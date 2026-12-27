"""HTTP справочника заказчиков. Читают «Отгрузка» и «Отгрузка — склад»; пишет право, которое правит отправки
(`shipping_editor_principal`: правка любого из двух разделов) — и архив с возвратом тоже.

Каждая команда отвечает заказчиком целиком: `{"customer": …, "notice": …}`; `notice` — что проверить человеку, или null. Маршруты встают в роутер отгрузки (`api.py`) — оттуда же право
правки, доступ к базе и перевод отказов в HTTP."""

from collections.abc import Callable
from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.shared.clock import shop_now
from app.shared.http_auth import Principal, shipping_view_principal

from .customers import CustomerSummary, OldValue, Usage
from .customers_application import (
    ADDED, ADDRESS, CONTACT, HIDDEN, RECORD_EVENTS, SAME, VALUE_EVENTS, By, Decision, DismissedName, LooseName, add_record, archive_customer, archive_record,
    claim_customer_name, create_customer, create_from_name, customer_of_project, dismiss_name, edit_customer, edit_record, loose_and_dismissed,
    release_customer_name, reopen_name, return_value, set_main_record, similar_customers, sort_value, sort_values,
)
from .customers_merge import MergeQuestion, merge_customers, merge_question
from .customers_proposals import Proposal, proposals
from .domain import DeliveryTerms

HISTORY_LIMIT = 200
# Все события, которые пишет справочник (`customers_application`): чужое событие на тот же ключ в историю не попадает.
HISTORY_EVENTS = (
    "shipping.customer_created", "shipping.customer_edited", "shipping.customer_archived", "shipping.customer_restored",
    "shipping.customer_name_added", "shipping.customer_name_removed", "shipping.customer_projects_given", "shipping.customer_projects_returned",
    # Решения о названии заказчика не касаются — в его истории их нет, но перечень событий справочника один.
    "shipping.customer_name_dismissed", "shipping.customer_name_reopened",
    "shipping.customer_merged", "shipping.customer_merged_away",
    "shipping.customer_project_unlinked", "shipping.customer_projects_moved", "shipping.customer_value_returned", *VALUE_EVENTS.values(), *(name for events in RECORD_EVENTS.values() for name in events.values()),
)


class _Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CustomerFields(_Payload):
    """Меняются только присланные поля; пустое или null стирает (кроме названия)."""

    name: str | None = Field(default=None, max_length=1000)
    inn: str | None = Field(default=None, max_length=64)
    kpp: str | None = Field(default=None, max_length=64)
    comment: str | None = Field(default=None, max_length=5000)
    default_terms: DeliveryTerms | None = None
    default_carrier: str | None = Field(default=None, max_length=255)
    verified: bool | None = None


class AddressFields(_Payload):
    text: str | None = Field(default=None, max_length=5000)
    consignee: str | None = Field(default=None, max_length=512)
    comment: str | None = Field(default=None, max_length=5000)


class ContactFields(_Payload):
    person: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=128)
    address_id: UUID | None = None


class NewAddress(AddressFields):
    main: bool = False


class NewContact(ContactFields):
    main: bool = False


class NamePayload(_Payload):
    """Название ровно как в списке «без заказчика» — как оно стоит на проекте или отправке, с «ИНН …»."""

    source: str = Field(min_length=1, max_length=1000)


class ProjectsPayload(NamePayload):
    """`projects` — только эти проекты с названием (один из тёзок; записаны за архивным); не прислано — всё название."""

    projects: list[Annotated[str, Field(min_length=1, max_length=255)]] | None = Field(default=None, min_length=1, max_length=1000)


class FromNamePayload(CustomerFields, NamePayload):
    pass


class Version(_Payload):
    version: int = Field(ge=1)


class CustomerPatch(CustomerFields, Version):
    pass


class AddressPatch(AddressFields, Version):
    pass


class ContactPatch(ContactFields, Version):
    pass


class MainPayload(Version):
    main: bool = True


class AddValuePayload(Version):
    """Запись из накопленного значения; `address` / `contact` — поправки к нему (опечатка, чужой телефон)."""

    address: NewAddress | None = None
    contact: NewContact | None = None


class SameValuePayload(Version):
    record_id: UUID


class DecisionPayload(AddValuePayload):
    """Решение об одном значении. `same` — с записью справочника (`record_id`) или со значением, которое добавляют этим же
    сохранением (`as_value`)."""

    value_id: UUID
    decision: Literal["added", "same", "hidden"]
    record_id: UUID | None = None
    as_value: UUID | None = None

    @model_validator(mode="after")
    def _fits(self) -> "DecisionPayload":
        if self.decision == SAME and (self.record_id is None) == (self.as_value is None):
            raise ValueError("Укажите, к какой записи отнести значение")
        if self.decision != SAME and (self.record_id or self.as_value) or self.decision != ADDED and (self.address or self.contact):
            raise ValueError("Лишнее поле у решения о значении")
        return self


