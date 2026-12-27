"""Подсказка «как у этого заказчика раньше» для пустой карточки доставки проекта (владелец 01.12.2026).

Источник — справочник заказчиков (`customers_infrastructure`): заказчика находят по ИНН, а пока его нет — по названию без
регистра и кавычек. Варианты: до трёх последних заполненных карточек других проектов заказчика (целиком, свежая первой)
и отдельным вариантом сводка справочника (самые частые адрес, получатель и ТК). Подсказка ничего не пишет: подставляет человек."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from app.shared.project_number import normalize_project_number

from .customers import CustomerSummary, is_generic_name
from .customers_references import project_customer, project_customer_name
from .domain import DeliveryTerms, ProjectAddressee, UpdType, without_pickup_delivery

if TYPE_CHECKING:
    from .application import UnitOfWork

CARD_LIMIT = 3  # столько прошлых карточек на выбор; сводка справочника — отдельным вариантом после них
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
    """Заказчик — правилом чтения (`project_customer`): по названию, которое знает экран, затем по названию из ГП проекта. По одной
    связи — только когда названия нет нигде: иначе она с тем, кого на проекте уже не пишут."""
    names = list(filter(None, (customer.strip(), project_customer_name(uow, project).strip())))
    if not names:
        return uow.customers.for_project(project)
    return next(filter(None, (project_customer(uow, project, name) for name in names)), None)


def _summary(row, uow: UnitOfWork) -> CustomerSummary | None:
    return next((item for item in uow.customers.summaries() if item.id == str(row.id)), None)


def addressee_suggestions(project: str, customer: str, uow: UnitOfWork) -> list[AddresseeSuggestion]:
    """Целые карточки других проектов заказчика (свежая первой, не больше `CARD_LIMIT`) и отдельным вариантом сводка
    справочника (самые частые адрес, получатель, ТК). Каждый вариант — из одного источника: поля не смешиваются."""
    row = find_customer(project, customer, uow)
    if row is None:
        return []
    if row.inn is None and is_generic_name(row.name):
        return []  # «ИП …», «Частное лицо», одно короткое слово: без ИНН разные заказчики сливались бы в одного
    own = normalize_project_number(project)
    keys = {key for key in uow.customers.project_keys(row.id) if key != own}
    cards = [card for card in uow.addressees.list() if normalize_project_number(card.project) in keys and is_filled(card)]
    cards.sort(key=lambda card: (card.updated_at is not None, card.updated_at, card.project), reverse=True)
    found: list[AddresseeSuggestion] = []
    seen: set[tuple] = set()
    for card in cards:
        carrier, point = without_pickup_delivery(card.terms, card.carrier, card.shipping_point)  # как на экране карточки
        card = replace(card, carrier=carrier, shipping_point=point)
        signature = (card.receiver, card.shipping_point, card.contact, card.phone, card.carrier)
        if signature in seen:
            continue
        seen.add(signature)
        found.append(AddresseeSuggestion("project", card.project, row.name, card))
        if len(found) >= CARD_LIMIT:
            break
    summary = _summary(row, uow)
    if summary is not None and (summary.addresses or summary.contacts or summary.carriers):
        address = summary.addresses[0].value if summary.addresses else ""
        contact = summary.contacts[0] if summary.contacts else None
        carrier = summary.carriers[0].value if summary.carriers else ""
        top = ProjectAddressee(
            project=summary.last_project, receiver=summary.name,
            shipping_point=address, contact=contact.value if contact else "", phone=contact.extra if contact else "", carrier=carrier,
            terms=(DeliveryTerms.PICKUP if carrier.casefold() == "самовывоз" else DeliveryTerms.CARRIER) if carrier else None,
            upd_type=UpdType(summary.upd_type) if summary.upd_type else None, updated_at=summary.updated_at,
        )
        found.append(AddresseeSuggestion("directory", top.project, summary.name, top))
    return found
