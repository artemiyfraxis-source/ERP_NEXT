"""Карточка проекта, доставка КБ и отправка ссылаются на справочник заказчиков: выбранная запись отдаёт свой текст, он и
показывается, и печатается; ссылка говорит, откуда он. Выбрать можно только запись заказчика этого проекта, действующую.
Без выбранной записи здесь ничего не происходит — обычную правку справочник не останавливает никогда."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from .domain import DeliveryTerms, ShippingValidationError

KINDS = {"address_id": "address", "contact_id": "contact"}
WORDS = {"address": "Адрес", "contact": "Получатель"}
WHERE = "«Справочники → Заказчики»"


def project_name(uow: Any, project: str) -> str:
    """Название заказчика в готовой продукции проекта — как его написали в расчёте или в приходе."""
    return next((good.customer for good in uow.goods.for_project(project) if str(good.customer or "").strip()), "")


def project_customer(uow: Any, project: str, name: str = ""):
    """Действующий заказчик справочника: чьё это название, иначе тот, к кому проект уже привязан."""
    owner = uow.customers.find(name) if str(name or "").strip() else None
    if owner is None:
        owner = uow.customers.for_project(project)
    return owner if owner is not None and owner.archived_at is None else None


def _refuse(uow: Any, kind: str, record_id: UUID, owner: Any, name: str) -> None:
    record = uow.customers.record_by_id(kind, record_id)
    if record is None:
        raise ShippingValidationError(f"{WORDS[kind]} не найден в справочнике заказчиков")
    holder = uow.customers.customer(record.customer_id)
    if holder.archived_at is not None:
        raise ShippingValidationError(f"Заказчик «{holder.name}» в архиве: верните его — {WHERE}")
    if owner is None:
        raise ShippingValidationError(
            f"{WORDS[kind]} заказчика «{holder.name}», а у проекта заказчик " + (f"«{name}» не найден в справочнике" if name else "не указан")
            + f": свяжите их — {WHERE}")
    if owner.id != holder.id:
        raise ShippingValidationError(f"{WORDS[kind]} другого заказчика: «{holder.name}», а здесь «{owner.name}»")
    if record.archived_at is not None:
        raise ShippingValidationError(f"{WORDS[kind]} в архиве: верните его в карточке заказчика «{owner.name}» или выберите другой")


def chosen_records(uow: Any, fields: Mapping[str, Any], current: Any, project: str, name: str = "") -> tuple[dict, dict, UUID | None]:
    """(поля с текстом выбранных записей, сами ссылки, их заказчик). Текст записи главнее присланного; null снимает
    ссылку, текст остаётся. Та же ссылка, что уже стоит, — не выбор: ничего не читается и не проверяется."""
    values = {key: value for key, value in fields.items() if key not in KINDS}
    wanted = {key: fields[key] for key in KINDS if key in fields and fields[key] != getattr(current, key, None)}
    if not wanted:
        return values, {}, None
    if not any(wanted.values()):
        return values, wanted, None
    owner = project_customer(uow, project, name)
    if owner is not None:
        # Под замком заказчика запись не меняют: ссылка ложится вместе с нынешним текстом.
        owner = uow.customers.locked_customer(owner.id)
    pickup = values.get("terms", getattr(current, "terms", None)) == DeliveryTerms.PICKUP
    for key, record_id in wanted.items():
        if record_id is None:
            continue
        kind = KINDS[key]
        record = uow.customers.record(kind, owner.id, record_id) if owner is not None and owner.archived_at is None else None
        if record is None or record.archived_at is not None:
            _refuse(uow, kind, record_id, owner, name)
        if kind == "contact":
            values.update(contact=record.person, phone=record.phone)
            continue
        values["shipping_point"] = record.text
        if record.consignee and not pickup and not str(values.get("receiver") or "").strip():
            values["receiver"] = record.consignee
    return values, wanted, owner.id


def shipment_records(uow: Any, records: Mapping[str, UUID | None], project: str, name: str = "") -> tuple[dict, UUID | None]:
    """Ссылки, которые отправка перенимает у карточки проекта и доставки КБ, и их заказчик. Не того заказчика, что у
    отправки, или двух разных — не перенимаются: заведение отправки они не останавливают, текст остаётся."""
    rows = {key: uow.customers.record_by_id(KINDS[key], record_id) for key, record_id in records.items() if record_id is not None}
    rows = {key: row for key, row in rows.items() if row is not None}
    if not rows:
        return dict.fromkeys(records), None
    owner = project_customer(uow, project, name)
    customer_id = owner.id if owner is not None else next(iter(rows.values())).customer_id
    kept = {key: rows[key].id if key in rows and rows[key].customer_id == customer_id else None for key in records}
    return kept, customer_id if any(kept.values()) else None
