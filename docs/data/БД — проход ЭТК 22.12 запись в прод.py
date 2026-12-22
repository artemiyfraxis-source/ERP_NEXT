"""Запись в прод 22.12.2026 — справочники прохода ЭТК по документам изготовителей («БД — проход ЭТК 22.12.csv» рядом).

Пишутся только строки CSV с действием «изменить», «дописать», «создать»; «нет документа», «предложение» и «уже есть» —
список для технолога, скрипт их не трогает. Запись — загрузкой приложения (`references.importers.import_rows`), сечение
наконечников — правкой строки (`edit_record`: загрузка его не пишет), диаметры кабеля — `set_coax_diameters_in`,
удаление при откате — `delete_record`. Сырого SQL нет. На каждую изменённую ячейку в журнал идёт
`references.tech_record_value_corrected`: прежнее значение, новое и документ.

Две группы, каждая — своя транзакция (всё или ничего):
  общая — можно писать сразу;
  N1    — наконечники РПИ-М / РПИ-М(н) / ВРПИ-М: только вместе с кодом дорожки N1. Без него у двойных обжимов карта
          напечатает норму одного провода, поэтому --apply этой группы отказывает, пока код не находит «2,5» по «2.5».

Оба файла копируются в контейнер API (как в refs-1221), `ERP_DATABASE_URL` уже в окружении:
  docker exec -e PYTHONPATH=/app/backend -w /tmp/etk1222 erp-api-1 python "<этот файл>" --group общая            # пробный прогон
  … --group общая --apply --rollback-out /tmp/rb-etk1222-main.json      # запись
  … --group общая                                                       # ещё раз: «уже так», к записи 0
  … --rollback /tmp/rb-etk1222-main.json [--apply]                      # откат (без --apply — пробный)

Прежнее значение не то, что в CSV, или строка «создать» уже есть с другими данными — отказ всей группы, ничего не
записано (код 2). `--skip "ключ"` (можно несколько раз) — оставить такую строку как есть и записать остальные.
Каждая запись ставит запрос на обновление ЭТК; ревизии выпускает `python -m app.workflows.etk_refresh`."""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from pathlib import Path
from uuid import UUID, uuid4

from app.modules.references.application import (
    EditRecordCommand, FieldEdit, SetCoaxDiametersCommand, delete_record, edit_record, set_coax_diameters_in,
)
from app.modules.references.cables import DIAMETERS, diameter_index
from app.modules.references.domain import TechOperationTab, normalized_cable_key
from app.modules.references.importers import import_rows
from app.modules.references.technology import TerminalRecord, matching_terminal_records
from app.shared.bulk_import import ImportRowIn
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.workflows import etk_refresh  # noqa: F401 — регистрирует запрос обновления ЭТК на запись справочника
from app.workflows.instrument_catalog import SqlAlchemyInstrumentReferencesUnitOfWork

CSV = Path(__file__).with_name("БД — проход ЭТК 22.12.csv")
AUTHOR = "Проход ЭТК 22.12.2026 — по документам изготовителей"
ROLLBACK_AUTHOR = "Откат прохода ЭТК 22.12.2026"
AGGREGATE = UUID("00000000-0000-0000-0000-000000000010")  # журнал справочников (`references.application._audit`)
GROUPS = ("общая", "N1")
SET, APPEND, CREATE = "изменить", "дописать", "создать"
TABS = {"ter": TechOperationTab.TERMINAL, "lug": TechOperationTab.LUG, "kab_coax": TechOperationTab.KAB_COAX}
KEY = "terArticle"
# Сечение загрузка контактов не пишет («заполняет технолог»); у наконечников его берут из артикула и каталога изготовителя
# правкой строки (владелец 16.11.2026: «сечения все есть в артикулах»).
BY_EDIT = ("mm2From", "mm2To")


class Refused(ValueError):
    """Состояние базы не то, что ожидалось: ничего не пишется."""


class SharedUnitOfWork(SqlAlchemyInstrumentReferencesUnitOfWork):
    """Unit of work приложения на одной общей сессии: команды «коммитят» только flush, итог решает `main`."""

    def __init__(self, session):
        super().__init__(lambda: session)

    def __exit__(self, exc_type, exc, traceback) -> None:
        return None

    def commit(self) -> None:
        self.session.flush()