class SortPayload(_Payload):
    decisions: list[DecisionPayload] = Field(min_length=1, max_length=1000)


class MergePayload(_Payload):
    """`other` — карточка, которая уйдёт в архив; `token` — отпечаток вопроса, на который ответил человек."""

    other: UUID
    token: str = Field(min_length=1, max_length=64)


class ArchiveRecordPayload(Version):
    """`next_main` — кто станет основным вместо убранного основного."""

    next_main: UUID | None = None


def _fixes(payload: AddValuePayload) -> dict:
    if payload.address is not None and payload.contact is not None:
        raise HTTPException(status_code=422, detail="Поправки — либо к адресу, либо к получателю, не к обоим сразу")
    return _sent(payload.address or payload.contact) if payload.address or payload.contact else {}


def _sent(payload: BaseModel) -> dict:
    return payload.model_dump(exclude_unset=True, exclude={"version"})


def _moment(value: date | datetime | None) -> str | None:
    return value.isoformat() if value else None


def _usage_result(usage: Usage) -> dict:
    return {"value": usage.value, "extra": usage.extra, "uses": usage.uses, "last_project": usage.last_project,
            "last_used_at": _moment(usage.last_used_at)}


def _value_result(item: OldValue) -> dict:
    return {"id": item.id, "kind": item.kind, **_usage_result(item.usage), "decision": item.decision, "record_id": item.record_id,
            "decided_at": _moment(item.decided_at), "decided_by": item.decided_by, "version": item.version}


def _proposal_result(item: Proposal | None) -> dict | None:
    return None if item is None else {"decision": item.decision, "why": item.why, "record_id": item.record_id, "value_id": item.value_id}


def _loose_result(item: LooseName) -> dict:
    return {"name": item.name, "projects": list(item.projects), "shipments": item.shipments, "last_used_at": _moment(item.last_used_at),
            "reason": item.reason, "candidates": _named(item.candidates), "similar": _named(item.similar)}


def _named(rows) -> list[dict]:
    return [{"id": identifier, "name": name} for identifier, name in rows]


def _dismissed_result(item: DismissedName) -> dict:
    return {"id": item.id, "name": item.name, "projects": list(item.projects), "shipments": item.shipments, "last_used_at": _moment(item.last_used_at),
            "decided_at": _moment(item.decided_at), "decided_by": item.decided_by}


def _question_result(item: MergeQuestion) -> dict:
    def both(moved: tuple[str, ...], same: tuple[str, ...]) -> dict:
        return {"moved": list(moved), "same": list(same)}

    return {"source": {"id": item.source_id, "name": item.source_name}, "target": item.target_name,
            "addresses": both(item.addresses, item.same_addresses), "contacts": both(item.contacts, item.same_contacts),
            "carriers": both(item.carriers, item.same_carriers), "unsorted": both(item.unsorted, item.same_unsorted),
            "names": list(item.names), "projects": list(item.projects), "shipments": list(item.shipments), "paper": item.paper,
            "requisites": list(item.requisites), "stays": list(item.stays), "notice": item.notice or None, "token": item.token}


