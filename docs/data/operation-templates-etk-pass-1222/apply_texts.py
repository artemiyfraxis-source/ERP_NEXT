"""Тексты карт операций по проходу ЭТК 22.12.2026: 26 карт, одна транзакция — одна волна автоматических ревизий.

    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_texts.py                                  # пробный прогон
    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_texts.py --apply --rollback-out rb.json
    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_texts.py --rollback rb.json [--apply]

Без --apply всё откатывается. Карта на базе должна быть ровно той, с которой снят `texts.json`: число шагов, у правимых шагов — прежние
текст и допуск (`old`, `anchor`), у названия, дефектов и безопасности — sha256 прежнего значения. Иначе отказ целиком: ни одна карта не
пишется. Карта, где все новые тексты уже стоят на своих местах, — «уже так», без записи. Откат — только если карту не правили после записи.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from app.modules.techcards.operation_cards import normalize_record_edit
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.workflows import etk_refresh  # noqa: F401 — регистрирует запрос пересчёта ЭТК на запись шаблонов
from app.workflows.new_operation import LIBRARY_AGGREGATE, NewOperationUnitOfWork

AUTHOR = "Тексты карт по проходу ЭТК — 22.12.2026"
ROLLBACK_AUTHOR = "Откат текстов карт по проходу ЭТК — 22.12.2026"
FIELDS = {"name": "название", "defects": "дефекты", "safety": "безопасность"}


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


def new_record(item: dict, was: dict) -> dict:
    """Запись карты после правки; любое расхождение с `texts.json` — отказ."""
    code, steps = item["code"], was["steps"]
    if len(steps) != item["steps"]:
        raise Refused(f"{code}: в карте {len(steps)} шагов, а было {item['steps']} — карту правили")
    replaced: dict[int, dict] = {}
    inserted: dict[int, dict] = {}
    deleted: set[int] = set()
    for edit in item["edits"]:
        number = edit["after"] if edit["op"] == "insert" else edit["number"]
        now = steps[number - 1]
        if edit["op"] == "insert":
            if now["text"] != edit["anchor"]:
                raise Refused(f"{code}: шаг {number}, после которого вставка, сейчас другой")
            inserted[number] = {"kind": edit["kind"], "text": edit["text"], "tolerance": edit["tolerance"]}
            continue
        if now["text"] != edit["old"] or now["tolerance"] != edit["old_tolerance"]:
            raise Refused(f"{code}: шаг {number} сейчас другой")
        if edit["op"] == "delete":
            deleted.add(number)
        else:
            replaced[number] = {**now, "text": edit["new"], "tolerance": edit.get("tolerance", now["tolerance"])}
    out = []
    for number, step in enumerate(steps, start=1):
        if number not in deleted:
            out.append(replaced.get(number, step))
        if number in inserted:
            out.append(inserted[number])
    record = {**was, "steps": out}
    for field, label in FIELDS.items():
        if field in item:
            if _sha(was[field]) != item[field]["old_sha256"]:
                raise Refused(f"{code}: {label} сейчас другое")
            record[field] = item[field]["new"]
    drop = {_tool_key(tool) for tool in item["drop_tooling"]}
    names = {_tool_key(tool) for tool in was["tooling"]}
    if not drop <= names:
        raise Refused(f"{code}: в оснастке нет строки, которую правка убирает")
    record["tooling"] = [*(tool for tool in was["tooling"] if _tool_key(tool) not in drop),
                         *(tool for tool in item["add_tooling"] if _tool_key(tool) not in names)]
    return record


def _affected(uow: NewOperationUnitOfWork, edited: list[tuple[str, str]]) -> list[str]:
    """Каких ЭТК коснётся запись и в скольких операциях усадки у них нет температуры материала (сначала — строки БД.МАТ)."""
    cards: dict[object, dict] = {}
    for row_id, code in edited:
        for card_id, project, index, _product, status, revision, _manual, document, _inputs in uow.operation_cards.card_documents_using(row_id, code):
            found = cards.setdefault(card_id, {"name": f"{project} {index} ({status}, ревизия {revision})", "codes": [], "document": document})
            found["codes"].append(code)
    lines = [f"ЭТК с правимыми картами: {len(cards)} — их пересчитает одна волна; ревизию получат те, чей текст изменится"]
    lines += [f"  {card['name']}: {', '.join(card['codes'])}" for card in cards.values()]
    shrink = {code for _id, code in edited if code.startswith("HEAT_")}
    unknown = {card_id: sum(1 for op in card["document"].get("operations") or [] if op.get("code") in shrink
                            and any(need.get("status") != "resolved" for need in (op.get("fields") or {}).get("shrinkRequirements") or []))
               for card_id, card in cards.items()}
    lines.append(f"усадка без температуры материала (шаг напечатает «не задано — проверить»): {sum(unknown.values())} операций в "
                 f"{sum(1 for count in unknown.values() if count)} ЭТК — сначала записать строки БД.МАТ")
    return lines


def apply_texts(payload: list[dict], uow: NewOperationUnitOfWork, *, who: Actor, now: datetime) -> dict:
    library = {row.code.casefold(): row for row in uow.operation_cards.sheets()}
    result: dict = {"edited": [], "kept": [], "changes": [], "rollback": {"author": AUTHOR, "texts": {}}}
    plan, refusals = [], []
    for item in payload:
        code = item["code"]
        row = library.get(code.casefold())
        if row is None:
            refusals.append(f"{code}: нет карты в библиотеке")
            continue
        was = card_record(uow.operation_cards.get(row.id))
        if is_done(item, was):
            result["kept"].append(code)
            continue
        try:
            plan.append((item, row, was, normalize_record_edit(new_record(item, was))))
        except Refused as error:
            refusals.append(str(error))
    if refusals:
        raise Refused("; ".join(refusals))
    if plan:
        result["changes"] += _affected(uow, [(row.id, row.code) for _item, row, _was, _new in plan])
    for item, row, was, new in plan:
        code = row.code
        uow.operation_cards.edit(code, new, changed_at=now, changed_by=who.name)
        counts = f"{len(was['steps'])} → {len(new.steps)}"
        fields = [label for field, label in FIELDS.items() if field in item]
        result["edited"].append(code)
        result["changes"].append(f"{code}: шагов {counts}, оснастки {len(was['tooling'])} → {len(new.tooling)}"
                                 + (f"; {', '.join(fields)}" if fields else ""))
        result["rollback"]["texts"][code] = {"id": row.id, "old": was, "hash": record_hash(new)}
        uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=LIBRARY_AGGREGATE, event_type="techcards.operation_template_text_edited",
                                 actor=who, occurred_at=now, details={"code": code, "steps": counts, "reason": item["reason"]}))
    uow.session.flush()
    return result


def rollback(data: dict, uow: NewOperationUnitOfWork, *, who: Actor, now: datetime) -> dict:
    if data.get("author") != AUTHOR:
        raise Refused("файл отката не от этой записи")
    library = {row.id: row for row in uow.operation_cards.sheets()}
    for code, saved in data["texts"].items():
        if saved["id"] not in library:
            raise Refused(f"{code}: карты нет в библиотеке")
        if record_hash(uow.operation_cards.get(saved["id"])) != saved["hash"]:
            raise Refused(f"{code}: карту правили после записи текста")
    for code, saved in data["texts"].items():
        uow.operation_cards.edit(library[saved["id"]].code, normalize_record_edit(saved["old"]), changed_at=now, changed_by=who.name)
        uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=LIBRARY_AGGREGATE, event_type="techcards.operation_template_text_edited",
                                 actor=who, occurred_at=now, details={"code": code, "steps": str(len(saved["old"]["steps"])), "reason": "откат"}))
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
    with NewOperationUnitOfWork(SqlAlchemyTechcardsUnitOfWork(sessions)) as uow:
        uow.serialise()
        saved = None
        try:
            if args.rollback:
                result = rollback(json.loads(args.rollback.read_text(encoding="utf-8")), uow, who=actor(ROLLBACK_AUTHOR), now=now)
            else:
                result = apply_texts(load_payload(), uow, who=actor(), now=now)
                saved = result.pop("rollback")
        except Refused as error:
            print(f"ОТКАЗ: {error}\nничего не записано")
            return 2
        for line in result.pop("changes", []):
            print(line)
        labels = {"edited": "правятся", "kept": "уже так", "restored": "возвращены"}
        for key, codes in result.items():
            print(f"{labels[key]}: {len(codes)}" + (f" — {', '.join(codes)}" if codes else ""))
        if not args.apply:
            print("пробный прогон — ничего не записано")
            return 0
        if saved is not None and saved["texts"]:
            with args.rollback_out.open("x", encoding="utf-8") as file:
                file.write(json.dumps(saved, ensure_ascii=False, indent=1) + "\n")
            print(f"файл отката: {args.rollback_out}")
        uow.commit()
        print("ЗАПИСАНО")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
