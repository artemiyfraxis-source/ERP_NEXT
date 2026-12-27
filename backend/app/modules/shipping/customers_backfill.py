"""Разовое (и повторяемое) накопление в справочник заказчиков значений из карточек проектов и отправок.

Реквизиты, адреса, получателей, архив и решения о накопленном (0279) ведёт человек — команда их не читает и не меняет;
заказчика ищет по написаниям названий (`shipping_customer_names`). Нового заводит только с `--create` и только когда
такого названия не знает никто: обычно заказчика заводит человек в справочнике («Названия без заказчика»).

  python -m app.modules.shipping.customers_backfill --dry-run   # печатает сводку, ничего не пишет
  python -m app.modules.shipping.customers_backfill --apply     # записывает
  python -m app.modules.shipping.customers_backfill --apply --create   # и заводит заказчиков, которых в справочнике нет

Идемпотентно: счётчики применений пересчитываются из данных и ЗАДАЮТСЯ (не прибавляются), поэтому повторный запуск
даёт то же самое. Заказчик проекта — из его ГП (`finished_goods.customer`), у отправки — её `customer`. Строки без
заказчика пропускаются и считаются в сводке. База — `--database-url` или `ERP_DATABASE_URL`."""

from __future__ import annotations

import argparse
import os
from dataclasses import dataclass, field
from datetime import datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.shared.clock import shop_now
from app.shared.project_number import normalize_project_number

from .customers import address_key, bounded_key, contact_key, is_pickup
from .customers_infrastructure import CustomerProjectRow, CustomerRow, CustomerUseRow, SqlAlchemyCustomerDirectory
from .infrastructure import FinishedGoodRow, ProjectAddresseeRow, ShipmentLineRow, ShipmentRow
from .domain import DeliveryTerms
from .normalize_rules import normalize_address

EPOCH = datetime(2000, 1, 1)


@dataclass
class Summary:
    customers_total: int = 0
    customers_new: int = 0
    projects_linked: int = 0
    uses_rows: int = 0
    cards_read: int = 0
    cards_without_customer: int = 0
    shipments_read: int = 0
    shipments_without_customer: int = 0
    by_kind: dict = field(default_factory=lambda: {"address": 0, "contact": 0, "carrier": 0})
    merged: dict = field(default_factory=dict)  # название заказчика -> написания, слитые в него (больше одного)

    def lines(self) -> list[str]:
        merged = [f"  {name} <- " + " | ".join(spellings) for name, spellings in sorted(self.merged.items())]
        return [
            f"Заказчиков в справочнике: {self.customers_total} (новых {self.customers_new})",
            f"Проектов привязано: {self.projects_linked}",
            f"Адресов {self.by_kind['address']}, получателей {self.by_kind['contact']}, ТК {self.by_kind['carrier']} (строк применений {self.uses_rows})",
            f"Карточек проектов прочитано {self.cards_read}, без заказчика {self.cards_without_customer}",
            f"Отправок прочитано {self.shipments_read}, без заказчика {self.shipments_without_customer}",
            f"Слито написаний названий заказчика: {sum(len(v) for v in self.merged.values())} в {len(self.merged)} заказчиков" + (":" if merged else ""),
            *merged,
        ]


def _naive(value: datetime | None) -> datetime:
    return value.replace(tzinfo=None) if value is not None and value.tzinfo else (value or EPOCH)


