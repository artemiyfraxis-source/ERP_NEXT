"""Команды справочника заказчиков (0279, 0282): заказчик, его адреса и получатели, разбор накопленных значений и названий.

Каждая команда проверяет версию записи, пишет журнал (событие — у заказчика) и отказывает по-русски раньше, чем базе
придётся отказать ключом. Ничего не удаляется: заказчик, адрес и получатель уходят в архив и возвращаются, решение о
накопленном значении отменяется. Сохранение без изменений не пишет ничего."""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from app.shared.clock import shop_ahead
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.shared.inn import OWN_INNS
from app.shared.project_number import normalize_project_number

from .application import (
    ConcurrentShippingUpdate, ShippingConflict, UnitOfWork, _addressee_id, _before_after, audit_frozen, freeze_papers,
    item_addressee_id, kept_notice, paper_label,
)
from .customers import (
    CustomerSummary, NameUndo, address_fields, address_key, check_defaults, clean_name, comment_text, contact_fields, contact_key, customer_key,
    extract_inn, is_generic_name, is_pickup, master_carrier, master_inn, master_kpp, master_name, matching_inn, spelling as _spelling,
)
from .customers_references import KINDS, agrees, project_customer, project_customer_name, without_stale_records
from .domain import MARKS, PICKUP_HIDES, DeliveryTerms, ShipmentStatus, ShippingValidationError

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
        raise ShippingConflict(_merged_away(uow, row) or "Заказчик в архиве: сначала верните его")
    return row


def _merged_away(uow: UnitOfWork, row: Any) -> str:
    """Карточку объединили с другой: назад её не вернуть, и ничего нового в неё не попадёт."""
    now = uow.customers.successor(row)
    return "" if now is row else f"Карточка «{row.name}» объединена с «{now.name}»: всё — в карточке «{now.name}»"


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
    """Присланные поля заказчика в виде для записи; неприсланное не проверяется и не меняется. Кроме двух следствий: у другого
    ИНН — другой КПП (не прислан — стирается), а отметка «проверен» стоит только на том, что проверяли: сменились название,
    ИНН или КПП — она снята, прислана вместе с ними — поставлена заново."""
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
    if "kpp" in fields or inn != kept("inn", None):
        values["kpp"] = master_kpp(fields.get("kpp"), inn)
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
    checked = kept("verified_at", None) is not None
    renewed = row is not None and any(values.get(name, getattr(row, name)) != getattr(row, name) for name in CHECKED)
    verified = bool(fields["verified"]) if "verified" in fields else checked and not renewed
    if verified != checked or verified and renewed:
        values["verified_at"] = by.now if verified else None
        values["verified_by"] = by.actor.name if verified else ""
    return values


CHECKED = {"name": "название", "inn": "ИНН", "kpp": "КПП"}  # что проверяет человек, ставя «проверен»


def _checked_notice(fields: Mapping[str, Any], details: Mapping[str, Any]) -> str:
    """Что правка сделала, а человек мог не заметить: заменила ИНН другим, стёрла КПП прежнего, сняла отметку «проверен»."""
    said = _joined(f"ИНН заменён, прежний — {details['before_inn']}" if details.get("before_inn") and details["after_inn"] else "",
                   f"КПП {details['before_kpp']} стёрт: он был у прежнего ИНН" if "kpp" not in fields and details.get("before_kpp") else "")
    if "verified" in fields or "after_verified_at" not in details:
        return said
    changed = [word for name, word in CHECKED.items() if f"after_{name}" in details]
    return _joined(said, f"Отметка «проверен» снята, проверьте снова: изменил{'ось' if changed == ['название'] else 'ись' if len(changed) > 1 else 'ся'} "
                        + ", ".join(changed))


# ------------------------------------------------------------------ чьи проекты

