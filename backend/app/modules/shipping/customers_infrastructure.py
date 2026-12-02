"""Хранимый справочник заказчиков отгрузки: одна строка на заказчика, его адреса, получатели и ТК с числом применений.

Заполняется сам: при каждой записи данных доставки проекта или отправки (`SqlAlchemyCustomerDirectory.remember`) и
разовым дозаполнением `customers_backfill`. Это производные данные — всё восстанавливается из карточек и отправок."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, Uuid, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.shared.persistence import Base
from app.shared.project_number import normalize_project_number

from .customers import (
    CustomerSummary, Usage, address_key, bounded_key, clean_name, contact_key, customer_key, extract_inn, is_generic_name, valid_inn,
)
from .normalize_rules import normalize_address

USE_KINDS = ("address", "contact", "carrier")


class CustomerRow(Base):
    __tablename__ = "shipping_customers"
    __table_args__ = (
        UniqueConstraint("inn", name="ux_shipping_customers_inn"),
        Index("ux_shipping_customers_name_key_no_inn", "name_key", unique=True,
              sqlite_where=text("inn IS NULL"), postgresql_where=text("inn IS NULL")),
        CheckConstraint("inn IS NULL OR length(inn) IN (10, 12)", name="ck_shipping_customers_inn"),
        CheckConstraint("name_key <> '' AND name <> ''", name="ck_shipping_customers_name"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    inn: Mapped[str | None] = mapped_column(String(12), nullable=True)
    name_key: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(512), nullable=False)
    last_project: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    upd_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CustomerUseRow(Base):
    __tablename__ = "shipping_customer_uses"
    __table_args__ = (
        UniqueConstraint("customer_id", "kind", "key", name="ux_shipping_customer_uses_key"),
        CheckConstraint("kind IN ('address', 'contact', 'carrier')", name="ck_shipping_customer_uses_kind"),
        CheckConstraint("uses >= 1 AND key <> '' AND value <> ''", name="ck_shipping_customer_uses_value"),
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


class CustomerProjectRow(Base):
    __tablename__ = "shipping_customer_projects"
    __table_args__ = (CheckConstraint("project_key <> ''", name="ck_shipping_customer_projects_key"),)
    project_key: Mapped[str] = mapped_column(String(255), primary_key=True)
    customer_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("shipping_customers.id", ondelete="CASCADE"), nullable=False, index=True)
    project: Mapped[str] = mapped_column(String(255), nullable=False)
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


def _naive(value: datetime) -> datetime:
    return value.replace(tzinfo=None) if value.tzinfo else value


class SqlAlchemyCustomerDirectory:
    def __init__(self, session: Session):
        self.session = session

    # ----- поиск
    def find(self, name: object, inn: object = None) -> CustomerRow | None:
        """По ИНН; без ИНН (или если по нему нет) — по названию: сперва заказчик без ИНН, затем свежий с ИНН."""
        number = valid_inn(inn) or extract_inn(name)
        if number:
            row = self.session.scalar(select(CustomerRow).where(CustomerRow.inn == number))
            if row is not None:
                return row
        key = customer_key(name)
        if not key:
            return None
        rows = list(self.session.scalars(select(CustomerRow).where(CustomerRow.name_key == key).order_by(CustomerRow.updated_at.desc())))
        without = next((row for row in rows if row.inn is None), None)
        if number and is_generic_name(name):
            return None  # «ИП Иванов» без ИНН — не конкретный заказчик: чужой ИНН к нему не приписываем
        if number or without is not None:  # свой ИНН у записи — подходит лишь заказчик без известного ИНН; иначе он единственный без ИНН
            return without
        # Без ИНН среди нескольких одноимённых заказчиков с разными ИНН выбирать нельзя: не угадываем.
        return rows[0] if len(rows) == 1 else None

    def ambiguous(self, name: object, inn: object = None) -> bool:
        """Название без ИНН подходит нескольким заказчикам с разными ИНН."""
        if valid_inn(inn) or extract_inn(name):
            return False
        key = customer_key(name)
        return bool(key) and self.session.query(CustomerRow).filter(CustomerRow.name_key == key).count() > 1             and self.find(name, inn) is None

    def for_project(self, project: str) -> CustomerRow | None:
        link = self.session.get(CustomerProjectRow, normalize_project_number(project))
        return self.session.get(CustomerRow, link.customer_id) if link is not None else None

    def project_keys(self, customer_id: UUID) -> list[str]:
        return list(self.session.scalars(select(CustomerProjectRow.project_key).where(CustomerProjectRow.customer_id == customer_id)))

    # ----- запись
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
            row = CustomerRow(id=uuid4(), inn=number, name_key=key, name=display, created_at=now, updated_at=now, last_project="")
            self.session.add(row)
            self.session.flush()
        elif number and row.inn is None:
            row.inn = number  # название уже было известно, ИНН узнали позже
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
                                            uses=uses, last_used_at=now, last_project=project))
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
        Справочник вторичен: любая ошибка записи справочника откатывает только его savepoint и не ронят сохранение."""
        try:
            with self.session.begin_nested():
                return self._remember(
                    project=project, customer=customer, now=now, inn=inn, address=address, contact=contact, phone=phone,
                    carrier=carrier, upd_type=upd_type, uses=uses)
        except SQLAlchemyError:
            return None  # справочник вторичен: его сбой (длина, гонка, база) не блокирует сохранение данных доставки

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

    # ----- чтение
    def summaries(self) -> list[CustomerSummary]:
        usages: dict[UUID, dict[str, list[Usage]]] = {}
        for use in self.session.scalars(select(CustomerUseRow)):
            usages.setdefault(use.customer_id, {}).setdefault(use.kind, []).append(
                Usage(use.value, use.extra, use.uses, use.last_used_at, use.last_project))
        projects: dict[UUID, list[str]] = {}
        for link in self.session.scalars(select(CustomerProjectRow).order_by(CustomerProjectRow.project)):
            projects.setdefault(link.customer_id, []).append(link.project)

        def order(items: list[Usage]) -> tuple[Usage, ...]:
            return tuple(sorted(items, key=lambda item: (-item.uses, -_naive(item.last_used_at).timestamp(), item.value)))

        result = []
        for row in self.session.scalars(select(CustomerRow).order_by(CustomerRow.name)):
            mine = usages.get(row.id, {})
            result.append(CustomerSummary(
                id=str(row.id), name=row.name, inn=row.inn, last_project=row.last_project, upd_type=row.upd_type,
                updated_at=row.updated_at, projects=tuple(projects.get(row.id, ())), addresses=order(mine.get("address", [])),
                contacts=order(mine.get("contact", [])), carriers=order(mine.get("carrier", [])),
            ))
        return result
