"""Справочник заказчиков отгрузки: заказчик с реквизитами, его названия, адреса и получатели — их ведёт человек
(0279, `customers_application`) — и накопленные значения `shipping_customer_uses`.

Накопленное пополняется само: при каждой записи данных доставки проекта или отправки (`SqlAlchemyCustomerDirectory.remember`)
и дозаполнением `customers_backfill`; его значения и число применений восстанавливаются из карточек и отправок. Решения
человека о них (`decision`), реквизиты, адреса и получатели — исходные данные: больше их взять неоткуда."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime
from functools import cached_property
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, String, Text, UniqueConstraint, Uuid,
    false, func, or_, select, text, union,
)
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.shared.advisory_lock import lock_key
from app.shared.persistence import AuditEventRow, Base, lost_race
from app.shared.project_number import normalize_project_number

from .customers import (
    AddressRecord, ContactRecord, CustomerShipment, CustomerSummary, OldValue, Usage, address_key, bounded_key, clean_name, contact_key, customer_key, is_generic_name, is_pickup, matching_inn,
)
from .domain import ShipmentStatus
from .normalize_rules import normalize_address

USE_KINDS = ("address", "contact", "carrier")


# Литералы — те же, что в миграции 0279. Выражения NULL-безопасны: CHECK с неизвестным результатом база пропускает.
CUSTOMER_CHECKS = {
    "ck_shipping_customers_inn": "inn IS NULL OR length(inn) IN (10, 12)",
    "ck_shipping_customers_name": "name_key <> '' AND name <> ''",
    "ck_shipping_customers_inn_digits": "inn IS NULL OR trim(inn, '0123456789') = ''",
    "ck_shipping_customers_kpp": (
        "kpp IS NULL OR (inn IS NOT NULL AND length(inn) = 10 AND length(kpp) = 9 "
        "AND trim(kpp, '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ') = '')"),
    "ck_shipping_customers_terms": "default_terms IS NULL OR default_terms IN ('САМОВЫВОЗ', 'ДОСТАВКА ТК')",
    # Самовывоз — способ доставки: ТК при нём нет.
    "ck_shipping_customers_carrier": "default_carrier = '' OR default_terms IS NULL OR default_terms <> 'САМОВЫВОЗ'",
    "ck_shipping_customers_verified": (
        "(verified_at IS NULL AND verified_by = '') OR (verified_at IS NOT NULL AND verified_by <> '')"),
    "ck_shipping_customers_version": "version >= 1",
}
NAME_CHECKS = {"ck_shipping_customer_names_name": "name_key <> '' AND name <> ''"}
ADDRESS_CHECKS = {
    "ck_shipping_customer_addresses_text": "trim(text) <> '' AND key <> ''",
    "ck_shipping_customer_addresses_main": "NOT (is_main AND archived_at IS NOT NULL)",
    "ck_shipping_customer_addresses_version": "version >= 1",
}
CONTACT_CHECKS = {
    "ck_shipping_customer_contacts_person": "trim(person) <> '' AND key <> ''",
    "ck_shipping_customer_contacts_main": "NOT (is_main AND archived_at IS NOT NULL)",
    "ck_shipping_customer_contacts_version": "version >= 1",
}
USE_CHECKS = {
    "ck_shipping_customer_uses_kind": "kind IN ('address', 'contact', 'carrier')",
    "ck_shipping_customer_uses_value": "uses >= 1 AND key <> '' AND value <> ''",
    "ck_shipping_customer_uses_decision": "decision IS NULL OR decision IN ('added', 'same', 'hidden')",
    "ck_shipping_customer_uses_decided": (
        "(decision IS NULL AND decided_at IS NULL AND decided_by = '') OR "
        "(decision IS NOT NULL AND decided_at IS NOT NULL AND decided_by <> '')"),
    # Решение и запись справочника — вместе: адрес у адреса, получатель у получателя, у ТК и «убрать» записи нет.
    "ck_shipping_customer_uses_record": (
        "((decision IS NULL OR decision = 'hidden') AND address_id IS NULL AND contact_id IS NULL) OR "
        "(decision IS NOT NULL AND decision IN ('added', 'same') AND ("
        "(kind = 'address' AND address_id IS NOT NULL AND contact_id IS NULL) OR "
        "(kind = 'contact' AND contact_id IS NOT NULL AND address_id IS NULL))) OR "
        "(decision IS NOT NULL AND decision = 'added' AND kind = 'carrier' AND address_id IS NULL AND contact_id IS NULL)"),
    "ck_shipping_customer_uses_record_version": (
        "record_version IS NULL OR (decision IS NOT NULL AND decision = 'added' AND kind <> 'carrier')"),
    "ck_shipping_customer_uses_sets_carrier": "NOT sets_carrier OR (decision IS NOT NULL AND decision = 'added' AND kind = 'carrier')",
    "ck_shipping_customer_uses_version": "version >= 1",
}


def _checks(checks: dict[str, str]) -> tuple[CheckConstraint, ...]:
    return tuple(CheckConstraint(sql, name=name) for name, sql in checks.items())


def _partial(name: str, *columns: str, where: str) -> Index:
    return Index(name, *columns, unique=True, sqlite_where=text(where), postgresql_where=text(where))


class CustomerRow(Base):
    """`version` растёт от правки записи; накопление (`remember`) её не двигает, кроме узнанного из текста ИНН."""

    __tablename__ = "shipping_customers"
    __table_args__ = (
        _partial("ux_shipping_customers_live_inn", "inn", where="archived_at IS NULL"),
        _partial("ux_shipping_customers_live_name_no_inn", "name_key", where="inn IS NULL AND archived_at IS NULL"),
        *_checks(CUSTOMER_CHECKS),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    inn: Mapped[str | None] = mapped_column(String(12), nullable=True)
    name_key: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(512), nullable=False)
    last_project: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    upd_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    kpp: Mapped[str | None] = mapped_column(String(9), nullable=True)
    comment: Mapped[str] = mapped_column(Text(), nullable=False, default="", server_default="")
    default_terms: Mapped[str | None] = mapped_column(String(32), nullable=True)
    default_carrier: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_by: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}


class CustomerNameRow(Base):
    """Заказчика так называют или называли: по строке на каждое его написание, прежние остаются. Чьё написание сейчас —
    не хранится, а выводится при чтении (`SqlAlchemyCustomerDirectory.owner`)."""

    __tablename__ = "shipping_customer_names"
    __table_args__ = _checks(NAME_CHECKS)
    customer_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("shipping_customers.id", name="fk_shipping_customer_names_customer", ondelete="CASCADE"), primary_key=True)
    name_key: Mapped[str] = mapped_column(String(512), primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(512), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CustomerAddressRow(Base):
    __tablename__ = "shipping_customer_addresses"
    __table_args__ = (
        UniqueConstraint("id", "customer_id", name="uq_shipping_customer_addresses_owner"),  # цель составных ключей
        _partial("ux_shipping_customer_addresses_live_key", "customer_id", "key", where="archived_at IS NULL"),
        _partial("ux_shipping_customer_addresses_main", "customer_id", where="is_main"),
        *_checks(ADDRESS_CHECKS),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    customer_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("shipping_customers.id", name="fk_shipping_customer_addresses_customer", ondelete="RESTRICT"),
        nullable=False, index=True)
    text: Mapped[str] = mapped_column(Text(), nullable=False)
    key: Mapped[str] = mapped_column(String(512), nullable=False)
    consignee: Mapped[str] = mapped_column(String(512), nullable=False, default="", server_default="")
    comment: Mapped[str] = mapped_column(Text(), nullable=False, default="", server_default="")
    is_main: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=False)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}


class CustomerContactRow(Base):
    __tablename__ = "shipping_customer_contacts"
    __table_args__ = (
        UniqueConstraint("id", "customer_id", name="uq_shipping_customer_contacts_owner"),
        ForeignKeyConstraint(["address_id", "customer_id"],
                             ["shipping_customer_addresses.id", "shipping_customer_addresses.customer_id"],
                             name="fk_shipping_customer_contacts_address", ondelete="RESTRICT"),
        _partial("ux_shipping_customer_contacts_live_key", "customer_id", "key", where="archived_at IS NULL"),
        _partial("ux_shipping_customer_contacts_main", "customer_id", where="is_main"),
        *_checks(CONTACT_CHECKS),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    customer_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("shipping_customers.id", name="fk_shipping_customer_contacts_customer", ondelete="RESTRICT"),
        nullable=False, index=True)
    person: Mapped[str] = mapped_column(String(255), nullable=False)
    phone: Mapped[str] = mapped_column(String(128), nullable=False, default="", server_default="")
    key: Mapped[str] = mapped_column(String(512), nullable=False)
    address_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    is_main: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=False)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}


class CustomerUseRow(Base):
    """Накопленное значение заказчика и решение человека о нём: `added` — из него сделана запись справочника (у ТК —
    ТК заказчика по умолчанию), `same` — это уже имеющаяся запись, `hidden` — убрано; NULL — не разобрано.
    `record_version` — версия записи сразу после «добавить»: пока она та же, возврат убирает и запись.
    `sets_carrier` — нынешнюю ТК заказчика поставило это значение; человек сменил ТК — отметка снята."""

    __tablename__ = "shipping_customer_uses"
    __table_args__ = (
        UniqueConstraint("customer_id", "kind", "key", name="ux_shipping_customer_uses_key"),
        ForeignKeyConstraint(["address_id", "customer_id"],
                             ["shipping_customer_addresses.id", "shipping_customer_addresses.customer_id"],
                             name="fk_shipping_customer_uses_address", ondelete="RESTRICT"),
        ForeignKeyConstraint(["contact_id", "customer_id"],
                             ["shipping_customer_contacts.id", "shipping_customer_contacts.customer_id"],
                             name="fk_shipping_customer_uses_contact", ondelete="RESTRICT"),
        _partial("ux_shipping_customer_uses_sets_carrier", "customer_id", where="sets_carrier"),
        *_checks(USE_CHECKS),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    customer_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("shipping_customers.id", ondelete="CASCADE"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    key: Mapped[str] = mapped_column(String(512), nullable=False)
    value: Mapped[str] = mapped_column(Text(), nullable=False)
    extra: Mapped[str] = mapped_column(String(128), nullable=False, default="")  # телефон получателя
    uses: Mapped[int] = mapped_column(Integer, nullable=False)
    last_used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_project: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    decision: Mapped[str | None] = mapped_column(String(16), nullable=True)
    address_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    contact_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    record_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sets_carrier: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=False, server_default=false())
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_by: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}


class CustomerProjectRow(Base):
    __tablename__ = "shipping_customer_projects"
    __table_args__ = (CheckConstraint("project_key <> ''", name="ck_shipping_customer_projects_key"),)
    project_key: Mapped[str] = mapped_column(String(255), primary_key=True)
    customer_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("shipping_customers.id", ondelete="CASCADE"), nullable=False, index=True)
    project: Mapped[str] = mapped_column(String(255), nullable=False)
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


RECORDS = {"address": CustomerAddressRow, "contact": CustomerContactRow}


def _naive(value: datetime) -> datetime:
    return value.replace(tzinfo=None) if value.tzinfo else value


def _shipment_owners():
    """Чья отправка: записан заказчик (`shipments.customer_id`) — его и только его; не записан — тех, к кому привязан проект
    любой её позиции. Отменённые ничьи. Пара (заказчик, отправка) — одна, сколько бы позиций и проектов ни подошло."""
    from .infrastructure import ShipmentLineRow, ShipmentRow  # он сам берёт отсюда справочник

    live = ShipmentRow.status != ShipmentStatus.CANCELLED.value
    return union(
        select(ShipmentRow.customer_id.label("customer_id"), ShipmentRow.id.label("shipment_id"))
        .where(ShipmentRow.customer_id.is_not(None), live),
        select(CustomerProjectRow.customer_id, ShipmentRow.id)
        .join(ShipmentLineRow, ShipmentLineRow.project_key == CustomerProjectRow.project_key)
        .join(ShipmentRow, ShipmentRow.id == ShipmentLineRow.shipment_id)
        .where(ShipmentRow.customer_id.is_(None), live),
    ).subquery()


@dataclass(frozen=True)
class ShipmentText:
    """Отправка, на которой написан заказчик; `customer_id` — записанный из справочника, `projects` — ключи её проектов."""

    id: UUID
    customer: str
    customer_id: UUID | None
    created_at: datetime
    cancelled: bool
    projects: tuple[str, ...]


class SqlAlchemyCustomerDirectory:
    def __init__(self, session: Session):
        self.session = session

    # ----- поиск
    def find(self, name: object, inn: object = None) -> CustomerRow | None:
        """Действующий заказчик: по ИНН; без ИНН — чьё это написание сейчас."""
        number = matching_inn(name, inn)
        if number:
            row = next(iter(self.by_inn(number)), None)
            if row is not None and row.archived_at is None:
                return row
        key = customer_key(name)
        if not key:
            return None
        row = self.owner(key)
        # Свой ИНН у записи подходит лишь заказчику без известного ИНН; «ИП Иванов» без ИНН — не конкретный заказчик:
        # чужой ИНН к нему не приписываем.
        if number and (row is None or row.inn is not None or is_generic_name(name)):
            return None
        return row

    def by_inn(self, inn: str) -> list[CustomerRow]:
        rows = self.session.scalars(select(CustomerRow).where(CustomerRow.inn == inn).order_by(CustomerRow.updated_at.desc()))
        return sorted(rows, key=lambda row: row.archived_at is not None)

    def claimants(self, key: str) -> list[CustomerRow]:
        """Все, кого так называют или называли, архивные тоже."""
        return list(self.session.scalars(select(CustomerRow).where(or_(
            CustomerRow.name_key == key, CustomerRow.id.in_(select(CustomerNameRow.customer_id).where(CustomerNameRow.name_key == key)),
        )).order_by(CustomerRow.updated_at.desc())))

    def _called(self, key: str) -> list[CustomerRow]:
        """Действующие, между которыми решается написание: названный так сейчас без ИНН (он один — UNIQUE), иначе все
        названные так сейчас, иначе те, кого так называли раньше."""
        live = [row for row in self.claimants(key) if row.archived_at is None]
        now = [row for row in live if row.name_key == key]
        return [row for row in now if row.inn is None] or now or live

    def owner(self, key: str) -> CustomerRow | None:
        """Чьё одно лишь название — единственного из `_called`. Несколько — ничьё: не угадываем. Архивный не владеет ничем."""
        called = self._called(key)
        return called[0] if len(called) == 1 else None

    def held_back(self, name: object, inn: object = None) -> bool:
        """Заказчика не нашли, но и заводить нового накоплению нельзя: название подходит нескольким действующим или
        известно только у архивных — архив не отменяется следующим сохранением карточки."""
        if self.find(name, inn) is not None:
            return False
        number = matching_inn(name, inn)
        known = self.claimants(customer_key(name))
        if not number:
            return bool(known)
        # С ИНН — тот же заказчик в архиве: по ИНН или по названию, у которого ИНН не был известен («ИП …» — не примета).
        return bool(self.by_inn(number)) or (not is_generic_name(name) and any(
            row.archived_at is not None and row.inn is None for row in known) and not any(row.archived_at is None for row in known))

    def for_project(self, project: str) -> CustomerRow | None:
        link = self.session.get(CustomerProjectRow, normalize_project_number(project))
        return self.session.get(CustomerRow, link.customer_id) if link is not None else None

    def project_keys(self, customer_id: UUID) -> list[str]:
        return list(self.session.scalars(select(CustomerProjectRow.project_key).where(CustomerProjectRow.customer_id == customer_id)))

    def loaded(self) -> _LoadedDirectory:
        """Тот же справочник, прочитанный целиком: поиск по сотне названий — без запроса на каждое. Только для чтения."""
        return _LoadedDirectory(self.session)

    def known_as(self, customer_id: UUID) -> tuple[set[str], str | None]:
        """Ключи всех названий заказчика и его ИНН — без замка и мимо прочитанных строк: чтобы узнать, что запирать."""
        found = self.session.execute(select(CustomerRow.name_key, CustomerRow.inn).where(CustomerRow.id == customer_id)).one_or_none()
        if found is None:
            return set(), None
        return {found.name_key, *self.session.scalars(select(CustomerNameRow.name_key).where(CustomerNameRow.customer_id == customer_id))}, found.inn

    def project_names(self) -> dict[str, tuple[str, str]]:
        """Ключ проекта → (проект, чей он) — правилом `project_customer_name`, одним запросом на все."""
        from .infrastructure import SqlAlchemyFinishedGoodsRepository

        found: dict[str, tuple[str, str]] = {}
        for project, name in SqlAlchemyFinishedGoodsRepository(self.session).project_customers():
            found.setdefault(normalize_project_number(project), (project, name))
        return found

    def shipment_texts(self) -> list[ShipmentText]:
        """Отправки, где заказчик написан, по порядку заведения."""
        from .infrastructure import ShipmentLineRow, ShipmentRow

        written = func.trim(ShipmentRow.customer) != ""
        projects: dict[UUID, list[str]] = {}
        for shipment_id, key in self.session.execute(
                select(ShipmentLineRow.shipment_id, ShipmentLineRow.project_key).join(ShipmentRow, ShipmentRow.id == ShipmentLineRow.shipment_id)
                .where(written).order_by(ShipmentLineRow.position)):
            projects.setdefault(shipment_id, []).append(key)
        rows = self.session.execute(select(ShipmentRow.id, ShipmentRow.customer, ShipmentRow.customer_id, ShipmentRow.created_at, ShipmentRow.status)
                                    .where(written).order_by(ShipmentRow.created_at, ShipmentRow.id))
        return [ShipmentText(row.id, row.customer, row.customer_id, row.created_at, row.status == ShipmentStatus.CANCELLED.value,
                             tuple(key for key in dict.fromkeys(projects.get(row.id, ())) if key)) for row in rows]

    # ----- запись
    def lock_names(self, keys: Iterable[str]) -> None:
        """Чьи это написания (ключи), решает одна команда за раз: вторая ждёт и видит решение первой. Раньше замка заказчика;
        несколько — по порядку, чтобы две команды не ждали друг друга по кругу."""
        connection = self.session.connection()
        if connection.dialect.name == "postgresql":
            for number in sorted(lock_key("shipping-customer-name", key) for key in set(keys)):
                self.session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": number})
        elif not connection.connection.driver_connection.in_transaction:
            connection.exec_driver_sql("BEGIN IMMEDIATE")

    def claim_name(self, customer: CustomerRow, now: datetime, name: str | None = None) -> None:
        """Написание — в список написаний заказчика: нынешнее название или `name`; прежние там остаются."""
        self.session.flush()
        key, shown = (customer_key(name), clean_name(name) or name) if name is not None else (customer.name_key, customer.name)
        if self.session.get(CustomerNameRow, (customer.id, key)) is None:
            self.session.add(CustomerNameRow(customer_id=customer.id, name_key=key, name=shown[:512], created_at=now))
            self.session.flush()

    def ensure(self, name: object, now: datetime, inn: object = None) -> CustomerRow | None:
        """`find`, а когда такого названия не знает никто — новый заказчик. Только для команды, которую запустил человек
        (`customers_backfill --create`): сохранение карточек и отправок, расчёты и лента партнёра заказчиков не заводят."""
        display, key = clean_name(name)[:512], customer_key(name)
        if not display or not key:
            return None
        number = matching_inn(name, inn)
        row = self.find(name, number)
        if row is None and not self.held_back(name, number):
            row = CustomerRow(id=uuid4(), inn=number, name_key=key, name=display, created_at=now, updated_at=now, last_project="",
                              version=1)
            self.session.add(row)
            self.claim_name(row, now)
        return row

    def link_project(self, project: str, customer: CustomerRow, now: datetime) -> None:
        key = normalize_project_number(project)
        if not key:
            return
        link = self.session.get(CustomerProjectRow, key)
        if link is None:
            self.session.add(CustomerProjectRow(project_key=key, customer_id=customer.id, project=project.strip(), linked_at=now))
        elif link.customer_id != customer.id:
            link.customer_id, link.project, link.linked_at = customer.id, project.strip(), now
        self.session.flush()

    def own_name(self, customer: CustomerRow, name: str) -> bool:
        """Так этого заказчика зовут или звали — и ИНН другой организации в названии не вписан."""
        number = matching_inn(name)
        if number and customer.inn:
            return number == customer.inn
        return any(row.id == customer.id for row in self.claimants(customer_key(name)))

    def settle_project(self, project: str, name: str, now: datetime) -> CustomerRow | None:
        """Проект — у заказчика, которого так зовут; прежний, от которого проект ушёл к тому, кого в справочнике нет, — в
        ответ: иначе проект «Б» получал бы подсказки «А». Своё название прежнего (он в архиве, у него есть тёзка) связь не
        рвёт — если в нём не вписан ИНН другой организации."""
        owner = self.find(name)
        if owner is not None:
            self.link_project(project, owner, now)
            return None
        link = self.session.get(CustomerProjectRow, normalize_project_number(project))
        if link is None:
            return None
        former = self.session.get(CustomerRow, link.customer_id)
        if former is not None and self.own_name(former, name):
            return None
        self.session.delete(link)
        self.session.flush()
        return former

    def _use(self, customer: CustomerRow, kind: str, key: str, value: str, extra: str, project: str, now: datetime, uses: int) -> None:
        if not key or not value:
            return
        row = self.session.scalar(select(CustomerUseRow).where(
            CustomerUseRow.customer_id == customer.id, CustomerUseRow.kind == kind, CustomerUseRow.key == key))
        if row is None:
            self.session.add(CustomerUseRow(id=uuid4(), customer_id=customer.id, kind=kind, key=key, value=value, extra=extra,
                                            uses=uses, last_used_at=now, last_project=project, version=1))
        else:
            row.uses += uses
            if _naive(now) >= _naive(row.last_used_at):
                row.value, row.last_used_at, row.last_project = value, now, project
                if extra:
                    row.extra = extra
        self.session.flush()

    def remember(
        self, *, project: str, customer: str, now: datetime, inn: object = None, address: str = "", contact: str = "",
        phone: str = "", carrier: str = "", upd_type: str | None = None, uses: int = 1, project_name: str = "",
        unlinked: Callable[[CustomerRow], None] | None = None,
    ) -> CustomerRow | None:
        """Одна запись данных доставки проекта/отправки заказчика: ссылка на проект и применения адреса, получателя, ТК.
        Заказчика нет в справочнике — ни ссылки, ни накопления: название остаётся текстом. Самовывоз — не адрес, не ТК.
        `project_name` — чей проект, когда у отправки вписан другой заказчик; `unlinked` — сообщить, от кого проект ушёл.
        Накопление вторично: любая ошибка его записи откатывает только его savepoint и не роняет сохранение. Проиграло
        гонку с правкой справочника (ключ, версия, взаимная блокировка) — один повтор по заново прочитанным строкам."""
        for last in (False, True):
            try:
                with self.session.begin_nested():
                    return self._remember(
                        project=project, customer=customer, now=now, inn=inn, address=address, contact=contact, phone=phone,
                        carrier=carrier, upd_type=upd_type, uses=uses, project_name=project_name or customer, unlinked=unlinked)
            except SQLAlchemyError as error:
                if last or not lost_race(error):
                    return None  # сбой накопления не блокирует сохранение данных доставки
                self._forget_read()
        return None

    def _forget_read(self) -> None:
        """Строки справочника, прочитанные до чужой правки, перечитать: иначе повтор проиграл бы ей той же старой версией."""
        for row in list(self.session.identity_map.values()):
            if isinstance(row, (CustomerRow, CustomerNameRow, CustomerUseRow, CustomerProjectRow)):
                self.session.expire(row)

    def _remember(
        self, *, project: str, customer: str, now: datetime, inn: object, address: str, contact: str,
        phone: str, carrier: str, upd_type: str | None, uses: int, project_name: str, unlinked: Callable[[CustomerRow], None] | None,
    ) -> CustomerRow | None:
        if project and project_name.strip():
            former = self.settle_project(project, project_name, now)
            if former is not None and unlinked is not None:
                unlinked(former)
        row = self.find(customer, inn)
        if row is None:
            return None
        address, contact, carrier = ("" if is_pickup(value) else value for value in (address, contact, carrier))
        address = normalize_address(address).text if address.strip() else ""
        self._use(row, "address", address_key(address), address, "", project, now, uses)
        if contact.strip():
            self._use(row, "contact", contact_key(contact, phone), contact.strip()[:255], phone.strip()[:128], project, now, uses)
        carrier = " ".join(carrier.split())
        self._use(row, "carrier", bounded_key(carrier.casefold()), carrier[:255], "", project, now, uses)
        if not (address or contact.strip() or carrier or upd_type):
            return row  # только привязка проекта: «последним проектом» становится тот, где что-то указано
        if project and (not row.last_project or _naive(now) >= _naive(row.updated_at)):
            row.last_project = project
        if upd_type:
            row.upd_type = upd_type
        if _naive(now) >= _naive(row.updated_at):
            row.updated_at = now
        self.session.flush()
        return row

    # ----- записи, которые ведёт человек (`customers_application`)
    def _locked(self, row_class, *where):
        """Строка под замком до конца операции, прочитанная заново. NO KEY: вставкам строк, которые на неё ссылаются
        (накопление, отправки), замок не мешает."""
        return self.session.scalar(select(row_class).where(*where).with_for_update(key_share=True)
                                   .execution_options(populate_existing=True))

    def locked_customer(self, customer_id: UUID) -> CustomerRow | None:
        return self._locked(CustomerRow, CustomerRow.id == customer_id)

    def locked_value(self, customer_id: UUID, value_id: UUID) -> CustomerUseRow | None:
        """Накопленное значение под замком; ТК — вместе с остальными ТК заказчика: возврат одной передаёт «поставила ТК»
        другой. Замки по порядку id и раньше заказчика — встречные операции не ждут друг друга по кругу."""
        mine = CustomerUseRow.id == value_id, CustomerUseRow.customer_id == customer_id
        if self.session.scalar(select(CustomerUseRow.kind).where(*mine)) == "carrier":
            self.carriers(customer_id, lock=True)
        return self._locked(CustomerUseRow, *mine)

    def lock_values(self, customer_id: UUID) -> None:
        """Всё накопленное заказчика под замком — раньше самого заказчика, как у накопления: команда будет писать счётчики."""
        self.session.execute(select(CustomerUseRow.id).where(CustomerUseRow.customer_id == customer_id).order_by(CustomerUseRow.id)
                             .with_for_update(key_share=True))

    def gather(self, customer: CustomerRow, now: datetime) -> None:
        """Адреса, получатели и ТК карточек и отправок, где назван этот заказчик, — в его накопленное, расчётом дозаполнения."""
        from .customers_backfill import backfill

        backfill(self.session, now, only=customer)

    def carriers(self, customer_id: UUID, *, lock: bool = False) -> list[CustomerUseRow]:
        query = select(CustomerUseRow).where(CustomerUseRow.customer_id == customer_id, CustomerUseRow.kind == "carrier").order_by(CustomerUseRow.id)
        if lock:
            query = query.with_for_update(key_share=True).execution_options(populate_existing=True)
        return list(self.session.scalars(query))

    def locked_carrier_source(self, customer_id: UUID) -> CustomerUseRow | None:
        """Накопленное значение, которое поставило нынешнюю ТК заказчика. Под замком — раньше заказчика, как у накопления."""
        return self._locked(CustomerUseRow, CustomerUseRow.customer_id == customer_id, CustomerUseRow.sets_carrier)

    def record(self, kind: str, customer_id: UUID, record_id: UUID):
        """Адрес или получатель именно этого заказчика; чужой — как несуществующий. Читается под замком заказчика."""
        row_class = RECORDS[kind]
        return self.session.scalar(select(row_class).where(row_class.id == record_id, row_class.customer_id == customer_id)
                                   .execution_options(populate_existing=True))

    def value(self, customer_id: UUID, value_id: UUID) -> CustomerUseRow | None:
        """Накопленное значение без замка — чтобы узнать, что запереть; решают по `locked_value`."""
        return self.session.scalar(select(CustomerUseRow).where(CustomerUseRow.id == value_id, CustomerUseRow.customer_id == customer_id))

    def record_by_id(self, kind: str, record_id: UUID):
        return self.session.get(RECORDS[kind], record_id)

    def customer(self, customer_id: UUID) -> CustomerRow | None:
        return self.session.get(CustomerRow, customer_id)

    def records(self, kind: str, customer_id: UUID) -> list:
        row_class = RECORDS[kind]
        return list(self.session.scalars(select(row_class).where(row_class.customer_id == customer_id)
                                         .order_by(row_class.created_at, row_class.id)))

    def new_customer(self, now: datetime, **values) -> CustomerRow:
        row = CustomerRow(id=uuid4(), created_at=now, updated_at=now, last_project="", version=1, **values)
        self.session.add(row)
        self.session.flush()
        return row

    def new_record(self, kind: str, customer_id: UUID, now: datetime, **values):
        row = RECORDS[kind](id=uuid4(), customer_id=customer_id, created_at=now, version=1, **values)
        self.session.add(row)
        self.session.flush()
        return row

    def flush(self) -> None:
        self.session.flush()

    def values_of(self, record_id: UUID) -> list[CustomerUseRow]:
        """Накопленные значения, отнесённые к записи справочника."""
        return list(self.session.scalars(select(CustomerUseRow).where(
            or_(CustomerUseRow.address_id == record_id, CustomerUseRow.contact_id == record_id))))

    # ----- чтение
    def _shipments_by_customer(self, directory: _LoadedDirectory, customer_id: UUID | None) -> dict[UUID, set[UUID]]:
        """Заказчик → его отправки: `_shipment_owners`, а где заказчик не записан — ещё и чьё на отправке название и чьи её
        проекты без связи (`unlinked`): название, у которого есть заказчик, в «Названиях без заказчика» уже не стоит."""
        from .infrastructure import ShipmentLineRow, ShipmentRow

        owners = _shipment_owners()
        query = select(owners.c.customer_id, owners.c.shipment_id)
        found: dict[UUID, set[UUID]] = {}
        for owner_id, shipment_id in self.session.execute(query if customer_id is None else query.where(owners.c.customer_id == customer_id)):
            found.setdefault(owner_id, set()).add(shipment_id)
        for item in self.shipment_texts():
            owner = None if item.customer_id is not None or item.cancelled else directory.find(item.customer)
            if owner is not None and customer_id in (None, owner.id):
                found.setdefault(owner.id, set()).add(item.id)
        unlinked = {key: owner_id for owner_id, projects in directory.unlinked.items() if customer_id in (None, owner_id) for key in projects}
        for key, shipment_id in self.session.execute(
                select(ShipmentLineRow.project_key, ShipmentLineRow.shipment_id).join(ShipmentRow, ShipmentRow.id == ShipmentLineRow.shipment_id)
                .where(ShipmentLineRow.project_key.in_(list(unlinked)), ShipmentRow.customer_id.is_(None),
                       ShipmentRow.status != ShipmentStatus.CANCELLED.value)):
            found.setdefault(unlinked[key], set()).add(shipment_id)
        return found

    def _shipment_totals(self, directory: _LoadedDirectory) -> dict[UUID, tuple[int, date | None]]:
        """Число отправок и последний день отгрузки у всех заказчиков — без запроса на каждого."""
        from .infrastructure import ShipmentRow

        shipped = dict(self.session.execute(select(ShipmentRow.id, ShipmentRow.shipped_at)).tuples().all())
        return {owner_id: (len(ids), max((day for number in ids if (day := shipped.get(number))), default=None))
                for owner_id, ids in self._shipments_by_customer(directory, None).items()}

    def _shipments_of(self, directory: _LoadedDirectory, customer_id: UUID) -> tuple[CustomerShipment, ...]:
        from .infrastructure import ShipmentRow

        ids = self._shipments_by_customer(directory, customer_id).get(customer_id, set())
        return tuple(CustomerShipment(str(row.id), row.number, row.status, row.shipped_at, row.created_at) for row in self.session.execute(
            select(ShipmentRow.id, ShipmentRow.number, ShipmentRow.status, ShipmentRow.shipped_at, ShipmentRow.created_at)
            .where(ShipmentRow.id.in_(list(ids))).order_by(ShipmentRow.created_at.desc(), ShipmentRow.id.desc())))

    def history(self, customer_id: UUID, events: tuple[str, ...], limit: int) -> tuple[list[AuditEventRow], bool] | None:
        """События `events` об этом заказчике, новые первыми, не больше `limit`, и остались ли более ранние. Нет заказчика — None."""
        if self.session.get(CustomerRow, customer_id) is None:
            return None
        rows = list(self.session.scalars(select(AuditEventRow).where(
            AuditEventRow.aggregate_id == customer_id, AuditEventRow.event_type.in_(events),
        ).order_by(AuditEventRow.occurred_at.desc(), AuditEventRow.id.desc()).limit(limit + 1)))
        return rows[:limit], len(rows) > limit

    def summary(self, customer_id: UUID) -> CustomerSummary | None:
        return next(iter(self.summaries(customer_id)), None)

    def summaries(self, customer_id: UUID | None = None) -> list[CustomerSummary]:
        """Все заказчики, архивные тоже (`archived_at`). `addresses` / `contacts` / `carriers` — накопленное, самое частое
        первым, без убранного человеком. Отправки: у списка — число и последняя, у одного заказчика — ещё и сами отправки.
        Проекты — привязанные и ещё не привязанные, чьё название за этим заказчиком (`unlinked`)."""
        def grouped(row_class, *order) -> dict[UUID, list]:
            query = select(row_class).order_by(*order)
            found: dict[UUID, list] = {}
            for row in self.session.scalars(query if customer_id is None else query.where(row_class.customer_id == customer_id)):
                found.setdefault(row.customer_id, []).append(row)
            return found

        uses = grouped(CustomerUseRow, CustomerUseRow.id)
        projects = grouped(CustomerProjectRow, CustomerProjectRow.project)
        names = grouped(CustomerNameRow, CustomerNameRow.name)
        addresses = grouped(CustomerAddressRow, CustomerAddressRow.created_at, CustomerAddressRow.id)
        contacts = grouped(CustomerContactRow, CustomerContactRow.created_at, CustomerContactRow.id)

        directory = self.loaded()
        unlinked = directory.unlinked
        shipments = self._shipments_of(directory, customer_id) if customer_id is not None else None
        totals = self._shipment_totals(directory) if shipments is None else {
            customer_id: (len(shipments), max((item.shipped_at for item in shipments if item.shipped_at), default=None))}

        def usage(row: CustomerUseRow) -> Usage:
            return Usage(row.value, row.extra, row.uses, row.last_used_at, row.last_project)

        def often(row: CustomerUseRow) -> tuple:
            return -row.uses, -_naive(row.last_used_at).timestamp(), row.value

        result = []
        query = select(CustomerRow).order_by(CustomerRow.name)
        for row in self.session.scalars(query if customer_id is None else query.where(CustomerRow.id == customer_id)):
            mine = sorted(uses.get(row.id, ()), key=often)
            shipped, last_shipped = totals.get(row.id, (0, None))
            mine_projects = tuple(link.project for link in projects.get(row.id, ()))
            if row.id in unlinked:
                mine_projects = tuple(sorted((*mine_projects, *unlinked[row.id].values())))
            shown = {kind: tuple(usage(use) for use in mine if use.kind == kind and use.decision != "hidden") for kind in USE_KINDS}
            result.append(CustomerSummary(
                id=str(row.id), name=row.name, inn=row.inn, last_project=row.last_project, upd_type=row.upd_type,
                updated_at=row.updated_at, projects=mine_projects,
                addresses=shown["address"], contacts=shown["contact"], carriers=shown["carrier"],
                kpp=row.kpp, comment=row.comment, default_terms=row.default_terms, default_carrier=row.default_carrier,
                verified_at=row.verified_at, verified_by=row.verified_by, archived_at=row.archived_at, version=row.version,
                names=tuple(name.name for name in names.get(row.id, ())),
                address_records=tuple(AddressRecord(
                    id=str(item.id), text=item.text, consignee=item.consignee, comment=item.comment, is_main=item.is_main,
                    archived_at=item.archived_at, version=item.version) for item in addresses.get(row.id, ())),
                contact_records=tuple(ContactRecord(
                    id=str(item.id), person=item.person, phone=item.phone, address_id=str(item.address_id) if item.address_id else None,
                    is_main=item.is_main, archived_at=item.archived_at, version=item.version) for item in contacts.get(row.id, ())),
                values=tuple(OldValue(
                    id=str(use.id), kind=use.kind, usage=usage(use), decision=use.decision,
                    record_id=str(use.address_id or use.contact_id) if use.address_id or use.contact_id else None,
                    decided_at=use.decided_at, decided_by=use.decided_by, version=use.version) for use in mine),
                shipments_count=shipped, last_shipped_at=last_shipped, shipments=shipments,
            ))
        return result


class _LoadedDirectory(SqlAlchemyCustomerDirectory):
    """Все заказчики, их написания и связи с проектами в памяти; правила поиска — те же."""

    def __init__(self, session: Session):
        super().__init__(session)
        self._rows = rows = {row.id: row for row in session.scalars(select(CustomerRow).order_by(CustomerRow.updated_at.desc()))}
        self._links = dict(session.execute(select(CustomerProjectRow.project_key, CustomerProjectRow.customer_id)).tuples().all())
        self._by_inn: dict[str, list[CustomerRow]] = {}
        called: dict[str, dict[UUID, CustomerRow]] = {}
        for row in rows.values():
            called.setdefault(row.name_key, {})[row.id] = row
            if row.inn:
                self._by_inn.setdefault(row.inn, []).append(row)
        for claim in session.scalars(select(CustomerNameRow)):
            if claim.customer_id in rows:
                called.setdefault(claim.name_key, {})[claim.customer_id] = rows[claim.customer_id]
        self._claimants = {key: list(holders.values()) for key, holders in called.items()}

    def by_inn(self, inn: str) -> list[CustomerRow]:
        return sorted(self._by_inn.get(inn, ()), key=lambda row: row.archived_at is not None)

    def claimants(self, key: str) -> list[CustomerRow]:
        return self._claimants.get(key, [])

    def customer(self, customer_id: UUID) -> CustomerRow | None:
        return self._rows.get(customer_id)

    def for_project(self, project: str) -> CustomerRow | None:
        return self._rows.get(self._links.get(normalize_project_number(project)))

    @cached_property
    def unlinked(self) -> dict[UUID, dict[str, str]]:
        """Заказчик → его проекты, ещё не привязанные к нему (ключ → проект): название уже за ним, а связи нет — её запишет
        сохранение данных доставки — или она с тем, кто в архиве либо так не зовётся. Проект из расчёта так и стоит у заказчика с
        первого дня, а не «нигде»."""
        found: dict[UUID, dict[str, str]] = {}
        for key, (project, name) in self.project_names().items():
            held = self.for_project(key)
            if not key or held is not None and held.archived_at is None and self.own_name(held, name):
                continue
            owner = self.find(name)
            if owner is not None and owner is not held:
                found.setdefault(owner.id, {})[key] = project
        return found