@dataclass
class _Reach:
    """Названия (ключи и вписанные ИНН), которых касается команда, проекты и отправки с ними — и кто за ними стоял до неё.

    Чей проект, выводится при чтении (`holder`), поэтому завели, переименовали или вписали ИНН — и проекты сменили заказчика все
    сразу. Команда записывает это связями (`settle`): своего проекта у действующего она не отнимает, тёзка ему не хозяин.
    Замки — как у сохранения карточки: проекты, написания, накопленное, заказчик."""

    uow: UnitOfWork
    pick: Callable[[], tuple[Collection[str], Collection[str | None]]]
    more: Callable[[], Collection[str]] = tuple  # проекты, которых касается команда, хотя названия на них другие

    def __post_init__(self) -> None:
        self.gone = Released()
        self.archive = False
        self.keys, self.projects = self._read()
        # Вместе с проектами запираются и их отправки: в отправке бывает и чужой проект, а упаковка запирает все.
        self.locked = self._all_projects()
        self.uow.lock_projects(sorted(self.locked))
        self.uow.customers.lock_names(self.keys)

    def _all_projects(self) -> set[str]:
        found = {normalize_project_number(project) for project, _ in self.projects.values()}
        return found.union(map(normalize_project_number, self.more()), *(item.projects for item in self.uow.customers.shipments_read()
                             if found & set(item.projects) or item.customer and self._covers(item.customer, self.keys)))

    def _read(self) -> tuple[set[str], dict[str, tuple[str, str]]]:
        keys, inns = self.pick()
        self.inns = {number for number in inns if number}
        keys = {key for key in keys if key}
        return keys, {key: row for key, row in self.uow.customers.project_names().items() if self._covers(row[1], keys)}

    def _covers(self, name: str, keys: Collection[str]) -> bool:
        key, number = _spelling(name)
        return key in keys or number in self.inns

    def named(self, source: str) -> list[str]:
        """Проекты, на которых написано ровно это (`_spelling`)."""
        return [project for project, name in self.projects.values() if _spelling(name) == _spelling(source)]

    def before(self, now: datetime) -> None:
        """Под всеми замками, до самой правки: кто за чем стоял. Проекты, которые заказчику ещё не привязаны, хотя название
        его, привязаны — тёзка, который сейчас появится или вернётся, их не отнимет."""
        keys, projects = self._read()
        if not (keys <= self.keys and projects.keys() <= self.projects.keys()):
            raise ConcurrentShippingUpdate("Проектов с этим названием стало больше: повторите действие")
        self.projects = projects
        if not self._all_projects() <= self.locked:
            raise ConcurrentShippingUpdate("Отправок с этими проектами стало больше: повторите действие")
        directory = self.uow.customers.loaded()
        self.stood = {project: directory.holder(project, name) for project, name in projects.values()}
        self.shipped = {item.id: directory.shipment_holder(item) for item in self.shipments()}
        for project, holder in self.stood.items():
            if holder is not None and directory.for_project(project) is None:
                self.uow.customers.link_project(project, holder, now)
        self.owners = self._owners(directory := self.uow.customers.loaded())
        self.written = {item.id: _written(directory, item.projects[0] if item.projects else "", item.customer) for item in self.shipments()}
        self.called = {item.id: _called(directory, item.customer) for item in self.shipments()}  # тёзка мог давно забрать само название

    def _owners(self, directory: Any) -> dict[str, frozenset[UUID]]:
        """Проект → чьи записи в нём на месте."""
        return {normalize_project_number(project): _whose_records(directory, project, name) for project, name in self.projects.values()}

    def shipments(self) -> list:
        return [item for item in self.uow.customers.shipments_read() if item.customer and self._covers(item.customer, self.keys)]

    def settle(self, customer: Any, by: By, source: str | None = None, *, only: Collection[str] | None = None,
               archive: bool = False) -> tuple[int, str]:
        """После правки: (сколько проектов встало к `customer`, что сказать человеку). Связь с тем, кого так зовут или звали,
        остаётся — кроме названия `source` (`only` — кроме этих его проектов), которое человек отдал `customer` сам: у кого проект
        был, помнит связь, чтобы отмена вернула его туда же. Связь не со своим названием снимается.
        `archive` — убирают в архив или возвращают: записанные связи не меняются вовсе, поэтому возврат возвращает и проекты."""
        self.archive = archive
        customers = self.uow.customers
        customers.flush()
        directory = customers.loaded()
        asked = set() if source is None else set(self.named(source) if only is None else only)
        came, moves, stale, takers = [], {}, {}, {}
        for project, name in self.projects.values():
            held, owner, before = directory.for_project(project), directory.find(name), self.stood[project]
            if project in asked and directory.own_name(customer, name):
                owner = customer
                if held is not customer:
                    customers.link_project(project, customer, by.now, moved_from=held)
                    takers[customer.id] = customer
                    if held is not None and held.archived_at is not None:
                        before = held  # показывали у тёзки, а записан он был за архивным — ушёл от него
            elif held is not None and project not in asked and (archive or directory.own_name(held, name)):
                owner = directory.holder(project, name)
            elif owner is not None and owner is not held and not (archive and owner is not customer):
                customers.link_project(project, owner, by.now)
                takers[owner.id] = owner
            elif owner is None and held is not None:
                customers.unlink_project(project)
                stale.setdefault((held, name), []).append(project)
            if owner is None or owner is before:
                continue
            if owner is customer:
                came.append(project)
            if before is not None or owner is not customer:
                moves.setdefault((before, owner), []).append(project)
        if came or any(directory.shipment_holder(item) is customer and self.shipped[item.id] is not customer for item in self.shipments()):
            takers[customer.id] = customer
        self._let_records_go(by)  # раньше накопления: текст, который больше не из справочника, копится у нового хозяина
        for owner in takers.values():
            customers.lock_values(owner.id)
            customers.gather(owner, by.now)
        for (held, name), projects in stale.items():
            _audit(self.uow, held.id, "shipping.customer_project_unlinked", by, {"customer": held.name, "project": ", ".join(projects), "source": name})
        told = len(set(came) - asked)
        lines = [f"По названию или ИНН отнесено{' ещё' if source is not None else ''} проектов: {told}"] if told else []
        for (before, owner), projects in moves.items():
            details = {"project": ", ".join(projects), **({"moved_from": before.name} if before is not None else {}), "moved_to": owner.name}
            for side in (before, owner):
                if side is not None:
                    _audit(self.uow, side.id, "shipping.customer_projects_moved", by, details)
            lines.append(f"Раньше были у заказчика «{before.name}»: {_few(projects)}" if owner is customer
                         else f"Пока он в архиве, у заказчика «{owner.name}» стоят проекты: {_few(projects)}" if archive
                         else f"К заказчику «{owner.name}» перешли проекты: {_few(projects)}")
        left = [project for projects in stale.values() for project in projects]
        if left:
            lines.append(f"Больше не у этого заказчика — в «Названиях без заказчика»: {_few(left)}")
        if self.gone.count:
            places = [f"карточек и КБ: {self.gone.count - len(self.gone.shipments)}"] if self.gone.count > len(self.gone.shipments) else []
            places += [f"отправок: {_few(self.gone.shipments)}"] if self.gone.shipments else []
            lines.append("Текст доставки прежний, но больше не из справочника прежнего заказчика — " + "; ".join(places))
        if self.gone.chosen:
            lines.append(f"Не изменены отправки, где адрес или получателя прежнего заказчика выбрал человек: {_few(self.gone.chosen)}")
        if not archive:
            self._no_longer_dismissed(directory, by, source)
        return len(came), _joined(*lines)

    def loosened(self) -> dict:
        return {"released": str(self.gone.count)} if self.gone.count else {}

    def _let_records_go(self, by: By) -> None:
        """Проекты, которые эта команда увела — или, при архиве и возврате, показала другому: записанных связей архив не меняет, но
        взятое у тёзки, пока он показывал проект, вернувшемуся хозяину не остаётся."""
        now = {project: whose for project, whose in self._owners(self.uow.customers.loaded()).items() if whose != self.owners[project]}
        self.gone = let_records_go(self.uow, lambda text, column: self._left(text, column, now), by)

    def _left(self, text: Any, column: str, now: Mapping[str, frozenset[UUID]]) -> bool:
        """Ссылка — на запись того, от кого проект этой командой ушёл; у отправки ещё и того, чьим было вписанное в неё название."""
        projects = {normalize_project_number(project) for project in text.projects}
        named = text.place == "shipment" and bool(text.customer.strip()) and self._covers(text.customer, self.keys)
        if not named and projects.isdisjoint(now):
            return False
        customer_id = self.uow.customers.record_by_id(KINDS[column], getattr(text, column)).customer_id
        if _written(self.uow.customers, text.project, text.customer) == customer_id or self.archive and self.written.get(text.shipment_id) == customer_id:
            return False  # он и вписан в отправку — хотя бы и в архиве: чей проект, ей не важно
        if any(customer_id in self.owners[project] - now[project] for project in projects & now.keys()):
            return True
        return named and not self.archive and (self.written.get(text.shipment_id) == customer_id or customer_id in (
            self.called.get(text.shipment_id, frozenset()) - _called(self.uow.customers, text.customer)))

    def _no_longer_dismissed(self, directory: Any, by: By, source: str | None) -> None:
        """Название, которому человек дал заказчика, больше не «не заказчик»: иначе, уйди заказчик в архив, оно пропало бы из списка.
        Сам архив и возврат решений не трогают."""
        for row in self.uow.customers.dismissed_like(self.keys, self.inns):
            owner = directory.find(row.name)
            if owner is not None or source is not None and _spelling(row.name) == _spelling(source):
                _reopen(self.uow, row, by, {"customer": owner.name} if owner is not None else {})


# ------------------------------------------------------------------ чьи записи

@dataclass
class Released:
    """Сколько карточек, КБ и отправок отпустили записи прежнего заказчика, какие из них отправки, и отправки, где такую запись
    выбрал человек: их не трогаем."""

    count: int = 0
    shipments: list[str] = field(default_factory=list)
    chosen: list[str] = field(default_factory=list)


def _whose_records(directory: Any, project: str, name: str) -> frozenset[UUID]:
    """Чьи записи на месте в карточке проекта: того, у кого он стоит, и того, за кем записан под своим названием (он в архиве)."""
    found = directory.holder(project, name), directory.linked_by_name(project, name)
    return frozenset(row.id for row in found if row is not None)


def _written(directory: Any, project: str, name: str) -> UUID | None:
    """Чьё название вписано в отправку — тем же правилом, что у проекта; не вписано или ничьё — None."""
    owner = directory.linked_by_name(project, name) or directory.find(name) if name.strip() else None
    return owner.id if owner is not None else None


def _called(directory: Any, name: str) -> frozenset[UUID]:
    """Все, кого так зовут или звали."""
    return frozenset(row.id for row in directory.claimants(customer_key(name)) if directory.own_name(row, name))


