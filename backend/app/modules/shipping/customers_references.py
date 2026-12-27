"""Карточка проекта, доставка КБ и отправка ссылаются на справочник заказчиков: выбранная запись отдаёт свой текст, он и
показывается, и печатается; ссылка говорит, откуда он. Выбрать можно только запись заказчика этого проекта, действующую.
Без выбранной записи здесь ничего не происходит — обычную правку справочник не останавливает никогда."""

from __future__ import annotations

from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any
from uuid import UUID

from .customers_proposals import same_record
from .domain import MARKS, RECORD_FIELDS, DeliveryTerms, ShippingValidationError, same_address, same_contact

KINDS = {"address_id": "address", "contact_id": "contact"}
WORDS = {"address": "Адрес", "contact": "Получатель"}
WHERE = "«Справочники → Заказчики»"


def project_customer_name(uow: Any, project: str) -> str:
    """Чей проект: заказчик первой КБ готовой продукции, у которой он написан, — одно правило для карточки, прихода, связи
    со справочником и списка названий без заказчика."""
    return next((good.customer for good in uow.goods.for_project(project) if str(good.customer or "").strip()), "")


def project_customer(uow: Any, project: str, name: str = ""):
    """Действующий заказчик справочника — правилом чтения (`holder`): к кому проект привязан, если так зовут или звали его
    самого, иначе — чьё это название. Связь с тем, кого на проекте уже не пишут, не в счёт — тем же правилом её снимает
    сохранение."""
    return uow.customers.holder(project, name)


def _refuse(uow: Any, kind: str, record_id: UUID, owner: Any, name: str) -> None:
    record = uow.customers.record_by_id(kind, record_id)
    if record is None:
        raise ShippingValidationError(f"{WORDS[kind]} не найден в справочнике заказчиков")
    holder = uow.customers.customer(record.customer_id)
    kept = uow.customers.successor(holder)
    if kept is not holder:
        raise ShippingValidationError(f"{WORDS[kind]} из карточки «{holder.name}», а её объединили с «{kept.name}»: выберите {'адрес' if kind == 'address' else 'получателя'} "
                                      f"заказчика «{kept.name}»")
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


def agrees(key: str, record: Any, holder: Any) -> bool:
    """Текст карточки или отправки — тот же, что у записи (в любом написании): тогда ссылка о нём говорит правду."""
    if key == "address_id":
        return same_address(record.text, holder.shipping_point)
    return same_contact((record.person, record.phone), (holder.contact, holder.phone))


def without_stale_records(uow: Any, shipment: Any) -> Any:
    """Отправка без ссылок, чей текст уже не её: запись с тех пор исправили. Текст остаётся — теперь он просто вписан."""
    kept = {name: getattr(shipment, name) for name in RECORD_FIELDS}
    for key in KINDS:
        record = uow.customers.record_by_id(KINDS[key], kept[key]) if kept[key] is not None else None
        if record is not None and not agrees(key, record, shipment):
            kept[key] = kept[MARKS[key]] = None
    return shipment.with_records(kept)


def shipment_records(uow: Any, records: Mapping[str, UUID | None], text: Mapping[str, Any], project: str, name: str = "") -> tuple[dict, UUID | None]:
    """Ссылки, которые отправка перенимает у карточки проекта и доставки КБ вместе с текстом `text`, и их заказчик. Запись,
    чей текст другой, не того заказчика, что у отправки, или двух разных — не перенимается: заведение отправки это не
    останавливает, текст остаётся."""
    holder = SimpleNamespace(**{key: text.get(key) or "" for key in ("shipping_point", "contact", "phone")})
    rows = {key: uow.customers.record_by_id(KINDS[key], records[key]) for key in KINDS if records.get(key) is not None}
    rows = {key: row for key, row in rows.items() if row is not None and agrees(key, row, holder)}
    if not rows:
        return dict.fromkeys(KINDS), None
    owner = project_customer(uow, project, name)
    customer_id = owner.id if owner is not None else next(iter(rows.values())).customer_id
    kept = {name: records.get(name) if key in rows and rows[key].customer_id == customer_id else None
            for key in KINDS for name in (key, MARKS[key])}
    return kept, customer_id if any(kept[key] for key in KINDS) else None


def at_kept_card(uow: Any, shipment: Any) -> Any:
    """Отправка ссылается на карточку, которую объединили с другой: на бумаге так и остаётся, а бумага кончилась — та же запись у
    остающейся. Её там с тех пор исправили — ссылки нет, текст прежний, как у всякой исправленной записи (`without_stale_records`)."""
    former = uow.customers.customer(shipment.customer_id) if shipment.customer_id is not None else None
    if former is None or (kept := uow.customers.successor(former)) is former:
        return shipment
    found = {name: getattr(shipment, name) for name in RECORD_FIELDS}
    for key, kind in KINDS.items():
        if found[key] is None:
            continue
        mine = uow.customers.record_by_id(kind, found[key])
        same = sorted((row for row in uow.customers.records(kind, kept.id) if same_record(kind, row, mine)), key=lambda row: row.archived_at is not None)
        found[key] = same[0].id if same else None
        found[MARKS[key]] = uow.customers.value_of_kept(found[MARKS[key]], kept.id, found[key]) if same else None
    return shipment.with_records(found, kept.id)


def moved_to_kept(uow: Any, before: Any, after: Any) -> dict:
    """Для журнала отправки: взятое из карточки проекта остаётся взятым из неё и под новым номером (`taken_from_card`)."""
    taken = uow.customers.taken_from_card(before.id)
    return {TAKEN: {key: str(getattr(after, key)) for key in KINDS if getattr(after, key) is not None and taken.get(key) == str(getattr(before, key))}}


TAKEN = "card_record_ids"  # деталь журнала отправки: {колонка: номер записи}


def taken_from_card(uow: Any, shipment: Any, before: Any = None) -> dict:
    """Для журнала отправки: какие её ссылки те же, что в карточке проекта или доставке её КБ, — взяты оттуда, а не выбраны в
    самой отправке. `before` — отправка до добавления КБ: в счёт только новые ссылки. Читает `SqlAlchemyCustomerDirectory.taken_from_card`."""
    held = {key: getattr(shipment, key) for key in KINDS if getattr(shipment, key) not in (None, getattr(before, key, None))}
    sources = [source for line in shipment.lines for source in (
        uow.addressees.get(line.project), uow.item_addressees.get(line.project, line.item_index)) if source is not None] if held else []
    taken = {key: str(record_id) for key, record_id in held.items() if any(getattr(source, key) == record_id for source in sources)}
    return {TAKEN: taken} if taken else {}