def customer_result(row: CustomerSummary) -> dict:
    proposed = proposals(row)
    return {
        # Прежние поля окна «Заказчики»: накопленные значения с числом применений.
        "id": row.id, "name": row.name, "inn": row.inn, "last_project": row.last_project, "upd_type": row.upd_type,
        "updated_at": _moment(row.updated_at), "projects": list(row.projects),
        "addresses": [_usage_result(item) for item in row.addresses],
        "contacts": [_usage_result(item) for item in row.contacts],
        "carriers": [_usage_result(item) for item in row.carriers],
        # Запись справочника (0279).
        "version": row.version, "kpp": row.kpp, "comment": row.comment, "default_terms": row.default_terms,
        "default_carrier": row.default_carrier, "verified_at": _moment(row.verified_at), "verified_by": row.verified_by,
        # Объединена с другой: назад не вернуть, всё — в той карточке.
        "merged_into": None if row.merged_into is None else {"id": row.merged_into[0], "name": row.merged_into[1]},
        "archived_at": _moment(row.archived_at), "names": list(row.names),
        # Кроме нынешнего; у каждого — проекты заказчика, где написано именно так: их уведёт `names/remove`.
        "former_names": [{"name": item.name, "projects": list(item.projects)} for item in row.former_names],
        "shipments_count": row.shipments_count, "last_shipped_at": _moment(row.last_shipped_at),
        # Сами отправки — у карточки и в ответах команд; в списке заказчиков их нет.
        **({} if row.shipments is None else {"shipments": [{
            "id": item.id, "number": item.number, "status": item.status, "shipped_at": _moment(item.shipped_at),
            "created_at": _moment(item.created_at)} for item in row.shipments]}),
        "address_records": [{
            "id": item.id, "text": item.text, "consignee": item.consignee, "comment": item.comment, "main": item.is_main,
            "archived_at": _moment(item.archived_at), "version": item.version} for item in row.address_records],
        "contact_records": [{
            "id": item.id, "person": item.person, "phone": item.phone, "address_id": item.address_id, "main": item.is_main,
            "archived_at": _moment(item.archived_at), "version": item.version} for item in row.contact_records],
        # Стоят у него, пока записаны за архивным: отдать насовсем — «это тот же, что …» с `source` и `projects`.
        "lent": [{"customer_id": item.customer_id, "name": item.name, "source": item.source, "projects": list(item.projects)} for item in row.lent],
        # «Не разобрано» с предложением, что с ним сделать, и то, что человек уже разобрал (решение можно отменить).
        "unsorted": [{**_value_result(item), "proposal": _proposal_result(proposed.get(item.id))} for item in row.values if item.decision is None],
        "sorted": [_value_result(item) for item in row.values if item.decision is not None],
    }