def let_records_go(uow: UnitOfWork, left: Callable[[Any, str], bool], by: By, *, freeze: bool = True) -> Released:
    """ОДНО ПРАВИЛО для всякого, кто держит проект, — карточки, доставки КБ и ещё не упакованной отправки: проект ушёл от
    заказчика — ссылок на его записи (`left`) не остаётся, иначе правка чужого адреса переписала бы доставку (`_follow_record`), и
    груз уехал бы не туда. Текст остаётся; бумага сперва получает снимок (`freeze`). В отправке снимается поставленное разбором (с
    отметкой) и взятое при заведении из карточки проекта (`taken_from_card`); выбранное в ней человеком и всякая отправка на бумаге
    остаются как есть. Откуда ссылка, журнал не говорит (отправка заведена раньше) — считается выбранной человеком."""
    result = Released()
    for text in uow.references.everywhere():
        foreign = [column for column in KINDS if getattr(text, column) is not None and left(text, column)]
        if not foreign or text.on_paper:
            continue
        if text.place == "shipment":
            label = uow.shipments.get(text.shipment_id).label
            taken = uow.customers.taken_from_card(text.shipment_id) if not text.marked >= set(foreign) else {}
            ours = [column for column in foreign if column in text.marked or taken.get(column) == str(getattr(text, column))]
            if len(ours) < len(foreign):
                result.chosen.append(label)
            if not ours:
                continue
            foreign = ours
            result.shipments.append(label)
        if freeze:
            _freeze_before_mark(uow, text, by)
        for column in foreign:
            uow.references.release(text, column)
        result.count += 1
    return result


def leave_former_customer(uow: UnitOfWork, project: str, name: str, actor: Actor, now: datetime) -> int:
    """Сохраняют данные доставки проекта, а написан на нём уже другой заказчик: связь с прежним это сохранение переведёт или снимет
    (`settle_project`) — ссылки на записи прежнего снимаются раньше неё (`let_records_go`). Проекты заперты сохранением. Снимок
    бумаге здесь не нужен: текста снятие не меняет, а карточку правит человек. Ответ — у скольких ссылка снята."""
    former = uow.customers.for_project(project)
    if former is None or uow.customers.linked_by_name(project, name) is not None:
        return 0
    key, owner, directory = normalize_project_number(project), uow.customers.find(name), uow.customers.loaded()

    def whose(text: Any, column: str) -> UUID:
        return uow.customers.record_by_id(KINDS[column], getattr(text, column)).customer_id

    def of_project(text: Any) -> bool:
        return key in {normalize_project_number(item) for item in text.projects}

    # Проект был у прежнего — или у тёзки, который показывал его, пока прежний в архиве: в карточке и КБ бывают записи только таких.
    were = {former.id} | {whose(text, column) for text in uow.references.everywhere() if text.place != "shipment" and of_project(text)
                          for column in KINDS if getattr(text, column) is not None}
    if owner is not None:
        were.discard(owner.id)

    def left(text: Any, column: str) -> bool:
        return of_project(text) and whose(text, column) in were and _written(directory, text.project, text.customer) != whose(text, column)

    released = let_records_go(uow, left, By(actor, now), freeze=False).count
    if released and owner is not None:  # связь перейдёт к другому молча, как всегда, — но не снятые ссылки
        for side in (former, owner):
            _audit(uow, side.id, "shipping.customer_projects_moved", By(actor, now), {
                "project": project, "moved_from": former.name, "moved_to": owner.name, "released": str(released)})
    return released


NAMED = 5  # столько проектов называет ответ, остальные — числом: полный список — в журнале


def _few(projects: Sequence[str]) -> str:
    return ", ".join(projects[:NAMED]) + (f" и ещё {len(projects) - NAMED}" if len(projects) > NAMED else "")


def _typed_inn(value: Any) -> str | None:
    """ИНН из формы, чтобы найти проекты с ним; негодный откажет позже — при проверке полей."""
    return matching_inn("", re.sub(r"\s+", "", str(value or "")))


def create_customer(fields: Mapping[str, Any], by: By, uow: UnitOfWork) -> CustomerSummary:
    with uow:
        reach = _Reach(uow, lambda: ({customer_key(fields.get("name"))}, {_typed_inn(fields.get("inn"))}))
        row, notice = _new_customer(uow, fields, by, reach)
        return replace(_done(uow, row.id), notice=notice)


def _new_customer(uow: UnitOfWork, fields: Mapping[str, Any], by: By, reach: _Reach, source: str | None = None) -> tuple[Any, str]:
    values = _customer_values(fields, by)
    _refuse_taken(uow, key=values["name_key"], inn=values.get("inn"))
    reach.before(by.now)
    notice = _former_notice(uow, values["name_key"])
    row = uow.customers.new_customer(by.now, **values)
    uow.customers.claim_name(row, by.now)
    if source is not None:
        uow.customers.claim_name(row, by.now, source)
    projects, told = reach.settle(row, by, source)
    _audit(uow, row.id, "shipping.customer_created", by, {
        **{key: _plain(value) for key, value in values.items() if key != "name_key" and value not in (None, "")},
        **({"source": source} if source is not None else {}), **({"projects": projects} if projects else {}), **reach.loosened()})
    return row, _joined(notice, told)


def edit_customer(customer_id: UUID, version: int, fields: Mapping[str, Any], by: By, uow: UnitOfWork) -> CustomerSummary:
    with uow:
        reach = None
        if "name" in fields or "inn" in fields:  # только они меняют, чьё это название
            def pick() -> tuple[set[str], set[str | None]]:
                keys, inn = uow.customers.known_as(customer_id)
                return keys | {customer_key(fields.get("name"))}, {inn, _typed_inn(fields.get("inn"))}

            reach = _Reach(uow, pick)
            uow.customers.lock_values(customer_id)
        source = uow.customers.locked_carrier_source(customer_id) if "default_carrier" in fields else None
        row = _customer(uow, customer_id, version)
        values = _customer_values(fields, by, row)
        renamed = values.get("name_key", row.name_key) != row.name_key
        if renamed or values.get("inn", row.inn) != row.inn:
            _refuse_taken(uow, key=values.get("name_key", row.name_key), inn=values.get("inn", row.inn), own_id=row.id)
        else:
            reach = None
        if reach is not None:
            reach.before(by.now)
        details = _apply(row, values)
        if not details:
            return uow.customers.summary(customer_id)
        row.version += 1
        uow.customers.flush()
        if renamed:
            uow.customers.claim_name(row, by.now)
        if source is not None and "after_default_carrier" in details:
            source.sets_carrier = False  # ТК теперь выбрал человек: возврат накопленного её не снимет
        notice = _joined(_checked_notice(fields, details), _former_notice(uow, row.name_key, row.id) if renamed else "")
        if reach is not None:
            projects, told = reach.settle(row, by)
            notice = _joined(notice, told)
            details = {**details, **({"projects": projects} if projects else {}), **reach.loosened()}
        _audit(uow, row.id, "shipping.customer_edited", by, {"customer": row.name, **details})
        return replace(_done(uow, row.id), notice=notice)


