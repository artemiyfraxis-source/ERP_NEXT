"""Карта INS_TUT_long «Монтаж длинной трубки» и строка БД.ОП к ней, ОДНОЙ транзакцией (17.12.2026).

Новый код: монтаж длинной трубки (ПВХ или ТУТ до усадки) на ствол или ветвь жгута. Строка БД.ОП — «Погонный»: 5 с на место
плюс 20 с на метр трубки (скорость проката 0,05 м/с, ход инструмента 5 с × 1); основа — INS_гофра_неразрез (25 с). Нормы
предварительные (оценка координатора) — проверить. Существующие карты и строки БД.ОП скрипт не меняет: он только добавляет.

    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_templates.py payload.json                 # пробный прогон
    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_templates.py payload.json --apply --rollback-out rb.json
    ERP_DATABASE_URL=... PYTHONPATH=backend python apply_templates.py --rollback rb.json [--apply]

Без --apply всё откатывается (карта, строка, журнал, очередь пересчёта ЭТК). Проверки «до», повтор, отказ и откат — как у
docs/data/operation-templates-389k3-1217/apply_templates.py (тот же код): аналог и его нормы должны совпасть с payload;
карта, правленая человеком, или строка с другими нормами — отказ целиком, ничего не пишется.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import select

from app.modules.references.application import FieldEdit, _edit_in, create_operation_row_in, operation_code
from app.modules.references.domain import TechOperationTab
from app.modules.references.technology import schema_columns, schema_keys
from app.modules.techcards.application import create_operation_templates_in, new_operation
from app.modules.techcards.infrastructure import OperationCardTemplateRow
from app.modules.techcards.operation_cards import normalize_record_edit
from app.modules.techcards.template_sheets import make_template_id
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.workflows import etk_refresh  # noqa: F401 — регистрирует триггер пересчёта ЭТК на запись шаблонов
from app.workflows.new_operation import LIBRARY_AGGREGATE, NewOperationUnitOfWork

AUTHOR = "Карта INS_TUT_long — 17.12.2026"
ROLLBACK_AUTHOR = "Откат карты INS_TUT_long — 17.12.2026"
REASON = "новая карта INS_TUT_long «Монтаж длинной трубки» (норма предварительная — проверить)"
CODES = ("INS_TUT_long",)
OUTCOMES = ("created", "unchanged", "rows_created", "rows_kept", "refused", "rows_edited", "edits_kept", "texts_edited", "texts_kept")


class Refused(ValueError):
    """Состояние «до» не то, что ожидалось: ничего не пишется."""


def actor(name: str = AUTHOR) -> Actor:
    return Actor(id=UUID(int=0), name=name, department="Технолог")


def _event(event_type: str, who: Actor, now: datetime, details: dict[str, str]) -> AuditEvent:
    return AuditEvent(id=uuid4(), aggregate_id=LIBRARY_AGGREGATE, event_type=event_type, actor=who, occurred_at=now,
                      details=details)


def _rows(uow: NewOperationUnitOfWork) -> dict[str, object]:
    found: dict[str, object] = {}
    for record in uow.tech_operations.list(tab=TechOperationTab.OPERATION, query="", limit=100_000):
        code = operation_code(record.fields)
        if code and code.casefold() in {key.casefold() for key in found}:
            raise Refused(f"Неоднозначный код БД.ОП: {code}")
        found[code] = record
    return found


def _cell(record, key: str) -> str:
    columns = schema_columns(TechOperationTab.OPERATION.value, record.fields)
    column = columns.get(key, key)
    if column not in record.fields:
        raise Refused(f"В строке БД.ОП «{operation_code(record.fields)}» нет колонки «{column}»")
    return str(record.fields[column] or "")


def _norms_of(record, keys) -> dict[str, str]:
    return {key: _cell(record, key) for key in keys}


def _edit_row(record, changes: dict[str, str], now: datetime, uow: NewOperationUnitOfWork) -> None:
    """Ячейки строки БД.ОП по тем же правилам, что правка на экране (`_edit_in`): колонка схемы или имя колонки."""
    columns = schema_columns(TechOperationTab.OPERATION.value, record.fields)
    edits = []
    for key, value in changes.items():
        column = columns.get(key, key)
        if column not in record.fields:
            raise Refused(f"В строке БД.ОП «{operation_code(record.fields)}» нет колонки «{column}»")
        if str(record.fields[column] or "") != value:
            edits.append(FieldEdit(field=column, old=record.fields[column], value=value))
    if edits:
        _edit_in(record.id, tuple(edits), now, uow)


def _card_record(card) -> dict:
    """Карта как запись для `normalize_record_edit`: название, безопасность, дефекты, ревизия, шаги (вид, текст, допуск), оснастка."""
    return {"name": card.name, "safety": card.safety, "defects": card.defects, "revision": card.revision,
            "steps": [{"kind": s.kind, "text": s.text, "tolerance": s.tolerance} for s in card.steps],
            "tooling": [dict(t.__dict__) for t in card.tooling]}


def card_hash(card) -> str:
    """Хеш того, что пишет запись: название, безопасность, дефекты, ревизия, шаги, оснастка."""
    value = {"name": card.name, "safety": card.safety, "defects": card.defects, "revision": card.revision,
             "steps": [step.__dict__ for step in card.steps], "tooling": [tool.__dict__ for tool in card.tooling]}
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _same_row(record, analog, norms: dict[str, str]) -> bool:
    """Строка кода = копия строки аналога с нормами payload: свои — только номер, название и ячейки норм. Ключи схемы
    (opNumber, tOp …) — производные колонок, сверяются через колонки."""
    if any(_cell(record, key) != value for key, value in norms.items()):
        return False
    columns = schema_columns(TechOperationTab.OPERATION.value, record.fields)
    own = {columns.get(key, key) for key in (*norms, "opNumber", "opName")} | set(schema_keys(TechOperationTab.OPERATION.value))
    shared = (set(record.fields) | set(analog.fields)) - own
    return all(str(record.fields.get(key) or "") == str(analog.fields.get(key) or "") for key in shared)


def apply_payload(payload: list[dict], uow: NewOperationUnitOfWork, *, who: Actor, now: datetime,
                  edits: list[dict] | None = None, texts: list[dict] | None = None) -> dict:
    """Payload в открытую единицу работы (ничего не фиксирует). Исходы по кодам и данные для файла отката.
    Любое неожиданное «до» — `Refused` до первой записи."""
    if [item["code"] for item in payload] != list(CODES):
        raise Refused(f"payload — не те коды: {[item['code'] for item in payload]}")
    result: dict = {outcome: [] for outcome in OUTCOMES}
    rollback: dict = {"author": AUTHOR, "templates": {}, "rows": {}}
    rows = _rows(uow)
    library = {row.code.casefold(): row for row in uow.operation_cards.sheets()}
    plan = []
    # 1. Только чтение: всё «до» сверяется раньше первой записи.
    for item in payload:
        code, spec, analog = item["code"], item["create"]["row"], item["analog"]
        edit = normalize_record_edit(item["record"])
        if spec["copy_of"] != analog["code"] or set(spec["norms"]) != set(analog["norms"]):
            raise Refused(f"{code}: аналог строки и аналог норм расходятся в payload")
        source = rows.get(analog["code"])
        if source is None:
            raise Refused(f"{code}: нет строки-аналога БД.ОП {analog['code']}")
        if _norms_of(source, analog["norms"]) != analog["norms"]:
            raise Refused(f"{code}: нормы аналога {analog['code']} не те, с которых взята норма "
                          f"(есть {_norms_of(source, analog['norms'])}, ждали {analog['norms']})")
        row = library.get(code.casefold())
        if row is None:
            template_id = make_template_id(f"{code} | {edit.name}", ())
            if uow.operation_cards.sheet(template_id) is not None:
                raise Refused(f"{code}: id карты {template_id} занят другой картой")
            card_state = "create"
        else:
            card = uow.operation_cards.get(row.id)
            if row.code != code or row.edited_by != AUTHOR or row.saved_by != AUTHOR or card_hash(card) != card_hash(edit):
                raise Refused(f"{code}: карта уже есть и не совпадает с payload (код {row.code}, правил {row.edited_by})")
            card_state = "same"
        existing = next((record for key, record in rows.items() if key.casefold() == code.casefold()), None)
        if existing is None:
            row_state = "create"
        elif operation_code(existing.fields) == code and _same_row(existing, source, spec["norms"]):
            row_state = "same"
        else:
            raise Refused(f"{code}: строка БД.ОП уже есть и не равна копии {analog['code']} с нормами payload")
        plan.append((item, edit, card_state, row_state))
    # 2. Запись.
    for item, edit, card_state, row_state in plan:
        code, spec, analog = item["code"], item["create"]["row"], item["analog"]
        made = ""
        if card_state == "create":
            create_operation_templates_in(new_operation(code, edit.name, "", item["create"]["category"]), who, now, uow)
            uow.operation_cards.edit(code, edit, changed_at=now, changed_by=who.name)
            result["created"].append(code)
        else:
            result["unchanged"].append(code)
        if row_state == "create":
            record = create_operation_row_in(code, spec["name"], spec["copy_of"], uow)
            _edit_row(record, spec["norms"], now, uow)
            result["rows_created"].append(code)
            made = (f"строка БД.ОП по аналогу {analog['code']} {analog['factor']}: "
                    + "; ".join(f"{key} = {value}" for key, value in spec["norms"].items() if value)
                    + f" — {analog['note']}")
        else:
            result["rows_kept"].append(code)
        if card_state == "create" or row_state == "create":
            uow.audit.add(_event("techcards.operation_template_created", who, now, {
                "code": code, "name": edit.name, "steps": str(len(edit.steps)), "tooling": str(len(edit.tooling)),
                "card": "создана" if card_state == "create" else "была", "row": made or "была", "reason": REASON,
            }))
    # 3. Правки ячеек существующих строк (`edits`: код, ячейки «было» → «станет»): только если сейчас ровно «было» (или уже «станет»).
    rollback["edits"] = {}
    result["changes"] = []
    current_rows = _rows(uow)
    for edit in edits or []:
        record = current_rows.get(edit["code"])
        if record is None:
            raise Refused(f"{edit['code']}: нет строки БД.ОП для правки")
        now_values = _norms_of(record, edit["new"])
        if now_values == edit["new"]:
            result["edits_kept"].append(edit["code"])
        elif now_values == edit["old"]:
            _edit_row(record, edit["new"], now, uow)
            result["rows_edited"].append(edit["code"])
            rollback["edits"][edit["code"]] = {"id": str(record.id), "old": edit["old"], "new": edit["new"]}
            uow.audit.add(_event("techcards.operation_row_edited", who, now, {
                "code": edit["code"], "cells": "; ".join(f"{key}: «{edit['old'][key]}» → «{edit['new'][key]}»" for key in edit["new"]),
                "reason": edit["note"]}))
        else:
            raise Refused(f"{edit['code']}: ячейки строки сейчас {now_values}, ждали {edit['old']} — правка отменена")
        for key in edit["new"]:
            result["changes"].append(f"{edit['code']} · {key}: «{now_values[key]}» → «{edit['new'][key]}»"
                                     + (" (уже так)" if now_values == edit["new"] else ""))
    # 4. Тексты прод-карт HEAT_*_long (`texts`): шаги заменяются, только если сейчас ровно прежние; остальное — как в карте.
    rollback["texts"] = {}
    library = {row.code.casefold(): row for row in uow.operation_cards.sheets()}
    for item in texts or []:
        code = item["code"]
        row = library.get(code.casefold())
        if row is None:
            raise Refused(f"{code}: нет карты в библиотеке для правки текста")
        was = _card_record(uow.operation_cards.get(row.id))
        used = uow.operation_cards.card_documents_using(row.id, code)
        for _id, project, index, _product, status, revision, *_rest in used:
            result["changes"].append(f"{code} · ЭТК с картой: {project} {index} ({status}, ревизия {revision}) — после правки текста получит новую ревизию")
        if was["steps"] == item["steps"]:
            result["texts_kept"].append(code)
            continue
        if was["steps"] != item["old_steps"]:
            raise Refused(f"{code}: шаги карты сейчас не прежние (правили после 03.12?) — правка текста отменена")
        tooling = [*was["tooling"], *(tool for tool in item["add_tooling"] if tool["name"] not in {t["name"] for t in was["tooling"]})]
        new = normalize_record_edit({**was, "steps": item["steps"], "tooling": tooling})
        uow.operation_cards.edit(code, new, changed_at=now, changed_by=who.name)
        result["texts_edited"].append(code)
        result["changes"].append(f"{code} · шагов {len(was['steps'])} → {len(item['steps'])}, оснастки {len(was['tooling'])} → {len(tooling)}; название, безопасность, дефекты не тронуты")
        rollback["texts"][code] = {"id": row.id, "old": was, "hash": card_hash(new)}
        uow.audit.add(_event("techcards.operation_template_text_edited", who, now, {
            "code": code, "steps": f"{len(was['steps'])} → {len(item['steps'])}", "reason": item["note"]}))
    uow.session.flush()
    rows = _rows(uow)
    for code in result["created"]:
        row = next(row for row in uow.operation_cards.sheets() if row.code == code)
        rollback["templates"][code] = {"id": row.id, "hash": card_hash(uow.operation_cards.get(row.id))}
    for code in result["rows_created"]:
        record = rows[code]
        rollback["rows"][code] = {"id": str(record.id), "fields": dict(record.fields)}
    result["rollback"] = rollback
    return result


def rollback(data: dict, uow: NewOperationUnitOfWork, *, who: Actor, now: datetime) -> dict[str, list[str]]:
    """Удаляет карты и строки из файла отката, только если их не меняли после записи; иначе `Refused` целиком."""
    if data.get("author") != AUTHOR:
        raise Refused("Файл отката не от этой записи")
    session = uow.session
    cards = []
    for code, saved in data.get("templates", {}).items():
        row = session.get(OperationCardTemplateRow, saved["id"])
        if row is None:
            continue
        current = uow.operation_cards.get(row.id)
        if row.code != code or row.edited_by != AUTHOR or row.saved_by != AUTHOR or card_hash(current) != saved["hash"]:
            raise Refused(f"Карту {code} правили после записи — откат отменён")
        used = uow.operation_cards.card_documents_using(row.id, code)
        if used:
            names = ", ".join(f"{project} {item}" for _id, project, item, *_rest in used[:5])
            raise Refused(f"Карта {code} уже стоит в ЭТК ({len(used)}: {names}) — откат отменён")
        cards.append(row)
    rows = _rows(uow)
    records = []
    for code, saved in data.get("rows", {}).items():
        record = rows.get(code)
        if record is None:
            continue
        if str(record.id) != saved["id"] or dict(record.fields) != saved["fields"]:
            raise Refused(f"Строку БД.ОП {code} правили после записи — откат отменён")
        records.append((code, record))
    texts = []
    for code, saved in data.get("texts", {}).items():
        row = session.get(OperationCardTemplateRow, saved["id"])
        if row is None:
            continue
        if card_hash(uow.operation_cards.get(row.id)) != saved["hash"]:
            raise Refused(f"Карту {code} правили после записи текста — откат отменён")
        texts.append((code, saved))
    for code, saved in texts:
        uow.operation_cards.edit(code, normalize_record_edit(saved["old"]), changed_at=now, changed_by=who.name)
    edited = []
    for code, saved in data.get("edits", {}).items():
        record = rows.get(code)
        if record is None:
            continue
        values = _norms_of(record, saved["new"])
        if str(record.id) != saved["id"] or values not in (saved["new"], saved["old"]):
            raise Refused(f"Ячейки строки БД.ОП {code} правили после записи — откат отменён")
        if values == saved["new"]:
            edited.append((record, saved))
    for record, saved in edited:
        _edit_row(record, saved["old"], now, uow)
    for row in cards:
        session.delete(row)
    for _code, record in records:
        uow.tech_operations.delete(record.id)
    done = {"deleted": sorted(row.code for row in cards), "rows_deleted": sorted(code for code, _ in records)}
    if texts:
        done["texts_restored"] = sorted(code for code, _ in texts)
    if edited:
        done["edits_restored"] = sorted(operation_code(record.fields) for record, _ in edited)
    if cards or records or edited or texts:
        uow.audit.add(_event("techcards.operation_template_deleted", who, now, {
            "codes": "; ".join(done["deleted"]), "rows": "; ".join(done["rows_deleted"]),
            "templates": "; ".join(sorted(row.id for row in cards)), "reason": "откат карты INS_TUT_long 17.12.2026",
        }))
    session.flush()
    return done


def _edits_for(argv: list[str], out: str | None) -> list[dict]:
    """Правки строк БД.ОП `heat-rows.json` рядом с payload (усадка длинного слоя — «Погонная»)."""
    payload = Path([arg for arg in argv if not arg.startswith("--") and arg != out][0])
    edits = payload.with_name("heat-rows.json")
    return json.loads(edits.read_text(encoding="utf-8")) if edits.exists() else []


def _texts_for(argv: list[str], out: str | None) -> list[dict]:
    """Тексты `heat-long-texts.json` рядом с payload (прод-карты усадки длинной трубки)."""
    payload = Path([arg for arg in argv if not arg.startswith("--") and arg != out][0])
    texts = payload.with_name("heat-long-texts.json")
    return json.loads(texts.read_text(encoding="utf-8")) if texts.exists() else []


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
                result = rollback(json.loads(Path(back).read_text(encoding="utf-8")), uow,
                                  who=actor(ROLLBACK_AUTHOR), now=now)
                saved = None
            else:
                payload = json.loads(Path([arg for arg in argv if not arg.startswith("--") and arg != out][0])
                                     .read_text(encoding="utf-8"))
                result = apply_payload(payload, uow, who=actor(), now=now, edits=_edits_for(argv, out), texts=_texts_for(argv, out))
                saved = result.pop("rollback")
        except Refused as error:
            print(f"ОТКАЗ: {error}\nничего не записано — rolled back")
            return 2
        for line in result.pop("changes", []):
            print("  правка:", line)
        for outcome, codes in result.items():
            print(f"{outcome}: {len(codes)}" + (f" — {', '.join(codes)}" if codes else ""))
        if apply:
            if saved is not None and (saved["templates"] or saved["rows"] or saved["edits"] or saved["texts"]):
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