def actor(name: str = AUTHOR) -> Actor:
    return Actor(id=UUID(int=0), name=name, department="Технолог")


def read_plan(group: str, skip: tuple[str, ...] = (), path: Path = CSV) -> list[dict]:
    """Строки базы группы: {tab, key, create, cells: [{field, old, new, append, source}]} — по одной на ключ."""
    plan: dict[tuple[str, str], dict] = {}
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["группа"] != group or row["ключ"] in skip:
                continue
            action = row["действие"]
            if action not in (SET, APPEND, CREATE):
                raise Refused(f"{row['ключ']}: неизвестное действие «{action}»")
            item = plan.setdefault((row["таблица"], row["ключ"]), {
                "tab": row["таблица"], "key": row["ключ"], "create": action == CREATE, "cells": []})
            if item["create"] != (action == CREATE):
                raise Refused(f"{row['ключ']}: «создать» смешано с правкой")
            source = ", ".join(filter(None, (row["документ"], f"с. {row['страница']}" if row["страница"] else "", row["ссылка"])))
            item["cells"].append({"field": row["поле"], "old": row["было"], "new": row["стало"],
                                  "append": action == APPEND, "source": source})
    return list(plan.values())


def find(uow, tab: str, key: str):
    """Строка базы по естественному ключу; None — нет. Похожее написание того же артикула — отказ: дубль не заводим."""
    records = uow.tech_operations.list(tab=TABS[tab], query="", limit=100_000)
    if tab == "kab_coax":
        return diameter_index(records).get(normalized_cable_key(key))
    folded = key.strip().casefold()
    rows = [r for r in records if str(r.fields.get(KEY) or "").strip().casefold() == folded]
    if len(rows) > 1:
        raise Refused(f"{key}: строк с таким артикулом {len(rows)}")
    if rows:
        return rows[0]
    alike = matching_terminal_records([TerminalRecord(article=str(r.fields.get(KEY) or ""),
                                                      article_bag=str(r.fields.get("terArticleBag") or "")) for r in records], key)
    if alike:
        raise Refused(f"{key}: в базе есть та же деталь под другим написанием — «{alike[0].article}»")
    return None


def value(record, field: str) -> str:
    return str(record.fields.get(field) or "").strip()


def pending(item: dict, record) -> dict[str, tuple[str, str]]:
    """Что ещё надо записать в строку: поле → (сейчас, станет). Пусто — уже так. Другое значение — отказ."""
    if item["create"]:
        if record is None:
            return {cell["field"]: ("", cell["new"]) for cell in item["cells"]}
        other = [f"{c['field']} «{value(record, c['field'])}» вместо «{c['new']}»" for c in item["cells"]
                 if value(record, c["field"]) != c["new"]]
        if other:
            raise Refused(f"{item['key']}: строка уже есть с другими данными: " + "; ".join(other))
        return {}
    if record is None:
        raise Refused(f"{item['key']}: строки нет в базе «{item['tab']}»")
    changes = {}
    for cell in item["cells"]:
        now = value(record, cell["field"])
        if cell["append"]:
            if cell["new"] not in now:
                changes[cell["field"]] = (now, "; ".join(filter(None, (now, cell["new"]))))
        elif now == cell["old"]:
            changes[cell["field"]] = (now, cell["new"])
        elif now != cell["new"]:
            raise Refused(f"{item['key']}: «{cell['field']}» сейчас «{now}», а ждали «{cell['old']}»")
    return changes