def archive_customer(customer_id: UUID, version: int, archived: bool, by: By, uow: UnitOfWork) -> CustomerSummary:
    """В архив — заказчик скрыт из справочника; его проекты, отправки, адреса и получатели остаются его: связи не переписываются.
    Пока он в архиве, проект читается по названию — у действующего тёзки, если он один, иначе в «Названиях без заказчика».
    Вернули — всё снова у него, и к нему встают проекты, которые без него ни к кому не привязали."""
    with uow:
        def pick() -> tuple[set[str], set[str | None]]:
            keys, inn = uow.customers.known_as(customer_id)
            return keys, {inn}

        reach = _Reach(uow, pick)
        uow.customers.lock_values(customer_id)
        row = _customer(uow, customer_id, version, archived=True)
        if (row.archived_at is not None) == archived:
            raise ShippingConflict("Заказчик уже в архиве" if archived else "Заказчик не в архиве")
        if merged := _merged_away(uow, row):
            raise ShippingConflict(merged)
        if not archived:
            _refuse_taken(uow, key=row.name_key, inn=row.inn, own_id=row.id)
        reach.before(by.now)
        row.archived_at = by.now if archived else None
        row.version += 1
        projects, notice = reach.settle(row, by, archive=True)
        _audit(uow, row.id, "shipping.customer_archived" if archived else "shipping.customer_restored", by, {
            "customer": row.name, **({"projects": projects} if projects else {})})
        return replace(_done(uow, row.id), notice=notice)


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
        in_work = _texts_under_lock(uow, lambda: [*uow.references.holding(COLUMN[kind], record_id), *_papers_of_merged(uow, kind, customer_id, record_id)])
        customer = _customer(uow, customer_id)
        row = _record(uow, kind, customer_id, record_id, version)
        if row.archived_at is not None:
            raise ShippingConflict(IN_ARCHIVE[kind])
        values = _record_values(uow, kind, customer_id, fields, row)
        if values.get("key", row.key) != row.key:
            _refuse_same_record(uow, kind, customer_id, values["key"], row.id)
        details = _apply(row, values)
        if not details:
            return uow.customers.summary(customer_id)
        row.version += 1
        uow.customers.flush()
        followed, notice, skipped = _follow_record(uow, kind, row, in_work(), by) if FOLLOWS[kind] & details.keys() else (0, "", {})
        _audit(uow, customer_id, RECORD_EVENTS[kind]["edited"], by, {
            "customer": customer.name, "value": _label(kind, row), **details, **({"followed": str(followed)} if followed else {}),
            **{key: ", ".join(names) for key, names in skipped.items() if names}})
        return replace(_done(uow, customer_id), notice=notice)


# ------------------------------------------------------------------ карточки, доставка КБ и отправки за справочником

FOLLOWS = {ADDRESS: {"after_text"}, CONTACT: {"after_person", "after_phone"}}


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


def _hides_from(kind: str, terms: DeliveryTerms | None) -> bool:
    """Карточка, КБ или отправка на самовывозе: адрес, который в ней с прежних времён остался, никто не видит — и правка адреса
    в справочнике до него не доходит."""
    return kind == ADDRESS and terms == DeliveryTerms.PICKUP


def _with_hidden(before: Any, after: Any, terms: DeliveryTerms | None) -> Any:
    """ОДНО ПРАВИЛО для всякого, кто идёт за записью справочника, — КБ, карточки, неупакованной отправки: правка получателя на
    самовывозе меняет только получателя, а спрятанные адрес и перевозчик, ссылка адреса и отметки «своё» / «из карточки» — ровно
    как были записаны. Обычная правка их стирает, но её просит человек, а эту — справочник."""
    if terms != DeliveryTerms.PICKUP:
        return after
    hidden = {key: getattr(before, key) for key in (*PICKUP_HIDES, COLUMN[ADDRESS], MARKS[COLUMN[ADDRESS]])}
    for marks in ("overridden", "inherited"):  # у КБ — что своё, у отправки — что из карточки
        if hasattr(before, marks):
            hidden[marks] = getattr(after, marks) - set(PICKUP_HIDES) | getattr(before, marks) & set(PICKUP_HIDES)
    return replace(after, **hidden)


MERGES = 1000  # столько объединений в одну карточку читается — с большим запасом


def _merged_copies(uow: UnitOfWork, kind: str, customer_id: UUID, record_id: UUID) -> set[UUID]:
    """Та же запись в карточках, которые объединили с этой, — и в тех, что ещё раньше объединили с ними. Откуда запись взята, помнит
    журнал объединения (`ids` в `customers_merge`)."""
    events, _more = uow.customers.history(customer_id, ("shipping.customer_merged",), MERGES) or ((), False)
    found: set[UUID] = set()
    for event in events:
        ids = event.details["ids"]
        for old, new in ids[{ADDRESS: "addresses", CONTACT: "contacts"}[kind]].items():
            if UUID(new) == record_id:
                found |= {UUID(old), *_merged_copies(uow, kind, UUID(ids["from"]), UUID(old))}
    return found


def _papers_of_merged(uow: UnitOfWork, kind: str, customer_id: UUID, record_id: UUID) -> list:
    """Неотгруженные отправки, которые были на бумаге, когда карточку объединяли: ссылка у них прежняя, а груз ещё здесь."""
    return [text for copy in sorted(_merged_copies(uow, kind, customer_id, record_id)) for text in uow.references.holding(COLUMN[kind], copy) if text.on_paper]


def _follow_record(uow: UnitOfWork, kind: str, row: Any, texts: Sequence[Any], by: By) -> tuple[int, str, dict[str, Sequence[str]]]:
    """Запись исправили — текст, взятый из неё карточками, доставкой КБ и отправками, которые ещё не упакованы, меняется
    вместе с ней, с «было → стало» в их журнале. Карточка — не документ: она идёт за записью и у завершённого проекта.
    Упакованная и всякая с выданным документом или треком остаётся как на бумаге: идущая за карточкой сперва получает
    снимок (`freeze_papers`), ссылка на исправленную запись снята; их называет `notice`. Уехавшие, закрытые и отменённые не
    трогаются. На самовывозе КБ, карточка и отправка берут из справочника получателя, а спрятанный адрес остаётся как был
    (`_hides_from`, `_with_hidden`). Отправку на бумаге со ссылкой на ту же запись карточки, которую объединили с этой, ответ тоже называет,
    а в ней не меняется ничего; о пропущенном говорит `notice` — первыми пятью, а весь перечень, как и оставшееся на бумаге, — третьим в ответе, для журнала. Порядок один: доставка КБ, карточка и за ней её отправки
    без снимка, затем остальные — каждая читается заново и меняется один раз."""
    column, mark = COLUMN[kind], MARKS[COLUMN[kind]]
    fields = {"shipping_point": row.text} if kind == ADDRESS else {"contact": row.person, "phone": row.phone}
    changed, kept, hidden = 0, [], []

    def chosen(current: Any) -> dict:
        return {column: row.id, mark: getattr(current, mark)}  # не выбор человека: кто поставил ссылку, остаётся

    def written(place: str, aggregate_id: UUID, before: Any, after: Any, where: dict) -> None:
        nonlocal changed
        changed += 1
        uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=aggregate_id, event_type=FOLLOWED[place], actor=by.actor, occurred_at=by.now,
                                 details={**where, **_before_after(before, after, fields)}))

    def differs(current: Any) -> bool:
        return any(getattr(current, key) != value for key, value in fields.items())

    for text in sorted(texts, key=lambda item: ("item", "card", "shipment").index(item.place)):
        where = {"project": text.project}
        if text.place == "item":
            current, card = uow.item_addressees.get(text.project, text.item_index), uow.addressees.get(text.project)
            terms = current.terms_under(card.terms if card is not None else None)
            if differs(current) and _hides_from(kind, terms):
                hidden.append(f"{text.item_index} ({text.project})")
            elif differs(current):
                updated = _with_hidden(current, current.edit(fields, (), chosen(current), card), terms)
                updated = replace(updated, version=current.version + 1, updated_by=by.actor.name, updated_at=by.now)
                uow.item_addressees.add(updated)
                written("item", item_addressee_id(text.project, text.item_index), current, updated, {**where, "item_index": text.item_index})
        elif text.place == "card":
            current = uow.addressees.get(text.project)
            if not differs(current):
                continue
            if _hides_from(kind, current.terms):
                hidden.append(f"проекта {text.project}")
                continue
            updated = _with_hidden(current, current.edit(fields, chosen(current)), current.terms)
            updated = replace(updated, version=current.version + 1, updated_by=by.actor.name, updated_at=by.now)
            kept.extend(freeze_papers(text.project, current, updated, by.actor, by.now, uow))
            uow.addressees.add(updated)
            written("card", _addressee_id(text.project), current, updated, where)
            for shipment in uow.shipments.open_for_project(text.project):
                if _hides_from(kind, shipment.terms):
                    if shipment.shipping_point and "shipping_point" in shipment.inherited and not shipment.holds_text:
                        hidden.append(f"отправки {shipment.label}")
                    continue
                followed = _with_hidden(shipment, shipment.follow(updated), shipment.terms)
                if replace(followed, version=shipment.version) != shipment and not shipment.holds_text:
                    uow.shipments.add(followed)
                    written("shipment", shipment.id, shipment, followed, where)
        else:
            current = uow.shipments.get(text.shipment_id)
            if getattr(text, column) != row.id:  # запись объединённой карточки (`_papers_of_merged`)
                if current.holds_text and not agrees(column, row, current):
                    kept.append(paper_label(current))
                continue
            if getattr(current, column) != row.id or not differs(current):
                continue
            if current.holds_text:
                if without_stale_records(uow, current) == current:
                    continue  # у записи сменилось только написание: ни текст, ни ссылка отправки не меняются
                base = current if current.delivery_snapshot_at is not None else current.frozen(uow.addressees.get(text.project), by.now)
                loosened = replace(without_stale_records(uow, base), version=current.version + 1)
                uow.shipments.add(loosened)
                audit_frozen(current, loosened, fields, by.actor, by.now, uow)
                kept.append(paper_label(current))
                continue
            if _hides_from(kind, current.terms):
                hidden.append(f"отправки {current.label}")
                continue
            updated = _with_hidden(
                current, current.edit_head(fields, uow.addressees.get(text.project), chosen(current), current.customer_id), current.terms)
            uow.shipments.add(updated)
            written("shipment", current.id, current, updated, where)
    skipped = list(dict.fromkeys(hidden))
    return changed, _joined(
        f"У {_few(skipped)} под самовывозом сохранён прежний адрес — не изменён" if hidden else "",
        kept_notice(kept, "Прежний адрес остался" if kind == ADDRESS else "Прежний получатель остался").replace(
            "Нужна новая — выберите её", "Нужен новый — выберите его")), {"skipped_pickup": skipped, "kept_papers": list(dict.fromkeys(kept))}