def add_customer_routes(router: APIRouter, *, editor: Callable, uow_factory: Callable, run: Callable) -> None:
    Reader = Annotated[Principal, Depends(shipping_view_principal)]
    Editor = Annotated[Principal, Depends(editor)]
    Now = Annotated[datetime, Depends(shop_now)]
    Uow = Annotated[Callable, Depends(uow_factory)]

    def answer(operation: Callable[[], CustomerSummary]) -> dict:
        row = run(operation)
        undo = {} if row.undo is None else {"undo": {"source": row.undo.source, "projects": None if row.undo.projects is None else list(row.undo.projects)}}
        return {"customer": customer_result(row), "notice": row.notice or None, **undo}

    @router.get("/customers")
    def customers_directory(
        _principal: Reader, uow: Uow,
        archived: Annotated[bool, Query(description="Вместе с архивными")] = False,
    ) -> dict:
        """Справочник заказчиков: реквизиты, адреса, получатели, накопленные значения с числом применений, число отправок."""
        with uow() as opened: rows = run(lambda: opened.customers.summaries())
        return {"customers": [customer_result(row) for row in rows if archived or row.archived_at is None]}

    # Раньше «/customers/{customer_id}»: иначе «names-without-customer» читалось бы как номер заказчика.
    @router.get("/customers/names-without-customer")
    def loose_names(_principal: Reader, uow: Uow) -> dict:
        """Названия на проектах и отправках, за которыми нет действующего заказчика справочника; `dismissed` — «не заказчик»."""
        with uow() as opened: found, dismissed = run(lambda: loose_and_dismissed(opened))
        return {"names": [_loose_result(item) for item in found], "dismissed": [_dismissed_result(item) for item in dismissed]}

    @router.post("/customers/names-without-customer/dismiss")
    def dismiss(payload: NamePayload, principal: Editor, now: Now, uow: Uow) -> dict:
        """«Не заказчик»: название уходит из списка; вернуть — `reopen` с номером из ответа."""
        return {"dismissed": _dismissed_result(run(lambda: dismiss_name(payload.source, By(principal.actor, now), uow())))}

    @router.post("/customers/names-without-customer/{decision_id}/reopen")
    def reopen(decision_id: UUID, principal: Editor, now: Now, uow: Uow) -> dict:
        run(lambda: reopen_name(decision_id, By(principal.actor, now), uow()))
        return {"reopened": str(decision_id)}

    @router.get("/customers/similar")
    def similar(_principal: Reader, uow: Uow, name: Annotated[str, Query(max_length=1000)] = "") -> dict:
        """Действующие с похожим названием — форме «Завести заказчика», до того как заведут второго."""
        with uow() as opened: found = run(lambda: similar_customers(opened, name))
        return {"customers": _named(found)}

    @router.get("/customers/unsorted")
    def unsorted(_principal: Reader, uow: Uow) -> dict:
        """У кого из действующих есть неразобранное — по порядку реестра: карточка открывает следующего."""
        with uow() as opened: total, rows = run(lambda: opened.customers.waiting())
        return {"total": total, "customers": [{"id": str(identifier), "name": name, "unsorted": count} for identifier, name, count in rows]}

    @router.get("/customers/of-project")
    def project_owner(
        _principal: Reader, uow: Uow, project: Annotated[str, Query(max_length=255)] = "",
        name: Annotated[str, Query(max_length=512)] = "",
    ) -> dict:
        """Заказчик справочника для карточки проекта или отправки — чьи адреса и получателей предлагать. Нет его — `name`,
        как написано на проекте, и `reason` — как у «Названий без заказчика» (`LooseName.reason`)."""
        with uow() as opened: row, shown, reason = run(lambda: customer_of_project(opened, project, name))
        return {"customer": customer_result(row) if row is not None else None, "name": shown, "reason": reason or None}

    @router.post("/customers/from-name")
    def from_name(payload: FromNamePayload, principal: Editor, now: Now, uow: Uow) -> dict:
        """«Завести заказчика из названия» — со справочника, карточки проекта или отправки; проекты привязаны."""
        fields = {key: value for key, value in _sent(payload).items() if key != "source"}
        return answer(lambda: create_from_name(payload.source, fields, By(principal.actor, now), uow()))

    @router.post("/customers/{customer_id}/names")
    def add_name(customer_id: UUID, payload: ProjectsPayload, principal: Editor, now: Now, uow: Uow) -> dict:
        """«Это тот же, что …»: название с проектов записано за имеющимся заказчиком. `undo` ответа — тело отмены (`names/remove`)."""
        return answer(lambda: claim_customer_name(customer_id, payload.source, By(principal.actor, now), uow(), payload.projects))

    @router.post("/customers/{customer_id}/names/remove")
    def remove_name(customer_id: UUID, payload: ProjectsPayload, principal: Editor, now: Now, uow: Uow) -> dict:
        """Отменить «это тот же, что …» — сразу или потом, у названия в карточке: проекты уходят туда, где были."""
        return answer(lambda: release_customer_name(customer_id, payload.source, By(principal.actor, now), uow(), payload.projects))

    @router.get("/customers/{customer_id}")
    def customer_card(customer_id: UUID, _principal: Reader, uow: Uow) -> dict:
        with uow() as opened: row = run(lambda: opened.customers.summary(customer_id))
        if row is None:
            raise HTTPException(status_code=404, detail="Заказчик не найден")
        return {"customer": customer_result(row)}

    @router.get("/customers/{customer_id}/history")
    def customer_history(customer_id: UUID, _principal: Reader, uow: Uow) -> dict:
        """«История» карточки: события справочника об этом заказчике, новые первыми, последние 200. `more` — были и раньше:
        весь журнал — в «Системном журнале»."""
        with uow() as opened:
            found = run(lambda: opened.customers.history(customer_id, HISTORY_EVENTS, HISTORY_LIMIT))
            if found is None:
                raise HTTPException(status_code=404, detail="Заказчик не найден")
            rows, more = found
            return {"events": [{"id": str(item.id), "event_type": item.event_type, "actor": item.actor_name,
                                "occurred_at": _moment(item.occurred_at), "details": item.details} for item in rows], "more": more}

    @router.get("/customers/{customer_id}/merge")
    def merge_ask(customer_id: UUID, other: UUID, principal: Editor, now: Now, uow: Uow) -> dict:
        """«Объединить с …»: что перейдёт из `other` в эту карточку, или отказ с причиной. Ничего не записывает."""
        return {"question": _question_result(run(lambda: merge_question(customer_id, other, By(principal.actor, now), uow())))}

    @router.post("/customers/{customer_id}/merge")
    def merge(customer_id: UUID, payload: MergePayload, principal: Editor, now: Now, uow: Uow) -> dict:
        """Объединить: `customer` — остающаяся, `merged` — вторая, уже в архиве."""
        kept, gone = run(lambda: merge_customers(customer_id, payload.other, payload.token, By(principal.actor, now), uow()))
        return {"customer": customer_result(kept), "merged": customer_result(gone), "notice": kept.notice or None}

    @router.post("/customers")
    def create(payload: CustomerFields, principal: Editor, now: Now, uow: Uow) -> dict:
        return answer(lambda: create_customer(_sent(payload), By(principal.actor, now), uow()))

    @router.put("/customers/{customer_id}")
    def edit(customer_id: UUID, payload: CustomerPatch, principal: Editor, now: Now, uow: Uow) -> dict:
        return answer(lambda: edit_customer(customer_id, payload.version, _sent(payload), By(principal.actor, now), uow()))

    def records(kind: str, path: str, new_payload: type, patch_payload: type) -> None:
        """Одни и те же команды у адресов и у получателей."""
        @router.post(f"/customers/{{customer_id}}/{path}", name=f"add_{kind}")
        def add(customer_id: UUID, payload: new_payload, principal: Editor, now: Now, uow: Uow) -> dict:  # type: ignore[valid-type]
            return answer(lambda: add_record(kind, customer_id, _sent(payload), By(principal.actor, now), uow()))

        @router.put(f"/customers/{{customer_id}}/{path}/{{record_id}}", name=f"edit_{kind}")
        def change(customer_id: UUID, record_id: UUID, payload: patch_payload, principal: Editor, now: Now, uow: Uow) -> dict:  # type: ignore[valid-type]
            return answer(lambda: edit_record(kind, customer_id, record_id, payload.version, _sent(payload), By(principal.actor, now), uow()))

        @router.post(f"/customers/{{customer_id}}/{path}/{{record_id}}/main", name=f"main_{kind}")
        def main(customer_id: UUID, record_id: UUID, payload: MainPayload, principal: Editor, now: Now, uow: Uow) -> dict:
            return answer(lambda: set_main_record(kind, customer_id, record_id, payload.version, payload.main, By(principal.actor, now), uow()))

        @router.post(f"/customers/{{customer_id}}/{path}/{{record_id}}/{{action}}", name=f"archive_{kind}")
        def archive_one(customer_id: UUID, record_id: UUID, action: Literal["archive", "restore"], payload: ArchiveRecordPayload,
                        principal: Editor, now: Now, uow: Uow) -> dict:
            return answer(lambda: archive_record(kind, customer_id, record_id, payload.version, action == "archive",
                                                 By(principal.actor, now), uow(), payload.next_main))

    records(ADDRESS, "addresses", NewAddress, AddressPatch)
    records(CONTACT, "contacts", NewContact, ContactPatch)

    @router.post("/customers/{customer_id}/values/{value_id}/add")
    def add_value(customer_id: UUID, value_id: UUID, payload: AddValuePayload, principal: Editor, now: Now, uow: Uow) -> dict:
        """«Добавить в справочник»: запись из накопленного значения; у ТК — ТК заказчика по умолчанию."""
        fixes = _fixes(payload)
        return answer(lambda: sort_value(customer_id, value_id, payload.version, ADDED, By(principal.actor, now), uow(), fields=fixes))

    @router.post("/customers/{customer_id}/values/sort")
    def sort_many(customer_id: UUID, payload: SortPayload, principal: Editor, now: Now, uow: Uow) -> dict:
        """«Сохранить разбор»: решения о нескольких значениях одной операцией — отказано в одном, не записано ни одного."""
        decisions = [Decision(item.value_id, item.version, item.decision, item.record_id, item.as_value, _fixes(item)) for item in payload.decisions]
        return answer(lambda: sort_values(customer_id, decisions, By(principal.actor, now), uow()))

    @router.post("/customers/{customer_id}/values/{value_id}/same")
    def same_value(customer_id: UUID, value_id: UUID, payload: SameValuePayload, principal: Editor, now: Now, uow: Uow) -> dict:
        """«Это то же, что …»: значение относится к имеющейся записи."""
        return answer(lambda: sort_value(customer_id, value_id, payload.version, SAME, By(principal.actor, now), uow(),
                                         record_id=payload.record_id))

    @router.post("/customers/{customer_id}/values/{value_id}/hide")
    def hide_value(customer_id: UUID, value_id: UUID, payload: Version, principal: Editor, now: Now, uow: Uow) -> dict:
        """«Убрать»: значение больше не показывается и не предлагается."""
        return answer(lambda: sort_value(customer_id, value_id, payload.version, HIDDEN, By(principal.actor, now), uow()))

    @router.post("/customers/{customer_id}/values/{value_id}/return")
    def put_back(customer_id: UUID, value_id: UUID, payload: Version, principal: Editor, now: Now, uow: Uow) -> dict:
        """Отменить решение: значение снова в «Не разобрано»."""
        return answer(lambda: return_value(customer_id, value_id, payload.version, By(principal.actor, now), uow()))

    # Последним: иначе «/addresses» читалось бы как действие.
    @router.post("/customers/{customer_id}/{action}")
    def archive(customer_id: UUID, action: Literal["archive", "restore"], payload: Version, principal: Editor, now: Now, uow: Uow) -> dict:
        return answer(lambda: archive_customer(customer_id, payload.version, action == "archive", By(principal.actor, now), uow()))