def load(uow, tab: str, key: str, changes: dict[str, tuple[str, str]], *, who: Actor, now) -> None:
    """Одна строка через загрузку приложения, сечение — правкой той же строки; отказ любой из них — отказ всей группы."""
    loaded = {field: pair for field, pair in changes.items() if field not in BY_EDIT}
    if loaded:
        # An empty «было» is not sent as `old` (the loader reads it as a value: «AWG «»» is no number); what the loader
        # really replaced is compared below instead.
        report = import_rows(tab, uow, [ImportRowIn(fields={KEY: key, **{f: new for f, (_, new) in loaded.items()}},
                                                    old={f: old for f, (old, _) in loaded.items() if old} or None)],
                             who, now, dry_run=False, limiter=None)
        if report.refused:
            raise Refused(f"{key}: загрузка приложения отказала — {report.refused[0].reason}")
        for row in report.updated:
            if moved := [f for f, (old, _) in row.changes.items() if str(old or "").strip() != loaded[f][0]]:
                raise Refused(f"{key}: значение изменили во время записи — {', '.join(moved)}")
    edits = tuple(FieldEdit(field, *changes[field]) for field in BY_EDIT if field in changes)
    if edits:
        edit_record(EditRecordCommand(find(uow, tab, key).id, edits, who, now), uow)


def journal(uow, record, tab: str, key: str, field: str, old: str, new: str, reason: str, *, who: Actor, now) -> None:
    uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=AGGREGATE, event_type="references.tech_record_value_corrected",
                             actor=who, occurred_at=now, details={
                                 "record_id": str(record.id), "tab": tab, "article": key, "field": field,
                                 "old": old, "new": new, "reason": reason[:500]}))


def apply_plan(plan: list[dict], uow, *, who: Actor, now) -> dict:
    todo = [(item, record, changes) for item in plan
            for record in [find(uow, item["tab"], item["key"])] for changes in [pending(item, record)]]
    out: dict = {"created": [], "changed": [], "kept": [], "lines": [], "rollback": []}
    for item, record, changes in todo:
        tab, key = item["tab"], item["key"]
        if not changes:
            out["kept"].append(key)
            continue
        sources = {cell["field"]: cell["source"] for cell in item["cells"]}
        if tab == "kab_coax":
            set_coax_diameters_in(SetCoaxDiametersCommand(
                cable=key, dia_id=None, old={}, value={name: changes.get(name, ("", ""))[1] for name in DIAMETERS},
                actor=who, now=now), uow, {"reason": next(iter(sources.values()))})
        else:
            load(uow, tab, key, changes, who=who, now=now)
        after = find(uow, tab, key)
        wrong = [field for field, (_, new) in changes.items() if after is None or value(after, field) != new]
        if wrong:
            raise Refused(f"{key}: после записи не те значения — {', '.join(wrong)}")
        if record is None:
            out["created"].append(key)
            out["rollback"].append({"tab": tab, "key": key, "record_id": str(after.id), "created": dict(after.fields)})
        else:
            for field, (old, new) in changes.items():
                journal(uow, after, tab, key, field, old, new, sources[field], who=who, now=now)
            out["changed"].append(key)
            out["rollback"].append({"tab": tab, "key": key, "record_id": str(after.id),
                                    "cells": {field: [old, new] for field, (old, new) in changes.items()}})
        out["lines"] += [f"{key} · {field}: «{old}» → «{new}»" for field, (old, new) in changes.items()]
    return out


def roll_back(data: dict, uow, *, who: Actor, now) -> dict:
    if data.get("author") != AUTHOR:
        raise Refused("Файл отката не от этой записи")
    out: dict = {"deleted": [], "restored": [], "kept": [], "lines": []}
    todo = []
    for item in data["rows"]:
        record = find(uow, item["tab"], item["key"])
        if "created" in item:
            if record is None:
                out["kept"].append(item["key"])
                continue
            if str(record.id) != item["record_id"] or dict(record.fields) != item["created"]:
                raise Refused(f"{item['key']}: строку правили после записи — откат отменён")
            todo.append((item, record, {}))
            continue
        if record is None or str(record.id) != item["record_id"]:
            raise Refused(f"{item['key']}: строка другая, чем при записи — откат отменён")
        changes = {}
        for field, (old, new) in item["cells"].items():
            current = value(record, field)
            if current == new:
                changes[field] = (new, old)
            elif current != old:
                raise Refused(f"{item['key']}: «{field}» правили после записи (сейчас «{current}») — откат отменён")
        if changes:
            todo.append((item, record, changes))
        else:
            out["kept"].append(item["key"])
    for item, record, changes in todo:
        tab, key = item["tab"], item["key"]
        if "created" in item:
            if tab == "kab_coax":  # the diameter table has no delete command: the same delete and event by hand
                uow.tech_operations.delete(record.id)
                uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=AGGREGATE, event_type="references.record_deleted", actor=who,
                                         occurred_at=now, details={"record_id": str(record.id), "tab": tab,
                                                                   "display_text": record.display_text, "fields": dict(record.fields),
                                                                   "reason": "откат прохода ЭТК 22.12.2026"}))
            else:
                delete_record(record.id, who, now, uow, "откат прохода ЭТК 22.12.2026")
            out["deleted"].append(key)
            continue
        load(uow, tab, key, changes, who=who, now=now)
        for field, (old, new) in changes.items():
            journal(uow, record, tab, key, field, old, new, "откат прохода ЭТК 22.12.2026", who=who, now=now)
        out["restored"].append(key)
        out["lines"] += [f"{key} · {field}: «{old}» → «{new}»" for field, (old, new) in changes.items()]
    return out


