"""Запись в прод 22.12.2026 — справочники прохода ЭТК по документам изготовителей («БД — проход ЭТК 22.12.csv» рядом).

Порядок запуска, что печатается и откат — «БД — проход ЭТК 22.12.md». Коротко:

  python "<этот файл>" --group общая | N1                                       # пробный прогон, ничего не пишет
  python "<этот файл>" --group … --apply --rollback-out /app/data/import/rb-….json   # запись
  python "<этот файл>" --rollback /app/data/import/rb-….json [--apply]          # откат (без --apply — пробный)

Группу N1 (наконечники) — только так: ETK_AUTO_REVISION выключить → выложить код N1 → записать группу N1 →
`etk_refresh --all --dry-run` → включить обратно. Иначе выпуск сервера сам разошлёт ревизии с кодом N1 и старым
диапазоном РПИ-М 2.5 (AWG 14–12): два провода 1,5 мм² получат 275 Н, один провод — «нет нормы», а после записи данных
придёт вторая волна.

Пишутся строки CSV с действием «изменить», «дописать», «создать»; остальные — список для технолога. Запись — загрузкой
приложения (`references.importers.import_rows`), сечение наконечников — правкой строки (`edit_record`: загрузка его не
пишет), диаметры кабеля — `set_coax_diameters_in`, удаление при откате — `delete_record`. Сырого SQL нет. На каждую
записанную ячейку в журнал идёт `references.tech_record_value_corrected`: прежнее значение, новое, документ и страница.

Группа — одна транзакция: прежнее значение не то, что в CSV, ключ и столбец листа расходятся, строка «создать» уже есть —
отказ целиком (код 2). `--skip "ключ"` (можно несколько раз) — оставить такую строку как есть и записать остальные.
Таблицы строк берутся в исключительное пользование до сверки (`hold`): правка технолога, начатая раньше, попадает в
сверку, начатая позже — ждёт и читает уже записанное; не дождались за 5 секунд — отказ, повторить."""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import shlex
import socket
import sys
from pathlib import Path
from uuid import UUID, uuid4

from app.modules.references.application import (
    EditRecordCommand, FieldEdit, SetCoaxDiametersCommand, delete_record, edit_record, set_coax_diameters_in,
)
from app.modules.references.cables import DIAMETERS, diameter_index
from app.modules.references.domain import TERMINAL_TABS, TechOperationTab, normalized_cable_key
from app.modules.references.importers import import_rows
from app.modules.references.infrastructure import CoaxDiaRecordRow, LugRecordRow, TerminalRecordRow
from app.modules.references.technology import (
    LUG_KIND, SeveralTerminals, TerminalRecord, find_terminal_records, section_pull_force, terminal_field_twins, wire_section,
)
from app.modules.techcards import etk_derive
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.project_cards import TechcardStatus
from app.shared.bulk_import import ImportRowIn
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.workflows import etk_refresh  # его импорт и регистрирует запрос обновления ЭТК на запись справочника
from app.workflows.instrument_catalog import SqlAlchemyInstrumentReferencesUnitOfWork
from app.workflows.techcard_build import enrich_terminal_norms, load_refs

CSV = Path(__file__).with_name("БД — проход ЭТК 22.12.csv")
AUTHOR = "Проход ЭТК 22.12.2026 — по документам изготовителей"
ROLLBACK_AUTHOR = "Откат прохода ЭТК 22.12.2026"
AGGREGATE = UUID("00000000-0000-0000-0000-000000000010")  # журнал справочников (`references.application._audit`)
GROUPS = ("общая", "N1")
SET, APPEND, CREATE = "изменить", "дописать", "создать"
TABS = {"ter": TechOperationTab.TERMINAL, "lug": TechOperationTab.LUG, "kab_coax": TechOperationTab.KAB_COAX}
ROWS = {"ter": TerminalRecordRow, "lug": LugRecordRow, "kab_coax": CoaxDiaRecordRow}
LOCK_WAIT = "5s"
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


