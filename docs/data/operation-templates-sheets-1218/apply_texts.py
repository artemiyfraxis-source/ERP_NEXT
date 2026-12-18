"""Тексты карт SDR_BANANA и POT_COMPOUND (18.12.2026): прозвонка цепей до закрытия корпуса и заливки — одной транзакцией.

Лист пайки «× N» (G5) называет другой конец каждого провода; карта пайки штекера «банан» не говорила, как найти жилу и
прозвонить цепь, а заливка не требовала прозвонки (после заливки ошибку не исправить). Здесь — только тексты шагов существующих карт
(`texts.json`), нормы и строки БД.ОП не трогаются.

    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_texts.py                                  # пробный прогон
    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_texts.py --apply --rollback-out rb.json
    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_texts.py --rollback rb.json [--apply]

Без --apply всё откатывается. Шаги карты сейчас должны быть ровно теми, с которых снят `texts.json`: у замен — `old`, у вставок — `anchor` (текст шага, после
которого вставка); иначе отказ целиком — ничего не пишется. Повтор после записи — «уже так», без новой правки. Откат — только если карту не правили после записи. Каждая правка текста
даёт ЭТК с этой картой новую ревизию — скрипт печатает, какие это ЭТК.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4

from app.modules.techcards.operation_cards import normalize_record_edit
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.workflows import etk_refresh  # noqa: F401 — регистрирует триггер пересчёта ЭТК на запись шаблонов
from app.workflows.new_operation import LIBRARY_AGGREGATE, NewOperationUnitOfWork

AUTHOR = "Тексты карт, листы G5 — 18.12.2026"
ROLLBACK_AUTHOR = "Откат текстов карт, листы G5 — 18.12.2026"


class Refused(ValueError):
    """Состояние «до» не то, что ожидалось: ничего не пишется."""


def actor(name: str = AUTHOR) -> Actor:
    return Actor(id=UUID(int=0), name=name, department="Технолог")


def _card_record(card) -> dict:
    return {"name": card.name, "safety": card.safety, "defects": card.defects, "revision": card.revision,
            "steps": [{"kind": s.kind, "text": s.text, "tolerance": s.tolerance} for s in card.steps],
            "tooling": [dict(t.__dict__) for t in card.tooling]}


def card_hash(card) -> str:
    value = {"name": card.name, "safety": card.safety, "defects": card.defects, "revision": card.revision,
             "steps": [step.__dict__ for step in card.steps], "tooling": [tool.__dict__ for tool in card.tooling]}
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def new_steps(code: str, old: list[dict], edits: list[dict]) -> list[dict]:
    """Шаги после правок: замены проверяются по номеру и прежнему тексту, вставки — после номера прежней нумерации."""
    steps = [dict(step) for step in old]
    after: dict[int, list[dict]] = {}
    for edit in edits:
        if edit["op"] == "replace":
            at = edit["number"] - 1
            if at >= len(steps) or steps[at]["text"] != edit["old"]:
                raise Refused(f"{code}: шаг {edit['number']} сейчас не прежний — правка текста отменена")
            steps[at] = {**steps[at], "text": edit["new"], **({"tolerance": edit["tolerance"]} if "tolerance" in edit else {})}
        elif edit["op"] == "insert":
            at = edit["after"] - 1
            if at >= len(old) or old[at]["text"] != edit["anchor"]:
                raise Refused(f"{code}: шаг {edit['after']}, после которого вставка, сейчас не прежний — правка текста отменена")
            after.setdefault(edit["after"], []).append({"kind": edit["kind"], "text": edit["text"], "tolerance": edit.get("tolerance", "")})
        else:
            raise Refused(f"{code}: неизвестная правка {edit['op']}")
    out: list[dict] = []
    for number, step in enumerate(steps, start=1):
        out.append(step)
        out.extend(after.get(number, []))
    return out


def apply_texts(payload: list[dict], uow: NewOperationUnitOfWork, *, who: Actor, now: datetime) -> dict:
    result: dict = {"texts_edited": [], "texts_kept": [], "changes": []}
    rollback: dict = {"author": AUTHOR, "texts": {}}
    library = {row.code.casefold(): row for row in uow.operation_cards.sheets()}
    plan = []
    for item in payload:
        code = item["code"]
        row = library.get(code.casefold())
        if row is None:
            raise Refused(f"{code}: нет карты в библиотеке")
        was = _card_record(uow.operation_cards.get(row.id))
        replaced = [e for e in item["edits"] if e["op"] == "replace"]
        # Уже записано: все новые тексты стоят на своих местах — повтор не пишет.
        done = all(any(step["text"] == e["new"] for step in was["steps"]) for e in replaced) and all(
            any(step["text"] == e["text"] for step in was["steps"]) for e in item["edits"] if e["op"] == "insert")
        if done:
            result["texts_kept"].append(code)
            continue
        steps = new_steps(code, was["steps"], item["edits"])
        names = {tool["name"] for tool in was["tooling"]}
        tooling = [*was["tooling"], *({**tool, "number": str(len(was["tooling"]) + i + 1)}
                                        for i, tool in enumerate(t for t in item["add_tooling"] if t["name"] not in names))]
        plan.append((item, row, was, normalize_record_edit({**was, "steps": steps, "tooling": tooling}), steps, tooling))
    for item, row, was, new, steps, tooling in plan:
        code = item["code"]
        for _id, project, index, _product, status, revision, *_rest in uow.operation_cards.card_documents_using(row.id, code):
            result["changes"].append(f"{code} · ЭТК с картой: {project} {index} ({status}, ревизия {revision}) — после правки текста получит новую ревизию")
        uow.operation_cards.edit(code, new, changed_at=now, changed_by=who.name)
        result["texts_edited"].append(code)
        result["changes"].append(f"{code} · шагов {len(was['steps'])} → {len(steps)}, оснастки {len(was['tooling'])} → {len(tooling)}; название, безопасность, дефекты не тронуты")
        rollback["texts"][code] = {"id": row.id, "old": was, "hash": card_hash(new)}
        uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=LIBRARY_AGGREGATE, event_type="techcards.operation_template_text_edited",
                                 actor=who, occurred_at=now, details={"code": code, "steps": f"{len(was['steps'])} → {len(steps)}", "reason": item["reason"]}))
    uow.session.flush()
    result["rollback"] = rollback
    return result


def rollback(data: dict, uow: NewOperationUnitOfWork, *, who: Actor, now: datetime) -> dict[str, list[str]]:
    from app.modules.techcards.infrastructure import OperationCardTemplateRow

    if data.get("author") != AUTHOR:
        raise Refused("Файл отката не от этой записи")
    texts = []
    for code, saved in data.get("texts", {}).items():
        row = uow.session.get(OperationCardTemplateRow, saved["id"])
        if row is None:
            continue
        if card_hash(uow.operation_cards.get(row.id)) != saved["hash"]:
            raise Refused(f"Карту {code} правили после записи текста — откат отменён")
        texts.append((code, saved))
    for code, saved in texts:
        uow.operation_cards.edit(code, normalize_record_edit(saved["old"]), changed_at=now, changed_by=who.name)
    uow.session.flush()
    return {"texts_restored": sorted(code for code, _ in texts)}


def main(argv: list[str]) -> int:
    from sqlalchemy.orm import Session, sessionmaker

    from app.database import build_engine
    from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
    from app.shared.clock import moscow_now

    def option(name: str) -> str | None:
        return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else None

    apply = "--apply" in argv
    back, out = option("--rollback"), option("--rollback-out")
    sessions = sessionmaker(bind=build_engine(os.environ["ERP_DATABASE_URL"]), expire_on_commit=False, class_=Session)
    now = moscow_now()
    with NewOperationUnitOfWork(SqlAlchemyTechcardsUnitOfWork(sessions)) as uow:
        uow.serialise()
        try:
            if back:
                result, saved = rollback(json.loads(Path(back).read_text(encoding="utf-8")), uow, who=actor(ROLLBACK_AUTHOR), now=now), None
            else:
                payload = json.loads((Path(__file__).parent / "texts.json").read_text(encoding="utf-8"))
                result = apply_texts(payload, uow, who=actor(), now=now)
                saved = result.pop("rollback")
        except Refused as error:
            print(f"ОТКАЗ: {error}\nничего не записано — rolled back")
            return 2
        for line in result.pop("changes", []):
            print("  правка:", line)
        for outcome, codes in result.items():
            print(f"{outcome}: {len(codes)}" + (f" — {', '.join(codes)}" if codes else ""))
        if apply:
            if saved is not None and saved["texts"]:
                if not out:
                    print("нужен --rollback-out <файл> — ничего не записано, rolled back")
                    return 2
                Path(out).write_text(json.dumps(saved, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
                print(f"файл отката: {out}")
            uow.commit()
            print("COMMITTED")
        else:
            print("dry run — rolled back")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
