"""Карточка проекта, доставка КБ и отправка ссылаются на справочник заказчиков: выбранная запись отдаёт свой текст, он и
показывается, и печатается; ссылка говорит, откуда он. Выбрать можно только запись заказчика этого проекта, действующую.
Без выбранной записи здесь ничего не происходит — обычную правку справочник не останавливает никогда."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from .domain import MARKS, DeliveryTerms, ShippingValidationError

KINDS = {"address_id": "address", "contact_id": "contact"}
WORDS = {"address": "Адрес", "contact": "Получатель"}
WHERE = "«Справочники → Заказчики»"


def project_customer_name(uow: Any, project: str) -> str:
    """Чей проект: заказчик первой КБ готовой продукции, у которой он написан, — одно правило для карточки, прихода, связи
    со справочником и списка названий без заказчика."""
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


def chosen_records(uow: Any, fields: Mapping[str, Any], current: Any, project: str, name: str = "",
                   receiver: str = "") -> tuple[dict, dict, UUID | None]:
    """(поля с текстом выбранных записей, сами ссылки, их заказчик). Присланная ссылка — выбор: текст записи главнее и
    присланного, и стоящего; null снимает ссылку, текст остаётся. Та же запись с тем же текстом — тоже выбор человека, но
    читать и проверять заказчика ради неё незачем. `receiver` — организация, которая уже записана: грузополучатель адреса
    заполняет только пустую."""
    values = {key: value for key, value in fields.items() if key not in KINDS}
    chosen = {key: fields[key] for key in KINDS if key in fields}
    fresh = {}
    for key, record_id in chosen.items():
        if record_id is None:
            continue
        text = _text_of(uow.customers.record_by_id(KINDS[key], record_id)) if record_id == getattr(current, key, None) else None
        if text is not None and all(getattr(current, field) == value for field, value in text.items()):
            values.update(text)
        else:
            fresh[key] = record_id
    if not fresh:
        return values, chosen, None
    owner = project_customer(uow, project, name)
    if owner is not None:
        # Под замком заказчика запись не меняют: ссылка ложится вместе с нынешним текстом.
        owner = uow.customers.locked_customer(owner.id)
    pickup = values.get("terms", getattr(current, "terms", None)) == DeliveryTerms.PICKUP
    for key, record_id in fresh.items():
        kind = KINDS[key]
        record = uow.customers.record(kind, owner.id, record_id) if owner is not None and owner.archived_at is None else None
        if record is None or record.archived_at is not None:
            _refuse(uow, kind, record_id, owner, name)
        values.update(_text_of(record))
        if kind == "address" and record.consignee and not pickup and not receiver.strip() and not str(values.get("receiver") or "").strip():
            values["receiver"] = record.consignee
    return values, chosen, owner.id


def _text_of(record: Any) -> dict[str, str] | None:
    if record is None:
        return None
    return {"shipping_point": record.text} if hasattr(record, "text") else {"contact": record.person, "phone": record.phone}


def shipment_records(uow: Any, records: Mapping[str, UUID | None], project: str, name: str = "") -> tuple[dict, UUID | None]:
    """Ссылки, которые отправка перенимает у карточки проекта и доставки КБ, и их заказчик. Не того заказчика, что у
    отправки, или двух разных — не перенимаются: заведение отправки они не останавливают, текст остаётся."""
    rows = {key: uow.customers.record_by_id(KINDS[key], records[key]) for key in KINDS if records.get(key) is not None}
    rows = {key: row for key, row in rows.items() if row is not None}
    if not rows:
        return dict.fromkeys(KINDS), None
    owner = project_customer(uow, project, name)
    customer_id = owner.id if owner is not None else next(iter(rows.values())).customer_id
    kept = {name: records.get(name) if key in rows and rows[key].customer_id == customer_id else None
            for key in KINDS for name in (key, MARKS[key])}
    return kept, customer_id if any(kept[key] for key in KINDS) else None