def hold(session, items) -> None:
    """The tables of the rows to write, for this transaction alone. A reference edit on main takes no lock: it reads the
    row and saves the whole of it, so a row lock here would not stop one that has already read — its save would put our
    cells back. ACCESS EXCLUSIVE waits for every transaction that has read the table and makes later ones wait to read;
    it also covers the rows not there yet. In a fixed order; not granted within `LOCK_WAIT` — an error, not a hang.
    Then the listed rows FOR UPDATE, re-read: what is compared below is what the last writer committed. SQLite (tests)
    has one writer at a time."""
    from sqlalchemy import select, text

    if session.get_bind().dialect.name != "postgresql":
        return
    session.execute(text("SELECT set_config('lock_timeout', :wait, true)"), {"wait": LOCK_WAIT})
    keys: dict[str, list[str]] = {}
    for item in items:
        keys.setdefault(item["tab"], []).append(item["key"])
    for tab in sorted(keys, key=lambda name: ROWS[name].__tablename__):
        session.execute(text(f"LOCK TABLE {ROWS[tab].__tablename__} IN ACCESS EXCLUSIVE MODE"))
    for tab, listed in sorted(keys.items()):
        row, name = ROWS[tab], "Кабель" if tab == "kab_coax" else KEY
        session.scalars(select(row).where(row.fields[name].as_string().in_(listed)).order_by(row.id)
                        .with_for_update().execution_options(populate_existing=True)).all()


def cards_report(sessions, refs_after, plan: list[dict], now) -> None:
    """What the coordinator checks on a production copy, printed with the card names (stdout only): the revisions the
    automatic refresh would issue because of this group and each line they change; the joints with several wires in a
    listed lug; the wires a narrowed range no longer covers; the pull-off forces other contacts borrow by section; the
    cable diameters. The cards go through the same `evaluate` as the refresh, on the references as they are and with the
    group (`refs_after`, read before the dry run was rolled back); the time norms are left out — the group has none."""
    refs_before = load_refs(lambda: SqlAlchemyInstrumentReferencesUnitOfWork(sessions))
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        metadata = uow.operation_cards.metadata()
        templates = tuple(uow.operation_cards.list())
        cards = [(card, tuple(uow.techcards.sketches(card.id))) for card in uow.techcards.list()
                 if card.inputs and card.document is not None and card.status is TechcardStatus.ISSUED]
    if metadata is None:
        print("ЭТК: библиотека операционных карт не загружена — ревизии не посчитаны")
    else:
        print_revisions(cards, refs_before, refs_after, metadata, templates, now)
    print_joints(cards, plan, refs_after.gost_awg)
    print_borrowed(refs_before.terminal_records, refs_after.terminal_records, plan)
    before, after = ({row["Кабель"]: row for row in refs.dia_rows} for refs in (refs_before, refs_after))
    moved = [name for name in dict.fromkeys([*before, *after]) if before.get(name) != after.get(name)]
    print(f"Диаметры кабелей, как их читает генератор: строк {len(before)} → {len(after)}, изменилось {len(moved)}")
    for name in moved:
        print(f"    {name}: " + " → ".join(" / ".join(str((rows.get(name) or {}).get(d) or "—") for d in DIAMETERS) for rows in (before, after)))


def print_revisions(cards, refs_before, refs_after, metadata, templates, now) -> None:
    contexts = [etk_refresh.Context(
        refs=refs, templates=templates, commit=str(metadata.get("source_commit") or ""),
        snapshot=dict(refs.snapshot) if refs.snapshot is not None else None, builder=etk_derive.builder_hash(),
        reason=etk_refresh.REASON_REFERENCE, now=now) for refs in (refs_before, refs_after)]
    revised, review, waiting = {}, {}, 0
    for card, sketches in cards:
        (before, _, was), (after, _, will) = (etk_refresh.evaluate(card, ctx, saved_sketches=sketches) for ctx in contexts)
        waiting += was.status == "revised"
        changes = etk_derive.document_diff(etk_refresh.without_identity((before or card).document),
                                           etk_refresh.without_identity((after or card).document),
                                           norm_loss=etk_refresh.norm_loss_db)
        if will.status == "revised" and (changes or was.status != "revised"):
            revised[will.label] = changes
        elif will.status == "conflict" and was.conflicts != will.conflicts:
            review[will.label] = will.conflicts
    print(f"ЭТК: выданных карт получат ревизию из-за этой группы — {len(revised)} (ждут ревизии и без неё — {waiting})")
    flat = lambda text: " / ".join(str(text or "—").split("\n"))  # noqa: E731
    for label, changes in sorted(revised.items()):
        print(f"    {label}")
        for item in changes:
            print(f"        {item['label']} · {item['field']}: {flat(item['old'])} → {flat(item['new'])}")
    print(f"ЭТК: на проверку технологу из-за этой группы — {len(review)}")
    for label, conflicts in sorted(review.items()):
        print(f"    {label}: " + "; ".join(item["message"] for item in conflicts))


