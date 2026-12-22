"""Тексты карт операций по проходу ЭТК 22.12.2026: 26 карт, одна транзакция — одна волна автоматических ревизий.

    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_texts.py                                  # пробный прогон с репетицией
    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_texts.py --apply --rollback-out rb.json
    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_texts.py --rollback rb.json [--apply]

Карта на базе должна быть ровно той, с которой снят `texts.json`: число шагов, у правимых шагов — прежние текст и допуск (`old`,
`anchor`), у названия, дефектов и безопасности — sha256 прежнего значения. Иначе отказ целиком: ни одна карта не пишется. Карта, где все
новые тексты уже стоят на своих местах, — «уже так», без записи. Переименование карты меняет и название в строке БД.ОП, как «Править» на
экране (`operation_card_save`). При записи и откате строки карт заблокированы (`FOR UPDATE`) до сверки: правка технолога не затирается.

Пробный прогон печатает по каждой карте, совпали ли прежние тексты, откатывает пробную запись и пересобирает все ЭТК новыми картами: сколько ревизий выйдет, у скольких операций усадки нет температуры материала и не остался ли в шагах незаполненный «‹…›» (код выхода 3).
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import select

from app.modules.references.application import FieldEdit, StaleRecordError, _edit_in, operation_code
from app.modules.references.domain import TechOperationTab
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork, TechOperationRecordRow
from app.modules.techcards import etk_derive
from app.modules.techcards.infrastructure import OperationCardTemplateRow
from app.modules.techcards.operation_cards import normalize_record_edit, takes_template
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.workflows import etk_refresh  # импорт ещё и регистрирует запрос пересчёта ЭТК на запись шаблонов
from app.workflows.new_operation import LIBRARY_AGGREGATE, NewOperationUnitOfWork
from app.workflows.operation_card_save import NAME_FIELDS
from app.workflows.techcard_build import Refs, load_refs

AUTHOR = "Тексты карт по проходу ЭТК — 22.12.2026"
ROLLBACK_AUTHOR = "Откат текстов карт по проходу ЭТК — 22.12.2026"
FIELDS = {"name": "название", "defects": "дефекты", "safety": "безопасность"}
STATUSES = {"revised": "новая ревизия", "refreshed": "черновик обновится", "unchanged": "без изменений"}
EVENT = "techcards.operation_record_edited"


class Refused(ValueError):
    """Состояние базы не то, что ожидалось: ничего не пишется."""


def load_payload() -> list[dict]:
    return json.loads((Path(__file__).parent / "texts.json").read_text(encoding="utf-8"))


def actor(name: str = AUTHOR) -> Actor:
    return Actor(id=UUID(int=0), name=name, department="Технолог")


def card_record(card) -> dict:
    return {"name": card.name, "safety": card.safety, "defects": card.defects, "revision": card.revision,
            "steps": [{"kind": s.kind, "text": s.text, "tolerance": s.tolerance} for s in card.steps],
            "tooling": [dict(t.__dict__) for t in card.tooling]}


def record_hash(card) -> str:
    """`card` — карта библиотеки или запись правки: у обеих одни и те же поля."""
    value = {"name": card.name, "safety": card.safety, "defects": card.defects, "revision": card.revision,
             "steps": [step.__dict__ for step in card.steps], "tooling": [tool.__dict__ for tool in card.tooling]}
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _tool_key(tool: dict) -> tuple[str, str]:
    return tool["name"], tool["inventory_number"]


def _target(edits: list[dict]) -> dict[int, dict]:
    """Номер шага после правки → {kind?, text, tolerance?}: где должны стоять новые тексты уже записанной карты."""
    out: dict[int, dict] = {}
    for edit in edits:
        if edit["op"] == "delete":
            continue
        own = edit["number"] if edit["op"] == "replace" else edit["after"]
        removed = sum(1 for other in edits if other["op"] == "delete" and other["number"] < own)
        inserted = sum(1 for other in edits if other["op"] == "insert" and other["after"] < own)
        if edit["op"] == "replace":
            out[own - removed + inserted] = {"text": edit["new"], "tolerance": edit.get("tolerance", edit["old_tolerance"])}
        else:
            out[own - removed + inserted + 1] = {"kind": edit["kind"], "text": edit["text"], "tolerance": edit["tolerance"]}
    return out


def is_done(item: dict, was: dict) -> bool:
    """Правка уже записана: число шагов, новые тексты на своих местах, поля и оснастка — новые."""
    edits = item["edits"]
    count = item["steps"] + sum({"insert": 1, "delete": -1}.get(edit["op"], 0) for edit in edits)
    names = {_tool_key(tool) for tool in was["tooling"]}
    return (len(was["steps"]) == count
            and all(was["steps"][number - 1].items() >= step.items() for number, step in _target(edits).items())
            and all(was[field] == item[field]["new"] for field in FIELDS if field in item)
            and all(_tool_key(tool) in names for tool in item["add_tooling"])
            and not any(_tool_key(tool) in names for tool in item["drop_tooling"]))


def mismatches(item: dict, was: dict) -> list[str]:
    """Чем карта на базе отличается от той, с которой снят `texts.json`; [] — все прежние тексты совпали."""
    steps = was["steps"]
    if len(steps) != item["steps"]:
        return [f"шагов {len(steps)}, а было {item['steps']}"]
    found = []
    for edit in item["edits"]:
        number = edit["after"] if edit["op"] == "insert" else edit["number"]
        now = steps[number - 1]
        if edit["op"] == "insert":
            if now["text"] != edit["anchor"]:
                found.append(f"шаг {number}, после которого вставка")
        elif now["text"] != edit["old"] or now["tolerance"] != edit["old_tolerance"]:
            found.append(f"шаг {number}")
    found += [label for field, label in FIELDS.items() if field in item and _sha(was[field]) != item[field]["old_sha256"]]
    names = {_tool_key(tool) for tool in was["tooling"]}
    found += [f"оснастка «{tool['name']}»" for tool in item["drop_tooling"] if _tool_key(tool) not in names]
    return found


def new_record(item: dict, was: dict) -> dict:
    """Запись карты после правки (прежние тексты уже сверены)."""
    by_number = {edit["number"]: edit for edit in item["edits"] if edit["op"] != "insert"}
    inserted = {edit["after"]: {"kind": edit["kind"], "text": edit["text"], "tolerance": edit["tolerance"]}
                for edit in item["edits"] if edit["op"] == "insert"}
    out = []
    for number, step in enumerate(was["steps"], start=1):
        edit = by_number.get(number)
        if edit is None:
            out.append(step)
        elif edit["op"] == "replace":
            out.append({**step, "text": edit["new"], "tolerance": edit.get("tolerance", step["tolerance"])})
        if number in inserted:
            out.append(inserted[number])
    drop = {_tool_key(tool) for tool in item["drop_tooling"]}
    names = {_tool_key(tool) for tool in was["tooling"]}
    return {**was, "steps": out, **{field: item[field]["new"] for field in FIELDS if field in item},
            "tooling": [*(tool for tool in was["tooling"] if _tool_key(tool) not in drop),
                        *(tool for tool in item["add_tooling"] if _tool_key(tool) not in names)]}


def _locked(uow: NewOperationUnitOfWork, codes: list[str]) -> dict[str, OperationCardTemplateRow]:
    """Строки карт под блокировкой до конца транзакции (SQLite её не знает) — по порядку id, чтобы не встретиться с другой записью."""
    rows = uow.session.scalars(select(OperationCardTemplateRow).where(OperationCardTemplateRow.code.in_(codes))
                               .order_by(OperationCardTemplateRow.id).with_for_update().execution_options(populate_existing=True))
    return {row.code: row for row in rows}


def _operation_rows(uow: NewOperationUnitOfWork, code: str) -> list:
    """Строки БД.ОП операции — под блокировкой."""
    found = [row.id for row in uow.tech_operations.list(tab=TechOperationTab.OPERATION, query="", limit=100_000)
             if operation_code(row.fields) == code]
    list(uow.session.scalars(select(TechOperationRecordRow).where(TechOperationRecordRow.id.in_(found))
                             .with_for_update().execution_options(populate_existing=True)))
    return [uow.tech_operations.get(row_id) for row_id in found]


def _rename_rows(uow: NewOperationUnitOfWork, code: str, name: str, now: datetime) -> list[dict]:
    """Название в строке БД.ОП — то же, что у карты (как `save_operation_card`); возвращает прежнее для отката."""
    saved = []
    for row in _operation_rows(uow, code):
        old = {key: row.fields[key] for key in NAME_FIELDS if key in row.fields and row.fields[key] != name}
        if old:
            _edit_in(row.id, tuple(FieldEdit(key, value, name) for key, value in old.items()), now, uow)
            saved.append({"id": str(row.id), "old": old, "name": name})
    return saved


def _audit(uow: NewOperationUnitOfWork, who: Actor, now: datetime, code: str, was: dict, new, reason: str, rows: list[dict]) -> None:
    uow.audit.add(AuditEvent(
        id=uuid4(), aggregate_id=LIBRARY_AGGREGATE, event_type=EVENT, actor=who, occurred_at=now,
        details={"code": code, "steps": str(len(new.steps)), "tooling": str(len(new.tooling)), "reason": reason,
                 **({"name": f"{was['name']} → {new.name}"} if new.name != was["name"] else {}),
                 **({"records": [row["id"] for row in rows], "fields": sorted({key for row in rows for key in row["old"]})} if rows else {})}))


def apply_texts(payload: list[dict], uow: NewOperationUnitOfWork, *, who: Actor, now: datetime) -> dict:
    library = _locked(uow, [item["code"] for item in payload])
    result: dict = {"edited": [], "kept": [], "changes": [], "rollback": {"author": AUTHOR, "texts": {}}}
    plan, refusals = [], []
    for item in payload:
        code = item["code"]
        row = library.get(code)
        if row is None:
            refusals.append(f"{code}: нет карты в библиотеке")
            continue
        was = card_record(uow.operation_cards.get(row.id))
        if is_done(item, was):
            result["kept"].append(code)
            continue
        if found := mismatches(item, was):
            refusals.append(f"{code}: не прежние — {', '.join(found)}")
            continue
        plan.append((item, row.id, was, normalize_record_edit(new_record(item, was))))
    if refusals:
        raise Refused("; ".join(refusals))
    for item, row_id, was, new in plan:
        code = item["code"]
        uow.operation_cards.edit(code, new, changed_at=now, changed_by=who.name)
        rows = _rename_rows(uow, code, new.name, now) if "name" in item else []
        _audit(uow, who, now, code, was, new, item["reason"], rows)
        fields = [label for field, label in FIELDS.items() if field in item]
        result["edited"].append(code)
        result["changes"].append(f"{code}: прежние тексты совпали ({len(item['edits']) + len(fields)} правок); шагов {len(was['steps'])} → {len(new.steps)}, "
                                 f"оснастки {len(was['tooling'])} → {len(new.tooling)}" + (f"; {', '.join(fields)}" if fields else "")
                                 + "".join(f"; строка БД.ОП «{' / '.join(row['old'].values())}» → «{new.name}»" for row in rows))
        result["rollback"]["texts"][code] = {"id": row_id, "old": was, "hash": record_hash(new), "rows": rows}
    uow.session.flush()
    return result


def rehearse(payload: list[dict], templates: tuple, uow, *, refs: Refs, now: datetime) -> tuple[list[str], int]:
    """Все ЭТК, пересобранные картами `templates` (только чтение): (строки отчёта, сколько шагов с незаполненным «‹…›»)."""
    codes = [item["code"] for item in payload]
    ids = {card.code: card.source_id for card in templates if card.code in codes}
    ctx = etk_refresh.Context(refs=refs, templates=templates, commit="", snapshot=refs.snapshot,
                              builder=etk_derive.builder_hash(), reason=etk_refresh.REASON_REFERENCE, now=now)
    lines, left, unknown = [], [], {}
    count = {"cards": 0, "revised": 0, "conflict": 0}
    for card in uow.techcards.list():
        if card.document is None:
            continue
        used = [code for code in codes if any(takes_template(op, ids[code], code) for op in card.document.get("operations") or [])]
        if not used:
            continue
        label = f"{card.project} {card.item_index}"
        updated, _revision, outcome = etk_refresh.evaluate(card, ctx, saved_sketches=tuple(uow.techcards.sketches(card.id))) \
            if card.inputs else (None, None, None)
        count["cards"] += 1
        count["revised"] += outcome is not None and outcome.status in ("revised", "refreshed")
        count["conflict"] += outcome is not None and outcome.status == "conflict"
        verdict = (f"конфликт: {'; '.join(item['message'] for item in outcome.conflicts)}" if outcome and outcome.status == "conflict"
                   else STATUSES.get(outcome.status, outcome.status) if outcome else "без исходных данных, не пересобирается")
        lines.append(f"  {label}: {', '.join(used)} — {verdict}")
        for op in (updated or card).document["operations"]:
            for step in (op.get("card") or {}).get("steps") or []:
                if "‹" in f"{step.get('text')} {step.get('tolerance')}":
                    left.append(f"  {label}, операция {op.get('position')} {op.get('code')}, шаг {step.get('number')}")
            if op.get("code") in codes and any(need.get("status") != "resolved" for need in (op.get("fields") or {}).get("shrinkRequirements") or []):
                unknown[card.id] = unknown.get(card.id, 0) + 1
    return [
        f"репетиция: ЭТК с этими картами {count['cards']}, новая ревизия у {count['revised']}, конфликт (новые тексты могли не встать — смотреть ниже) у {count['conflict']}", *lines,
        f"усадка без температуры материала: {sum(unknown.values())} операций в {len(unknown)} ЭТК — сначала записать строки БД.МАТ",
        f"незаполненных «‹…›» в шагах: {len(left)}" + (" — НЕ ЗАПИСЫВАТЬ" if left else ""), *left], len(left)


def rollback(data: dict, uow: NewOperationUnitOfWork, *, who: Actor, now: datetime) -> dict:
    if data.get("author") != AUTHOR:
        raise Refused("файл отката не от этой записи")
    library = _locked(uow, list(data["texts"]))
    refusals = [f"{code}: карты нет или её правили после записи" for code, saved in data["texts"].items()
                if code not in library or library[code].id != saved["id"] or record_hash(uow.operation_cards.get(saved["id"])) != saved["hash"]]
    if refusals:
        raise Refused("; ".join(refusals))
    for code, saved in data["texts"].items():
        old = normalize_record_edit(saved["old"])
        now_record = card_record(uow.operation_cards.get(saved["id"]))
        uow.operation_cards.edit(code, old, changed_at=now, changed_by=who.name)
        if saved["rows"]:
            _operation_rows(uow, code)
        for row in saved["rows"]:
            try:
                _edit_in(UUID(row["id"]), tuple(FieldEdit(key, row["name"], value) for key, value in row["old"].items()), now, uow)
            except (StaleRecordError, LookupError) as error:
                raise Refused(f"{code}: строку БД.ОП правили после записи — {error}") from error
        _audit(uow, who, now, code, now_record, old, "откат", saved["rows"])
    uow.session.flush()
    return {"restored": list(data["texts"])}


def main(argv: list[str]) -> int:
    import argparse

    from sqlalchemy.orm import Session, sessionmaker

    from app.database import build_engine
    from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork

    parser = argparse.ArgumentParser(description="Тексты карт операций по проходу ЭТК 22.12.2026")
    parser.add_argument("--apply", action="store_true", help="записать (без ключа — пробный прогон)")
    parser.add_argument("--rollback-out", type=Path, help="куда записать файл отката (новый файл)")
    parser.add_argument("--rollback", type=Path, help="вернуть прежние тексты из файла отката")
    args = parser.parse_args(argv)
    if args.apply and not args.rollback and (args.rollback_out is None or args.rollback_out.exists()):
        parser.error("для записи нужен --rollback-out <новый файл>")
    sessions = sessionmaker(bind=build_engine(os.environ["ERP_DATABASE_URL"]), expire_on_commit=False, class_=Session)
    now = datetime.now(UTC)
    labels = {"edited": "правятся", "kept": "уже так", "restored": "возвращены"}
    payload, templates, saved = load_payload(), (), None
    with NewOperationUnitOfWork(SqlAlchemyTechcardsUnitOfWork(sessions)) as uow:
        uow.serialise()
        try:
            if args.rollback:
                result = rollback(json.loads(args.rollback.read_text(encoding="utf-8")), uow, who=actor(ROLLBACK_AUTHOR), now=now)
            else:
                result = apply_texts(payload, uow, who=actor(), now=now)
                saved = result.pop("rollback")
        except Refused as error:
            print(f"ОТКАЗ: {error}\nничего не записано")
            return 2
        for line in result.pop("changes", []):
            print(line)
        for key, codes in result.items():
            print(f"{labels[key]}: {len(codes)}" + (f" — {', '.join(codes)}" if codes else ""))
        if args.apply:
            if saved is not None and saved["texts"]:
                with args.rollback_out.open("x", encoding="utf-8") as file:
                    file.write(json.dumps(saved, ensure_ascii=False, indent=1) + "\n")
                print(f"файл отката: {args.rollback_out}")
            uow.commit()
            print("ЗАПИСАНО")
            return 0
        templates = tuple(uow.operation_cards.list())
    # Пробная запись откачена и карты разблокированы: репетиция дальше только читает.
    left = 0
    if not args.rollback:
        refs = load_refs(lambda: SqlAlchemyReferencesUnitOfWork(sessions))
        with SqlAlchemyTechcardsUnitOfWork(sessions) as reading:
            lines, left = rehearse(payload, templates, reading, refs=refs, now=now)
        print("\n".join(lines))
    print("пробный прогон — ничего не записано")
    return 3 if left else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
