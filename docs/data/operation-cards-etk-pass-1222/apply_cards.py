"""Карты резки многожильного кабеля CUT_CABLE+1strip и CUT_CABLE+2strip со строками БД.ОП — одной транзакцией.

    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_cards.py                                  # пробный прогон
    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_cards.py --apply --rollback-out rb.json   # запись
    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_cards.py --rollback rb.json [--apply]     # откат

Скрипт только добавляет: карту (`payload.json`), строку БД.ОП — копию строки CUT_COAX+1strip / +2strip целиком, кроме номера и
названия, — и привязку станков карты к моделям БД.ОБ (`equipment_template_tools`: без неё ЭТК не знает модель станка).
Прежние карты, строки и ЭТК не меняются.

Отказ целиком, ничего не пишется (код выхода 2): норма строки CUT_COAX не та, что в payload; код уже есть с другим содержимым или в
архиве; станка с инвентарным номером карты нет или он не один. Повтор на записанной базе — «уже есть», без записи.
Откат удаляет ровно записанное — если карты и строки после записи не правили и карта не стоит ни в одной ЭТК.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import select

from app.modules.references.application import create_operation_row_in, operation_code
from app.modules.references.domain import ReferenceValidationError, TechOperationTab
from app.modules.references.equipment import INV_KEY, field, inv_key
from app.modules.references.infrastructure import (
    EquipmentModelRow, EquipmentRecordRow, EquipmentTemplateToolRow, TechOperationRecordRow,
)
from app.modules.references.technology import schema_columns
from app.modules.techcards.application import create_operation_templates_in, new_operation
from app.modules.techcards.infrastructure import OperationCardTemplateRow
from app.modules.techcards.operation_cards import normalize_record_edit
from app.modules.techcards.project_cards import TechcardValidationError
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.workflows import etk_refresh  # noqa: F401 — регистрирует запрос пересчёта ЭТК на запись шаблонов
from app.workflows.new_operation import LIBRARY_AGGREGATE, NewOperationUnitOfWork

AUTHOR = "Карты резки кабеля — 22.12.2026"
ROLLBACK_AUTHOR = "Откат карт резки кабеля — 22.12.2026"
REASON = "многожильный кабель режется по своей карте, не по карте коаксиала; станок и нормы — строки {analog}"
OP = TechOperationTab.OPERATION


class Refused(ValueError):
    """Состояние базы не то, что ожидалось: ничего не пишется."""


def load_payload() -> list[dict]:
    return json.loads((Path(__file__).parent / "payload.json").read_text(encoding="utf-8"))


def actor(name: str = AUTHOR) -> Actor:
    return Actor(id=UUID(int=0), name=name, department="Технолог")


def card_hash(card) -> str:
    """Хеш того, что пишет запись; `card` — карта библиотеки или запись правки (поля одни и те же)."""
    value = {"name": card.name, "safety": card.safety, "defects": card.defects, "revision": card.revision,
             "steps": [step.__dict__ for step in card.steps], "tooling": [tool.__dict__ for tool in card.tooling]}
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _number(value: object) -> Decimal | None:
    try:
        return Decimal(str(value or "").strip().replace("\u00a0", "").replace(",", "."))
    except InvalidOperation:
        return None


def _operation_rows(uow: NewOperationUnitOfWork, code: str) -> list:
    """Строки БД.ОП операции — под блокировкой до конца транзакции (SQLite её не знает)."""
    found = [row.id for row in uow.tech_operations.list(tab=OP, query="", limit=100_000)
             if operation_code(row.fields).casefold() == code.casefold()]
    list(uow.session.scalars(select(TechOperationRecordRow).where(TechOperationRecordRow.id.in_(found))
                             .order_by(TechOperationRecordRow.id).with_for_update().execution_options(populate_existing=True)))
    return [uow.tech_operations.get(row_id) for row_id in found]


def _analog_row(uow: NewOperationUnitOfWork, item: dict):
    code = item["analog"]
    rows = _operation_rows(uow, code)
    if len(rows) != 1:
        raise Refused(f"{item['code']}: строк {code} в БД.ОП {len(rows)}, нужна одна")
    now = {key: rows[0].fields.get(key) for key in item["norms"]}
    if any(_number(now[key]) is None or _number(now[key]) != _number(value) for key, value in item["norms"].items()):
        raise Refused(f"{item['code']}: норма {code} не та, с которой снята карта (есть {now}, ждали {item['norms']})")
    return rows[0]


def _same_row(row, analog, name: str) -> bool:
    """Строка — копия аналога: отличаются только номер и название (ключи схемы и их колонки)."""
    columns = schema_columns(OP.value, row.fields)
    own = {key for name_key in ("opNumber", "opName") for key in (name_key, columns.get(name_key, name_key))}
    keys = (set(row.fields) | set(analog.fields)) - own
    return str(row.fields.get("opName") or "") == name and all(
        str(row.fields.get(key) or "") == str(analog.fields.get(key) or "") for key in keys)


def _machines(uow: NewOperationUnitOfWork, code: str, edit) -> dict[int, UUID]:
    """Место строки «Оборудование» в оснастке карты → модель БД.ОБ единственного станка с этим инвентарным номером."""
    found = {}
    units = list(uow.session.scalars(select(EquipmentRecordRow)))
    for position, tool in enumerate(edit.tooling):
        if tool.section != "Оборудование":
            continue
        own = [unit for unit in units if inv_key(field(unit.fields, INV_KEY, "inventoryNumber")) == inv_key(tool.inventory_number)]
        model = uow.session.get(EquipmentModelRow, own[0].equipment_model_id) if len(own) == 1 else None
        if model is None or model.role != "operational":
            raise Refused(f"{code}: станок {tool.inventory_number} — в БД.ОБ единиц {len(own)}, нужна одна с моделью")
        found[position] = model.id
    return found


def _audit(uow: NewOperationUnitOfWork, event_type: str, who: Actor, now: datetime, details: dict[str, str]) -> None:
    uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=LIBRARY_AGGREGATE, event_type=event_type, actor=who, occurred_at=now,
                             details=details))


def apply_cards(payload: list[dict], uow: NewOperationUnitOfWork, *, who: Actor, now: datetime) -> dict:
    """Записывает недостающее в открытую транзакцию (ничего не фиксирует); любое неожиданное «до» — `Refused` до первой записи."""
    result: dict = {"cards": [], "rows": [], "machines": [], "kept": [], "rollback": {"author": AUTHOR, "cards": {}, "rows": {}}}
    plan = []
    for item in payload:
        code, edit = item["code"], normalize_record_edit(item["record"])
        analog = _analog_row(uow, item)
        card = next(iter(uow.session.scalars(select(OperationCardTemplateRow).where(OperationCardTemplateRow.code == code))), None)
        if card is not None and card_hash(uow.operation_cards.get(card.id)) != card_hash(edit):
            raise Refused(f"{code}: карта уже есть с другим содержимым (правил {card.edited_by or card.saved_by or 'неизвестно кто'})")
        rows = _operation_rows(uow, code)
        if len(rows) > 1 or (rows and not _same_row(rows[0], analog, edit.name)):
            raise Refused(f"{code}: строка БД.ОП уже есть и не равна копии {item['analog']}")
        plan.append((item, edit, card, rows, _machines(uow, code, edit)))
    for item, edit, card, rows, machines in plan:
        code = item["code"]
        if card is None:
            create_operation_templates_in(new_operation(code, edit.name, "", item["category"]), who, now, uow)
            uow.operation_cards.edit(code, edit, changed_at=now, changed_by=who.name)
            uow.session.flush()
            result["cards"].append(code)
        if not rows:
            row = create_operation_row_in(code, edit.name, item["analog"], uow)
            result["rows"].append(code)
            result["rollback"]["rows"][code] = {"id": str(row.id)}
        card_id = uow.session.scalars(select(OperationCardTemplateRow.id).where(OperationCardTemplateRow.code == code)).one()
        linked = 0
        for position, model_id in machines.items():
            tool = edit.tooling[position]
            values = {"tool_name": tool.name, "inventory_number": tool.inventory_number, "model_id": model_id, "candidates": 1}
            link = uow.session.get(EquipmentTemplateToolRow, (card_id, position))
            if link is None:
                uow.session.add(EquipmentTemplateToolRow(template_id=card_id, position=position, **values))
                linked += 1
            elif any(getattr(link, key) != value for key, value in values.items()):
                raise Refused(f"{code}: станок {tool.inventory_number} привязан к другой модели")
        if linked:
            result["machines"].append(code)
        if card is None:
            result["rollback"]["cards"][code] = {"id": card_id, "hash": card_hash(uow.operation_cards.get(card_id))}
        if card is None or not rows or linked:
            _audit(uow, "techcards.operation_template_created", who, now, {
                "code": code, "name": edit.name, "steps": str(len(edit.steps)), "tooling": str(len(edit.tooling)),
                "card": "создана" if card is None else "была", "row": "была" if rows else f"копия {item['analog']}",
                "reason": REASON.format(analog=item["analog"])})
        else:
            result["kept"].append(code)
    uow.session.flush()
    for code, saved in result["rollback"]["rows"].items():
        saved["fields"] = dict(uow.tech_operations.get(UUID(saved["id"])).fields)
    return result


def rollback(data: dict, uow: NewOperationUnitOfWork, *, who: Actor, now: datetime) -> dict:
    if data.get("author") != AUTHOR:
        raise Refused("файл отката не от этой записи")
    cards, rows = [], []
    for code, saved in data["cards"].items():
        row = uow.session.get(OperationCardTemplateRow, saved["id"], with_for_update=True)
        if row is None:
            continue
        if row.code != code or card_hash(uow.operation_cards.get(row.id)) != saved["hash"]:
            raise Refused(f"карту {code} правили после записи")
        if used := uow.operation_cards.card_documents_using(row.id, code):
            names = ", ".join(f"{project} {item}" for _id, project, item, *_rest in used[:5])
            raise Refused(f"карта {code} уже стоит в ЭТК ({len(used)}: {names})")
        cards.append(row)
    for code, saved in data["rows"].items():
        found = next((row for row in _operation_rows(uow, code) if str(row.id) == saved["id"]), None)
        if found is None:
            continue
        if dict(found.fields) != saved["fields"]:
            raise Refused(f"строку БД.ОП {code} правили после записи")
        rows.append((code, found.id))
    for row in cards:
        for link in uow.session.scalars(select(EquipmentTemplateToolRow).where(EquipmentTemplateToolRow.template_id == row.id)):
            uow.session.delete(link)
        uow.session.delete(row)
    for _code, row_id in rows:
        uow.tech_operations.delete(row_id)
    done = {"cards_deleted": [row.code for row in cards], "rows_deleted": [code for code, _ in rows]}
    if cards or rows:
        _audit(uow, "techcards.operation_template_deleted", who, now, {
            "codes": "; ".join(done["cards_deleted"]), "rows": "; ".join(done["rows_deleted"]), "reason": "откат карт резки кабеля"})
    uow.session.flush()
    return done


def using(payload: list[dict], uow: NewOperationUnitOfWork) -> int:
    """Сколько ЭТК стоят на новых кодах: 0 — запись не меняет ни одной и ревизий не выпускает."""
    ids = {}
    for item in payload:
        card_id = uow.session.scalar(select(OperationCardTemplateRow.id).where(OperationCardTemplateRow.code == item["code"]))
        ids |= {found[0]: found for found in uow.operation_cards.card_documents_using(card_id or "", item["code"])}
    return len(ids)


LABELS = {"cards": "карт создано", "rows": "строк БД.ОП создано", "machines": "станки привязаны", "kept": "уже есть",
          "cards_deleted": "карт удалено", "rows_deleted": "строк БД.ОП удалено"}


def main(argv: list[str]) -> int:
    import argparse

    from sqlalchemy.orm import Session, sessionmaker

    from app.database import build_engine
    from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Карты резки многожильного кабеля 22.12.2026")
    parser.add_argument("--apply", action="store_true", help="записать (без ключа — пробный прогон)")
    parser.add_argument("--rollback-out", type=Path, help="куда записать файл отката (новый файл)")
    parser.add_argument("--rollback", type=Path, help="удалить записанное по файлу отката")
    args = parser.parse_args(argv)
    if args.apply and not args.rollback and (args.rollback_out is None or args.rollback_out.exists()):
        parser.error("для записи нужен --rollback-out <новый файл>")
    engine = build_engine(os.environ["ERP_DATABASE_URL"])
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    payload, saved, now = load_payload(), None, datetime.now(UTC)
    try:
        with NewOperationUnitOfWork(SqlAlchemyTechcardsUnitOfWork(sessions)) as uow:
            uow.serialise()
            try:
                if args.rollback:
                    result = rollback(json.loads(args.rollback.read_text(encoding="utf-8")), uow, who=actor(ROLLBACK_AUTHOR), now=now)
                else:
                    result = apply_cards(payload, uow, who=actor(), now=now)
                    saved = result.pop("rollback")
            except (Refused, ReferenceValidationError, TechcardValidationError) as error:
                print(f"ОТКАЗ: {error}\nничего не записано")
                return 2
            for key, codes in result.items():
                print(f"{LABELS[key]}: {len(codes)}" + (f" — {', '.join(codes)}" if codes else ""))
            print(f"ЭТК с этими картами: {using(payload, uow)}")
            if not args.apply:
                print("пробный прогон — ничего не записано")
                return 0
            if saved is not None and (saved["cards"] or saved["rows"]):
                with args.rollback_out.open("x", encoding="utf-8") as file:
                    file.write(json.dumps(saved, ensure_ascii=False, indent=1) + "\n")
                print(f"файл отката: {args.rollback_out}")
            uow.commit()
            print("ЗАПИСАНО")
            return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
