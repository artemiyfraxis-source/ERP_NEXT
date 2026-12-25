"""Справочник заказчиков отгрузки: заказчик с реквизитами, его названия, адреса и получатели — их ведёт человек
(0279, `customers_application`) — и накопленные значения `shipping_customer_uses`.

Накопленное пополняется само: при каждой записи данных доставки проекта или отправки (`SqlAlchemyCustomerDirectory.remember`)
и дозаполнением `customers_backfill`; его значения и число применений восстанавливаются из карточек и отправок. Решения
человека о них (`decision`), реквизиты, адреса и получатели — исходные данные: больше их взять неоткуда."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, String, Text, UniqueConstraint, Uuid,
    or_, select, text,
)
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Mapped, Session, mapped_column
from sqlalchemy.orm.exc import StaleDataError

from app.shared.persistence import Base
from app.shared.project_number import normalize_project_number

from .customers import (
    AddressRecord, ContactRecord, CustomerSummary, OldValue, Usage, address_key, bounded_key, clean_name, contact_key, customer_key, extract_inn, is_generic_name, valid_inn,
)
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
        _partial("ux_shipping_customers_name_key_no_inn", "name_key", where="inn IS NULL"),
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
    """Написание названия → заказчик. `customer_id` NULL — чьё это название, не решено (одинаковые названия у разных ИНН):
    по нему заказчика не угадывают и нового не заводят."""

    __tablename__ = "shipping_customer_names"
    __table_args__ = _checks(NAME_CHECKS)
    name_key: Mapped[str] = mapped_column(String(512), primary_key=True)
    customer_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("shipping_customers.id", name="fk_shipping_customer_names_customer", ondelete="CASCADE"),
        nullable=True, index=True)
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
    `record_version` — версия записи сразу после «добавить»: пока она та же, возврат убирает и запись."""

    __tablename__ = "shipping_customer_uses"
    __table_args__ = (
        UniqueConstraint("customer_id", "kind", "key", name="ux_shipping_customer_uses_key"),
        ForeignKeyConstraint(["address_id", "customer_id"],
                             ["shipping_customer_addresses.id", "shipping_customer_addresses.customer_id"],
                             name="fk_shipping_customer_uses_address", ondelete="RESTRICT"),
        ForeignKeyConstraint(["contact_id", "customer_id"],
                             ["shipping_customer_contacts.id", "shipping_customer_contacts.customer_id"],
                             name="fk_shipping_customer_uses_contact", ondelete="RESTRICT"),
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


def _owner(holders: list[CustomerRow]) -> CustomerRow | None:
    """Чьё название: среди действующих (нет таких — среди архивных) единственный без ИНН, иначе единственный вообще.
    Несколько с разными ИНН — не угадываем."""
    rows = [row for row in holders if row.archived_at is None] or holders
    without = [row for row in rows if row.inn is None]
    return without[0] if len(without) == 1 else rows[0] if len(rows) == 1 else None


def _naive(value: datetime) -> datetime:
    return value.replace(tzinfo=None) if value.tzinfo else value


class SqlAlchemyCustomerDirectory:
    def __init__(self, session: Session):
        self.session = session

    # ----- поиск
    def find(self, name: object, inn: object = None) -> CustomerRow | None:
        """По ИНН (сперва действующий, затем архивный); без ИНН — по решённому написанию названия."""
        number = valid_inn(inn) or extract_inn(name)
        if number:
            row = next(iter(self.by_inn(number)), None)
            if row is not None:
                return row
        key = customer_key(name)
        if not key:
            return None
        row = self._named(key)
        # Свой ИНН у записи подходит лишь заказчику без известного ИНН; «ИП Иванов» без ИНН — не конкретный заказчик:
        # чужой ИНН к нему не приписываем.
        if number and (row is None or row.inn is not None or is_generic_name(name)):
            return None
        return row

    def by_inn(self, inn: str) -> list[CustomerRow]:
        rows = self.session.scalars(select(CustomerRow).where(CustomerRow.inn == inn).order_by(CustomerRow.updated_at.desc()))
        return sorted(rows, key=lambda row: row.archived_at is not None)

    def _named(self, key: str) -> CustomerRow | None:
        settled = self.session.get(CustomerNameRow, key)
        if settled is None:
            return _owner(self.name_holders(key))  # заказчик записан мимо справочника названий
        return self.session.get(CustomerRow, settled.customer_id) if settled.customer_id is not None else None

    def name_holders(self, key: str) -> list[CustomerRow]:
        """Все, кого так называют: название у заказчика сейчас или прежнее написание, решённое в его пользу."""
        rows = list(self.session.scalars(select(CustomerRow).where(CustomerRow.name_key == key).order_by(CustomerRow.updated_at.desc())))
        settled = self.session.get(CustomerNameRow, key)
        if settled is not None and settled.customer_id is not None and all(row.id != settled.customer_id for row in rows):
            alias = self.session.get(CustomerRow, settled.customer_id)
            rows += [alias] if alias is not None else []
        return rows

    def ambiguous(self, name: object, inn: object = None) -> bool:
        """Название без ИНН, а чьё оно — не решено: подходит нескольким заказчикам с разными ИНН."""
        if valid_inn(inn) or extract_inn(name):
            return False
        key = customer_key(name)
        if not key or self.find(name, inn) is not None:
            return False
        settled = self.session.get(CustomerNameRow, key)
        return (settled is not None and settled.customer_id is None) or bool(self.name_holders(key))

    def for_project(self, project: str) -> CustomerRow | None:
        link = self.session.get(CustomerProjectRow, normalize_project_number(project))
        return self.session.get(CustomerRow, link.customer_id) if link is not None else None

    def project_keys(self, customer_id: UUID) -> list[str]:
        return list(self.session.scalars(select(CustomerProjectRow.project_key).where(CustomerProjectRow.customer_id == customer_id)))

    # ----- запись
    def settle_name(self, key: str, name: str, now: datetime) -> None:
        """Чьё это написание: единственного действующего заказчика (без ИНН — раньше остальных); одинаковые названия у
        разных ИНН — ничьё. Написание один раз появилось — и остаётся, даже когда заказчика переименовали."""
        self.session.flush()
        owner = _owner(self.name_holders(key))
        row = self.session.get(CustomerNameRow, key)
        if row is None:
            self.session.add(CustomerNameRow(name_key=key, customer_id=owner.id if owner else None, name=name[:512], created_at=now))
        elif row.customer_id != (owner.id if owner else None):
            row.customer_id = owner.id if owner else None
        self.session.flush()

    def settle_customer(self, customer: CustomerRow, now: datetime) -> None:
        """Название, ИНН или архив заказчика изменились — все его написания решаются заново."""
        self.session.flush()
        for row in list(self.session.scalars(select(CustomerNameRow).where(
                CustomerNameRow.customer_id == customer.id, CustomerNameRow.name_key != customer.name_key))):
            self.settle_name(row.name_key, row.name, now)
        self.settle_name(customer.name_key, customer.name, now)

    def ensure(self, name: object, now: datetime, inn: object = None) -> CustomerRow | None:
        display = clean_name(name)[:512]
        key = customer_key(name)
        if not display or not key:
            return None
        number = valid_inn(inn) or extract_inn(name)
        row = self.find(name, number)
        if row is None and self.ambiguous(name, number):
            return None  # не выбираем «первого попавшегося» и не заводим нового: ни связи, ни применений
        if row is None:
            row = CustomerRow(id=uuid4(), inn=number, name_key=key, name=display, created_at=now, updated_at=now, last_project="",
                              version=1)
            self.session.add(row)
            self.settle_name(key, display, now)
        elif number and row.inn is None:
            row.inn, row.version = number, row.version + 1  # название уже было известно, ИНН узнали позже
            self.settle_customer(row, now)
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
        phone: str = "", carrier: str = "", upd_type: str | None = None, uses: int = 1,
    ) -> CustomerRow | None:
        """Одна запись данных доставки проекта/отправки заказчика: ссылка на проект и применения адреса, получателя, ТК.
        Накопление вторично: любая ошибка его записи откатывает только его savepoint и не роняет сохранение. Проиграло
        гонку с правкой справочника — один повтор: чужая запись уже видна."""
        for last in (False, True):
            try:
                with self.session.begin_nested():
                    return self._remember(
                        project=project, customer=customer, now=now, inn=inn, address=address, contact=contact, phone=phone,
                        carrier=carrier, upd_type=upd_type, uses=uses)
            except (IntegrityError, StaleDataError):
                if last:
                    return None
            except SQLAlchemyError:
                return None  # сбой накопления (длина, база) не блокирует сохранение данных доставки
        return None

    def _remember(
        self, *, project: str, customer: str, now: datetime, inn: object, address: str, contact: str,
        phone: str, carrier: str, upd_type: str | None, uses: int,
    ) -> CustomerRow | None:
        row = self.ensure(customer, now, inn)
        if row is None:
            return None
        if project:
            self.link_project(project, row, now)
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
        return self._locked(CustomerUseRow, CustomerUseRow.id == value_id, CustomerUseRow.customer_id == customer_id)

    def record(self, kind: str, customer_id: UUID, record_id: UUID):
        """Адрес или получатель именно этого заказчика; чужой — как несуществующий. Читается под замком заказчика."""
        row_class = RECORDS[kind]
        return self.session.scalar(select(row_class).where(row_class.id == record_id, row_class.customer_id == customer_id)
                                   .execution_options(populate_existing=True))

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
    def summary(self, customer_id: UUID) -> CustomerSummary | None:
        return next(iter(self.summaries(customer_id)), None)

    def summaries(self, customer_id: UUID | None = None) -> list[CustomerSummary]:
        """Все заказчики, архивные тоже (`archived_at`). `addresses` / `contacts` / `carriers` — накопленное, самое частое
        первым, без убранного человеком."""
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

        def usage(row: CustomerUseRow) -> Usage:
            return Usage(row.value, row.extra, row.uses, row.last_used_at, row.last_project)

        def often(row: CustomerUseRow) -> tuple:
            return -row.uses, -_naive(row.last_used_at).timestamp(), row.value

        result = []
        query = select(CustomerRow).order_by(CustomerRow.name)
        for row in self.session.scalars(query if customer_id is None else query.where(CustomerRow.id == customer_id)):
            mine = sorted(uses.get(row.id, ()), key=often)
            shown = {kind: tuple(usage(use) for use in mine if use.kind == kind and use.decision != "hidden") for kind in USE_KINDS}
            result.append(CustomerSummary(
                id=str(row.id), name=row.name, inn=row.inn, last_project=row.last_project, upd_type=row.upd_type,
                updated_at=row.updated_at, projects=tuple(link.project for link in projects.get(row.id, ())),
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
            ))
        return result
