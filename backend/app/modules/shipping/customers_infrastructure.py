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
    and_, false, func, or_, select, text,
)
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.shared.advisory_lock import lock_key
from app.shared.persistence import AuditEventRow, Base, lost_race
from app.shared.project_number import normalize_project_number

from .customers import (
    AddressRecord, ContactRecord, CustomerShipment, CustomerSummary, FormerName, LentProjects, Likeness, OldValue, Usage, address_key, bounded_key, clean_name,
    contact_key, customer_key, is_generic_name, is_pickup, matching_inn, spelling,
)
from .customers_references import TAKEN
from .domain import ShipmentStatus
from .normalize_rules import normalize_address

USE_KINDS = ("address", "contact", "carrier")


# Литералы — те же, что в миграциях 0279, 0282 и 0283. Выражения NULL-безопасны: CHECK с неизвестным результатом база пропускает.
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
    "ck_shipping_customers_merged_archived": "merged_into_id IS NULL OR archived_at IS NOT NULL",
    "ck_shipping_customers_merged_other": "merged_into_id IS NULL OR merged_into_id <> id",
}
NAME_CHECKS = {"ck_shipping_customer_names_name": "name_key <> '' AND name <> ''"}
LINK_CHECKS = {
    "ck_shipping_customer_projects_key": "project_key <> ''",
    "ck_shipping_customer_projects_moved_from": "moved_from_id IS NULL OR moved_from_id <> customer_id",
}
DISMISSED_CHECKS = {
    "ck_shipping_dismissed_names_name": "trim(name) <> '' AND name_key <> ''",
    "ck_shipping_dismissed_names_inn": "inn = '' OR (length(inn) IN (10, 12) AND trim(inn, '0123456789') = '')",
    "ck_shipping_dismissed_names_decided": "decided_by <> ''",
}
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
    """`version` растёт от правки записи; накопление (`remember`) её не двигает, кроме узнанного из текста ИНН. `merged_into_id` —
    карточку объединили с другой (0283): она в архиве, и CHECK её оттуда не выпустит."""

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
    merged_into_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("shipping_customers.id", name="fk_shipping_customers_merged_into", ondelete="RESTRICT"), nullable=True, index=True)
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
    """К кому проект привязан. `moved_from_id` — от кого его забрал человек словами «это тот же, что …»: отмена вернёт туда же
    (0282). Связь поменялась иначе — отметки нет."""

    __tablename__ = "shipping_customer_projects"
    __table_args__ = _checks(LINK_CHECKS)
    project_key: Mapped[str] = mapped_column(String(255), primary_key=True)
    customer_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("shipping_customers.id", ondelete="CASCADE"), nullable=False, index=True)
    project: Mapped[str] = mapped_column(String(255), nullable=False)
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    moved_from_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("shipping_customers.id", name="fk_shipping_customer_projects_moved_from", ondelete="SET NULL"), nullable=True, index=True)


class DismissedNameRow(Base):
    """«Не заказчик» (0282): так написано на проектах или отправках, но это не организация — «звонок с сайта», «обучение». Одно
    решение на написание (ключ и ИНН); вернули название в список — строки нет, кто и когда — в журнале. Название, у которого
    заказчик всё-таки есть, читается у него: решение места проекта не меняет."""

    __tablename__ = "shipping_dismissed_names"
    __table_args__ = (UniqueConstraint("name_key", "inn", name="uq_shipping_dismissed_names_spelling"), *_checks(DISMISSED_CHECKS))
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    name_key: Mapped[str] = mapped_column(String(512), nullable=False)
    inn: Mapped[str] = mapped_column(String(12), nullable=False, default="", server_default="")
    name: Mapped[str] = mapped_column(Text(), nullable=False)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decided_by: Mapped[str] = mapped_column(String(255), nullable=False)


RECORDS = {"address": CustomerAddressRow, "contact": CustomerContactRow}


def _naive(value: datetime) -> datetime:
    return value.replace(tzinfo=None) if value.tzinfo else value


