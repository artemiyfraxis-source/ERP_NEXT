"""Приведение данных доставки в карточках проектов и отправках к нормальному виду — только по правилам, без внешних сервисов.

  python -m app.modules.shipping.address_normalize --dry-run [--report FILE.csv]   # отчёт, ничего не меняет
  python -m app.modules.shipping.address_normalize --apply   [--report FILE.csv]   # то же, но «применить» записывается

Поля: организация, адрес доставки (и адрес заказчика карточки), получатель, телефон («+7 XXX XXX-XX-XX» — только явно
российский номер), ТК (список СДЭК / Деловые линии / ПЭК / Яндекс Доставка / Самовывоз / Почта России; неизвестное остаётся).
Правим только уверенно эквивалентное; сомнительное остаётся в отчёте как «проверить вручную».

Запись — через доменный слой, с событием аудита: карточка проекта — `set_project_addressee`; активная отправка —
`edit_shipment_head` (поля, которые она наследует от карточки, не трогаются — она сама за ней последует); отгруженная и
закрытая — `normalize_shipment_history`: версия растёт, статус не меняется, закрытая остаётся закрытой. Отменённые пропускаются.
Отчёт — CSV (таблица, строка, поле, было → стало, правило, статус) и рядом `*.summary.csv` со счётом по таблицам и полям.
После `--apply` стоит повторить `customers_backfill --apply`: справочник заказчиков пересчитается по новому виду."""

from __future__ import annotations

import argparse
import csv
import os
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid5, NAMESPACE_URL

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.shared.clock import shop_now
from app.shared.identity import Actor

from .application import (
    ConcurrentShippingUpdate, EditHeadCommand, HistoryCorrectionCommand, SetProjectAddresseeCommand,
    edit_shipment_head, normalize_shipment_history, set_project_addressee,
)
from .domain import ShipmentStatus
from .infrastructure import ProjectAddresseeRow, ShipmentRow, SqlAlchemyShippingUnitOfWork
from .normalize_rules import FIELD_RULES

CARD_FIELDS = ("receiver", "shipping_point", "customer_address", "contact", "phone", "carrier")
SHIPMENT_FIELDS = ("receiver", "shipping_point", "contact", "phone", "carrier")
ACTOR = Actor(id=uuid5(NAMESPACE_URL, "erp-next:shipping:address-normalize"), name="Нормализация данных доставки", department="ERP")
APPLY, MANUAL = "применить", "проверить вручную"
FINISHED = {ShipmentStatus.SHIPPED.value, ShipmentStatus.CLOSED.value}
REASON = "Приведение данных доставки к нормальному виду по правилам"


@dataclass
class Change:
    table: str
    row_id: str
    field: str
    old: str
    new: str
    rule: str
    status: str
    version: int = 0
    kind: str = ""  # card | active | finished


def _inherited(row: ShipmentRow) -> set[str]:
    return set(filter(None, (row.inherited_fields or "").split(",")))


def scan(session: Session) -> tuple[list[Change], Counter]:
    """Все предлагаемые правки и счётчик «просмотрено» по (таблица, поле); ничего не пишет."""
    changes: list[Change] = []
    scanned: Counter = Counter()

    def check(table, row_id, field, value, version, kind, skip=""):
        old = str(value or "")
        if not old.strip():
            return
        scanned[(table, field)] += 1
        fix = FIELD_RULES[field](old)
        if fix.manual:
            changes.append(Change(table, row_id, field, old, fix.text, "; ".join(fix.rules), f"{MANUAL}: {fix.reason}", version, kind))
        elif fix.text != old:
            status = skip or APPLY
            rule = "; ".join(fix.rules) or "пробелы"  # правка без названного правила в отчёт не попадает
            changes.append(Change(table, row_id, field, old, fix.text, rule, status, version, kind))

    for card in session.scalars(select(ProjectAddresseeRow).order_by(ProjectAddresseeRow.project)):
        for field in CARD_FIELDS:
            check("shipping_project_addressees", card.project, field, getattr(card, field), card.version, "card")
    for shipment in session.scalars(select(ShipmentRow).order_by(ShipmentRow.number)):
        if shipment.status == ShipmentStatus.CANCELLED.value:
            kind, skip = "cancelled", "пропущено: отправка отменена"
        elif shipment.status in FINISHED:
            kind, skip = "finished", ""
        else:
            kind, skip = "active", ""
        inherited = _inherited(shipment)
        for field in SHIPMENT_FIELDS:
            own = "пропущено: поле следует карточке проекта" if kind == "active" and field in inherited else skip
            check("shipments", shipment.number, field, getattr(shipment, field), shipment.version, kind, own)
    return changes, scanned