def _freeze_before_mark(uow: UnitOfWork, text: Any, by: By) -> None:
    """Разбор и возврат пишут карточке ссылку — тоже запись справочника в карточку: сначала снимок бумаге."""
    if text.place == "card":
        card = uow.addressees.get(text.project)
        freeze_papers(text.project, card, card, by.actor, by.now, uow)


def _same_text(uow: UnitOfWork, customer_id: UUID, value: Any, texts: Sequence[Any] | None = None) -> list:
    """Тексты в работе этого заказчика, которые дают ровно тот же ключ, что накопленное значение, и ссылки ещё не имеют. Проекты
    архивного, которые он только показывает, — не его (`keeper`). `texts` — уже прочитанные."""
    found = []
    for text in uow.references.in_work() if texts is None else texts:
        written = text.shipping_point if value.kind == ADDRESS else text.contact
        if text.pickup or text.on_paper or not written.strip() or getattr(text, COLUMN[value.kind]) is not None:
            continue
        if (address_key(written) if value.kind == ADDRESS else contact_key(written, text.phone)) != value.key:
            continue
        owner = uow.customers.keeper(text.project, text.customer.strip() or project_customer_name(uow, text.project))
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


def archive_record(kind: str, customer_id: UUID, record_id: UUID, version: int, archived: bool, by: By, uow: UnitOfWork,
                   next_main: UUID | None = None) -> CustomerSummary:
    """`next_main` — кто станет основным вместо уходящего в архив основного: их осталось несколько, и человек выбрал."""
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
        if next_main is not None:
            if not archived or not row.is_main:
                raise ShippingConflict("Эта запись больше не основная: обновите данные")
            heir = _record(uow, kind, customer_id, next_main)
            if heir.archived_at is not None or heir.id == row.id:
                raise ShippingConflict(IN_ARCHIVE[kind])
        if archived:
            details, notice = _archive(uow, kind, row, by, next_main)
        else:
            _set_archived(row, False, by)
            details, notice = {}, "" if any(other.is_main for other in uow.customers.records(kind, customer_id)) else MAIN[kind][2]
        _audit(uow, customer_id, RECORD_EVENTS[kind]["archived" if archived else "restored"], by,
               {"customer": customer.name, "value": _label(kind, row), **details})
        return replace(_done(uow, customer_id), notice=notice)


MAIN = {  # в архив ушла основная запись: осталось несколько, не осталось ни одной; вернули, а основной нет
    ADDRESS: ("Основной адрес убран в архив: отметьте основным другой", "Основной адрес убран в архив, других адресов нет",
              "Основной адрес не отмечен"),
    CONTACT: ("Основной получатель убран в архив: отметьте основным другого", "Основной получатель убран в архив, других получателей нет",
              "Основной получатель не отмечен"),
}


def _archive(uow: UnitOfWork, kind: str, row: Any, by: By, chosen: UUID | None = None) -> tuple[dict, str]:
    """Запись — в архив. Была основной — основной становится выбранная человеком или единственная оставшаяся; иначе ответ говорит
    ему выбрать: (подробности для журнала, замечание)."""
    main = row.is_main
    _set_archived(row, True, by)
    if not main:
        return {}, ""
    left = [other for other in uow.customers.records(kind, row.customer_id) if other.archived_at is None and other.id != row.id]
    left = [other for other in left if other.id == chosen] or left
    if len(left) != 1:
        return {"was_main": "да"}, MAIN[kind][0 if left else 1]
    _make_main(uow, kind, left[0], True)
    left[0].version += 1
    label = _label(kind, left[0])
    return {"was_main": "да", "main_moved": label}, f"Основной {'адрес' if kind == ADDRESS else 'получатель'} убран в архив, основным стал «{label}»"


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
        _decide(uow, customer, row, decision, by, record_id, fields or {}, same_text)
        return _done(uow, customer_id)


def _decide(uow: UnitOfWork, customer: Any, row: Any, decision: str, by: By, record_id: UUID | None, fields: Mapping[str, Any],
            same_text: Callable[[], Sequence[Any]]) -> None:
    """Одно решение о значении под всеми замками; `same_text` — тексты, которым оно ставит ссылку."""
    if row.decision is not None:
        raise ShippingConflict("Значение уже разобрано: сначала верните его в «Не разобрано»")
    details: dict = {}
    if decision == ADDED:
        details = _add_from_value(uow, customer, row, fields, by)
    elif decision == SAME:
        if row.kind == CARRIER:
            raise ShippingValidationError("ТК выбирают из списка: добавьте её заказчику или уберите значение")
        if record_id is None:
            raise ShippingValidationError("Выберите запись справочника")
        record = _record(uow, row.kind, customer.id, record_id)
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
    linked = 0
    for text in same_text():
        _freeze_before_mark(uow, text, by)
        linked += uow.references.refer(text, COLUMN[row.kind], row.address_id or row.contact_id, customer.id, row.id)
    _audit(uow, customer.id, VALUE_EVENTS[decision], by, {
        "customer": customer.name, "kind": row.kind, "value": _value_text(row), **details, **({"linked": str(linked)} if linked else {})})


@dataclass(frozen=True)
class Decision:
    """Решение о значении в общем сохранении. У «то же, что» — запись справочника (`record_id`) или значение, которое добавляют тем
    же сохранением (`as_value`): его записи до сохранения ещё нет."""

    value_id: UUID
    version: int
    decision: str
    record_id: UUID | None = None
    as_value: UUID | None = None
    fields: Mapping[str, Any] = field(default_factory=dict)