def comma_is_ignored() -> bool:
    """Код дорожки N1 на месте: артикул «2,5» находит строку «2.5»."""
    return bool(matching_terminal_records([TerminalRecord(article="РПИ-М 2.5 (4.8)")], "РПИ-М 2,5-(4.8)"))


def main(argv: list[str]) -> int:
    from sqlalchemy.orm import Session, sessionmaker

    from app.database import build_engine
    from app.shared.clock import moscow_now

    parser = argparse.ArgumentParser(description="Проход ЭТК 22.12.2026: справочники по документам изготовителей")
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--group", choices=GROUPS)
    what.add_argument("--rollback", type=Path)
    parser.add_argument("--skip", action="append", default=[], metavar="КЛЮЧ")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--rollback-out", type=Path)
    args = parser.parse_args(argv)
    if args.group and args.apply and not args.rollback_out:
        print("для --apply нужен --rollback-out <файл> — ничего не записано")
        return 2
    if args.rollback_out and args.rollback_out.exists():
        print(f"{args.rollback_out} уже есть — файл отката не перезаписываю, ничего не записано")
        return 2
    if args.group == "N1" and not comma_is_ignored():
        print("код дорожки N1 не выложен: «2,5» не находит «2.5» — эта группа пишется только вместе с ним")
        if args.apply:
            return 2
    session = sessionmaker(bind=build_engine(os.environ["ERP_DATABASE_URL"]), expire_on_commit=False, class_=Session)()
    uow = SharedUnitOfWork(session)
    uow.__enter__()
    now = moscow_now()
    try:
        if args.group:
            plan = read_plan(args.group, tuple(args.skip))
            if unknown := set(args.skip) - {item["key"] for item in read_plan(args.group)}:
                raise Refused("--skip: нет такого ключа в группе — " + ", ".join(sorted(unknown)))
            result = apply_plan(plan, uow, who=actor(), now=now)
        else:
            result = roll_back(json.loads(args.rollback.read_text(encoding="utf-8")), uow, who=actor(ROLLBACK_AUTHOR), now=now)
        session.flush()
        saved = result.pop("rollback", None)
        for line in result.pop("lines"):
            print("  " + line)
        for name, keys in result.items():
            print(f"{name}: {len(keys)}" + (f" — {', '.join(keys)}" if keys else ""))
        if not args.apply:
            session.rollback()
            print("dry run — rolled back")
            return 0
        if saved:
            args.rollback_out.write_text(json.dumps({"author": AUTHOR, "group": args.group, "rows": saved}, ensure_ascii=False, indent=1)
                                         + "\n", encoding="utf-8")
            print(f"файл отката: {args.rollback_out}")
        session.commit()
        print("COMMITTED")
        return 0
    except Exception as error:  # отказ скрипта или команды приложения: старое значение, формат, уникальность
        session.rollback()
        print(f"ОТКАЗ: {error if isinstance(error, Refused) else f'{type(error).__name__}: {error}'}\nничего не записано")
        return 2
    finally:
        session.close()


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
