"""Подсказка «как у этого заказчика раньше» для пустой карточки доставки проекта (владелец 01.12.2026).

Источник — справочник заказчиков (`customers_infrastructure`): заказчика находят по ИНН, а пока его нет — по названию без
регистра и кавычек. Первой идёт сводка справочника (самые частые адрес, получатель и ТК), следом — до трёх последних
заполненных карточек других проектов того же заказчика. Подсказка ничего не пишет: подставляет человек."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.shared.project_number import normalize_project_number

from .customers import CustomerSummary
from .domain import DeliveryTerms, ProjectAddressee, UpdType

if TYPE_CHECKING:
    from .application import UnitOfWork

CARD_LIMIT = 3  # столько прошлых карточек на выбор после сводки справочника
# Поля, из которых складывается «заполненная» карточка доставки.
FILLED_FIELDS = ("receiver", "shipping_point", "contact", "phone", "carrier", "po")


def is_filled(card: ProjectAddressee) -> bool:
    return any(str(getattr(card, key) or "").strip() for key in FILLED_FIELDS) or card.terms is not None or card.upd_type is not None


@dataclass(frozen=True)
class AddresseeSuggestion:
    source: str  # "directory" — сводка справочника, "project" — карточка другого проекта
    project: str
    customer: str
    card: ProjectAddressee


def find_customer(project: str, customer: str, uow: UnitOfWork):
    """Заказчик: по названию, которое знает экран, затем по связи проекта, затем по ГП проекта."""
    directory = uow.customers
    row = directory.find(customer) if customer.strip() else None
    row = row or directory.for_project(project)
    if row is None:
        name = next((good.customer for good in uow.goods.for_project(project) if good.customer), "")
        row = directory.find(name) if name else None
    return row


def _summary(row, uow: UnitOfWork) -> CustomerSummary | None:
    return next((item for item in uow.customers.summaries() if item.id == str(row.id)), None)


def addressee_suggestions(project: str, customer: str, uow: UnitOfWork) -> list[AddresseeSuggestion]:
    row = find_customer(project, customer, uow)
    if row is None:
        return []
    own = normalize_project_number(project)
    keys = {key for key in uow.customers.project_keys(row.id) if key != own}
    cards = [card for card in uow.addressees.list() if normalize_project_number(card.project) in keys and is_filled(card)]
    cards.sort(key=lambda card: (card.updated_at is not None, card.updated_at, card.project), reverse=True)
    summary = _summary(row, uow)
    found: list[AddresseeSuggestion] = []
    if summary is not None and (summary.addresses or summary.contacts or summary.carriers):
        address = summary.addresses[0].value if summary.addresses else ""
        contact = summary.contacts[0] if summary.contacts else None
        carrier = summary.carriers[0].value if summary.carriers else ""
        top = ProjectAddressee(
            project=summary.last_project or (cards[0].project if cards else ""), receiver=cards[0].receiver if cards else "",
            shipping_point=address, contact=contact.value if contact else "", phone=contact.extra if contact else "", carrier=carrier,
            terms=(DeliveryTerms.PICKUP if carrier.casefold() == "самовывоз" else DeliveryTerms.CARRIER) if carrier else None,
            upd_type=UpdType(summary.upd_type) if summary.upd_type else None, updated_at=summary.updated_at,
        )
        found.append(AddresseeSuggestion("directory", top.project, summary.name, top))
    same = {(item.card.shipping_point, item.card.contact, item.card.carrier) for item in found}
    for card in cards:
        if (card.shipping_point, card.contact, card.carrier) in same:
            continue
        same.add((card.shipping_point, card.contact, card.carrier))
        found.append(AddresseeSuggestion("project", card.project, row.name, card))
        if len(found) > CARD_LIMIT:
            break
    return found