def sort_values(customer_id: UUID, decisions: Sequence[Decision], by: By, uow: UnitOfWork) -> CustomerSummary:
    """Разбор накопленного одним сохранением: те же решения, что `sort_value`, в одной операции — отказано в одном, не записано ни
    одного, и отказ называет значение. Добавляемое — первым, в присланном порядке: на него ссылается «то же, что»."""
    if not decisions or len({item.value_id for item in decisions}) != len(decisions):
        raise ShippingValidationError("Укажите значения без повторов")
    linking = [item.value_id for item in decisions if item.decision in (ADDED, SAME)]
    with uow:
        seen = [row for value_id in linking if (row := uow.customers.value(customer_id, value_id)) is not None and row.kind != CARRIER]

        def pick() -> list:
            texts = uow.references.in_work() if seen else []
            return [(row.id, text) for row in seen for text in _same_text(uow, customer_id, row, texts)]

        locked = {project for _, text in pick() for project in text.projects}
        uow.lock_projects(sorted(locked))
        rows = uow.customers.locked_values(customer_id)
        customer = _customer(uow, customer_id)
        found: dict[UUID, list] = {}
        for value_id, text in pick():
            if any(project not in locked for project in text.projects):
                raise ConcurrentShippingUpdate("Данные доставки только что изменились: повторите действие")
            found.setdefault(value_id, []).append(text)
        for step, item in enumerate(sorted(decisions, key=lambda item: item.decision != ADDED)):
            at = By(by.actor, shop_ahead(by.now, timedelta(microseconds=step)))  # записи и журнал — в том порядке, в котором решали
            row = rows.get(item.value_id)
            if row is None:
                raise CustomerNotFound("Значение не найдено у этого заказчика")
            try:
                _check_version(row, item.version, "Значение уже разобрал кто-то другой: обновите данные")
                record_id = item.record_id
                if item.as_value is not None:
                    target = rows.get(item.as_value)
                    if target is None or target.kind != row.kind or target.decision != ADDED:
                        raise ShippingConflict("Запись, к которой его относят, этим разбором не добавлена: выберите другую")
                    record_id = target.address_id or target.contact_id
                _decide(uow, customer, row, item.decision, at, record_id, item.fields, lambda value_id=row.id: found.get(value_id, ()))
            except (ShippingConflict, ShippingValidationError, ConcurrentShippingUpdate) as error:
                raise type(error)(f"«{_value_text(row)}»: {error}") from error
        return _done(uow, customer_id)


def return_value(customer_id: UUID, value_id: UUID, version: int, by: By, uow: UnitOfWork) -> CustomerSummary:
    """Отменить решение: значение снова «не разобрано». Запись, сделанная из него, уходит в архив, только если её с тех
    пор не меняли и на неё ничего не опирается; иначе она остаётся — убрать её можно отдельно."""
    with uow:
        seen = uow.customers.value(customer_id, value_id)
        # Ссылки, которые поставило именно это решение и которых с тех пор никто не выбирал сам (`*_value_id`).
        marked = _texts_under_lock(uow, lambda: uow.references.holding(MARKS[COLUMN[seen.kind]], value_id)) \
            if seen is not None and seen.kind != CARRIER else list
        customer, row = _value(uow, customer_id, value_id, version)
        if row.decision is None:
            raise ShippingConflict("Значение и так не разобрано")
        details = {"decision": row.decision}
        record_id, notice = row.address_id or row.contact_id, ""
        released = 0
        for text in marked():
            if text.on_paper:
                continue  # отправку на бумаге возврат не трогает, как не трогал и разбор
            _freeze_before_mark(uow, text, by)
            released += uow.references.release(text, COLUMN[row.kind])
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
                main, notice = _archive(uow, row.kind, record, by)
                details |= {"record_archived": _label(row.kind, record), **main}
        row.decision = row.address_id = row.contact_id = row.record_version = row.decided_at = None
        row.decided_by, row.version = "", row.version + 1
        _audit(uow, customer_id, "shipping.customer_value_returned", by,
               {"customer": customer.name, "kind": row.kind, "value": _value_text(row), **details})
        return replace(_done(uow, customer_id), notice=notice)


# ------------------------------------------------------------------ названия без заказчика

UNKNOWN, AMBIGUOUS, ARCHIVED, OTHER_INN, ANOTHER_INN = "unknown", "ambiguous", "archived", "other_inn", "another_inn"


@dataclass(frozen=True)
class LooseName:
    """Название на проектах и отправках, за которым нет действующего заказчика справочника."""

    name: str  # как написано — вместе с «ИНН …»: этот же текст принимают команды
    projects: tuple[str, ...]
    shipments: int
    last_used_at: datetime | None
    # unknown — такого не знает никто, ambiguous — называются несколько, archived — заказчик в архиве, other_inn — так
    # называется действующий, у которого ИНН не записан (вписать ему ИНН из текста), another_inn — у всех названных так
    # записан другой ИНН: скорее всего, другая организация (завести)
    reason: str
    candidates: tuple[tuple[str, str], ...]  # (id, название) — о ком говорит причина: тёзки или архивный
    similar: tuple[tuple[str, str], ...] = ()  # действующие с похожим названием (`Likeness`), кроме тех, кто уже в `candidates`


@dataclass(frozen=True)
class DismissedName:
    """Название, про которое человек сказал «не заказчик», и где оно стоит сейчас."""

    id: str
    name: str
    projects: tuple[str, ...]
    shipments: int
    last_used_at: datetime | None
    decided_at: datetime
    decided_by: str


def _why_loose(directory: Any, name: str) -> tuple[str, list]:
    key, number = _spelling(name)
    named = directory.claimants(key)
    live = [row for row in named if row.archived_at is None]
    if number:
        gone = directory.by_inn(number)
        if live and not gone:
            blank = [row for row in live if row.inn is None]
            return (OTHER_INN, blank) if blank else (ANOTHER_INN, live)
        gone = gone or [row for row in named if row.inn is None and not is_generic_name(name)]
        return (ARCHIVED, gone) if gone else (UNKNOWN, [])
    return (AMBIGUOUS, live) if live else (ARCHIVED, named) if named else (UNKNOWN, [])


def names_without_customer(uow: UnitOfWork) -> list[LooseName]:
    return loose_and_dismissed(uow)[0]


def loose_and_dismissed(uow: UnitOfWork) -> tuple[list[LooseName], list[DismissedName]]:
    """Заказчики проектов (готовая продукция) и отправок, которых в справочнике нет: строка на название, частые первыми; отдельно —
    те, про которые сказано «не заказчик». Проект и отправка, у которых заказчик есть, сюда не попадают, даже когда их
    название подходит и его тёзке — и когда его отметили «не заказчиком»: проект стоит ровно в одном месте."""
    directory = uow.customers.loaded()
    saved = {normalize_project_number(card.project): card.updated_at for card in uow.addressees.list()}
    groups: dict[tuple[str, str], tuple[list[str], list[str], list]] = {}
    shipments: dict[tuple[str, str], int] = {}
    for key, (project, name) in uow.customers.project_names().items():
        if directory.holder(project, name) is not None:
            continue
        names, projects, used = groups.setdefault(_spelling(name), ([], [], []))
        names.append(name)
        projects.append(project)
        used.append(saved.get(key))
    for item in uow.customers.shipments_read():
        if not item.customer or directory.shipment_holder(item) is not None:
            continue
        spelling = _spelling(item.customer)
        names, _projects, used = groups.setdefault(spelling, ([], [], []))
        names.append(item.customer)
        used.append(item.created_at)
        shipments[spelling] = shipments.get(spelling, 0) + 1
    found = []
    decisions = uow.customers.dismissed()
    away = {(row.name_key, row.inn) for row in decisions}

    def last(used: list) -> datetime | None:
        moments = [at for at in used if at is not None]
        return max(moments, key=lambda at: at.replace(tzinfo=None)) if moments else None

    for spelling, (names, projects, used) in groups.items():
        name = " ".join(names[0].split())
        if not spelling[0] or spelling in away:
            continue
        reason, holders = _why_loose(directory, name)
        named = {row.id for row in holders}
        found.append(LooseName(
            name=name, projects=tuple(projects), shipments=shipments.get(spelling, 0), last_used_at=last(used), reason=reason,
            candidates=tuple((str(row.id), row.name) for row in holders),
            similar=tuple((str(row.id), row.name) for row in directory.similar(name) if row.id not in named)))
    dismissed = []
    for row in decisions:
        spelling = (row.name_key, row.inn)
        _names, projects, used = groups.get(spelling, ([], [], []))
        if not projects and spelling not in shipments and directory.find(row.name) is not None:
            continue  # у названия теперь есть заказчик — и проекты стоят у него
        dismissed.append(DismissedName(
            id=str(row.id), name=row.name, projects=tuple(projects), shipments=shipments.get(spelling, 0), last_used_at=last(used),
            decided_at=row.decided_at, decided_by=row.decided_by))
    return sorted(found, key=lambda item: (-len(item.projects) - item.shipments, item.name)), dismissed