def print_joints(cards, plan: list[dict], gost_awg) -> None:
    """The joints of the issued cards in the listed lugs: with several wires; with a wire outside the new AWG range."""
    lugs = {article_key(item["key"]): item for item in plan if item["tab"] == "lug"}
    several, outside = [], []
    for card, _ in cards:
        for number, op in enumerate(card.inputs.get("ops") or [], start=1):
            for name in ("ep", "epB"):
                end = op.get(name) if isinstance(op, dict) else None
                item = lugs.get(article_key((end or {}).get("termArt") or (end or {}).get("termName")))
                if item is None or op.get("type") not in ("prsTerm", "cutWireCrimp"):
                    continue
                wires = [str(wire.get("art") or wire.get("name") or "") for wire in op.get("wires") or []]
                where = f"{card.project} {card.item_index}, операция {number}: {end.get('termArt') or end.get('termName')} — {', '.join(wires) or 'проводов нет'}"
                if end.get("double") or end.get("doublePins"):
                    several.append(where)
                span = [int(cell["new"]) for cell in item["cells"] if cell["field"] in ("awgFrom", "awgTo")]
                sections = [wire_section(wire, gost_awg) for wire in wires]
                if span and any(section.awg and not min(span) <= section.awg <= max(span) for section in sections):
                    outside.append(where)
    for title, found in (("Наконечники группы: два провода и больше в одном", several),
                         ("Наконечники группы: провод вне нового диапазона AWG (в том числе 4 мм² / AWG 12)", outside)):
        print(f"{title} — {len(found)}")
        for line in found:
            print(f"    {line}")


def article_key(text: object) -> str:
    """The article without the signs the ЭТК lookup skips, the comma included (lane N1)."""
    return "".join(char for char in str(text or "").casefold() if char.isalnum())


def print_borrowed(before, after, plan: list[dict]) -> None:
    """The pull-off force a contact without its own takes from the others of its kind by section (`section_pull_force`):
    the changed rows vote there too. Asked for every maker of lugs and every AWG whose force the group writes."""
    text = " ".join(value for item in plan for cell in item["cells"] if cell["field"] == "terPullForceMin"
                    for value in (cell["old"], cell["new"]))
    gauges = sorted({int(awg) for awg in re.findall(r"(\d+) AWG", text)})
    moved = []
    for maker in sorted({record.maker for record in after if record.kind == LUG_KIND}) if gauges else ():
        asks = TerminalRecord(article="", maker=maker, kind=LUG_KIND)
        for awg in gauges:
            was, will = (section_pull_force(records, [asks], awg) for records in (before, after))
            if was != will:
                moved.append(f"{maker or 'без изготовителя'}, AWG {awg}: " + " → ".join(f"{one[0]} Н" if one else "нет" for one in (was, will)))
    print(f"Усилие «по сечению, как у других наконечников» изменится — {len(moved)}")
    for line in moved:
        print(f"    {line}")


def actor(name: str = AUTHOR) -> Actor:
    return Actor(id=UUID(int=0), name=name, department="System")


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
            source = f"{row['документ']}, с. {row['страница']}" + (" (зеркало)" if row["ссылка"].startswith("зеркало") else "")
            item["cells"].append({"field": row["поле"], "old": row["было"], "new": row["стало"],
                                  "append": action == APPEND, "source": source})
    return list(plan.values())