@dataclass(frozen=True)
class ShipmentRead:
    """Отправка глазами справочника: заказчик, который на ней написан, записанный из справочника (`customer_id`) и её проекты."""

    id: UUID
    number: str
    status: str
    customer: str
    customer_id: UUID | None
    created_at: datetime
    shipped_at: date | None
    projects: tuple[str, ...]  # ключи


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
        rows = self.session.scalars(select(CustomerRow).where(
            CustomerRow.inn == inn, CustomerRow.merged_into_id.is_(None)).order_by(CustomerRow.updated_at.desc()))
        return sorted(rows, key=lambda row: row.archived_at is not None)

    def successor(self, customer: CustomerRow) -> CustomerRow:
        """Карточка, в которой теперь всё, что было в этой: сама она или та, с которой её объединили, — и дальше по цепочке."""
        while customer.merged_into_id is not None:
            customer = self.customer(customer.merged_into_id)
        return customer

    def claimants(self, key: str) -> list[CustomerRow]:
        """Все, кого так называют или называли, архивные тоже. Объединённую — нет: её названия у остающейся."""
        return list(self.session.scalars(select(CustomerRow).where(CustomerRow.merged_into_id.is_(None), or_(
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
        """К кому проект привязан. К объединённой карточке его могли привязать, пока её объединяли, — тогда он у остающейся."""
        link = self.session.get(CustomerProjectRow, normalize_project_number(project))
        return self.successor(self.session.get(CustomerRow, link.customer_id)) if link is not None else None

    def linked_by_name(self, project: str, name: object) -> CustomerRow | None:
        """К кому проект привязан, если так зовут или звали его самого (или названия нет), — архивный тоже. Такую связь ничто
        попутное не меняет: ни сохранение доставки, ни приход, ни разбор, ни архив с возвратом."""
        held, named = self.for_project(project), str(name or "").strip()
        return held if held is not None and (not named or self.own_name(held, named)) else None

    def holder(self, project: str, name: object) -> CustomerRow | None:
        """ПРАВИЛО ЧТЕНИЯ — у кого проект (или отправка с ним) стоит, когда написано `name`: действующий, к кому он привязан, если
        так зовут или звали его самого; иначе — чьё это название. Названия нет — тот, к кому привязан."""
        held = self.linked_by_name(project, name)
        if held is not None and held.archived_at is None:
            return held
        return self.find(name) if str(name or "").strip() else None

    def keeper(self, project: str, name: object) -> CustomerRow | None:
        """У кого копить вписанное и чьи ссылки ставить: как `holder`, но проект архивного тёзка только показывает — его адреса и
        получатели копятся не у тёзки, а ни у кого: вернут из архива — соберутся у своего."""
        held = self.linked_by_name(project, name)
        if held is not None:
            return held if held.archived_at is None else None
        return self.find(name) if str(name or "").strip() else None

    def project_keys(self, customer_id: UUID) -> list[str]:
        """Привязанные к заказчику проекты, где написан он сам (или никто)."""
        directory, names = self.loaded(), self.project_names()
        return [key for key in self.session.scalars(select(CustomerProjectRow.project_key).where(CustomerProjectRow.customer_id == customer_id))
                if directory.linked_by_name(key, names.get(key, ("", ""))[1]) is not None]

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

    def shipments_read(self) -> list[ShipmentRead]:
        """Все отправки по порядку заведения — двумя запросами."""
        from .infrastructure import ShipmentLineRow, ShipmentRow

        projects: dict[UUID, dict[str, None]] = {}
        for shipment_id, key in self.session.execute(select(ShipmentLineRow.shipment_id, ShipmentLineRow.project_key).order_by(ShipmentLineRow.position)):
            if key:
                projects.setdefault(shipment_id, {})[key] = None
        rows = self.session.execute(select(
            ShipmentRow.id, ShipmentRow.number, ShipmentRow.status, ShipmentRow.customer, ShipmentRow.customer_id, ShipmentRow.created_at,
            ShipmentRow.shipped_at).order_by(ShipmentRow.created_at, ShipmentRow.id))
        return [ShipmentRead(row.id, row.number, row.status, (row.customer or "").strip(), row.customer_id, row.created_at, row.shipped_at,
                             tuple(projects.get(row.id, ()))) for row in rows]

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

    def link_project(self, project: str, customer: CustomerRow, now: datetime, moved_from: CustomerRow | None = None) -> None:
        """`moved_from` — у кого проект забрал человек; связь меняется иначе — прежней отметки нет."""
        key = normalize_project_number(project)
        if not key:
            return
        link = self.session.get(CustomerProjectRow, key)
        former = moved_from.id if moved_from is not None else None
        if link is None:
            self.session.add(CustomerProjectRow(project_key=key, customer_id=customer.id, project=project.strip(), linked_at=now, moved_from_id=former))
        elif link.customer_id != customer.id:
            link.customer_id, link.project, link.linked_at, link.moved_from_id = customer.id, project.strip(), now, former
        self.session.flush()

    def moved_from(self, project: str) -> CustomerRow | None:
        link = self.session.get(CustomerProjectRow, normalize_project_number(project))
        return self.successor(self.session.get(CustomerRow, link.moved_from_id)) if link is not None and link.moved_from_id is not None else None

    def drop_name(self, customer: CustomerRow, key: str) -> bool:
        """Снять написание с заказчика; False — оно и так не за ним."""
        row = self.session.get(CustomerNameRow, (customer.id, key), populate_existing=True)
        if row is None:
            return False
        self.session.delete(row)
        self.session.flush()
        return True

    def values_known(self, customer_id: UUID) -> dict[str, list]:
        """Накопленное заказчика сейчас: номер → [раз, последний проект, когда]. Пишется в журнал решения о названии."""
        return {str(use.id): [use.uses, use.last_project, use.last_used_at.isoformat()] for use in self.session.scalars(
            select(CustomerUseRow).where(CustomerUseRow.customer_id == customer_id).order_by(CustomerUseRow.id))}

    def _known_before(self, customer_id: UUID, name: str) -> Callable[[str], dict[str, list] | None]:
        """Проект → что у заказчика было накоплено до решения, которое отдало ему этот проект; None — решение принято до 0282 и
        этого не записало."""
        key = customer_key(name)
        told = [row.details for row in self.session.scalars(select(AuditEventRow).where(
            AuditEventRow.aggregate_id == customer_id,
            AuditEventRow.event_type.in_(("shipping.customer_name_added", "shipping.customer_projects_given")),
        ).order_by(AuditEventRow.occurred_at.desc())) if customer_key(row.details.get("source")) == key]

        def known(project: str) -> dict[str, list] | None:
            for details in told:
                given = details.get("project")  # названы — решение только о них; иначе — обо всём названии
                if given is None or project in {normalize_project_number(item) for item in given.split(", ")}:
                    return details.get("known_values")
            return None

        return known

    def forget_projects(self, customer: CustomerRow, projects: Iterable[str], name: str, now: datetime) -> list[str]:
        """Проекты с названием `name` от заказчика ушли — уходит и накопленное только из них. Значение, которое было у него и до этого
        решения, остаётся с прежним счётом: его источник другой, хотя бы в карточках его давно не было. Не известно, было ли, —
        остаётся: убрать лишнее может человек, вернуть потерянное — никто. Что уже добавлено в справочник, остаётся — ответ
        называет."""
        from .infrastructure import ItemAddresseeRow, ProjectAddresseeRow, ShipmentRow

        gone, added = {normalize_project_number(project) for project in projects}, []
        # На значение может ссылаться отправка на бумаге: возврат решения её не трогал — и значение остаётся.
        marked = {found for table in (ProjectAddresseeRow, ItemAddresseeRow, ShipmentRow) for mark in (table.address_value_id, table.contact_value_id)
                  for found in self.session.scalars(select(mark).where(mark.is_not(None)))}
        known_before = self._known_before(customer.id, name)
        for use in self.session.scalars(select(CustomerUseRow).where(CustomerUseRow.customer_id == customer.id).order_by(CustomerUseRow.id)):
            project = normalize_project_number(use.last_project)
            if project not in gone:
                continue
            known, seen = known_before(project), set()
            had = known.get(str(use.id)) if known is not None else None
            # Решений об этом названии было несколько, и до последнего значение стояло на проекте, который отдало другое: он тоже
            # ушёл — сейчас или прежней отменой, — значит, и спрашивать надо то решение.
            while had is not None and (other := normalize_project_number(had[1])) != project and other not in seen and (
                    before := known_before(other)) is not None and (other in gone or self._held_by(other) != customer.id):
                seen.add(other)
                had = before.get(str(use.id))
            if had is not None:
                use.uses, use.last_project, use.last_used_at = had[0], had[1], datetime.fromisoformat(had[2])
            elif use.decision is None and use.id not in marked and known is not None:
                self.session.delete(use)
            elif use.decision == "added":
                added.append(", ".join(filter(None, (use.value, use.extra))))
        if normalize_project_number(customer.last_project) in gone:
            customer.last_project, customer.upd_type = "", None
        self.session.flush()
        self.gather(customer, now)
        return added

    def _held_by(self, project: str) -> UUID | None:
        held = self.for_project(project)
        return held.id if held is not None else None

    def taken_from_card(self, shipment_id: UUID) -> dict[str, str]:
        """Какие ссылки отправка взяла из карточки проекта: колонка → номер записи — по её журналу (`customers_references.taken_from_card`).
        Выбрали или сняли запись в самой отправке — она уже выбрана человеком. Журнал молчит — и ответ пустой."""
        found: dict[str, str] = {}
        rows = self.session.scalars(select(AuditEventRow).where(AuditEventRow.aggregate_id == shipment_id, AuditEventRow.event_type.in_(
            ("shipping.created", "shipping.pieces_added", "shipping.head_edited", "shipping.head_customer_merged"))).order_by(AuditEventRow.occurred_at))
        for row in sorted(rows, key=lambda item: item.event_type != "shipping.created"):  # заведение — раньше всего, что с отправкой делали
            if row.event_type == "shipping.head_edited":
                for column in list(found) if row.details.get("refresh_delivery") else row.details.get("fields") or ():
                    found.pop(column, None)  # «Обновить доставку» взяла ссылки из карточки заново — какие, говорит она сама
            found.update(row.details.get(TAKEN) or {})
        return found

    # ----- «не заказчик»
    def dismissed(self) -> list[DismissedNameRow]:
        return list(self.session.scalars(select(DismissedNameRow).order_by(DismissedNameRow.decided_at.desc(), DismissedNameRow.id)))

    def dismissed_name(self, decision_id: UUID) -> DismissedNameRow | None:
        return self.session.get(DismissedNameRow, decision_id, populate_existing=True)

    def dismissed_like(self, keys: Iterable[str], inns: Iterable[str] = ()) -> list[DismissedNameRow]:
        return list(self.session.scalars(select(DismissedNameRow).where(or_(
            DismissedNameRow.name_key.in_(list(keys)), DismissedNameRow.inn.in_([number for number in inns if number])))))

    def dismiss_name(self, name: str, now: datetime, by: str) -> DismissedNameRow:
        key, number = spelling(name)
        row = DismissedNameRow(id=uuid4(), name_key=key, inn=number, name=name, decided_at=now, decided_by=by)
        self.session.add(row)
        self.session.flush()
        return row

    def reopen_name(self, row: DismissedNameRow) -> None:
        self.session.delete(row)
        self.session.flush()

    def unlink_project(self, project: str) -> None:
        link = self.session.get(CustomerProjectRow, normalize_project_number(project))
        if link is not None:
            self.session.delete(link)
            self.session.flush()

    def own_name(self, customer: CustomerRow, name: str) -> bool:
        """Так этого заказчика зовут или звали — и ИНН другой организации в названии не вписан: ни не тот, что у него, ни — пока
        у него ИНН не записан — уже записанный у другого действующего. Объединённую карточку никак не зовут: её названия у той,
        с которой её объединили."""
        if customer.merged_into_id is not None:
            return False
        number = matching_inn(name)
        if number and customer.inn:
            return number == customer.inn
        if number and any(row.archived_at is None and row.id != customer.id for row in self.by_inn(number)):
            return False
        return any(row.id == customer.id for row in self.claimants(customer_key(name)))

    def settle_project(self, project: str, name: str, now: datetime) -> CustomerRow | None:
        """Проект — у заказчика, которого так зовут; прежний, от которого проект ушёл к тому, кого в справочнике нет, — в
        ответ: иначе проект «Б» получал бы подсказки «А». Своё название прежнего связь не рвёт и к тёзке её не уводит — и пока
        прежний в архиве (`linked_by_name`)."""
        if self.linked_by_name(project, name) is not None:
            return None
        former, owner = self.for_project(project), self.find(name)
        if owner is not None:
            self.link_project(project, owner, now)
            return None
        if former is not None:
            self.unlink_project(project)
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
        row = self.find(customer, inn) if matching_inn("", inn) else self.keeper(project, customer)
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

    def locked_values(self, customer_id: UUID) -> dict[UUID, CustomerUseRow]:
        """То же, что `lock_values`, и сами значения, прочитанные заново."""
        return {row.id: row for row in self.session.scalars(
            select(CustomerUseRow).where(CustomerUseRow.customer_id == customer_id).order_by(CustomerUseRow.id)
            .with_for_update(key_share=True).execution_options(populate_existing=True))}

    def waiting(self) -> tuple[int, list[tuple[UUID, str, int]]]:
        """(сколько действующих заказчиков, у кого есть неразобранное: номер, название, сколько) — по названию, как в реестре."""
        rows = list(self.session.execute(
            select(CustomerRow.id, CustomerRow.name, func.count(CustomerUseRow.id))
            .outerjoin(CustomerUseRow, and_(CustomerUseRow.customer_id == CustomerRow.id, CustomerUseRow.decision.is_(None)))
            .where(CustomerRow.archived_at.is_(None)).group_by(CustomerRow.id, CustomerRow.name).order_by(CustomerRow.name, CustomerRow.id)))
        return len(rows), [(found, name, count) for found, name, count in rows if count]

    def lock_values(self, *customer_ids: UUID) -> None:
        """Всё накопленное заказчика (или нескольких) под замком — раньше самого заказчика, как у накопления: команда будет писать
        счётчики."""
        self.session.execute(select(CustomerUseRow.id).where(CustomerUseRow.customer_id.in_(customer_ids)).order_by(CustomerUseRow.id)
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

    # ----- объединение двух карточек (`customers_merge`)
    def read_again(self) -> None:
        """Всё прочитанное до замков — забыть: дальше решают по тому, что стоит под ними."""
        self.session.flush()
        self.session.expire_all()

    def record_ids(self, customer_id: UUID) -> set[UUID]:
        """Номера всех адресов и получателей заказчика — без замка и мимо прочитанных строк."""
        return {found for row_class in RECORDS.values() for found in self.session.scalars(select(row_class.id).where(row_class.customer_id == customer_id))}

    def linked(self, customer_id: UUID) -> list[str]:
        """Все проекты, которые за ним записаны, — и те, на которых пишут уже другого."""
        return list(self.session.scalars(select(CustomerProjectRow.project).where(CustomerProjectRow.customer_id == customer_id)
                                         .order_by(CustomerProjectRow.project_key)))

    def all_values(self, customer_id: UUID) -> list[CustomerUseRow]:
        return list(self.session.scalars(select(CustomerUseRow).where(CustomerUseRow.customer_id == customer_id).order_by(CustomerUseRow.id)))

    def copy_to(self, row, customer: CustomerRow, **changed):
        """Такая же строка у другого заказчика, под новым номером: на прежнюю ссылается бумага — она остаётся, где была."""
        table = type(row)
        same = {column.key: getattr(row, column.key) for column in table.__table__.columns if column.key not in ("id", "customer_id")}
        copied = table(id=uuid4(), customer_id=customer.id, **{**same, **changed})
        self.session.add(copied)
        self.session.flush()
        return copied

    def give_names(self, source: CustomerRow, target: CustomerRow) -> tuple[list[str], list[str]]:
        """Все написания — другому заказчику; ответ — чего у него ещё не было и что было у обоих."""
        given, shared = [], []
        rows = {row.name_key: row for row in self.session.scalars(
            select(CustomerNameRow).where(CustomerNameRow.customer_id == source.id).order_by(CustomerNameRow.name_key))}
        for key, name, at in [(source.name_key, source.name, source.created_at)] * (source.name_key not in rows) + [
                (row.name_key, row.name, row.created_at) for row in rows.values()]:
            if self.session.get(CustomerNameRow, (target.id, key)) is None:
                self.session.add(CustomerNameRow(customer_id=target.id, name_key=key, name=name, created_at=at))
                given.append(name)
            else:
                shared.append(name)
        for row in rows.values():
            self.session.delete(row)
        self.session.flush()
        return given, shared

    def value_of_kept(self, value_id: UUID | None, customer_id: UUID, record_id: UUID) -> UUID | None:
        """То же накопленное значение у остающейся карточки, если там оно отнесено к этой же записи; иначе — прежний номер."""
        value = self.session.get(CustomerUseRow, value_id) if value_id is not None else None
        if value is None:
            return None
        found = self.session.scalar(select(CustomerUseRow.id).where(
            CustomerUseRow.customer_id == customer_id, CustomerUseRow.kind == value.kind, CustomerUseRow.key == value.key,
            or_(CustomerUseRow.address_id == record_id, CustomerUseRow.contact_id == record_id)))
        return found or value_id

    def values_of(self, record_id: UUID) -> list[CustomerUseRow]:
        """Накопленные значения, отнесённые к записи справочника."""
        return list(self.session.scalars(select(CustomerUseRow).where(
            or_(CustomerUseRow.address_id == record_id, CustomerUseRow.contact_id == record_id))))

    # ----- чтение
    def _shipments_by_customer(self, directory: _LoadedDirectory) -> dict[UUID, list[ShipmentRead]]:
        """Заказчик → его отправки, старые первыми (`shipment_places`)."""
        found: dict[UUID, list[ShipmentRead]] = {}
        for item in self.shipments_read():
            for customer_id in directory.shipment_places(item):
                found.setdefault(customer_id, []).append(item)
        return found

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
        Проекты и отправки — по правилу чтения (`holder`): у архивного — ещё и свои, пока их показывает действующий тёзка."""
        def grouped(row_class, *order) -> dict[UUID, list]:
            query = select(row_class).order_by(*order)
            found: dict[UUID, list] = {}
            for row in self.session.scalars(query if customer_id is None else query.where(row_class.customer_id == customer_id)):
                found.setdefault(row.customer_id, []).append(row)
            return found

        uses = grouped(CustomerUseRow, CustomerUseRow.id)
        names = grouped(CustomerNameRow, CustomerNameRow.name)
        addresses = grouped(CustomerAddressRow, CustomerAddressRow.created_at, CustomerAddressRow.id)
        contacts = grouped(CustomerContactRow, CustomerContactRow.created_at, CustomerContactRow.id)

        directory = self.loaded()
        shipped = self._shipments_by_customer(directory)

        def usage(row: CustomerUseRow) -> Usage:
            return Usage(row.value, row.extra, row.uses, row.last_used_at, row.last_project)

        def often(row: CustomerUseRow) -> tuple:
            return -row.uses, -_naive(row.last_used_at).timestamp(), row.value

        result = []
        query = select(CustomerRow).order_by(CustomerRow.name)
        for row in self.session.scalars(query if customer_id is None else query.where(CustomerRow.id == customer_id)):
            mine = sorted(uses.get(row.id, ()), key=often)
            sent = shipped.get(row.id, [])
            shown = {kind: tuple(usage(use) for use in mine if use.kind == kind and use.decision != "hidden") for kind in USE_KINDS}
            result.append(CustomerSummary(
                id=str(row.id), name=row.name, inn=row.inn, last_project=row.last_project, upd_type=row.upd_type,
                updated_at=row.updated_at, projects=tuple(sorted(directory.standing.get(row.id, {}).values())),
                addresses=shown["address"], contacts=shown["contact"], carriers=shown["carrier"],
                kpp=row.kpp, comment=row.comment, default_terms=row.default_terms, default_carrier=row.default_carrier,
                verified_at=row.verified_at, verified_by=row.verified_by, archived_at=row.archived_at, version=row.version,
                names=tuple(name.name for name in names.get(row.id, ())),
                former_names=tuple(directory.former_name(row, name) for name in names.get(row.id, ()) if name.name_key != row.name_key),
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
                shipments_count=len(sent), last_shipped_at=max((item.shipped_at for item in sent if item.shipped_at), default=None),
                lent=directory.lent(row.id),
                merged_into=None if (now := directory.successor(row)) is row else (str(now.id), now.name),
                shipments=None if customer_id is None else tuple(
                    CustomerShipment(str(item.id), item.number, item.status, item.shipped_at, item.created_at) for item in reversed(sent)),
            ))
        return result


class _LoadedDirectory(SqlAlchemyCustomerDirectory):
    """Все заказчики, их написания и связи с проектами в памяти; правила поиска — те же."""

    def __init__(self, session: Session):
        super().__init__(session)
        self._rows = rows = {row.id: row for row in session.scalars(select(CustomerRow).order_by(CustomerRow.updated_at.desc()))}
        self._links = {row.project_key: row for row in session.execute(
            select(CustomerProjectRow.project_key, CustomerProjectRow.customer_id, CustomerProjectRow.project))}
        self._by_inn: dict[str, list[CustomerRow]] = {}
        called: dict[str, dict[UUID, CustomerRow]] = {}
        for row in rows.values():
            if row.merged_into_id is not None:
                continue
            called.setdefault(row.name_key, {})[row.id] = row
            if row.inn:
                self._by_inn.setdefault(row.inn, []).append(row)
        self._spelled = {row.id: [row.name] for row in rows.values()}
        for claim in session.scalars(select(CustomerNameRow).order_by(CustomerNameRow.name_key)):
            if claim.customer_id in rows and rows[claim.customer_id].merged_into_id is None:
                called.setdefault(claim.name_key, {})[claim.customer_id] = rows[claim.customer_id]
                self._spelled[claim.customer_id].append(claim.name)
        self._claimants = {key: list(holders.values()) for key, holders in called.items()}

    def by_inn(self, inn: str) -> list[CustomerRow]:
        return sorted(self._by_inn.get(inn, ()), key=lambda row: row.archived_at is not None)

    def claimants(self, key: str) -> list[CustomerRow]:
        return self._claimants.get(key, [])

    def customer(self, customer_id: UUID) -> CustomerRow | None:
        return self._rows.get(customer_id)

    def for_project(self, project: str) -> CustomerRow | None:
        link = self._links.get(normalize_project_number(project))
        return self.successor(self._rows[link.customer_id]) if link is not None and link.customer_id in self._rows else None

    @cached_property
    def likeness(self) -> Likeness:
        """Похожие — среди действующих, по всем их написаниям."""
        return Likeness({who: names for who, names in self._spelled.items() if self._rows[who].archived_at is None})

    def similar(self, name: object) -> list[CustomerRow]:
        return [self._rows[who] for who in self.likeness.to(name)]

    @cached_property
    def _texts(self) -> dict[str, tuple[str, str]]:
        return self.project_names()

    @cached_property
    def _lent(self) -> dict[UUID, dict[tuple, list]]:
        names, found = self._texts, {}
        for customer_id, projects in self.standing.items():
            for key, project in projects.items():
                held, name = self.for_project(key), names.get(key, ("", ""))[1]
                if name and held is not None and held.archived_at is not None and held.id != customer_id:
                    found.setdefault(customer_id, {}).setdefault((held.id, *spelling(name)), []).append((project, name))
        return found

    def lent(self, customer_id: UUID) -> tuple[LentProjects, ...]:
        """Что у действующего стоит, но записано за архивным, — по строке на архивного и написание."""
        return tuple(LentProjects(str(held), self._rows[held].name, " ".join(items[0][1].split()), tuple(sorted(project for project, _ in items)))
                     for (held, *_), items in self._lent.get(customer_id, {}).items())

    def former_name(self, customer: CustomerRow, name: CustomerNameRow) -> FormerName:
        """Прежнее написание и проекты заказчика, где стоит ровно оно: их уведёт «Убрать». Где вписан его собственный ИНН — останутся."""
        texts = ((project, self._texts.get(key, ("", ""))[1]) for key, project in self.standing.get(customer.id, {}).items())
        return FormerName(name.name, tuple(sorted(project for project, text in texts if customer_key(text) == name.name_key
                                                  and not (customer.inn and matching_inn(text) == customer.inn))))

    @cached_property
    def standing(self) -> dict[UUID, dict[str, str]]:
        """Заказчик → проекты, которые у него стоят (ключ → проект). Действующий — по правилу чтения (`holder`), поэтому проект из
        расчёта у него с первого дня, хотя связь запишет только сохранение данных доставки. Архивный — свои привязанные."""
        names, found = self._texts, {}
        for key in {**self._links, **names}:
            held, (project, name) = self.for_project(key), names.get(key, ("", ""))
            if held is not None and held.archived_at is not None and (not name or self.own_name(held, name)):
                found.setdefault(held.id, {})[key] = self._links[key].project
            owner = self.holder(key, name) if key else None
            if owner is not None:
                found.setdefault(owner.id, {})[key] = self._links[key].project if owner is held else project
        return found

    @cached_property
    def _at(self) -> dict[str, set[UUID]]:
        found: dict[str, set[UUID]] = {}
        for customer_id, projects in self.standing.items():
            for key in projects:
                found.setdefault(key, set()).add(customer_id)
        return found

    def shipment_holder(self, item: ShipmentRead) -> CustomerRow | None:
        """Чья отправка: записанный действующий заказчик (карточку объединили — та, с которой); иначе — чьё на ней название, тем же
        правилом (`holder`) по её проектам."""
        recorded = self._recorded(item)
        if recorded is not None and recorded.archived_at is None:
            return recorded
        if not item.customer:
            return None
        held = (self.for_project(key) for key in item.projects)
        return next((row for row in held if row is not None and row.archived_at is None and self.own_name(row, item.customer)), None) \
            or self.find(item.customer)

    def _recorded(self, item: ShipmentRead) -> CustomerRow | None:
        recorded = self._rows.get(item.customer_id)
        return self.successor(recorded) if recorded is not None else None

    def shipment_places(self, item: ShipmentRead) -> set[UUID]:
        """У кого отправка видна: у своего заказчика (`shipment_holder`), у записанного архивного, а заказчик не записан — и у
        того, у кого стоят её проекты. Отменённая ничья."""
        if item.status == ShipmentStatus.CANCELLED.value:
            return set()
        holder = self.shipment_holder(item)
        places = {holder.id} if holder is not None else set()
        if item.customer_id is not None:
            recorded = self._recorded(item)
            return places | {item.customer_id} | ({recorded.id} if recorded is not None else set())
        return places.union(*(self._at.get(key, set()) for key in item.projects))