def similar_customers(uow: UnitOfWork, name: str) -> list[tuple[str, str]]:
    """Кто уже есть в справочнике с похожим названием — форме «Завести заказчика», до того как заведут второго."""
    return [(str(row.id), row.name) for row in uow.customers.loaded().similar(name)]


@dataclass(frozen=True)
class _Source:
    text: str
    inn: str | None
    notice: str


def _source(name: str) -> _Source:
    """Название с проектов и его ИНН."""
    text = " ".join(str(name or "").split())
    if not customer_key(text):
        raise ShippingValidationError("Укажите название заказчика, как оно стоит на проекте")
    if is_pickup(text):
        raise ShippingValidationError("Самовывоз — способ доставки, а не заказчик")
    number, written = matching_inn(text), extract_inn(text)
    return _Source(text, number, "" if number or not written else "В названии наш собственный ИНН — не записан" if written in OWN_INNS
                   else "ИНН в названии не проходит проверку — не записан")


def _refuse_taken_name(uow: UnitOfWork, source: _Source, own_id: UUID | None = None) -> tuple[bool, bool]:
    """Название уже чьё-то или ничьё между чужими тёзками — отказ. Ответ: оно уже за `own_id`; он — один из нескольких тёзок."""
    owner = uow.customers.find(source.text)
    if owner is not None and owner.id != own_id:
        raise ShippingConflict(f"Название уже отнесено к заказчику «{owner.name}»")
    reason, named = _why_loose(uow.customers, source.text) if owner is None else ("", [])
    twin = reason == AMBIGUOUS and any(row.id == own_id for row in named)
    if reason == AMBIGUOUS and not twin:
        raise ShippingConflict("Так называются несколько заказчиков: их различает только ИНН")
    return owner is not None or twin, twin


def _joined(*notices: str) -> str:
    return ". ".join(filter(None, notices))


def create_from_name(name: str, fields: Mapping[str, Any], by: By, uow: UnitOfWork) -> CustomerSummary:
    """«Завести заказчика из названия»: новый заказчик, а проекты с этим названием привязаны к нему. Название — из самого
    текста, если не прислали своё; ИНН из текста остаётся за заказчиком: по нему это название и узнают."""
    with uow:
        source = _source(name)
        reach = _Reach(uow, lambda: ({customer_key(source.text), customer_key(fields.get("name"))}, {source.inn, _typed_inn(fields.get("inn"))}))
        _refuse_taken_name(uow, source)
        if source.inn and "inn" in fields and master_inn(fields["inn"]) != source.inn:
            raise ShippingValidationError(f"В названии на проекте ИНН {source.inn}: другой указать нельзя")
        if not clean_name(source.text) and not str(fields.get("name") or "").strip():
            raise ShippingValidationError("На проекте вместо названия стоит ИНН: укажите название заказчика")
        values = {"name": clean_name(source.text), **fields, **({"inn": source.inn} if source.inn else {})}
        row, notice = _new_customer(uow, values, by, reach, source.text)
        return replace(_done(uow, row.id), notice=_joined(notice, source.notice))


def _asked(uow: UnitOfWork, reach: _Reach, source: _Source, customer: Any, projects: Collection[str] | None, twin: bool) -> list[str]:
    """Какие проекты с этим названием отдают заказчику. Все — или названные; у одного из тёзок «все» — те, что ни у кого не стоят:
    чужого проекта такая команда не берёт."""
    named = reach.named(source.text)
    if projects is None and not twin:
        return named
    directory = uow.customers.loaded()
    held = {project: directory.holder(project, source.text) for project in named}
    free = [project for project in named if held[project] is None or held[project].id == customer.id]
    if projects is None:
        found = free
    else:
        wanted = {normalize_project_number(project) for project in projects}
        found = [project for project in named if normalize_project_number(project) in wanted]
        if len(found) != len(wanted):
            raise ShippingConflict("На проекте уже другое название: обновите список")
        for project in found:
            if project not in free:
                raise ShippingConflict(f"Проект {project} уже у заказчика «{held[project].name}»: обновите список")
    if not found:
        raise ShippingConflict("Проектов с этим названием нет, оно только на отправках: заказчика выбирают в самой отправке" if twin
                               else "Выберите проекты")
    return found


def claim_customer_name(customer_id: UUID, name: str, by: By, uow: UnitOfWork, projects: Collection[str] | None = None) -> CustomerSummary:
    """«Это тот же, что …»: написание — за имеющимся заказчиком, проекты с ним привязаны к нему. Подходит нескольким тёзкам — одному
    из них отдают сами проекты (`projects`), а новый проект с этим названием снова спросит, чей он. ИНН эта команда не пишет:
    в тексте он есть, а у заказчика не тот или никакого — сначала человек впишет его в карточке. Повтор ничего не пишет.
    Чем отменить — в ответе (`undo`), сама отмена — `release_customer_name`."""
    with uow:
        source = _source(name)
        reach = _Reach(uow, lambda: ({customer_key(source.text)}, {source.inn}))
        uow.customers.lock_values(customer_id)
        customer = _customer(uow, customer_id)
        known, twin = _refuse_taken_name(uow, source, customer.id)
        if source.inn and customer.inn != source.inn:
            raise ShippingConflict(
                f"В названии стоит ИНН {source.inn}, а у заказчика «{customer.name}» записан ИНН {customer.inn}: изменить его можно только в его карточке"
                if customer.inn else
                f"В названии стоит ИНН {source.inn}, у заказчика «{customer.name}» он не записан — впишите ИНН в карточке заказчика, если это он")
        directory = uow.customers.loaded()
        asked = _asked(uow, reach, source, customer, projects, twin)
        if known and all((held := directory.for_project(project)) is None and not twin or held is not None and held.id == customer.id
                         for project in asked):
            return replace(uow.customers.summary(customer_id), notice=source.notice)
        reach.before(by.now)
        asked = _asked(uow, reach, source, customer, projects, twin)
        directory = uow.customers.loaded()
        given = [project for project in asked if (held := directory.for_project(project)) is None or held.id != customer.id]
        if not known:
            uow.customers.claim_name(customer, by.now, source.text)
        had = uow.customers.values_known(customer.id)
        count, told = reach.settle(customer, by, source.text, only=asked)
        _audit(uow, customer.id, "shipping.customer_projects_given" if twin else "shipping.customer_name_added", by, {
            "customer": customer.name, "source": source.text, **({"projects": count} if count else {}),
            **({"project": ", ".join(given)} if known and given else {}), **reach.loosened(),
            # Что было накоплено до этого решения: отмена вернёт счётчики и не примет своё за пришедшее с чужими проектами.
            "known_values": had})
        undo = NameUndo(source.text, tuple(given) if known else None) if given or not known else None
        return replace(_done(uow, customer.id), notice=_joined(source.notice, told), undo=undo)