def find(uow, tab: str, key: str):
    """Строка базы по естественному ключу; None — нет. ЭТК ищет наконечник и контакт в обеих базах сразу («Терминалы» и
    «Наконечники»), поэтому и дубль ищется в обеих: та же деталь в соседней базе или под другим написанием — отказ."""
    if tab == "kab_coax":
        return diameter_index(uow.tech_operations.list(tab=TABS[tab], query="", limit=100_000)).get(normalized_cable_key(key))
    records = uow.tech_operations.list(tab=TERMINAL_TABS, query="", limit=100_000)
    folded = key.strip().casefold()
    rows = [r for r in records if str(r.fields.get(KEY) or "").strip().casefold() == folded]
    if len(rows) > 1:
        raise Refused(f"{key}: строк с таким артикулом {len(rows)}")
    if rows and rows[0].tab != TABS[tab]:
        raise Refused(f"{key}: строка стоит в другой базе — «{rows[0].tab.value}», а не «{tab}»")
    if rows:
        return rows[0]
    try:
        alike = find_terminal_records([TerminalRecord(article=str(r.fields.get(KEY) or ""),
                                                      article_bag=str(r.fields.get("terArticleBag") or "")) for r in records], key,
                                      any_sign=True)  # и под другим знаком: «НВИ 2,5-4» при «НВИ 2.5-4»
    except SeveralTerminals as several:  # не «нет строки»: создавать третью нельзя
        raise Refused(f"{key}: в базе несколько строк той же детали под другим написанием — {several}") from None
    if alike:
        raise Refused(f"{key}: в базе есть та же деталь под другим написанием — «{alike[0].article or alike[0].article_bag}»")
    return None


def value(record, field: str) -> str:
    """Значение ячейки; ключ генератора и столбец листа обязаны совпадать — иначе неясно, что именно заменяем."""
    names = terminal_field_twins(record.fields).get(field, (field,)) if record.tab in TERMINAL_TABS else (field,)
    values = {name: str(record.fields.get(name) or "").strip() for name in names}
    if len(set(values.values())) > 1:
        raise Refused(f"{record.fields.get(KEY)}: ключ и столбец расходятся — "
                      + ", ".join(f"{name} «{text}»" for name, text in values.items()))
    return values[names[0]]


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
                                 "old": old, "new": new, "reason": reason}))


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
                actor=who, now=now), uow)
        else:
            load(uow, tab, key, changes, who=who, now=now)
        after = find(uow, tab, key)
        wrong = [field for field, (_, new) in changes.items() if after is None or value(after, field) != new]
        if wrong:
            raise Refused(f"{key}: после записи не те значения — {', '.join(wrong)}")
        for field, (old, new) in changes.items():
            journal(uow, after, tab, key, field, old, new, sources[field], who=who, now=now)
        if record is None:
            out["created"].append(key)
            out["rollback"].append({"tab": tab, "key": key, "record_id": str(after.id), "created": dict(after.fields)})
        else:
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


def n1_problem() -> str:
    """Чего не хватает коду дорожки N1 для этой группы; пусто — можно писать. Не признак в коде, а сам расчёт ЭТК: артикул с
    запятой находит строку с точкой, один провод 1,5 мм² получает свою норму, два в одном наконечнике 1,5–2,5 мм² — нет, как бы карта
    ни писала артикул (поиск по запятой, #1622, двум проводам ничего не даёт, но с точкой их считают по одному, как раньше)."""
    lug = TerminalRecord(article="РПИ-М 2.5 (4.8)", kind=LUG_KIND, awg_from="16", awg_to="14", mm2_from="1,5", mm2_to="2,5",
                         pull_force_min="16 AWG: 135; 14 AWG: 200")

    def norm(wires: int, article: str = "РПИ-М 2,5-(4.8)") -> dict:
        joint = {"type": "prsTerm", "ep": {"termArt": article, "double": wires > 1, "perTerm": 2},
                 "wires": [{"art": f"НВ4 1,5 {colour}", "qty": 1} for colour in ("красный", "черный")[:wires]]}
        return enrich_terminal_norms({"ops": [joint]}, [lug])["ops"][0].get("terminalNorm") or {}

    one = norm(1)
    if [row.get("pullForce") for row in one.get("bySection") or [] if row.get("found")] != ["135"]:
        return "«2,5» не находит «2.5»: у одного провода 1,5 мм² нет нормы"
    for two in (norm(2), norm(2, lug.article)):
        if not two.get("bySection") or two.get("pullForce") or any(row.get("found") or row.get("pullForce") for row in two["bySection"]):
            return "два провода 1,5 мм² в наконечнике 1,5–2,5 мм² получают норму одного, а не «вне диапазона»"
    return ""


