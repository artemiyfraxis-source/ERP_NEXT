"""Команды справочника заказчиков (0279): заказчик, его адреса и получатели, разбор накопленных значений.

Каждая команда проверяет версию записи, пишет журнал (событие — у заказчика) и отказывает по-русски раньше, чем базе
придётся отказать ключом. Ничего не удаляется: заказчик, адрес и получатель уходят в архив и возвращаются, решение о
накопленном значении отменяется. Сохранение без изменений не пишет ничего."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from app.shared.events import AuditEvent
from app.shared.identity import Actor

from .application import (
    ConcurrentShippingUpdate, ShippingConflict, UnitOfWork, _addressee_id, _before_after, follow_card, item_addressee_id,
)
from .customers import (
    CustomerSummary, address_fields, address_key, check_defaults, clean_name, comment_text, contact_fields, contact_key, customer_key,
    extract_inn, is_pickup, master_carrier, master_inn, master_kpp, master_name,
)
from .customers_references import project_customer, project_name
from .domain import DeliveryTerms, ShippingValidationError

ADDRESS, CONTACT, CARRIER = "address", "contact", "carrier"
ADDED, SAME, HIDDEN = "added", "same", "hidden"
WORDS = {  # вид записи: чего нет, что уже есть
    ADDRESS: ("Адрес не найден у этого заказчика", "Такой адрес"),
    CONTACT: ("Получатель не найден у этого заказчика", "Такой получатель"),
}
CHANGED = {ADDRESS: "Адрес изменился после загрузки формы: обновите данные", CONTACT: "Получатель изменился после загрузки формы: обновите данные"}
FIELDS = {ADDRESS: {"text", "consignee", "comment", "main"}, CONTACT: {"person", "phone", "address_id", "main"}, CARRIER: set()}
IN_ARCHIVE = {ADDRESS: "Адрес в архиве: сначала верните его", CONTACT: "Получатель в архиве: сначала верните его"}

# Типы событий — литералами: по ним тест `test_audit_event_names` требует русское название у каждого.
RECORD_EVENTS = {
    ADDRESS: {
        "added": "shipping.customer_address_added", "edited": "shipping.customer_address_edited",
        "main_set": "shipping.customer_address_main_set", "main_cleared": "shipping.customer_address_main_cleared",
        "archived": "shipping.customer_address_archived", "restored": "shipping.customer_address_restored",
    },
    CONTACT: {
        "added": "shipping.customer_contact_added", "edited": "shipping.customer_contact_edited",
        "main_set": "shipping.customer_contact_main_set", "main_cleared": "shipping.customer_contact_main_cleared",
        "archived": "shipping.customer_contact_archived", "restored": "shipping.customer_contact_restored",
    },
}
COLUMN = {ADDRESS: "address_id", CONTACT: "contact_id"}
FOLLOWED = {"card": "shipping.addressee_followed_record", "item": "shipping.item_addressee_followed_record",
            "shipment": "shipping.head_followed_record"}
VALUE_EVENTS = {ADDED: "shipping.customer_value_added", SAME: "shipping.customer_value_same", HIDDEN: "shipping.customer_value_hidden"}


class CustomerNotFound(KeyError):
    def __str__(self) -> str:  # KeyError показывает repr — человеку нужен сам текст
        return str(self.args[0])


@dataclass(frozen=True)
class By:
    actor: Actor
    now: datetime


def _audit(uow: UnitOfWork, customer_id: UUID, event_type: str, by: By, details: dict) -> None:
    uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=customer_id, event_type=event_type, actor=by.actor,
                             occurred_at=by.now, details=details))


def _plain(value: Any) -> str:
    return "" if value is None else value.isoformat() if isinstance(value, datetime) else str(value)


def _apply(row: Any, values: Mapping[str, Any]) -> dict:
    """Записывает только изменившееся; ответ — «было / стало» для журнала, пустой — менять нечего."""
    details = {}
    for name, value in values.items():
        before = getattr(row, name)
        if before == value:
            continue
        setattr(row, name, value)
        if name not in ("key", "name_key"):
            details[f"before_{name}"], details[f"after_{name}"] = _plain(before), _plain(value)
    return details


def _check_version(row: Any, version: int, message: str) -> None:
    if row.version != version:
        raise ConcurrentShippingUpdate(message)


# ------------------------------------------------------------------ заказчик

def _customer(uow: UnitOfWork, customer_id: UUID, version: int | None = None, *, archived: bool = False):
    """Заказчик под замком — им же сторожатся его адреса и получатели. В архивном не меняется ничего, кроме возврата."""
    row = uow.customers.locked_customer(customer_id)
    if row is None:
        raise CustomerNotFound("Заказчик не найден")
    if version is not None:
        _check_version(row, version, "Заказчик изменился после загрузки формы: обновите данные")
    if row.archived_at is not None and not archived:
        raise ShippingConflict("Заказчик в архиве: сначала верните его")
    return row


def _refuse_taken(uow: UnitOfWork, *, key: str, inn: str | None, own_id: UUID | None = None) -> None:
    """Нынешнее название и ИНН держит действующий заказчик; прежнее написание свободно (`_former_notice`). Архивный не
    держит ничего — только при заведении нового напоминаем, что такой уже был."""
    if inn:
        for other in uow.customers.by_inn(inn):
            if other.id != own_id and other.archived_at is None:
                raise ShippingConflict(f"ИНН {inn} уже записан у заказчика «{other.name}»")
    # Одно название у двух организаций бывает, но тогда их различает ИНН — у обеих.
    others = [other for other in uow.customers.claimants(key)
              if other.id != own_id and other.name_key == key and not (inn and other.inn and inn != other.inn)]
    for other in others:
        if other.archived_at is None:
            raise ShippingConflict(f"Заказчик с таким названием уже есть: «{other.name}». Другая организация — укажите ИНН у обеих")
    if others and own_id is None:
        raise ShippingConflict(f"Заказчик «{others[0].name}» с таким названием в архиве: верните его или укажите ИНН у обоих")


def _former_notice(uow: UnitOfWork, key: str, own_id: UUID | None = None) -> str:
    former = [f"«{other.name}»" for other in uow.customers.claimants(key)
              if other.id != own_id and other.archived_at is None and other.name_key != key]
    return f"Так раньше назывался заказчик {', '.join(former)}: проверьте, что это не он" if former else ""


def _customer_values(fields: Mapping[str, Any], by: By, row: Any = None) -> dict:
    """Присланные поля заказчика в виде для записи; неприсланное не проверяется и не меняется."""
    def kept(name: str, empty: Any) -> Any:
        return getattr(row, name) if row is not None else empty

    if row is not None:  # форма прислала сохранённое как есть: накопленное раньше («Самовывоз», ИНН с ошибкой) не мешает править другое
        fields = {name: value for name, value in fields.items()
                  if name not in ("name", "inn", "default_carrier") or value != getattr(row, name)}
    values: dict[str, Any] = {}
    if row is None or "name" in fields:
        values["name"] = master_name(fields.get("name"))
        values["name_key"] = customer_key(values["name"])
    if "inn" in fields:
        values["inn"] = master_inn(fields["inn"])
    inn = values.get("inn", kept("inn", None))
    if "kpp" in fields or "inn" in fields:
        values["kpp"] = master_kpp(fields.get("kpp", kept("kpp", None)), inn)
    if "comment" in fields:
        values["comment"] = comment_text(fields["comment"])
    if "default_terms" in fields:
        terms = fields["default_terms"]
        values["default_terms"] = DeliveryTerms(terms).value if terms else None
    if "default_carrier" in fields:
        values["default_carrier"] = master_carrier(fields["default_carrier"])
    if "default_terms" in fields or "default_carrier" in fields:
        check_defaults(values.get("default_terms", kept("default_terms", None)),
                       values.get("default_carrier", kept("default_carrier", "")))
    if "verified" in fields and bool(fields["verified"]) != (kept("verified_at", None) is not None):
        values["verified_at"] = by.now if fields["verified"] else None
        values["verified_by"] = by.actor.name if fields["verified"] else ""
    return values


def create_customer(fields: Mapping[str, Any], by: By, uow: UnitOfWork) -> CustomerSummary:
    with uow:
        row, notice = _new_customer(uow, fields, by)
        return replace(_done(uow, row.id), notice=notice)


def _new_customer(uow: UnitOfWork, fields: Mapping[str, Any], by: By, details: Mapping[str, Any] | None = None) -> tuple[Any, str]:
    values = _customer_values(fields, by)
    _refuse_taken(uow, key=values["name_key"], inn=values.get("inn"))
    notice = _former_notice(uow, values["name_key"])
    row = uow.customers.new_customer(by.now, **values)
    uow.customers.claim_name(row, by.now)
    _audit(uow, row.id, "shipping.customer_created", by, {
        key: _plain(value) for key, value in values.items() if key != "name_key" and value not in (None, "")} | dict(details or {}))
    return row, notice


def edit_customer(customer_id: UUID, version: int, fields: Mapping[str, Any], by: By, uow: UnitOfWork) -> CustomerSummary:
    with uow:
        source = uow.customers.locked_carrier_source(customer_id) if "default_carrier" in fields else None
        row = _customer(uow, customer_id, version)
        values = _customer_values(fields, by, row)
        renamed = values.get("name_key", row.name_key) != row.name_key
        if renamed or values.get("inn", row.inn) != row.inn:
            _refuse_taken(uow, key=values.get("name_key", row.name_key), inn=values.get("inn", row.inn), own_id=row.id)
        details = _apply(row, values)
        if not details:
            return uow.customers.summary(customer_id)
        row.version += 1
        if renamed:
            uow.customers.claim_name(row, by.now)
        if source is not None and "after_default_carrier" in details:
            source.sets_carrier = False  # ТК теперь выбрал человек: возврат накопленного её не снимет
        notice = _former_notice(uow, row.name_key, row.id) if renamed else ""
        _audit(uow, row.id, "shipping.customer_edited", by, {"customer": row.name, **details})
        return replace(_done(uow, row.id), notice=notice)


def archive_customer(customer_id: UUID, version: int, archived: bool, by: By, uow: UnitOfWork) -> CustomerSummary:
    """В архив — заказчик скрыт из справочника, его проекты, отправки, адреса и получатели остаются как есть."""
    with uow:
        row = _customer(uow, customer_id, version, archived=True)
        if (row.archived_at is not None) == archived:
            raise ShippingConflict("Заказчик уже в архиве" if archived else "Заказчик не в архиве")
        if not archived:
            _refuse_taken(uow, key=row.name_key, inn=row.inn, own_id=row.id)
        row.archived_at = by.now if archived else None
        row.version += 1
        _audit(uow, row.id, "shipping.customer_archived" if archived else "shipping.customer_restored", by, {"customer": row.name})
        return _done(uow, row.id)


def _done(uow: UnitOfWork, customer_id: UUID) -> CustomerSummary:
    uow.customers.flush()
    result = uow.customers.summary(customer_id)
    uow.commit()
    return result


# ------------------------------------------------------------------ адреса и получатели

def _record(uow: UnitOfWork, kind: str, customer_id: UUID, record_id: UUID, version: int | None = None):
    row = uow.customers.record(kind, customer_id, record_id)
    if row is None:
        raise CustomerNotFound(WORDS[kind][0])
    if version is not None:
        _check_version(row, version, CHANGED[kind])
    return row


def _label(kind: str, row: Any) -> str:
    return row.text if kind == ADDRESS else ", ".join(filter(None, (row.person, row.phone)))


def _record_values(uow: UnitOfWork, kind: str, customer_id: UUID, fields: Mapping[str, Any], row: Any = None) -> dict:
    if kind == ADDRESS:
        return address_fields(fields if row is not None else {"text": "", **fields})
    values = contact_fields(fields if row is not None else {"person": "", **fields},
                            row.person if row is not None else "", row.phone if row is not None else "")
    if "address_id" in fields:
        address_id = fields["address_id"]
        if address_id is not None and (row is None or address_id != row.address_id):
            address = _record(uow, ADDRESS, customer_id, address_id)
            if address.archived_at is not None:
                raise ShippingConflict(IN_ARCHIVE[ADDRESS])
        values["address_id"] = address_id
    return values


def _refuse_same_record(uow: UnitOfWork, kind: str, customer_id: UUID, key: str, own_id: UUID | None = None) -> None:
    for other in uow.customers.records(kind, customer_id):
        if other.id != own_id and other.archived_at is None and other.key == key:
            raise ShippingConflict(f"{WORDS[kind][1]} уже есть в справочнике: «{_label(kind, other)}»")


def _make_main(uow: UnitOfWork, kind: str, row: Any, main: bool) -> dict:
    """Основной у заказчика один: прежний снимается первым — порядок записи проверяет UNIQUE в базе."""
    details = {}
    if main:
        for other in uow.customers.records(kind, row.customer_id):
            if other.is_main and other.id != row.id:
                other.is_main, other.version = False, other.version + 1
                details["was_main"] = _label(kind, other)
        uow.customers.flush()
    row.is_main = main
    return details


def add_record(kind: str, customer_id: UUID, fields: Mapping[str, Any], by: By, uow: UnitOfWork) -> CustomerSummary:
    with uow:
        customer = _customer(uow, customer_id)
        row, details = _new_record(uow, kind, customer_id, fields, by)
        _audit(uow, customer_id, RECORD_EVENTS[kind]["added"], by, {"customer": customer.name, "value": _label(kind, row), **details})
        return _done(uow, customer_id)


def _new_record(uow: UnitOfWork, kind: str, customer_id: UUID, fields: Mapping[str, Any], by: By) -> tuple[Any, dict]:
    values = _record_values(uow, kind, customer_id, fields)
    _refuse_same_record(uow, kind, customer_id, values["key"])
    row = uow.customers.new_record(kind, customer_id, by.now, is_main=False, **values)
    return row, _first_main(uow, kind, row, fields)


def _first_main(uow: UnitOfWork, kind: str, row: Any, fields: Mapping[str, Any]) -> dict:
    """`main` при добавлении — только пока основного нет: сменить его — отдельная команда (`set_main_record`)."""
    if not fields.get("main") or any(other.is_main for other in uow.customers.records(kind, row.customer_id)):
        return {}
    row.is_main = True
    return {"main": "да"}


def edit_record(kind: str, customer_id: UUID, record_id: UUID, version: int, fields: Mapping[str, Any], by: By,
                uow: UnitOfWork) -> CustomerSummary:
    with uow:
        in_work = _texts_under_lock(uow, lambda: [text for text in uow.references.in_work() if getattr(text, COLUMN[kind]) == record_id])
        customer = _customer(uow, customer_id)
        row = _record(uow, kind, customer_id, record_id, version)
        if row.archived_at is not None:
            raise ShippingConflict(IN_ARCHIVE[kind])
        old_consignee = row.consignee if kind == ADDRESS else ""
        values = _record_values(uow, kind, customer_id, fields, row)
        if values.get("key", row.key) != row.key:
            _refuse_same_record(uow, kind, customer_id, values["key"], row.id)
        details = _apply(row, values)
        if not details:
            return uow.customers.summary(customer_id)
        row.version += 1
        uow.customers.flush()
        followed, notice = _follow_record(uow, kind, row, old_consignee, in_work(), by) if FOLLOWS[kind] & details.keys() else (0, "")
        _audit(uow, customer_id, RECORD_EVENTS[kind]["edited"], by, {
            "customer": customer.name, "value": _label(kind, row), **details, **({"followed": str(followed)} if followed else {})})
        return replace(_done(uow, customer_id), notice=notice)


# ------------------------------------------------------------------ карточки, доставка КБ и отправки за справочником

FOLLOWS = {ADDRESS: {"after_text", "after_consignee"}, CONTACT: {"after_person", "after_phone"}}


def _texts_under_lock(uow: UnitOfWork, pick: Callable[[], list]) -> Callable[[], list]:
    """Запереть проекты, чьи карточки и отправки команда изменит, — раньше заказчика, как их запирает обычная правка.
    Ответ — чем прочитать их под замком заказчика ещё раз: появилась новая — повторить команду, а не пропустить её."""
    locked = {project for text in pick() for project in text.projects}
    uow.lock_projects(sorted(locked))

    def again() -> list:
        texts = pick()
        if any(project not in locked for text in texts for project in text.projects):
            raise ConcurrentShippingUpdate("Данные доставки только что изменились: повторите действие")
        return texts

    return again


def _follow_record(uow: UnitOfWork, kind: str, row: Any, old_consignee: str, texts: Sequence[Any], by: By) -> tuple[int, str]:
    """Запись исправили — текст карточек в работе и неотгруженных отправок, взятый из неё, меняется вместе с ней, с событием
    в их журнале. Уехавшие, закрытые и отменённые остаются как были. Ответ — сколько изменено и что перепечатать."""
    chosen = {COLUMN[kind]: row.id}
    changed, reprint = 0, []
    for text in texts:
        def fields_for(current: Any) -> dict:
            if kind == CONTACT:
                return {"contact": row.person, "phone": row.phone}
            moved = old_consignee and row.consignee and current.receiver == old_consignee
            return {"shipping_point": row.text, **({"receiver": row.consignee} if moved else {})}

        if text.place == "shipment":
            current = uow.shipments.get(text.shipment_id)
            fields = fields_for(current)
            updated = current.edit_head(fields, uow.addressees.get(text.project), chosen, current.customer_id)
            if updated is current:
                continue
            uow.shipments.add(updated)
            aggregate_id = current.id
            if current.has_documents:
                reprint.append(current.pl_number or current.dn_number)
        elif text.place == "card":
            current = uow.addressees.get(text.project)
            fields = fields_for(current)
            updated = current.edit(fields, chosen)
            if not updated.differs(current):
                continue
            updated = replace(updated, version=current.version + 1, updated_by=by.actor.name, updated_at=by.now)
            uow.addressees.add(updated)
            follow_card(text.project, updated, by.actor, by.now, uow)
            aggregate_id = _addressee_id(text.project)
        else:
            current = uow.item_addressees.get(text.project, text.item_index)
            fields = {key: value for key, value in fields_for(current).items() if key in current.overridden}
            updated = current.edit(fields, (), chosen)
            if updated == current:
                continue
            updated = replace(updated, version=current.version + 1, updated_by=by.actor.name, updated_at=by.now)
            uow.item_addressees.add(updated)
            aggregate_id = item_addressee_id(text.project, text.item_index)
        changed += 1
        uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=aggregate_id, event_type=FOLLOWED[text.place], actor=by.actor, occurred_at=by.now,
                                 details={"project": text.project, **({"item_index": text.item_index} if text.item_index else {}),
                                          **_before_after(current, updated, fields)}))
    notice = f"Данные доставки изменены и в упакованных отправках: перепечатайте {', '.join(reprint)}" if reprint else ""
    return changed, notice


def _same_text(uow: UnitOfWork, customer_id: UUID, value: Any) -> list:
    """Тексты в работе этого заказчика, которые дают ровно тот же ключ, что накопленное значение, и ссылки ещё не имеют."""
    found = []
    for text in uow.references.in_work():
        written = text.shipping_point if value.kind == ADDRESS else text.contact
        if not written.strip() or getattr(text, COLUMN[value.kind]) is not None:
            continue
        if (address_key(written) if value.kind == ADDRESS else contact_key(written, text.phone)) != value.key:
            continue
        owner = project_customer(uow, text.project, text.customer.strip() or project_name(uow, text.project))
        if owner is not None and owner.id == customer_id:
            found.append(text)
    return found


def set_main_record(kind: str, customer_id: UUID, record_id: UUID, version: int, main: bool, by: By, uow: UnitOfWork) -> CustomerSummary:
    with uow:
        customer = _customer(uow, customer_id)
        row = _record(uow, kind, customer_id, record_id, version)
        if row.archived_at is not None:
            raise ShippingConflict(IN_ARCHIVE[kind])
        if row.is_main == main:
            return uow.customers.summary(customer_id)
        details = _make_main(uow, kind, row, main)
        row.version += 1
        _audit(uow, customer_id, RECORD_EVENTS[kind]["main_set" if main else "main_cleared"], by,
               {"customer": customer.name, "value": _label(kind, row), **details})
        return _done(uow, customer_id)


def _linked_contacts(uow: UnitOfWork, customer_id: UUID, address_id: UUID) -> list:
    return [contact for contact in uow.customers.records(CONTACT, customer_id)
            if contact.address_id == address_id and contact.archived_at is None]


def archive_record(kind: str, customer_id: UUID, record_id: UUID, version: int, archived: bool, by: By, uow: UnitOfWork) -> CustomerSummary:
    with uow:
        customer = _customer(uow, customer_id)
        row = _record(uow, kind, customer_id, record_id, version)
        if (row.archived_at is not None) == archived:
            raise ShippingConflict(f"{'Адрес' if kind == ADDRESS else 'Получатель'} {'уже' if archived else 'не'} в архиве")
        if archived and kind == ADDRESS:
            linked = _linked_contacts(uow, customer_id, row.id)
            if linked:
                raise ShippingConflict("По этому адресу записаны получатели: " + "; ".join(_label(CONTACT, item) for item in linked)
                                       + ". Сначала смените им адрес")
        if not archived:
            _refuse_same_record(uow, kind, customer_id, row.key, row.id)
            if kind == CONTACT and row.address_id is not None and _record(uow, ADDRESS, customer_id, row.address_id).archived_at is not None:
                raise ShippingConflict("Адрес этого получателя в архиве: сначала верните адрес")
        _set_archived(row, archived, by)
        _audit(uow, customer_id, RECORD_EVENTS[kind]["archived" if archived else "restored"], by,
               {"customer": customer.name, "value": _label(kind, row)})
        return _done(uow, customer_id)


def _set_archived(row: Any, archived: bool, by: By) -> None:
    row.archived_at = by.now if archived else None
    if archived:
        row.is_main = False
    row.version += 1


# ------------------------------------------------------------------ разбор накопленного

def _value(uow: UnitOfWork, customer_id: UUID, value_id: UUID, version: int):
    # Замки в порядке накопления (`remember`): сперва значение, затем заказчик — иначе они ждали бы друг друга.
    row = uow.customers.locked_value(customer_id, value_id)
    if row is None:
        if uow.customers.locked_customer(customer_id) is None:
            raise CustomerNotFound("Заказчик не найден")
        raise CustomerNotFound("Значение не найдено у этого заказчика")
    customer = _customer(uow, customer_id)
    _check_version(row, version, "Значение уже разобрал кто-то другой: обновите данные")
    return customer, row


def _value_text(row: Any) -> str:
    return ", ".join(filter(None, (row.value, row.extra)))


def _add_from_value(uow: UnitOfWork, customer: Any, row: Any, fields: Mapping[str, Any], by: By) -> dict:
    if not set(fields) <= FIELDS[row.kind]:
        raise ShippingValidationError("Поправки относятся к другому виду значения")
    if row.kind == CARRIER:
        carrier = master_carrier(row.value)
        if customer.default_carrier and customer.default_carrier != carrier:
            raise ShippingConflict(f"ТК по умолчанию уже «{customer.default_carrier}» — смените её в карточке заказчика")
        if not customer.default_carrier:
            check_defaults(customer.default_terms, carrier)
            customer.default_carrier, customer.version, row.sets_carrier = carrier, customer.version + 1, True
        return {"record": carrier}
    source = {"text": row.value} if row.kind == ADDRESS else {"person": row.value, "phone": row.extra}
    values = _record_values(uow, row.kind, customer.id, {**source, **fields})
    same = [item for item in uow.customers.records(row.kind, customer.id) if item.key == values["key"]]
    if any(item.archived_at is None for item in same):
        raise ShippingConflict(f"{WORDS[row.kind][1]} уже есть в справочнике: выберите «Это то же, что …»")
    # Та же запись в архиве (вернули значение и добавили снова) — возвращается она, а не заводится вторая.
    back = next((item for item in same if _can_come_back(uow, item, fields)), None)
    if back is not None:
        _apply(back, {name: value for name, value in values.items() if name in fields})
        _set_archived(back, False, by)
        record, details = back, {"record_restored": "да", **_first_main(uow, row.kind, back, fields)}
    else:
        record, details = _new_record(uow, row.kind, customer.id, {**source, **fields}, by)
    if row.kind == ADDRESS:
        row.address_id = record.id
    else:
        row.contact_id = record.id
    row.record_version = record.version
    return {"record": _label(row.kind, record), **details}


def _can_come_back(uow: UnitOfWork, item: Any, fields: Mapping[str, Any]) -> bool:
    """Получатель возвращается со своим адресом, поэтому не с архивным — если адрес не прислали другой."""
    address_id = getattr(item, "address_id", None)
    return address_id is None or "address_id" in fields or _record(uow, ADDRESS, item.customer_id, address_id).archived_at is None


def sort_value(customer_id: UUID, value_id: UUID, version: int, decision: str, by: By, uow: UnitOfWork, *,
               record_id: UUID | None = None, fields: Mapping[str, Any] | None = None) -> CustomerSummary:
    """Что делать с накопленным значением: `added` — сделать из него запись, `same` — это запись `record_id`,
    `hidden` — убрать. Карточки в работе и неотгруженные отправки с ровно таким же текстом получают ссылку на запись;
    сам текст не меняется."""
    with uow:
        seen = uow.customers.value(customer_id, value_id)
        same_text = _texts_under_lock(uow, lambda: _same_text(uow, customer_id, seen)) \
            if seen is not None and seen.kind != CARRIER and decision in (ADDED, SAME) else list
        customer, row = _value(uow, customer_id, value_id, version)
        if row.decision is not None:
            raise ShippingConflict("Значение уже разобрано: сначала верните его в «Не разобрано»")
        details: dict = {}
        if decision == ADDED:
            details = _add_from_value(uow, customer, row, fields or {}, by)
        elif decision == SAME:
            if row.kind == CARRIER:
                raise ShippingValidationError("ТК выбирают из списка: добавьте её заказчику или уберите значение")
            if record_id is None:
                raise ShippingValidationError("Выберите запись справочника")
            record = _record(uow, row.kind, customer_id, record_id)
            if record.archived_at is not None:
                raise ShippingConflict(IN_ARCHIVE[row.kind])
            if row.kind == ADDRESS:
                row.address_id = record.id
            else:
                row.contact_id = record.id
            details = {"record": _label(row.kind, record)}
        elif decision != HIDDEN:
            raise ShippingValidationError("Неизвестное решение о значении")
        row.decision, row.decided_at, row.decided_by = decision, by.now, by.actor.name
        row.version += 1
        uow.customers.flush()
        record_id = row.address_id or row.contact_id
        linked = [text.where for text in same_text() if uow.references.refer(text.where, COLUMN[row.kind], record_id, customer_id)]
        # `linked_to` читает возврат: снять надо ровно эти ссылки.
        _audit(uow, customer_id, VALUE_EVENTS[decision], by, {
            "customer": customer.name, "kind": row.kind, "value": _value_text(row), **details, "value_id": str(row.id),
            **({"linked": str(len(linked)), "linked_to": linked} if linked else {})})
        return _done(uow, customer_id)


def _linked_to(uow: UnitOfWork, customer_id: UUID, value_id: UUID) -> list[list[str]]:
    """Какие ссылки поставило последнее решение о значении."""
    decisions = [event.details for event in uow.audit.for_aggregate(customer_id, (VALUE_EVENTS[ADDED], VALUE_EVENTS[SAME]))
                 if event.details.get("value_id") == str(value_id)]
    return list(decisions[-1].get("linked_to") or ()) if decisions else []


def _projects_of(uow: UnitOfWork, places: Sequence[Sequence[str]]) -> list[str]:
    found: list[str] = []
    for place, key, _item in places:
        shipment = uow.shipments.get(UUID(key)) if place == "shipment" else None
        found += [line.project for line in shipment.lines] if shipment is not None else [key] if place != "shipment" else []
    return found


def return_value(customer_id: UUID, value_id: UUID, version: int, by: By, uow: UnitOfWork) -> CustomerSummary:
    """Отменить решение: значение снова «не разобрано». Запись, сделанная из него, уходит в архив, только если её с тех
    пор не меняли и на неё ничего не опирается; иначе она остаётся — убрать её можно отдельно."""
    with uow:
        places = _linked_to(uow, customer_id, value_id)
        uow.lock_projects(_projects_of(uow, places))
        customer, row = _value(uow, customer_id, value_id, version)
        if row.decision is None:
            raise ShippingConflict("Значение и так не разобрано")
        if places != _linked_to(uow, customer_id, value_id):
            raise ConcurrentShippingUpdate("Значение только что разобрали заново: обновите данные")
        details = {"decision": row.decision}
        record_id = row.address_id or row.contact_id
        released = sum(uow.references.release(where, COLUMN[row.kind], record_id) for where in places) if row.kind != CARRIER else 0
        if released:
            details["released"] = str(released)
        if row.decision == ADDED and row.kind == CARRIER:
            if row.sets_carrier:  # ТК поставило это значение, и человек её с тех пор не менял
                row.sets_carrier = False
                uow.customers.flush()
                heir = next((other for other in uow.customers.carriers(customer_id) if other.id != row.id and other.decision == ADDED
                             and master_carrier(other.value) == customer.default_carrier), None)
                if heir is not None:
                    heir.sets_carrier = True  # на той же ТК стоит ещё одно решение: ТК остаётся, снимет её его возврат
                else:
                    customer.default_carrier, customer.version = "", customer.version + 1
                    details["carrier_cleared"] = "да"
        elif row.decision == ADDED:
            record = _record(uow, row.kind, customer_id, record_id)
            others = [item for item in uow.customers.values_of(record.id) if item.id != row.id]
            linked = _linked_contacts(uow, customer_id, record.id) if row.kind == ADDRESS else []
            if record.archived_at is None and record.version == row.record_version and not others and not linked \
                    and not uow.references.used(COLUMN[row.kind], record.id):
                _set_archived(record, True, by)
                details["record_archived"] = _label(row.kind, record)
        row.decision = row.address_id = row.contact_id = row.record_version = row.decided_at = None
        row.decided_by, row.version = "", row.version + 1
        _audit(uow, customer_id, "shipping.customer_value_returned", by,
               {"customer": customer.name, "kind": row.kind, "value": _value_text(row), **details})
        return _done(uow, customer_id)


# ------------------------------------------------------------------ названия без заказчика

UNKNOWN, AMBIGUOUS, ARCHIVED = "unknown", "ambiguous", "archived"


@dataclass(frozen=True)
class LooseName:
    """Название на проектах и отправках, за которым нет действующего заказчика справочника."""

    name: str
    projects: tuple[str, ...]
    shipments: int
    last_used_at: datetime | None
    reason: str  # unknown — такого не знает никто, ambiguous — называются несколько, archived — заказчик в архиве
    candidates: tuple[tuple[str, str], ...]  # (id, название) — чьим оно могло бы быть


def _why_loose(uow: UnitOfWork, name: str) -> tuple[str, list]:
    number = extract_inn(name)
    holders = (uow.customers.by_inn(number) if number else []) or uow.customers.claimants(customer_key(name))
    live = [row for row in holders if row.archived_at is None]
    return (AMBIGUOUS, live) if live else (ARCHIVED, holders) if holders else (UNKNOWN, [])


def names_without_customer(uow: UnitOfWork) -> list[LooseName]:
    """Заказчики проектов и отправок, которых в справочнике нет: одна строка на название, чаще используемые первыми."""
    groups: dict[tuple[str, str], list] = {}
    for item in uow.references.customer_names():
        groups.setdefault((customer_key(item[0]), extract_inn(item[0]) or ""), []).append(item)
    found = []
    for (key, _inn), items in groups.items():
        name = items[-1][0]
        if not key or uow.customers.find(name) is not None:
            continue
        reason, holders = _why_loose(uow, name)
        used = [at for _name, _project, _shipment, at in items if at is not None]
        found.append(LooseName(
            name=clean_name(name) or name, projects=tuple(dict.fromkeys(project for _name, project, _shipment, _at in items if project)),
            shipments=sum(1 for item in items if item[2] is not None),
            last_used_at=max(used, key=lambda at: at.replace(tzinfo=None)) if used else None, reason=reason,
            candidates=tuple((str(row.id), row.name) for row in holders)))
    return sorted(found, key=lambda item: (-len(item.projects) - item.shipments, item.name))


def _projects_named(uow: UnitOfWork, name: str) -> list[str]:
    wanted = (customer_key(name), extract_inn(name) or "")
    return list(dict.fromkeys(project for spelling, project, _shipment, _at in uow.references.customer_names()
                              if project and (customer_key(spelling), extract_inn(spelling) or "") == wanted))


def _claimable(name: str) -> str:
    text = str(name or "").strip()
    if not text or not customer_key(text):
        raise ShippingValidationError("Укажите название заказчика, как оно стоит на проекте")
    if is_pickup(text):
        raise ShippingValidationError("Самовывоз — способ доставки, а не заказчик")
    return text


def create_from_name(name: str, fields: Mapping[str, Any], by: By, uow: UnitOfWork) -> CustomerSummary:
    """«Завести заказчика из названия»: новый заказчик, а проекты с этим названием привязаны к нему. Название и ИНН — из
    самого текста, если в `fields` не прислали свои; исходное написание остаётся за ним."""
    source = _claimable(name)
    with uow:
        projects = _projects_named(uow, source)
        uow.lock_projects(projects)
        row, notice = _new_customer(uow, {"name": clean_name(source), "inn": extract_inn(source), **fields}, by, {
            "source": source, **({"projects": len(projects)} if projects else {})})
        uow.customers.claim_name(row, by.now, source)
        for project in projects:
            uow.customers.link_project(project, row, by.now)
        return replace(_done(uow, row.id), notice=notice)


def claim_customer_name(customer_id: UUID, name: str, by: By, uow: UnitOfWork) -> CustomerSummary:
    """«Это тот же, что …»: написание записывается за имеющимся заказчиком, проекты с ним привязаны к нему."""
    source = _claimable(name)
    with uow:
        projects = _projects_named(uow, source)
        uow.lock_projects(projects)
        customer = _customer(uow, customer_id)
        number = extract_inn(source)
        if number and customer.inn and number != customer.inn:
            raise ShippingConflict(f"В названии ИНН {number}, а у заказчика «{customer.name}» — {customer.inn}: это другая организация")
        owner = uow.customers.find(source)
        if owner is not None and owner.id != customer.id:
            raise ShippingConflict(f"Это название уже у заказчика «{owner.name}»")
        if owner is None and _why_loose(uow, source)[0] == AMBIGUOUS:
            raise ShippingConflict("Так называются несколько заказчиков: их различает только ИНН — укажите его на проекте")
        if owner is None:
            uow.customers.claim_name(customer, by.now, source)
        moved = [project for project in projects if (link := uow.customers.for_project(project)) is None or link.id != customer.id]
        if owner is not None and not moved:
            return uow.customers.summary(customer_id)
        for project in moved:
            uow.customers.link_project(project, customer, by.now)
        _audit(uow, customer.id, "shipping.customer_name_added", by, {
            "customer": customer.name, "source": source, **({"projects": len(moved)} if moved else {})})
        return _done(uow, customer.id)


def customer_of_project(uow: UnitOfWork, project: str, name: str = "") -> tuple[CustomerSummary | None, str, str]:
    """(заказчик справочника, название на проекте, почему его нет) — чьи адреса и получателей предлагать карточке."""
    shown = name.strip() or project_name(uow, project)
    owner = project_customer(uow, project, shown)
    if owner is not None:
        return uow.customers.summary(owner.id), shown, ""
    return None, shown, _why_loose(uow, shown)[0] if shown else ""