def release_customer_name(customer_id: UUID, name: str, by: By, uow: UnitOfWork, projects: Collection[str] | None = None) -> CustomerSummary:
    """Отмена «это тот же, что …»: написание снято с заказчика, а проекты с ним — у того, у кого их забрали, иначе у того, чьё это
    название, иначе снова в «Названиях без заказчика». `projects` — вернуть только эти, название остаётся за заказчиком (он один из
    тёзок или так зовётся). Накопленное из ушедших проектов уходит с ними; что уже добавлено в справочник, отправки, где
    запись выбрал человек, и отправки на бумаге остаются — ответ их называет. Нынешнее название не снимается: его меняют в карточке."""
    with uow:
        source = _source(name)
        key = customer_key(source.text)
        reach = _Reach(uow, lambda: ({key}, {source.inn}))
        uow.customers.lock_values(customer_id)
        customer = _customer(uow, customer_id)
        if projects is None and customer.name_key == key:
            raise ShippingConflict(f"Так заказчик называется сейчас: «{customer.name}». Другое название ставят в его карточке")
        reach.before(by.now)
        if projects is None and not uow.customers.drop_name(customer, key):
            raise ShippingConflict(f"Название уже не за заказчиком «{customer.name}»: обновите данные")
        directory = uow.customers.loaded()
        mine = {normalize_project_number(project): (project, text) for project, text in reach.projects.values()
                if customer_key(text) == key and (held := directory.for_project(project)) is not None and held.id == customer.id}
        if projects is None:  # проект с его собственным ИНН в названии — его и без этого написания
            mine = {number: row for number, row in mine.items() if not directory.own_name(customer, row[1])}
        else:
            wanted = {normalize_project_number(project) for project in projects}
            if not wanted or not wanted <= mine.keys():
                raise ShippingConflict(f"Проект уже не у заказчика «{customer.name}»: обновите данные")
            mine = {number: mine[number] for number in wanted}
        back: dict[UUID, Any] = {}
        for project, text in mine.values():
            former = uow.customers.moved_from(project)
            # Карточку, у которой забирали, объединили с этой же — возвращать некому.
            if former is not None and former is not customer and directory.own_name(former, text):
                uow.customers.link_project(project, former, by.now)
                back[former.id] = former
            else:
                uow.customers.unlink_project(project)
        _count, told = reach.settle(customer, by)
        for former in back.values():
            if former.archived_at is None:
                uow.customers.lock_values(former.id)
                uow.customers.gather(former, by.now)
        now = uow.customers.loaded()
        gone = sorted(project for project, _ in mine.values() if now.for_project(project) is not customer)
        if projects is not None and not gone:
            raise ShippingConflict(f"Проект останется у заказчика «{customer.name}»: больше так никого не называют. Другое название ставят на самом проекте")
        # Отправка с этим названием в чужом проекте — тоже ушла вместе с тем, что в неё вписано.
        sent = {key for item in reach.shipments() if reach.shipped[item.id] is customer and now.shipment_holder(item) is not customer
                for key in item.projects if now.for_project(key) is not customer}
        added = uow.customers.forget_projects(customer, {*gone, *sent}, source.text, by.now)
        # Что осталось за ним и почему: выбранное человеком назвал `told`, здесь — отправки на бумаге.
        working = {text.shipment_id for text in uow.references.everywhere() if text.place == "shipment" and not text.on_paper}
        away = {normalize_project_number(project) for project in gone}
        paper = [uow.shipments.get(item.id).label for item in uow.customers.shipments_read()
                 if item.customer_id == customer.id and item.status != ShipmentStatus.CANCELLED.value and item.id not in working
                 and (away & set(item.projects) or item.customer and customer_key(item.customer) == key)]
        _audit(uow, customer.id, "shipping.customer_name_removed" if projects is None else "shipping.customer_projects_returned", by, {
            "customer": customer.name, "source": source.text, **({"project": ", ".join(gone)} if gone else {}), **reach.loosened()})
        return replace(_done(uow, customer.id), notice=_joined(
            told, f"Из этих проектов в справочник уже добавлено: {'; '.join(added)} — уберите, если это не его" if added else "",
            f"Упакованные и уехавшие отправки остались за ним, как на бумаге: {_few(paper)}" if paper else ""))


# ------------------------------------------------------------------ «не заказчик»

def dismiss_name(name: str, by: By, uow: UnitOfWork) -> DismissedName:
    """«Не заказчик»: название уходит из списка и из счётчика — и на новых проектах тоже. Проектов решение не касается: ни названия,
    ни связи. Вернуть — `reopen_name`."""
    with uow:
        text = " ".join(str(name or "").split())
        written = _spelling(text)
        if not written[0]:
            raise ShippingValidationError("Укажите название, как оно стоит на проекте")
        uow.customers.lock_names({written[0]})
        loose, dismissed = loose_and_dismissed(uow)
        if any(_spelling(item.name) == written for item in dismissed):
            raise ShippingConflict("Название уже убрано как «не заказчик»: обновите список")
        item = next((item for item in loose if _spelling(item.name) == written), None)
        if item is None:
            owner = uow.customers.find(text)
            raise ShippingConflict(f"Название уже отнесено к заказчику «{owner.name}»" if owner is not None
                                   else "Такого названия на проектах и отправках уже нет: обновите список")
        for stale in uow.customers.dismissed_like({written[0]}):  # решение спряталось за заказчиком, а он ушёл — одно на написание
            if (stale.name_key, stale.inn) == written:
                uow.customers.reopen_name(stale)
        row = uow.customers.dismiss_name(item.name, by.now, by.actor.name)
        _audit(uow, _name_id(row), "shipping.customer_name_dismissed", by, {
            "source": row.name, **({"project": ", ".join(item.projects)} if item.projects else {})})
        uow.commit()
        return DismissedName(id=str(row.id), name=row.name, projects=item.projects, shipments=item.shipments, last_used_at=item.last_used_at,
                             decided_at=row.decided_at, decided_by=row.decided_by)


def reopen_name(decision_id: UUID, by: By, uow: UnitOfWork) -> None:
    """Название снова в списке «без заказчика»."""
    with uow:
        row = uow.customers.dismissed_name(decision_id)
        if row is not None:
            uow.customers.lock_names({row.name_key})
            row = uow.customers.dismissed_name(decision_id)
        if row is None:
            raise CustomerNotFound("Название уже вернули в список: обновите данные")
        _reopen(uow, row, by, {})
        uow.commit()


def _name_id(row: Any) -> UUID:
    """Журнал решений об одном написании — под одним ключом, сколько бы раз его ни возвращали."""
    return uuid5(NAMESPACE_URL, f"erp-next:shipping:dismissed-name:{row.name_key}:{row.inn}")


def _reopen(uow: UnitOfWork, row: Any, by: By, details: dict) -> None:
    _audit(uow, _name_id(row), "shipping.customer_name_reopened", by, {"source": row.name, **details})
    uow.customers.reopen_name(row)


def customer_of_project(uow: UnitOfWork, project: str, name: str = "") -> tuple[CustomerSummary | None, str, str]:
    """(заказчик справочника, название на проекте, почему его нет) — чьи адреса и получателей предлагать карточке."""
    shown = name.strip() or project_customer_name(uow, project)
    owner = project_customer(uow, project, shown)
    if owner is not None:
        return uow.customers.summary(owner.id), shown, ""
    return None, shown, _why_loose(uow.customers, shown)[0] if shown else ""