def kept_outside(path: Path) -> bool:
    """The file survives the container: outside one, or under a mounted folder (not /tmp)."""
    if not Path("/.dockerenv").exists():
        return True
    folders = [folder for folder in path.resolve().parents if folder != Path("/")]
    return any(os.path.ismount(folder) for folder in folders) and Path("/tmp") not in folders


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
    if args.apply and args.rollback_out and not kept_outside(args.rollback_out):
        print(f"{args.rollback_out} пропадёт вместе с контейнером — укажите папку на диске сервера: /app/data/import/…; ничего не записано")
        return 2
    if args.group == "N1" and (missing := n1_problem()):
        print(f"код дорожки N1 не выложен: {missing} — эта группа пишется только после него")
        if args.apply:
            return 2
    sessions = sessionmaker(bind=build_engine(os.environ["ERP_DATABASE_URL"]), expire_on_commit=False, class_=Session)
    session = sessions()
    uow = SharedUnitOfWork(session)
    uow.__enter__()
    now = moscow_now()
    wrote: Path | None = None
    try:
        if args.group:
            plan = read_plan(args.group, tuple(args.skip))
            if unknown := set(args.skip) - {item["key"] for item in read_plan(args.group)}:
                raise Refused("--skip: нет такого ключа в группе — " + ", ".join(sorted(unknown)))
            if args.apply:
                hold(session, plan)
            result = apply_plan(plan, uow, who=actor(), now=now)
        else:
            data = json.loads(args.rollback.read_text(encoding="utf-8"))
            if args.apply:
                hold(session, data["rows"])
            result = roll_back(data, uow, who=actor(ROLLBACK_AUTHOR), now=now)
        session.flush()
        saved = result.pop("rollback", None)
        for line in result.pop("lines"):
            print("  " + line)
        for name, keys in result.items():
            print(f"{name}: {len(keys)}" + (f" — {', '.join(keys)}" if keys else ""))
        if not args.apply:
            refs_after = load_refs(lambda: SharedUnitOfWork(session)) if args.group else None
            session.rollback()
            print("dry run — rolled back")
            if args.group:
                cards_report(sessions, refs_after, plan, now)
            return 0
        if saved:
            args.rollback_out.write_text(json.dumps({"author": AUTHOR, "group": args.group, "rows": saved}, ensure_ascii=False, indent=1)
                                         + "\n", encoding="utf-8")
            wrote = args.rollback_out
        session.commit()
        print("COMMITTED")
        if wrote:
            print(f"файл отката: {wrote}\n  забрать: docker cp {socket.gethostname()}:{shlex.quote(str(wrote.resolve()))} .")
        return 0
    except Exception as error:  # отказ скрипта или команды приложения: старое значение, формат, уникальность
        session.rollback()
        if wrote:  # nothing was committed: a rollback file of nothing must not stay
            wrote.unlink(missing_ok=True)
        busy = getattr(getattr(error, "orig", None), "sqlstate", None) in ("55P03", "40P01")  # lock timeout, deadlock
        why = "справочник сейчас правят — повторите позже" if busy else \
            str(error) if isinstance(error, Refused) else f"{type(error).__name__}: {error}"
        print(f"ОТКАЗ: {why}\nничего не записано")
        return 2
    finally:
        session.close()


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