def backfill(session: Session, now: datetime | None = None, *, create: bool = False, only: CustomerRow | None = None) -> Summary:
    """Пересчитывает справочник из данных в `session`; фиксацию (или откат) решает вызывающий. `only` — одному заказчику:
    тем же расчётом, но только его значения; связи проектов пишет команда, которая его к ним и отнесла."""
    now = now or shop_now()
    directory = SqlAlchemyCustomerDirectory(session)
    if only is not None:
        session.flush()
        directory = directory.loaded()
    summary = Summary()
    existing_before = {row.id for row in session.scalars(select(CustomerRow))}
    spellings: dict = {}

    def ensure(name, project):
        """Чьё накопленное: к кому проект привязан, если так зовут его самого, — иначе чьё это название. Привязанный в архиве —
        ничьё: действующему тёзке адреса его проектов не достаются."""
        row = directory.for_project(project)
        if row is None or not directory.own_name(row, name):
            row = directory.ensure(name, now) if create else directory.find(name)
        if row is None or row.archived_at is not None or only is not None and row is not only:
            return None
        spellings.setdefault(row.id, {})[" ".join(str(name).split())] = None
        return row

    project_customer: dict[str, str] = {}
    for project, customer in session.execute(
        select(FinishedGoodRow.project, FinishedGoodRow.customer).where(FinishedGoodRow.customer != "").order_by(FinishedGoodRow.project, FinishedGoodRow.item_index)
    ):
        if str(customer or "").strip():
            project_customer.setdefault(normalize_project_number(project), customer)

    # (customer_id, kind, key) -> [uses, last_at, value, extra, project]
    totals: dict[tuple, list] = {}
    upd: dict = {}
    last: dict = {}
    linked: dict[str, tuple] = {}  # project_key -> (customer, project name)

    def add(customer_row: CustomerRow, project: str, at: datetime, *, address="", contact="", phone="", carrier="", upd_type=None):
        """Как `remember`: самовывоз — не адрес, не получатель и не ТК, длинное обрезано по колонке."""
        stamp = _naive(at)
        address, contact, carrier = ("" if is_pickup(value) else value for value in (address, contact, carrier))
        uses = []
        address = normalize_address(address).text if address.strip() else ""
        if address:
            uses.append(("address", address_key(address), address, ""))
        if contact.strip():
            uses.append(("contact", contact_key(contact, phone), contact.strip()[:255], phone.strip()[:128]))
        carrier = " ".join(carrier.split())
        if carrier:
            uses.append(("carrier", bounded_key(carrier.casefold()), carrier[:255], ""))
        for kind, key, value, extra in uses:
            if not key:
                continue
            entry = totals.setdefault((customer_row.id, kind, key), [0, EPOCH, value, extra, project])
            entry[0] += 1
            if stamp >= entry[1]:
                entry[1:] = [stamp, value, extra or entry[3], project]
        if project and stamp >= last.get(customer_row.id, (EPOCH, ""))[0]:
            last[customer_row.id] = (stamp, project)
        if upd_type and stamp >= upd.get(customer_row.id, (EPOCH, None))[0]:
            upd[customer_row.id] = (stamp, upd_type)

    for card in session.scalars(select(ProjectAddresseeRow).order_by(ProjectAddresseeRow.project)):
        summary.cards_read += 1
        customer = project_customer.get(normalize_project_number(card.project), "")
        row = ensure(customer, card.project) if customer else None
        if row is None:
            summary.cards_without_customer += 1
            continue
        linked[normalize_project_number(card.project)] = (row, card.project)
        pickup = card.terms == DeliveryTerms.PICKUP.value  # самовывоз: ни ТК, ни адреса в справочник не идёт
        # Текст, взятый из самого справочника (`address_id`, `contact_id`), не копится — как у `_remember_delivery`.
        add(row, card.project, card.updated_at or now, address="" if pickup or card.address_id else card.shipping_point or "",
            contact="" if card.contact_id else card.contact or "", phone=card.phone or "", carrier="" if pickup else card.carrier or "", upd_type=card.upd_type)

    first_project: dict = {}
    for shipment_id, project in session.execute(select(ShipmentLineRow.shipment_id, ShipmentLineRow.project).order_by(ShipmentLineRow.position)):
        first_project.setdefault(shipment_id, project)
    for shipment in session.scalars(select(ShipmentRow).order_by(ShipmentRow.created_at)):
        summary.shipments_read += 1
        project = first_project.get(shipment.id, "")
        customer = (shipment.customer or "").strip() or project_customer.get(normalize_project_number(project), "")
        row = ensure(customer, project) if customer else None
        if row is None:
            summary.shipments_without_customer += 1
            continue
        if project and normalize_project_number(project) not in project_customer:
            linked[normalize_project_number(project)] = (row, project)  # заказчик, вписанный в отправку, чужого проекта не уводит
        pickup = shipment.terms == DeliveryTerms.PICKUP.value
        add(row, project, shipment.created_at, address="" if pickup or shipment.address_id else shipment.shipping_point or "",
            contact="" if shipment.contact_id else shipment.contact or "", phone=shipment.phone or "", carrier="" if pickup else shipment.carrier or "", upd_type=shipment.upd_type)

    # Заказчики из ГП без карточек и отправок тоже попадают в справочник со своими проектами.
    for key, customer in project_customer.items():
        row = ensure(customer, key)
        if row is not None and key not in linked:
            linked[key] = (row, key)

    for key, (row, project) in linked.items() if only is None else ():
        link = session.get(CustomerProjectRow, key)
        if link is None:
            session.add(CustomerProjectRow(project_key=key, customer_id=row.id, project=project, linked_at=now))
        elif link.customer_id != row.id:
            link.customer_id, link.project = row.id, project
    session.flush()
    for (customer_id, kind, key), (uses, at, value, extra, project) in totals.items():
        use = session.scalar(select(CustomerUseRow).where(
            CustomerUseRow.customer_id == customer_id, CustomerUseRow.kind == kind, CustomerUseRow.key == key))
        if use is None:
            session.add(CustomerUseRow(id=uuid4(), customer_id=customer_id, kind=kind, key=key, value=value, extra=extra,
                                       uses=uses, last_used_at=at, last_project=project))
        else:
            use.uses, use.last_used_at, use.value, use.extra, use.last_project = uses, at, value, extra, project
    for customer_id, (at, project) in last.items():
        row = session.get(CustomerRow, customer_id)
        row.last_project = project
        if at > _naive(row.updated_at):
            row.updated_at = at
    for customer_id, (_at, value) in upd.items():
        session.get(CustomerRow, customer_id).upd_type = value
    session.flush()
    if only is not None:
        return summary

    for customer_id, names in spellings.items():
        if len(names) > 1:
            summary.merged[session.get(CustomerRow, customer_id).name] = sorted(names)
    summary.customers_total = session.query(CustomerRow).count()
    summary.customers_new = len({row.id for row in session.scalars(select(CustomerRow))} - existing_before)
    summary.projects_linked = session.query(CustomerProjectRow).count()
    for kind in summary.by_kind:
        summary.by_kind[kind] = session.query(CustomerUseRow).filter(CustomerUseRow.kind == kind).count()
    summary.uses_rows = sum(summary.by_kind.values())
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="сводка без записи")
    mode.add_argument("--apply", action="store_true", help="записать справочник")
    parser.add_argument("--create", action="store_true", help="заводить заказчиков, которых в справочнике нет")
    parser.add_argument("--database-url", default=os.environ.get("ERP_DATABASE_URL", ""))
    args = parser.parse_args(argv)
    if not args.database_url:
        parser.error("нужен --database-url или ERP_DATABASE_URL")
    from app.database import build_engine

    engine = build_engine(args.database_url)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    with sessions() as session:
        summary = backfill(session, create=args.create)
        if args.apply:
            session.commit()
        else:
            session.rollback()
    print("Справочник заказчиков —", "записано" if args.apply else "пробный прогон, ничего не записано")
    print("\n".join(summary.lines()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