def summarize(changes: list[Change], scanned: Counter) -> list[dict]:
    rows = []
    for (table, field), total in sorted(scanned.items()):
        mine = [change for change in changes if change.table == table and change.field == field]
        rows.append({
            "таблица": table, "поле": field, "просмотрено": total,
            "применить": sum(c.status == APPLY or c.status == "применено" for c in mine),
            "проверить вручную": sum(c.status.startswith(MANUAL) for c in mine),
            "пропущено": sum(c.status.startswith("пропущено") or c.status.startswith("ошибка") for c in mine),
        })
    return rows


def summary_of(path: Path) -> Path:
    return path.with_suffix(".summary.csv")


def write_reports(changes: list[Change], scanned: Counter, path: Path) -> Path:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(["таблица", "строка", "поле", "было", "стало", "правило", "статус"])
        for change in changes:
            writer.writerow([change.table, change.row_id, change.field, change.old, change.new, change.rule, change.status])
    summary_path = summary_of(path)
    rows = summarize(changes, scanned)
    with summary_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, delimiter=";")
        header = ["таблица", "поле", "просмотрено", "применить", "проверить вручную", "пропущено"]
        writer.writerow(header)
        for row in rows:
            writer.writerow([row[key] for key in header])
        for table in sorted({row["таблица"] for row in rows}):
            mine = [row for row in rows if row["таблица"] == table]
            writer.writerow([table, "ИТОГО", *(sum(row[key] for row in mine) for key in header[2:])])
    return summary_path


def apply(sessions: sessionmaker, changes: list[Change], now: datetime) -> Counter:
    """Записывает «применить» через домен; каждая строка — одна команда (одно событие аудита) со всеми её полями."""
    done: Counter = Counter()
    uow = lambda: SqlAlchemyShippingUnitOfWork(sessions)  # noqa: E731
    pending: dict[tuple[str, str], list[Change]] = {}
    for change in changes:
        if change.status == APPLY:
            pending.setdefault((change.table, change.row_id), []).append(change)
    ordered = sorted(pending.items(), key=lambda item: item[0][0] != "shipping_project_addressees")  # карточки первыми
    for (table, row_id), group in ordered:
        fields = {change.field: change.new for change in group}
        try:
            if table == "shipping_project_addressees":
                set_project_addressee(SetProjectAddresseeCommand(
                    project=row_id, fields=fields, expected_version=group[0].version, actor=ACTOR, now=now,
                    track_directory=False), uow())
            else:
                with sessions() as session:
                    row = session.scalar(select(ShipmentRow).where(ShipmentRow.number == row_id))
                    shipment_id, status, inherited = row.id, row.status, _inherited(row)
                version = group[0].version  # версия при просмотре: чужая правка за это время отменяет строку
                if status == ShipmentStatus.CANCELLED.value:
                    raise ConcurrentShippingUpdate("отправка отменена")
                if status in FINISHED:
                    normalize_shipment_history(HistoryCorrectionCommand(
                        shipment_id=shipment_id, expected_version=version, actor=ACTOR, now=now, fields=fields,
                        reason=REASON, source="address_normalize", allowed=True), uow())
                else:
                    own = {key: value for key, value in fields.items() if key not in inherited}
                    if own:
                        edit_shipment_head(EditHeadCommand(
                            shipment_id=shipment_id, expected_version=version, actor=ACTOR, now=now, fields=own,
                            track_directory=False), uow())
            for change in group:
                change.status = "применено"
                done[(table, change.field)] += 1
        except Exception as error:  # одна строка не должна останавливать остальные
            for change in group:
                change.status = f"ошибка: {error}"
    return done


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="отчёт, ничего не меняет")
    mode.add_argument("--apply", action="store_true", help="записать «применить» через домен")
    parser.add_argument("--report", default="", help="путь к CSV (по умолчанию address-normalize-<время>.csv, на сервере — в папке отчётов import/)")
    parser.add_argument("--database-url", default=os.environ.get("ERP_DATABASE_URL", ""))
    args = parser.parse_args(argv)
    if not args.database_url:
        parser.error("нужен --database-url или ERP_DATABASE_URL")
    from app.database import build_engine
    from app.shared.clock import shop_now
    from app.shared.report_files import default_report, why_not_writable

    path = Path(args.report) if args.report else default_report(f"address-normalize-{shop_now():%Y%m%d-%H%M%S}.csv")
    if refused := why_not_writable(path, summary_of(path)):
        print(f"Отчёт не записать, база не тронута: {refused}", file=sys.stderr)
        return 2
    engine = build_engine(args.database_url)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    with sessions() as session:
        changes, scanned = scan(session)
    if args.apply:
        apply(sessions, changes, shop_now())
    summary_path = write_reports(changes, scanned, path)
    print("Режим:", "применено" if args.apply else "пробный прогон, ничего не изменено")
    for row in summarize(changes, scanned):
        print("  {таблица}.{поле}: просмотрено {просмотрено}, применить {применить}, вручную {проверить вручную}, пропущено {пропущено}".format(**row))
    print(f"Отчёт: {path}\nСводка: {summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
