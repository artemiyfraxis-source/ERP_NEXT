"""«Проекты» — карточки наборов по проектам (SUPPLYMAP erptechmap: portalKitset*, portalKd*, portalKitMark,
portalIssueFromKitset). Composed like the production plan API: this router reads other modules' units of work
through app.state and hands cross-module steps to `app.workflows.project_kitset`."""

from __future__ import annotations

import base64
import binascii
import logging
from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, StrictInt
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from app.modules.fulfillment.application import (
    ConcurrentFulfillmentUpdate, free_for_project, kit_requests_of, project_reserve_by_lot,
)
from app.modules.fulfillment.domain import DuplicateKitRequest, FulfillmentValidationError, item_index_key
from app.modules.production.domain import ProductionValidationError
from app.modules.requests.application import CalcSheetError
from app.modules.requests.domain import ValidationError as RequestValidationError
from app.modules.warehouse.domain import WarehouseValidationError
from app.modules.production.plan import (
    KIT_STAGES, PLAN_BLOCKERS, PROJECT_TERMINALS, TC_REVIEW_VALUES, normalize_project_number, project_markers,
    project_terminal, stage_plan_message, summarize_journal, summarize_plan_marks,
)
from app.modules.production.plan_application import AddPlanEventCommand, ProjectStatusConflict, StageChangeConflict, add_plan_event
from app.shared.clock import shop_now, shop_today
from app.shared.http_auth import (
    Principal, kitset_tiles_principal, projects_edit_principal, projects_view_principal, section_allowed,
)
from app.shared.stored_files import file_response
from app.workflows import kitset_reserve as reserve_flow
from app.workflows import kd_from_folder as kd_flow
from app.workflows.kitset_refresh import LEFT_REASON
from app.workflows.folders_from_calc import (
    NO_ACCESS, NO_CALC, DriveError, FolderError, drive_reader_from_env, find_folder, save_folder,
)
from app.workflows import project_kitset as flow
from app.workflows.kb_exclusion import exclusion_json
from app.workflows import project_now as now_flow
from app.workflows.finished_goods import read_delivered
from app.workflows.project_deadlines import shop_calendar
from app.workflows import project_track as track_flow
from app.workflows import stage_cascade

from .application import CreateProjectTechcardCommand, create_project_techcard
from .card_holds import project_refusal
from .kitsets import (
    KitComponent,
    Kitset,
    KitsetNotFound,
    clean_folder_url,
    is_printed_mark,
    KitsetCellConflict,
    KitsetFieldError,
    KitsetValidationError,
    component_unit,
    document_json,
    document_kind,
    index_key,
    item_id,
    kit_number,
    sort_kitsets,
    supply_state,
)
from .project_cards import TechcardValidationError


router = APIRouter(prefix="/api/techcards/kitsets", tags=["Проекты"])


def _factory(request: Request, name: str, *, required: bool = False):
    factory = getattr(request.app.state, name, None)
    if callable(factory):
        return factory
    if required:
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    return None


def techcards_factory(request: Request):
    return _factory(request, "techcards_uow_factory", required=True)


def production_factory(request: Request):
    return _factory(request, "production_uow_factory")


def shipping_factory(request: Request):
    return _factory(request, "shipping_uow_factory")


def fulfillment_factory(request: Request):
    return _factory(request, "fulfillment_uow_factory")


def requests_factory(request: Request):
    return _factory(request, "uow_factory")


def operations_factory(request: Request):
    return _factory(request, "operations_uow_factory")


def procurement_factory(request: Request):
    return _factory(request, "procurement_uow_factory")


def receiving_factory(request: Request):
    return _factory(request, "receiving_uow_factory")


def references_factory(request: Request):
    return _factory(request, "references_uow_factory")


def _name_queue(request: Request):
    """tcKitNamesEnqueue_: очередь фонового добора наименований (app.state.kitset_name_queue)."""
    queue = getattr(request.app.state, "kitset_name_queue", None)
    return queue.enqueue if queue is not None else None


def _read(factory, reader, default=()):
    if factory is None:
        return default
    with factory() as uow:
        return reader(uow)


def _run(operation):
    try:
        return operation()
    except KitsetNotFound as error:
        # «Не найдена» — не сбой: плитка висела на открытом экране после сноса. gone → клиент вернётся к списку.
        raise HTTPException(status_code=404, detail={"message": str(error), "gone": True}) from error
    except DuplicateKitRequest as error:  # every КБ already has its kit request
        raise HTTPException(status_code=409, detail=str(error)) from error
    except flow.KitsetPartnerManaged as error:  # «Обновить из расчёта» on a project the partner's feed leads
        raise HTTPException(status_code=409, detail=str(error)) from error
    except flow.KitsetHeld as error:  # «Удалить проект…» with issued ETKs or ТД kits: refused for every level
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ProjectStatusConflict as error:  # cancelling a cancelled project / returning an open one
        raise HTTPException(status_code=409, detail=str(error)) from error
    except (
        KitsetValidationError, TechcardValidationError, ProductionValidationError, FulfillmentValidationError,
        WarehouseValidationError,
    ) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except StageChangeConflict as error:  # changed since the screen was loaded, or worked tasks not confirmed
        raise HTTPException(status_code=409, detail=stage_cascade.conflict_detail(error)) from error
    except ConcurrentFulfillmentUpdate as error:  # changed since the screen was loaded
        raise HTTPException(status_code=409, detail=str(error)) from error
    except (IntegrityError, StaleDataError, reserve_flow.ConcurrentKitsetUpdate) as error:
        raise HTTPException(status_code=409, detail="Карточка проекта изменена конкурентно — обновите") from error


def _number(value: Decimal) -> str:
    return flow.kit_number_payload(value)


def _facts(request: Request) -> flow.KitsetFacts:
    return flow.kitset_facts(
        techcards_factory(request), production_factory(request),
        fulfillment_factory(request), shipping_factory(request),
    )


def _project_facts(request: Request, kitset: Kitset) -> flow.KitsetFacts:
    """Факты ОДНОГО проекта (карточка, «Где сейчас»): читатели модулей отбирают по ключу проекта, а не всю базу."""
    return flow.project_kitset_facts(
        kitset, techcards_factory(request), production_factory(request),
        fulfillment_factory(request), shipping_factory(request),
    )


def _kb_stage(stage) -> dict[str, Any]:
    return {
        "index": stage.item_index, "status": stage.status, "manual": stage.manual,
        "tc": stage.tc, "kit": stage.kit, "skipped": list(stage.skipped),
        **({"progress": {"run": stage.progress.run, "counts": stage.progress.counts(), "warnings": list(stage.progress.warnings())}} if stage.progress is not None else {}),
        "review": None if stage.review is None else {
            "value": stage.review.value, "text": stage.review.text, "who": stage.review.who,
        },
    }


def _next(steps: tuple[tuple[str, str], ...]) -> dict[str, Any]:
    """«Дальше» (`project_now.next_actions`): одной строкой с местом первого шага и списком — у двух шагов разные люди."""
    return {
        "next_step": " · ".join(text for text, _place in steps), "next_place": steps[0][1] if steps else "",
        "next_steps": [{"step": text, "place": place} for text, place in steps],
    }


def _kit_requests(request: Request, facts: flow.KitsetFacts) -> dict[str, list] | None:
    """Заявки на комплектацию по проектам для «Дальше: Отправить на комплектацию»; None — комплектация не подключена."""
    return None if fulfillment_factory(request) is None else now_flow.requests_by_project(facts.fulfillment)


def _rests(request: Request, facts: flow.KitsetFacts, headers, stages) -> dict[str, dict[str, bool]]:
    """{проект: чем закончить тираж, когда ОТК ждать нечего (`rest_of_run`)} — только у проектов, которые ждут ОТК или приёмки.
    Сданное и брак читаются один раз на все их задания: число запросов списка с проектами не растёт (ревью #1330)."""
    waiting = {project: header for project, header in headers.items() if now_flow.waits_for_qc(header, stages[project][0])}
    if not waiting:
        return {}
    canons = {normalize_project_number(project) for project in waiting}
    tasks = [task for task in facts.tasks if normalize_project_number(task.project) in canons]
    delivered, rejects = {}, {}
    if tasks:
        with production_factory(request)() as uow:
            delivered, rejects = read_delivered(uow, tasks), now_flow.read_rejects(uow, tasks)
    shop = now_flow.shop_by_project(tasks, delivered, rejects, boxes=facts.boxes, inspected=facts.inspected, journal=facts.box_journal)
    return {project: now_flow.rest_of_run(header, stages[project][0], lambda project=project: shop(project, stages[project][0]))
            for project, header in waiting.items()}


@router.get("")
def kitsets(
    request: Request,
    _principal: Annotated[Principal, Depends(kitset_tiles_principal)],
    today: Annotated[date, Depends(shop_today)],
    sort: Annotated[str, Query(max_length=16)] = "upd",
) -> dict:
    """`portalKitsetList`: one tile per project with the computed status, КБ stages and the active blocker; for the
    projects table (UX 09.12.2026) also the deadline, work days left, ordered / made / shipped and the parts' arrival."""
    with techcards_factory(request)() as uow:
        items = list(uow.kitsets.list())
    facts = _facts(request)
    stages = flow.kitset_stages(items, facts)
    plan_marks = summarize_plan_marks(facts.events)
    statuses = flow.kitset_statuses()
    holidays, weekdays = shop_calendar(production_factory(request))
    # Без чтения снабжения: «Приход» комплектующих — в строке фактов карточки, список его не считает (ревью #1330).
    extra = now_flow.project_facts(
        items, events=facts.events, snapshots=facts.projects, cards=facts.cards, goods=facts.goods, today=today,
        holidays=holidays, weekdays=weekdays,
    )
    requests = _kit_requests(request, facts)
    rests = _rests(request, facts, extra, stages)
    rows = []
    for kitset in items:
        stage, blocker = stages[kitset.project]
        markers = project_markers(stage, plan_marks.get(normalize_project_number(kitset.project)))
        rows.append({
            "project": kitset.project, "customer": kitset.customer, "calc_source": kitset.calc_source,
            "updated_at": kitset.updated_at, "updated_by": kitset.updated_by,
            "assemblies": len(kitset.live_assemblies), "lines": kitset.lines,
            "kbs": [assembly.index for assembly in kitset.live_assemblies],
            "excluded_kbs": [item.item_index for item in kitset.exclusions if item.active],
            "status": stage.status, "kb_stages": [_kb_stage(item) for item in stage.kits], "blocker": blocker,
            **markers.payload(),
            **extra[kitset.project].payload(),
            "work_over": extra[kitset.project].work_over(stage.status),
            **_next(extra[kitset.project].next_actions(
                stage, tc_ready=markers.tc_ready, kit_picked=markers.kit_picked,
                to_send=bool(now_flow.unsent_kbs(kitset, stage, requests)),
                **rests.get(kitset.project, {}),
            )),
        })
    rows = sort_kitsets(rows, sort, statuses)
    for row in rows:
        row["updated_at"] = row["updated_at"].isoformat()
    return {
        "items": rows, "statuses": statuses, "stages": list(KIT_STAGES),
        "terminals": list(PROJECT_TERMINALS), "blockers": list(PLAN_BLOCKERS),
    }


class ShipPayload(BaseModel):
    shipping_point: str = Field(default="", max_length=2000)
    contact: str = Field(default="", max_length=255)
    phone: str = Field(default="", max_length=128)


class RequestsPayload(BaseModel):
    """«Сразу создать заявки на закупку»: общие поля пачки «Оформить заявку → Из расчёта»."""

    purpose: str = Field(min_length=1, max_length=128)
    delivery_point: str = Field(min_length=1, max_length=512)
    procurement_deadline: date


class LoadPayload(BaseModel):
    """Расчёт — ссылкой на Google Таблицу, как в SUPPLYMAP (`portalKitsetLoad(token, url, ship, opts)`)."""

    url: str = Field(min_length=1, max_length=2048)
    number: str = Field(default="", max_length=255)
    deadline: date | None = None
    ship: ShipPayload | None = None
    requests: RequestsPayload | None = None


def _decode(value: str) -> bytes:
    try:
        return base64.b64decode(value.split(",", 1)[-1], validate=True)
    except (binascii.Error, ValueError) as error:
        raise HTTPException(status_code=422, detail="Файл передан не в base64") from error


_CALC_SHEET_STATUS = {"config": 503, "access": 422, "unsupported": 422, "upstream": 502}


def _calc(payload: LoadPayload, request: Request):
    try:
        return flow.read_calc_by_link(payload.url, lambda: flow.calc_sheets_reader(request.app.state))
    except CalcSheetError as error:
        raise HTTPException(status_code=_CALC_SHEET_STATUS.get(error.kind, 502), detail=str(error)) from error


@router.post("/load")
def load(
    payload: LoadPayload,
    request: Request,
    principal: Annotated[Principal, Depends(projects_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
) -> dict:
    """`portalKitsetLoad`: create a project from the calculation, or refresh it («Обновить из расчёта»). A project led
    from the partner's ERP (an adopted link) is refused with 409 before the calc is read; `load_kitset` checks it
    again in its own transaction."""
    if payload.number and _read(techcards_factory(request),
                                lambda uow: flow.partner_managed(uow, str(payload.number).strip())):
        raise HTTPException(status_code=409, detail=flow.PARTNER_MANAGED_MESSAGE)
    data = _run(lambda: _calc(payload, request))
    left = _left_calc(request, str(payload.number or "").strip() or data.project)
    result = _run(lambda: flow.load_kitset(flow.LoadKitsetCommand(
        data=data,
        number=payload.number, deadline=payload.deadline,
        ship=payload.ship.model_dump() if payload.ship else {},
        actor=principal.actor, now=now,
    ), techcards_factory(request), production_factory(request), shipping_factory(request),
        _name_queue(request)))
    # «Обновить из расчёта»: a row dropped from the calculation gives its ГРН reserve back, a new run re-counts it.
    units = flow.material_units(flow.reference_records(references_factory(request)))
    reserve_error = reserve_flow.resync_project(
        result.project, principal.actor, now, techcards_factory(request), fulfillment_factory(request),
        reference_units=units,
    )
    notes = _with_retaken_reserves(request, result, left, principal, now, units) if left else list(result.notes)
    requests, requests_error = _project_requests(payload, request, principal, result.project, now)
    return {"res": {
        "project": result.project, "assemblies": result.assemblies, "lines": result.lines,
        "erp": result.erp, "erp_error": result.erp_error, "ship": result.ship, "ship_error": result.ship_error,
        "ship_to_error": result.ship_to_error, "deadline_error": result.deadline_error,
        "requests": requests, "requests_error": requests_error, "reserve_error": reserve_error,
        "notes": notes,
    }}


def _left_calc(request: Request, project: str) -> frozenset[str]:
    """КБ of the card a refresh took out of the order before: the calculation may return them now."""
    kitset = _read(techcards_factory(request), lambda uow: uow.kitsets.get(project), None)
    return frozenset() if kitset is None else frozenset(
        index_key(item.item_index) for item in kitset.exclusions if item.active and item.reason == LEFT_REASON)


def _with_retaken_reserves(
    request: Request, result, left: frozenset[str], principal: Principal, now: datetime, units,
) -> list[str]:
    """The КБ this refresh returned to the order hold their ГРН again, and the note of each says what came of it. The
    refresh is saved: a failure here is told, never raised."""
    notes, fulfillment = list(result.notes), fulfillment_factory(request)
    if fulfillment is None:
        return notes
    try:
        kitset = _kitset(request, result.project)
        back = [item.index for item in kitset.live_assemblies if index_key(item.index) in left]
        told = reserve_flow.retake_reserves(
            kitset, back, principal.actor, now, fulfillment, reference_units=units) if back else {}
    except Exception:  # noqa: BLE001
        logging.exception("kitset load %s: reserves of returned КБ", result.project)
        return [*notes, "Резерв ГРН возвращённых КБ не пересчитан — проверьте «Спецификацию»."]
    for index, words in told.items():
        place = next((i for i, note in enumerate(notes) if note.startswith(f"{index} снова есть в расчёте")), None)
        if place is None:
            notes.append(f"{index}: {words}")
        else:
            notes[place] = f"{notes[place]} {words}"
    return notes


def _project_requests(
    payload: LoadPayload, request: Request, principal: Principal, project: str, now: datetime,
) -> tuple[dict[str, Any] | None, str]:
    """Заявки не роняют заведение проекта: сбой — в `requests_error`, как прочие побочные шаги."""
    options = payload.requests
    if options is None:
        return None, ""
    if principal.permissions.get("newrequest") != "edit":
        return None, "раздел «Оформить заявку» вам не открыт"
    factory = requests_factory(request)
    if factory is None:
        return None, "база заявок не настроена"
    try:
        created = flow.create_kitset_requests(flow.KitsetRequestsCommand(
            project=project, url=payload.url, purpose=options.purpose, delivery_point=options.delivery_point,
            procurement_deadline=options.procurement_deadline, actor=principal.actor, now=now,
        ), factory, lambda: flow.requests_calc_reader(request.app.state))
    except (ValueError, CalcSheetError) as error:
        return None, str(error)
    except Exception:  # noqa: BLE001 — проект уже заведён, заявку оформят кнопкой
        logging.exception("kitset requests:%s", project)
        return None, "заявки не созданы — оформи кнопкой «Оформить заявку из расчёта»"
    return {"created": created.created, "existing": created.existing, "skipped": list(created.skipped)}, ""


@router.get("/lots")
def lots(
    request: Request,
    _principal: Annotated[Principal, Depends(projects_edit_principal)],
    q: Annotated[str, Query(max_length=255)] = "",
    project: Annotated[str, Query(max_length=255)] = "",
) -> dict:
    """The warehouse picker of the spec (stockPick_): the whole stock with a search, not only «matching names» —
    a matched list misses when acceptance named the goods differently from the КД."""
    factory = fulfillment_factory(request)
    if factory is None:
        return {"lots": []}
    with factory() as uow:
        found = uow.warehouse.list(limit=300, query=q, include_zero=False)
        held = project_reserve_by_lot(uow, found, project.strip())  # the project's «Со склада» reserve is its own
    return {"lots": [{
        "lot_id": str(lot.id), "warehouse": lot.warehouse, "grn": lot.grn, "package": lot.package,
        "article": lot.article, "name": lot.name, "unit": lot.unit,
        "storage_location": lot.storage_location, "available": _number(free_for_project(lot, held)),
        "version": lot.version,  # sent back with the pick: a lot changed since the list was loaded is refused (409)
        **({"reserved": _number(held[lot.id])} if held.get(lot.id) else {}),
    } for lot in found if free_for_project(lot, held) > 0]}


def _kitset(request: Request, project: str) -> Kitset:
    with techcards_factory(request)() as uow:
        kitset = uow.kitsets.get(project)
    if kitset is None:
        raise HTTPException(status_code=404, detail={"message": f"Карточка набора «{project}» не найдена", "gone": True})
    return kitset


def _excluded_json(kitset: Kitset, index: str) -> dict[str, str] | None:
    """«КБ снята с заказа»: who / when / why of the open exclusion of the КБ; None — the КБ is in the order."""
    return exclusion_json(kitset.exclusion(index))


def _card(request: Request, kitset: Kitset) -> dict:
    facts = _project_facts(request, kitset)
    stage, blocker = flow.kitset_stages([kitset], facts)[kitset.project]
    stage_of = {item.item_index: item for item in stage.kits}
    cards = flow.cards_state(kitset.project, facts.cards)
    canon = normalize_project_number(kitset.project)
    journal = summarize_journal(event for event in facts.events if normalize_project_number(event.project) == canon).get(canon)
    active = journal.blocker if journal is not None else None
    snapshot = next((item for item in facts.projects if normalize_project_number(item.project) == canon), None)
    reserves = reserve_flow.reserves_by_row(kitset.project, fulfillment_factory(request))
    units = flow.material_units(flow.reference_records(references_factory(request)))
    stale, made = _kit_stale(kitset, facts.fulfillment, facts.goods, units)
    lot_notes = _lot_notes(request, kitset, facts.fulfillment, reserves, units)
    with techcards_factory(request)() as uow:
        documents = uow.kitsets.documents(kitset.project)
        holds = uow.techcards.project_holds(kitset.project)
    return {
        "project": kitset.project, "customer": kitset.customer, "calc_source": kitset.calc_source,
        "folder_url": kitset.folder_url or None,
        "updated_at": kitset.updated_at.isoformat(), "updated_by": kitset.updated_by, "version": kitset.version,
        "status": stage.status, "blocker": blocker,
        # «ТК готова» / «КБ набрана» (owner 29.10): bool + ручной переключатель («да» / «нет», None — авто).
        **project_markers(stage, summarize_plan_marks(facts.events).get(canon)).payload(),
        "blocker_info": None if active is None else {
            "type": active.type, "text": active.text, "since": active.since.isoformat(), "who": active.who,
        },
        "deadline": ((journal.deadline if journal is not None else None) or (snapshot.deadline if snapshot else None)),
        "journal": [{
            "id": str(event.id), "occurred_at": event.occurred_at.isoformat(), "who": event.who, "kind": event.kind,
            "blocker": event.blocker, "text": event.text, "item_index": event.item_index, "value": event.value,
            "from_value": event.from_value, "reason": event.reason, "field": event.field,
        } for event in (journal.events[:30] if journal is not None else ())],
        "stages": list(KIT_STAGES), "review_values": list(TC_REVIEW_VALUES),
        "terminals": list(PROJECT_TERMINALS), "blockers": list(PLAN_BLOCKERS),
        # «Удалить проект…»: what holds it, in words for the menu row, and the refusal DELETE answers — the same rule and
        # the same text. The command decides again under the project lock.
        "delete_holds": [hold.short for hold in holds],
        "delete_refusal": project_refusal(kitset.project, holds) if holds else "",
        "assemblies": [{
            "index": assembly.index, "name": assembly.name, "run": _number(assembly.run),
            "run_manual": assembly.run_manual,
            "excluded": _excluded_json(kitset, assembly.index),
            "item": item_id(kitset.project, assembly.index),
            "stage": _kb_stage(stage_of[assembly.index]) if assembly.index in stage_of else None,
            "techcard": cards.get(assembly.index),
            "kd": [document_json(document) for document in documents if document.item_index == assembly.index],
            "components": [{
                "art": component.article, "type": component.type, "name": component.name, "link": component.link,
                "per": _number(component.per_unit), "scrap": _number(component.scrap_pct),
                "batch": _number(component.batch(assembly.run, unit=component_unit(component, units))),
                "unit": component_unit(component, units),
                "lot": None if component.lot is None else {
                    "lot_id": str(component.lot.lot_id) if component.lot.lot_id else None,
                    "warehouse": component.lot.warehouse, "grn": component.lot.grn,
                    "package": component.lot.package,
                },
                "reserve": _reserve_json(*held[pos]),
                # A mark the shop prints itself: the row stays, the screen says it is not picked. The rule of
                # `kit_marks_cleanup`; a row with a bound ГРН is a normal position.
                "printer_mark": component.lot is None and is_printed_mark(component.article, component.name),
                "pos": pos,
                # The row takes the ГРН of the article's first row (its place): one reserve covers both.
                **({"lot_from": leads[pos]} if pos in leads else {}),
                # A picked ГРН without a reserve: why (the kit holds it, nothing free on the lot, another unit…).
                **({"lot_note": lot_notes[at, pos]} if (at, pos) in lot_notes else {}),
                **({"tolling": True} if component.tolling else {}),  # the customer's material: never from our stock
            } for pos, component in enumerate(assembly.components)],
        } for at, assembly in enumerate(kitset.assemblies)
          for leads, held in ((reserve_flow.lot_leads(assembly, units), reserve_flow.row_reserves(assembly, reserves, units)),)],
        # Открытые заявки на комплектацию со старым количеством: пересчитаны где угодно — здесь их больше нет.
        "kit_stale": stale,
        # Те же расхождения у КБ, чей тираж уже целиком принят на склад ГП: пересчитывать нечего, только сказать.
        "kit_made": made,
        # Заявки, до которых пересчёт сейчас не доходит (открытая «Довыдача», полка выдачи, выдана частично), с
        # наименованиями не как в составе.
        "kit_names": _kit_names(kitset, facts.fulfillment),
    }


def _kit_stale(kitset: Kitset, requests, goods, units) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """→ (open kit requests a recount brings in line, the same of the КБ already made — no recount is offered)."""
    try:
        kits = reserve_flow.open_stale_kits(kitset, requests, reference_units=units)
        return _told_apart(kitset, kits, requests, goods, units)
    except Exception:  # noqa: BLE001 — the card opens without the warning rather than not at all
        logging.exception("kitset card %s: stale kit requests", kitset.project)
        return [], []


def _told_apart(kitset: Kitset, kits, requests, goods, units) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Every request with what the recount changes («было → нужно»), the КБ already made apart from the rest."""
    if not kits:
        return [], []
    changes = reserve_flow.stale_changes(kitset, requests, reference_units=units)
    made = reserve_flow.made_kbs(kitset, goods)
    open_, done = [], []
    for kit in kits:
        kb = item_index_key(kit["index"])
        if kb in made:
            done.append({"index": kit["index"], "no": kit["no"], "status": kit["status"],  # no number: finished goods may be closed to the reader
                         **({"only_marks": True} if kit.get("only_marks") else {})})
            continue
        open_.append({**kit, "changes": [
            {**item, "was": _number(item["was"]), "need": _number(item["need"])} for item in changes.get(kb, [])]})
    return open_, done


def _lot_notes(request: Request, kitset: Kitset, requests, reserves, units) -> dict[tuple[int, int], dict[str, str]]:
    try:
        return reserve_flow.lot_notes(kitset, requests, reserves, fulfillment_factory(request), units)
    except Exception:  # noqa: BLE001 — as `_kit_stale`: a hint never keeps the card shut
        logging.exception("kitset card %s: lots without a reserve", kitset.project)
        return {}


def _kit_names(kitset: Kitset, requests) -> list[dict[str, Any]]:
    try:
        return reserve_flow.requests_with_other_names(kitset, requests)
    except Exception:  # noqa: BLE001 — as `_kit_stale`: a warning never keeps the card shut
        logging.exception("kitset card %s: names of kit requests", kitset.project)
        return []


def _reserve_json(reserves, share: Decimal | None = None) -> dict | None:
    """What the row's ГРН holds for its КБ right now (the techcard reserve); None — nothing held. Of rows that share one
    ГРН each shows its `share`, `total` is all of it: a screen that knows no `total` reads every row right too."""
    if not reserves:
        return None
    first = reserves[0]
    total = sum((item.quantity for item in reserves), Decimal("0"))
    return {
        "quantity": _number(total if share is None else share), "unit": first.unit,
        **({} if share is None else {"total": _number(total)}),
        "lot_id": str(first.lot_id), "warehouse": first.warehouse, "grn": first.grn, "package": first.package,
    }


@router.get("/{project}")
def kitset(
    project: str,
    request: Request,
    _principal: Annotated[Principal, Depends(projects_view_principal)],
) -> dict:
    """`portalKitsetGet`: шапка + сборки со своим составом, этап КБ, техкарта, КД."""
    return _card(request, _kitset(request, project))


class LinePayload(BaseModel):
    index: str = Field(min_length=1, max_length=64)
    art: str = Field(min_length=1, max_length=255)
    # Нет поля (или null) — значение не меняется; неверное число — 422 `{message, field}`, а не 0 (обход 17.12, PRJ-01).
    per: str | None = Field(default=None, max_length=32)
    scrap: str | None = Field(default=None, max_length=32)
    name: str | None = Field(default=None, max_length=1024)
    link: str | None = Field(default=None, max_length=2000)
    lot: dict[str, Any] | None = None
    # Что экран видел в ячейках перед правкой ({ячейка: значение}): ячейку, которую с тех пор изменили, сервер не
    # перезаписывает — 409 `{message, conflict, current}` (ревью #1463). Экран шлёт только изменённые ячейки.
    base: dict[str, Any] | None = None
    # Место строки в КБ (`pos` карточки): две строки одного артикула в КБ правятся каждая своя.
    pos: Annotated[int, Field(ge=0, le=10000)] | None = None


class LinesPayload(BaseModel):
    edits: list[LinePayload] = Field(min_length=1, max_length=500)


@router.put("/{project}/lines")
def save_lines(
    project: str,
    payload: LinesPayload,
    request: Request,
    principal: Annotated[Principal, Depends(projects_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
) -> dict:
    """`portalKitsetSave`: autosave of ONE spec row — an edit of one cell must not overwrite twenty others.
    A picked ГРН is reserved for the row's КБ at once (a re-pick moves the reserve, a cleared ГРН releases it);
    `lot.version` from the picker refuses a lot changed since the list was loaded (409).
    A wrong «На 1 шт» / «% брака» is refused with the column (`field`), nothing is stored. `kits` — КБ whose live kit
    request keeps the old quantities after this edit (the same run again in `PUT /run` recounts it). `names` — what a
    changed «Наименование» did to the КБ's kit requests: renamed in this save (`reason` empty) or left with the reason."""
    units = flow.material_units(flow.reference_records(references_factory(request)))
    fulfillment = fulfillment_factory(request)

    def save():
        edits = []
        for item in payload.edits:
            edit = item.model_dump(exclude_unset=True)
            if "lot" in edit and edit["lot"] is None:
                edit["lot"] = {}
            edits.append(edit)
        try:
            updated, count, before, renames = reserve_flow.save_rows(
                project, edits, principal.actor, now, techcards_factory(request), fulfillment, reference_units=units,
            )
        except KitsetFieldError as error:  # под ячейкой, не баннером
            raise HTTPException(status_code=422, detail={"message": str(error), "field": error.field}) from error
        except KitsetCellConflict as error:  # ячейку изменили с другого экрана: кто/что — в тексте, строка остаётся
            raise HTTPException(status_code=409, detail={
                "message": str(error), "conflict": error.field, "current": error.current,
            }) from error
        try:  # the rows are saved: a failed read of the kit requests never turns that into an error
            kits = reserve_flow.stale_kit_requests(before, updated, edits, fulfillment, reference_units=units)
            if kits:
                kits, _made = _told_apart(
                    updated, kits, _read(fulfillment, lambda uow: tuple(uow.fulfillment.for_project(updated.project))),
                    _read(shipping_factory(request), lambda uow: tuple(uow.goods.for_project(updated.project))), units)
        except Exception:  # noqa: BLE001
            logging.exception("kitset lines %s: kit requests", project)
            kits = []
        return {
            "project": updated.project, "updated": count, "version": updated.version, "kits": kits,
            "names": [{
                "index": item.item_index, "no": item.number, "status": item.status.word, "kind": item.kind.value,
                "positions": list(item.positions), "reason": item.reason, "unclear": item.unclear,
                "lots": list(item.lots),
            } for item in renames],
        }

    return {"res": _run(save)}


class RunPayload(BaseModel):
    index: str = Field(min_length=1, max_length=64)
    run: StrictInt | Annotated[str, Field(min_length=1, max_length=32)]
    version: StrictInt
    # Почему меняют тираж (окно «Изменить тираж»): обязательна для смены — сервер пишет «было → стало · причина» в
    # журнал проекта в одной транзакции с тиражом (ревью #1343, B2). Повтор того же тиража (пересчёт следом) — без неё.
    reason: str = Field(default="", max_length=500)
    # Коды предупреждений предпросмотра, которые человек видел и подтвердил («work», «kit»): сохранение сверяет их с
    # предупреждениями на момент записи и отказывает (409 `changed`), если появилось новое.
    confirmed: list[Annotated[str, Field(max_length=16)]] = Field(default_factory=list, max_length=8)


def _run_command(project: str, payload: RunPayload, principal: Principal, now: datetime, *, dry_run: bool):
    return flow.ChangeRunCommand(
        project=project, index=payload.index, run=payload.run, expected_version=payload.version,
        actor=principal.actor, now=now, reason=payload.reason, confirmed=tuple(payload.confirmed), dry_run=dry_run,
    )


def _change_run(request: Request, command):
    return flow.change_kitset_run(
        command, techcards_factory(request), shipping_factory(request), fulfillment_factory(request),
        references_uow=references_factory(request), production_uow=production_factory(request),
    )


def _already_changed(error: flow.RunAlreadyChanged) -> HTTPException:
    """Повтор после потерянного ответа: тираж уже тот — окно объясняет это и предлагает пересчёт следом."""
    return HTTPException(status_code=409, detail={
        "message": str(error), "already": True, "index": error.index, "run": _number(error.run), "version": error.version,
    })


@router.post("/{project}/run/preview")
def preview_run(
    project: str,
    payload: RunPayload,
    request: Request,
    principal: Annotated[Principal, Depends(projects_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
) -> dict:
    """Предпросмотр окна «Изменить тираж» (ревью #1343, B1): тот же `change_kitset_run` с теми же блокировками, но
    каждая его транзакция откатывается — в базе не остаётся ничего. Отдаёт то, что сделает сохранение: строки
    спецификации было → станет и хватит ли склада, задания цеха, «Заказано», заявку на комплектацию, запись «Истории»,
    отказы и предупреждения (их сохранение требует `confirm`)."""
    kitset = _kitset(request, project)
    current = kitset.assembly(payload.index)
    if current is None:
        raise HTTPException(status_code=422, detail=f"В проекте «{kitset.project}» нет сборки «{payload.index}».")
    base = {"project": kitset.project, "index": current.index, "run_from": _number(current.run), "version": kitset.version}
    try:
        result = flow.change_kitset_run(
            # Причина в предпросмотр не входит (ревью: не гонять пробный прогон на каждую паузу набора): запись «Истории»
            # приходит шаблоном с «…» на месте причины, окно подставляет набранную.
            _run_command(project, payload.model_copy(update={"reason": ""}), principal, now, dry_run=True),
            techcards_factory(request),
            shipping_factory(request), fulfillment_factory(request),
            references_uow=references_factory(request), production_uow=production_factory(request),
        )
    except flow.RunAlreadyChanged as error:
        raise _already_changed(error) from error
    except KitsetValidationError as error:  # отказ — часть предпросмотра: окно показывает его и не даёт сохранить
        return {**base, "run_to": str(payload.run), "refusals": [str(error)], "warnings": [], "lines": []}
    except (StaleDataError, IntegrityError, reserve_flow.ConcurrentKitsetUpdate) as error:
        raise HTTPException(status_code=409, detail="Карточка проекта изменена конкурентно — обновите") from error
    assembly = result.kitset.assembly(payload.index)
    units = flow.material_units(flow.reference_records(references_factory(request)))
    try:
        supply, _requests = flow.project_supply(
            result.kitset, requests_factory(request), procurement_factory(request), fulfillment_factory(request),
            references_factory(request),
        )
        short = {(line.article, line.unit): line.short for line in supply}
    except Exception:  # noqa: BLE001 — без склада предпросмотр всё равно показывает пересчёт
        logging.exception("kitset run preview %s: supply", project)
        short = None
    lines = []
    for component in assembly.components:
        unit = component_unit(component, units)
        missing = None if short is None else short.get((component.article, unit), short.get((component.article, "")))
        lines.append({
            "art": component.article, "name": component.name, "unit": unit,
            "before": _number(component.batch(current.run, unit=unit)), "after": _number(component.batch(assembly.run, unit=unit)),
            "short": None if missing is None else _number(missing),
        })
    return {
        **base, "run_to": _number(assembly.run), "refusals": [],
        "warnings": [{"code": code, "text": text} for code, text in result.warnings],
        "lines": lines, "tasks": result.tasks, "ordered": result.ordered, "ship_error": result.ship_error,
        "kit": result.kit, "kit_error": result.kit_error, "journal": result.journal, "reason_placeholder": "…",
        "reserve": any(component.lot is not None for component in assembly.components),
    }


@router.put("/{project}/run")
def change_run(
    project: str,
    payload: RunPayload,
    request: Request,
    principal: Annotated[Principal, Depends(projects_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
) -> dict:
    """Тираж КБ, введённый вручную (владелец 02.12.2026): тираж и его запись в журнале проекта — одна транзакция;
    «Заказано» готовой продукции, живая заявка на комплектацию этой КБ и резервы ГРН идут следом; их сбои не откатывают
    тираж и приходят текстом (`*_error`) — тот же тираж ещё раз пересчитывает только их.
    `version` — версия карточки, с которой открыт экран: изменённая с тех пор карточка — 409 (если тираж уже тот —
    `already`: ответ на прошлое сохранение потерялся)."""
    references = references_factory(request)

    def attempt():
        try:
            return _change_run(request, _run_command(project, payload, principal, now, dry_run=False))
        except flow.RunAlreadyChanged as error:
            raise _already_changed(error) from error
        except flow.RunReasonRequired as error:  # под полем «Причина», не баннером
            raise HTTPException(status_code=422, detail={"message": str(error), "field": "reason"}) from error
        except flow.RunChangeNeedsConfirm as error:  # окно перечитывает предпросмотр и показывает новые предупреждения
            raise HTTPException(status_code=409, detail={
                "message": str(error), "warnings": [{"code": code, "text": text} for code, text in error.warnings],
                "confirm": True, "changed": True,
            }) from error

    result = _run(attempt)
    try:  # the run is saved: a failure from here on is reported, never a 500
        reserve_error = reserve_flow.resync_project(
            result.kitset.project, principal.actor, now, techcards_factory(request), fulfillment_factory(request),
            reference_units=flow.material_units(flow.reference_records(references)),
        )
    except Exception as error:  # noqa: BLE001
        logging.exception("kitset run %s: reserve resync", project)
        reserve_error = str(error) or "справочник единиц недоступен"
    assembly = result.kitset.assembly(payload.index)
    return {"res": {
        "project": result.kitset.project, "index": assembly.index, "run": _number(assembly.run),
        "run_from": _number(result.run_from), "version": result.kitset.version,
        "ship": result.ship, "ship_error": result.ship_error,
        "kit": result.kit, "kit_error": result.kit_error, "reserve_error": reserve_error,
        "journal": result.journal,
    }}


@router.get("/{project}/now")
def project_now(
    project: str,
    request: Request,
    principal: Annotated[Principal, Depends(projects_view_principal)],
    today: Annotated[date, Depends(shop_today)],
) -> dict:
    """«Где сейчас» карточки проекта (UX 09.12.2026, макет manager 02): строка фактов (срок, осталось, приход,
    изготовлено / отгружено) и строка на каждую КБ — комплект, в работе, брак, сдано на ГП, ждёт упаковки, упаковано,
    отгружено. Только чтение. Число раздела, который читателю не открыт (цех, ОТК, отгрузка, комплектация), не
    считается — `null`, а `rights` говорит экрану, какие колонки показать."""
    kitset = _kitset(request, project)
    rights = now_flow.NowRights(
        work=section_allowed(principal, ("production",), "view"),
        quality=section_allowed(principal, ("quality",), "view"),
        shipping=section_allowed(principal, ("shipping", "shipping_goods"), "view"),
        kitting=section_allowed(principal, ("fulfillment", "handout"), "view"),
    )
    facts = _project_facts(request, kitset)
    canon = normalize_project_number(kitset.project)
    tasks = [task for task in facts.tasks if normalize_project_number(task.project) == canon]
    goods = [good for good in facts.goods if normalize_project_number(good.project) == canon]
    production = production_factory(request)
    delivered = {}
    if rights.work and production is not None and tasks:
        with production() as uow:
            delivered = read_delivered(uow, tasks)
    defects = now_flow.read_defects(production, tasks) if rights.quality else {}
    kit_requests = kit_requests_of(facts.fulfillment, kitset.project) if rights.kitting else {}
    holidays, weekdays = shop_calendar(production)
    header = now_flow.project_facts(
        [kitset], events=facts.events, snapshots=facts.projects, cards=facts.cards, goods=facts.goods, today=today,
        holidays=holidays, weekdays=weekdays,
        supply=now_flow.read_supply(requests_factory(request), procurement_factory(request), kitset.project),
    )[kitset.project]
    stage, _blocker = flow.kitset_stages([kitset], facts)[kitset.project]
    markers = project_markers(stage, summarize_plan_marks(facts.events).get(canon))
    rows = now_flow.kb_rows(
        kitset, rights=rights, tasks=tasks, delivered=delivered, defects=defects, goods=goods,
        kit_requests={item_index_key(key): value for key, value in kit_requests.items()},
        # «Комплектация» строки — слово лестницы этапов, как чип «КБ набрана» шапки (ручная отметка проекта — для всех КБ).
        kit_picked={
            item_index_key(item.item_index): item.kit if markers.kit_manual is None else markers.kit_picked
            for item in stage.kits
        },
        # Ручная отметка «КБ набрана» побеждает и в строке (как в чипе шапки), закрытый остаток — в подсказке.
        kit_manual=markers.kit_manual == "да",
        progress={item_index_key(item.item_index): item.progress for item in stage.kits if item.progress is not None},
    )
    return {
        "project": kitset.project, "customer": kitset.customer, **header.payload(),
        # Тот же «Дальше», что в строке списка: одна функция по лестнице этапов.
        **_next(header.next_actions(
            stage, tc_ready=markers.tc_ready, kit_picked=markers.kit_picked,
            to_send=bool(now_flow.unsent_kbs(kitset, stage, _kit_requests(request, facts))),
            **_rests(request, facts, {kitset.project: header}, {kitset.project: (stage, _blocker)}).get(kitset.project, {}),
            ships=section_allowed(principal, ("shipping", "shipping_goods"), "edit"),
        )),
        "rights": {"work": rights.work, "quality": rights.quality, "shipping": rights.shipping, "kitting": rights.kitting},
        "kbs": [row.payload() for row in rows],
    }


@router.get("/{project}/supply")
def supply(
    project: str,
    request: Request,
    _principal: Annotated[Principal, Depends(projects_view_principal)],
) -> dict:
    """`portalKitsetSupply`: что по позициям закуплено, что едет, что есть на складе (и без ГРН) и чего не хватает."""
    kitset = _kitset(request, project)
    lines, _requests = flow.project_supply(
        kitset, requests_factory(request), procurement_factory(request), fulfillment_factory(request),
        references_factory(request),
    )
    return {"project": kitset.project, "lines": [{
        "key": line.key, "art": line.article, "name": line.name, "name_source": line.name_source, "name_hint": line.name_hint,
        **_state_json(supply_state(line)),
        "kbs": list(line.kbs), "need": _number(line.need),
        "unit": line.unit,
        "free": _number(line.free), "off_book": _number(line.off_book), "ordered": _number(line.ordered),
        "kitted": _number(line.kitted),
        "short": _number(line.short),
        "grn": line.grn, "stage": line.stage, "received": line.received,
        "rows": [{"where": row.where, "status": row.status, "source_id": row.source_id} for row in line.rows],
    } for line in lines]}


def _state_json(state) -> dict[str, str]:
    """«Стадия» of a supply position: one word, its tone and the numbers behind it (`supply_state`)."""
    return {"state": state.key, "state_label": state.label, "state_tone": state.tone, "state_hint": state.hint}


class OrderMissingPayload(BaseModel):
    """Selected supply keys (article + normalized unit when ambiguous); empty means every shortage."""

    articles: list[str] = Field(default_factory=list, max_length=500)
    deadline: date | None = None
    delivery_point: str = Field(default="", max_length=512)


@router.post("/{project}/order-missing")
def order_missing(
    project: str,
    payload: OrderMissingPayload,
    request: Request,
    principal: Annotated[Principal, Depends(projects_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    today: Annotated[date, Depends(shop_today)],
) -> dict:
    """Заявки на закупку недостающего: Нужно − Свободно − Без ГРН − В закупке по каждой позиции; повтор не дублирует.
    Срок закупки раньше сегодняшнего (дата цеха) — 422 (обход 17.12, PRJ-06)."""
    if principal.permissions.get("newrequest") != "edit":
        raise HTTPException(status_code=403, detail="Раздел «Оформить заявку» вам не открыт")
    factory = requests_factory(request)
    if factory is None:
        raise HTTPException(status_code=503, detail="База заявок не настроена")
    command = flow.OrderMissingCommand(
        project=project, articles=tuple(str(item) for item in payload.articles), actor=principal.actor, now=now,
        deadline=payload.deadline, delivery_point=payload.delivery_point, today=today,
    )

    def run():
        try:
            return flow.order_missing(
                command, techcards_factory(request), factory, procurement_uow=procurement_factory(request),
                fulfillment_uow=fulfillment_factory(request), production_uow=production_factory(request),
                references_uow=references_factory(request),
            )
        except RequestValidationError as error:
            raise KitsetValidationError(str(error)) from error

    result = _run(run)
    return {"created": result.created, "skipped": result.skipped, "message": result.message}


@router.get("/{project}/track")
def track(
    project: str,
    request: Request,
    _principal: Annotated[Principal, Depends(projects_view_principal)],
) -> dict:
    """«Трек проекта» (ARCH-TRACK-3): всё, что по проекту создано в модулях, по времени; без даты — в конце.
    Только чтение через порты модулей; модуль без фабрики пропускается. Задачи арбитра — раздел «Задачи»."""
    kitset = _kitset(request, project)
    entries = track_flow.project_track(
        kitset.project, techcards=techcards_factory(request), requests=requests_factory(request),
        procurement=procurement_factory(request), receiving=receiving_factory(request),
        fulfillment=fulfillment_factory(request), production=production_factory(request),
        shipping=shipping_factory(request), tasks=operations_factory(request),
    )
    return {"project": kitset.project, "entries": [entry.payload() for entry in entries]}


class IssuePayload(BaseModel):
    deadline: date | None = None
    # The КБ the person ticked: required and non-empty, so «send everything» can never come back by accident.
    indexes: list[str] = Field(min_length=1)


@router.get("/{project}/issue")
def issue_state(
    project: str,
    request: Request,
    _principal: Annotated[Principal, Depends(projects_view_principal)],
) -> dict:
    """Before «Отправить на комплектацию»: per КБ — its live kit request (number, status) or none."""
    factory = fulfillment_factory(request)
    if factory is None:
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    kitset = _kitset(request, project)
    rows = flow.kitset_issue_state(kitset, factory)
    # A КБ снятая с заказа may be absent from the rows (the reader omits it): then there is nothing to mark.
    return {"project": kitset.project, "closed": _closed(request, kitset.project), "assemblies": [
        {**row, "excluded": _excluded_json(kitset, str(row.get("index", "")))} for row in rows
    ]}


def _closed(request: Request, project: str) -> str:
    """«Отменён» — the window warns before a kit request of a closed project; '' — the project is open."""
    canon = normalize_project_number(project)

    def read(uow) -> str:
        return project_terminal(
            next((item for item in uow.plan_projects.list() if normalize_project_number(item.project) == canon), None),
            summarize_journal(uow.plan_events.of_project(project)).get(canon),
        )

    try:
        return _read(production_factory(request), read, "")
    except Exception:  # noqa: BLE001 — a warning never keeps the window shut
        logging.exception("kitset issue %s: project status", project)
        return ""


@router.post("/{project}/issue")
def issue(
    project: str,
    payload: IssuePayload,
    request: Request,
    principal: Annotated[Principal, Depends(projects_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
) -> dict:
    """`portalIssueFromKitset`: по заявке на комплектацию на каждую сборку с составом."""
    factory = fulfillment_factory(request)
    if factory is None:
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    kitset = _kitset(request, project)
    units = flow.material_units(flow.reference_records(references_factory(request)))

    def send():
        nonlocal kitset
        if payload.deadline is not None:  # else the send is refused below and nothing is written
            kitset = reserve_flow.share_lots_for_kit(
                kitset, payload.indexes, principal.actor, now, techcards_factory(request), factory, reference_units=units)
        try:
            return flow.issue_from_kitset(
                kitset, payload.deadline, principal.actor, now, factory, references_uow=references_factory(request),
                indexes=payload.indexes,
            )
        except (flow.KbExcludedMeanwhile, flow.KitBindInterrupted) as error:
            if error.created:  # the requests made before the stop keep their ГРН reserves in order
                try:
                    problem = reserve_flow.resync_project(
                        kitset.project, principal.actor, now, techcards_factory(request), factory,
                        reference_units=flow.material_units(flow.reference_records(references_factory(request))),
                    )
                except Exception as failure:  # noqa: BLE001 — never replaces the refusal the person must read
                    logging.exception("kitset issue %s: reserve resync after a partial send", kitset.project)
                    problem = str(failure) or "ошибка пересчёта"
                if problem:
                    raise type(error)(
                        f"{str(error).rstrip('.')}; резерв не пересчитан: {problem}",
                    ) from error
            raise

    result = _run(send)
    # The kits took the КБ's ГРН reserves over; what a kit did not take goes back to the lot, never held twice.
    reserve_error = reserve_flow.resync_project(
        kitset.project, principal.actor, now, techcards_factory(request), factory,
        reference_units=flow.material_units(flow.reference_records(references_factory(request))),
    )
    return {
        "created": result.created, "skipped": result.skipped, "already": result.already, "message": result.message,
        "reserve_error": reserve_error,
    }


@router.delete("/{project}")
def delete(
    project: str,
    request: Request,
    principal: Annotated[Principal, Depends(projects_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
) -> dict:
    """`portalKitsetDelete`: проект уходит целиком во всех разделах сразу, с хвостами без движения; резервы ГРН его
    спецификации возвращаются партиям. Есть выданные ЭТК или выпуски ТД — 409 с тем, что держит и чем заменить удаление;
    ничего не удаляется, и для суперадминистратора тоже."""
    result = _run(lambda: flow.delete_kitset(
        project, principal.actor, now,
        techcards_factory(request), production_factory(request), shipping_factory(request),
        fulfillment_uow=fulfillment_factory(request), requests_uow=requests_factory(request),
        procurement_uow=procurement_factory(request),
    ))
    result["reserve_error"] = reserve_flow.release_project(
        result["project"], principal.actor, now, fulfillment_factory(request),
    )
    return {"res": result}


class MarkPayload(BaseModel):
    kb: str = Field(default="", max_length=64)
    kind: str = Field(min_length=1, max_length=16)
    value: str = Field(default="", max_length=64)
    text: str = Field(default="", max_length=5000)
    # Ручной этап назад — причина обязательна (для этапа годится и `text`).
    reason: str = Field(default="", max_length=2000)
    # Из предпросмотра: изменилось закрываемое (задания, заявки, резервы) или этапы — 409.
    preview_token: str = Field(default="", max_length=64)
    # Подтверждена отмена заданий с выполненной работой; без него такая смена — 409 со списком.
    confirm_cancel: bool = False
    # Перевод в «ОТК», хотя не всё сделано / не всё в коробках: подтверждён человеком; без него — 409 `not_ready`.
    confirm_not_ready: bool = False


class KbProgressPayload(BaseModel):
    counts: dict[str, StrictInt] = Field(min_length=1, max_length=4)
    expected_sequence: StrictInt = Field(ge=0)
    expected_run: StrictInt = Field(gt=0)


def _stage_state(request: Request, kitset: Kitset, kb: str = "", value: str = "") -> flow.ProjectStageState:
    factory = production_factory(request)
    if factory is None:
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    return flow.load_project_stage_state(
        kitset.project, production=factory, techcards=techcards_factory(request),
        fulfillment=fulfillment_factory(request), shipping=shipping_factory(request),
        item_indexes=[assembly.index for assembly in kitset.live_assemblies], kb=kb, value=value,
    )


@router.get("/{project}/status/preview")
def status_preview(
    project: str,
    request: Request,
    _principal: Annotated[Principal, Depends(projects_view_principal)],
    value: Annotated[str, Query(min_length=1, max_length=64)],
    kb: Annotated[str, Query(max_length=64)] = "",
) -> dict:
    """Что сделает ручная смена этапа (проекта или одной КБ) — до записи: по КБ «было → станет», пропущенные этапы,
    что закроется (`close`: задания цеха, заявки на комплектацию, резервы) и что останется с причиной (`keep`),
    итоги, `preview_token` для записи, нужна ли причина."""
    kitset = _kitset(request, project)
    return _run(lambda: flow.preview_project_stage(_stage_state(request, kitset, kb, value), value, kb))


@router.get("/{project}/progress/{kb}")
def kb_progress(
    project: str, kb: str, request: Request,
    _principal: Annotated[Principal, Depends(projects_view_principal)],
) -> dict:
    kitset = _kitset(request, project)
    return _run(lambda: flow.preview_project_kb_progress(_stage_state(request, kitset, kb), kb))


@router.post("/{project}/progress/{kb}")
def save_kb_progress(
    project: str, kb: str, payload: KbProgressPayload, request: Request,
    principal: Annotated[Principal, Depends(projects_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
) -> dict:
    kitset = _kitset(request, project)
    return _run(lambda: flow.save_project_kb_progress(
        _stage_state(request, kitset, kb), kb=kb, changes=payload.counts,
        expected_sequence=payload.expected_sequence, expected_run=payload.expected_run,
        actor=principal.actor, now=now, uow_factory=production_factory(request),
    ))


@router.post("/{project}/marks")
def mark(
    project: str,
    payload: MarkPayload,
    request: Request,
    principal: Annotated[Principal, Depends(projects_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
) -> dict:
    """`portalKitMark`: ручной этап КБ (через единую смену этапа) и проверка ТК — в журнал проекта."""
    if payload.kind not in {"stage", "tcReview"}:
        raise HTTPException(status_code=422, detail="Неизвестный вид отметки.")
    factory = production_factory(request)
    if factory is None:
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    kitset = _kitset(request, project)
    if payload.kind == "stage":
        change = _run(lambda: flow.change_project_stage(flow.ChangeProjectStageCommand(
            project=kitset.project, value=payload.value, kb=payload.kb, reason=payload.reason or payload.text,
            actor=principal.actor, now=now, preview_token=payload.preview_token, confirm_cancel=payload.confirm_cancel,
            confirm_not_ready=payload.confirm_not_ready,
        ), _stage_state(request, kitset, payload.kb, payload.value), factory))
        last = change.events[-1] if change.events else None
        return {
            "msg": stage_plan_message(change.plan), "change": change.payload(),
            "event": None if last is None else {"kind": last.kind, "value": last.value, "item_index": last.item_index},
        }
    event = _run(lambda: add_plan_event(AddPlanEventCommand(
        project=kitset.project, kind=payload.kind, blocker="", text=payload.text, deadline=None,
        known_projects=(kitset.project,), actor=principal.actor, now=now,
        item_index=payload.kb, value=payload.value,
    ), factory()))
    return {"msg": event.text or event.value, "event": {"kind": event.kind, "value": event.value, "item_index": event.item_index}}


class StatusPayload(BaseModel):
    action: str = Field(min_length=1, max_length=16)
    value: str = Field(default="", max_length=64)
    # action «marker»: tc_ready («ТК готова») или kit_picked («КБ набрана»), value да / нет / авто.
    field: str = Field(default="", max_length=32)
    text: str = Field(default="", max_length=5000)
    # Этап назад — причина обязательна (для этапа годится и `text`).
    reason: str = Field(default="", max_length=2000)
    # Этап — из предпросмотра: изменилось закрываемое или этапы — 409.
    preview_token: str = Field(default="", max_length=64)
    # Этап: подтверждена отмена заданий с выполненной работой; без него такая смена — 409 со списком.
    confirm_cancel: bool = False
    # Перевод в «ОТК», хотя не всё сделано / не всё в коробках: подтверждён человеком; без него — 409 `not_ready`.
    confirm_not_ready: bool = False


@router.post("/{project}/status")
def change_status(
    project: str,
    payload: StatusPayload,
    request: Request,
    principal: Annotated[Principal, Depends(projects_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
) -> dict:
    """Статус проекта в один клик: этап (поднимает отставшие КБ; назад — с причиной) / «авто» / «Отменён»,
    блокер или его снятие, отметка «ТК готова» / «КБ набрана» (action «marker», field, value да / нет / авто)."""
    factory = production_factory(request)
    if factory is None:
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    kitset = _kitset(request, project)
    stage = payload.action == flow.PROJECT_STATUS and payload.value not in PROJECT_TERMINALS
    result = _run(lambda: flow.change_project_status(flow.ChangeProjectStatusCommand(
        project=kitset.project, item_indexes=tuple(assembly.index for assembly in kitset.live_assemblies),
        action=payload.action, value=payload.value,
        text=(payload.reason or payload.text) if stage else payload.text, actor=principal.actor, now=now,
        preview_token=payload.preview_token if stage else "", field=payload.field,
        confirm_cancel=payload.confirm_cancel if stage else False,
        confirm_not_ready=payload.confirm_not_ready if stage else False,
    ), factory, techcards=techcards_factory(request), fulfillment=fulfillment_factory(request),
        shipping=shipping_factory(request)))
    if isinstance(result, flow.ProjectStageChange):
        return {"events": len(result.events), "change": result.payload(), "card": _card(request, kitset)}
    return {"events": len(result), "change": None, "card": _card(request, kitset)}


class JournalPayload(BaseModel):
    kind: str = Field(min_length=1, max_length=16)
    text: str = Field(default="", max_length=5000)
    deadline: date | None = None


@router.post("/{project}/journal")
def journal_note(
    project: str,
    payload: JournalPayload,
    request: Request,
    principal: Annotated[Principal, Depends(projects_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
) -> dict:
    """Комментарий или дедлайн в журнал проекта прямо из карточки (раньше — только нижняя панель плана)."""
    if payload.kind not in {"note", "deadline"}:
        raise HTTPException(status_code=422, detail="Неизвестный вид записи.")
    factory = production_factory(request)
    if factory is None:
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    kitset = _kitset(request, project)
    _run(lambda: add_plan_event(AddPlanEventCommand(
        project=kitset.project, kind=payload.kind, blocker="", text=payload.text, deadline=payload.deadline,
        known_projects=(kitset.project,), actor=principal.actor, now=now,
    ), factory()))
    return {"card": _card(request, kitset)}


class FolderPayload(BaseModel):
    url: str = Field(default="", max_length=4000)


@router.put("/{project}/folder")
def set_folder(
    project: str,
    payload: FolderPayload,
    request: Request,
    principal: Annotated[Principal, Depends(projects_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
) -> dict:
    """Ссылка на папку проекта: поставить, сменить или убрать (пустая строка); правка идёт в журнал проекта."""
    factory = production_factory(request)
    if factory is None:
        raise HTTPException(status_code=503, detail="База ERP не настроена")

    def save():
        url = clean_folder_url(payload.url)
        save_folder(techcards_factory(request), factory, project, url, principal.actor, now)
        return _kitset(request, project)

    return {"card": _card(request, _run(save))}


@router.post("/{project}/folder/from-calc")
def folder_from_calc(
    project: str,
    request: Request,
    principal: Annotated[Principal, Depends(projects_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
) -> dict:
    """Папка проекта — прямой родитель файла расчёта на Диске (только чтение). Заданную вручную папку не трогает."""
    factory = production_factory(request)
    if factory is None:
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    kitset = _kitset(request, project)
    if kitset.folder_url:
        return {"card": _card(request, kitset)}
    if not kitset.calc_source:
        raise HTTPException(status_code=422, detail=NO_CALC)
    try:
        reader = getattr(request.app.state, "drive_reader", None) or drive_reader_from_env()
        found = find_folder(reader, kitset.calc_source)
    except DriveError as error:
        raise HTTPException(status_code=422, detail=NO_ACCESS) from error
    except FolderError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    _run(lambda: save_folder(techcards_factory(request), factory, project, found.url, principal.actor, now, found_by_calc=True))
    return {"card": _card(request, _kitset(request, project))}


NO_FOLDER_ACCESS = "Нет доступа к папке проекта на Диске у сервисного аккаунта ERP"


@router.post("/{project}/documents/from-folder")
def documents_from_folder(
    project: str,
    request: Request,
    principal: Annotated[Principal, Depends(projects_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
) -> dict:
    """Attach PDFs from the project folder on Google Drive by the assembly decimal designation."""
    factory = production_factory(request)
    if factory is None:
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    try:
        reader = getattr(request.app.state, "drive_reader", None) or drive_reader_from_env()
        result = _run(lambda: kd_flow.pull_kd(
            project, reader, techcards_factory(request), factory, principal.actor, now,
        ))
    except DriveError as error:
        detail = NO_FOLDER_ACCESS if error.kind in ("missing", "config") else str(error)
        raise HTTPException(status_code=422, detail=detail) from error
    except FolderError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return {"card": _card(request, _kitset(request, project)), "res": asdict(result)}


class DocumentPayload(BaseModel):
    index: str = Field(min_length=1, max_length=64)
    file_name: str = Field(min_length=1, max_length=400)
    content_type: str = Field(default="", max_length=255)
    content_b64: str = Field(min_length=1)


@router.post("/{project}/documents", status_code=201)
def add_document(
    project: str,
    payload: DocumentPayload,
    request: Request,
    principal: Annotated[Principal, Depends(projects_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
) -> dict:
    """`portalKdAdd`: вложить файл к сборке — файл хранится в базе ERP, строка — в реестре КД."""
    content = _decode(payload.content_b64)
    document = _run(lambda: flow.attach_document(
        project, payload.index, payload.file_name, payload.content_type, content,
        principal.actor, now, techcards_factory(request),
    ))
    return {"res": document_json(document)}


@router.get("/{project}/documents/{document_id}")
def document(
    project: str,
    document_id: UUID,
    request: Request,
    _principal: Annotated[Principal, Depends(projects_view_principal)],
) -> Response:
    """Файл КД из базы ERP. У строки из времён Диска байтов нет — 404, карточка ведёт на архивную ссылку."""
    kitset = _kitset(request, project)
    with techcards_factory(request)() as uow:
        found = uow.kitsets.document_content(kitset.project, document_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Файл КД не найден")
    meta, content = found
    return file_response(content, meta.file_name)


@router.delete("/{project}/documents/{document_id}")
def delete_document(
    project: str,
    document_id: UUID,
    request: Request,
    principal: Annotated[Principal, Depends(projects_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
) -> dict:
    """`portalKdDelete`: отвязать вложение — строка реестра и файл уходят из ERP. Чертёж жгута так не удаляется: его
    отвязывают с возвратом (`harness_api.unlink_harness` / `restore_harness`)."""
    kitset = _kitset(request, project)
    with techcards_factory(request)() as uow:
        document = uow.kitsets.document(kitset.project, document_id)
    if document is not None and document_kind(document) != "file":
        raise HTTPException(status_code=409, detail=(
            "Чертёж жгута не удаляется: его отвязывают от позиции («Отвязать»), вернуть можно кнопкой «Вернуть»"
        ))
    deleted = _run(lambda: flow.detach_document(
        project, document_id, principal.actor, now, techcards_factory(request),
    ))
    return {"res": {"deleted": deleted}}


@router.get("/{project}/bom/{index}")
def bom(
    project: str,
    index: str,
    request: Request,
    _principal: Annotated[Principal, Depends(projects_view_principal)],
) -> dict:
    """`tcLoadBomFromKit`: состав сборки для генератора — из сохранённой карточки, с правками оператора.
    Аналог по КД → оригинал к применению (kitUseArt_): генератор ищет контакт по артикулу к применению.
    `calc_ops` — строки листа КБn расчёта (`tcCalcOps_`): длины резки и лужение сметчика. Хранятся в карточке с
    заведения / «Обновить из расчёта»; у старой карточки лист читается один раз и запоминается."""
    return _bom(request, _kitset(request, project), index)



class BomComponentPayload(BaseModel):
    type: str = Field(default="", max_length=64)
    art: str = Field(min_length=1, max_length=255)
    name: str = Field(default="", max_length=1024)
    per: str = Field(min_length=1, max_length=32)


class BomComponentRef(BaseModel):
    art: str = Field(min_length=1, max_length=255)


def _bom(request: Request, kitset: Kitset, index: str) -> dict:
    assembly = kitset.assembly(index)
    if assembly is None:
        raise HTTPException(status_code=404, detail=f"В наборе «{kitset.project}» нет сборки {index}")
    return flow.generator_bom(kitset, assembly, flow.assembly_calc_ops(
        kitset, assembly, lambda: flow.calc_sheets_reader(request.app.state), techcards_factory(request),
    ), flow.bom_names(kitset, references_factory(request), fulfillment_factory(request)),
        reference_units=flow.material_units(flow.reference_records(references_factory(request))),
    )


@router.post("/{project}/bom/{index}/components")
def add_bom_component(
    project: str,
    index: str,
    payload: BomComponentPayload,
    request: Request,
    principal: Annotated[Principal, Depends(projects_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
) -> dict:
    """Технолог добавляет комплектующее в состав КБ из генератора (владелец 21.10.2026): строка встаёт в набор проекта —
    её видят «Проекты», резерв ГРН и «Отправить на комплектацию». Ответ — обновлённый состав и `note`, если КБ уже
    отправлена на комплектацию (в живую заявку строка не попадёт)."""
    component = KitComponent(article=payload.art, type=payload.type, name=payload.name, per_unit=kit_number(payload.per))
    kitset, kitted = _run(lambda: reserve_flow.add_row(
        project, index, component, principal.actor, now, techcards_factory(request), fulfillment_factory(request),
    ))
    note = (f"{index} уже отправлена на комплектацию — в её заявку строка не попадёт: после выдачи комплекта "
            "довыдайте её («Довыдать» в заявке).") if kitted else ""
    return {"bom": _bom(request, kitset, index), "note": note}


@router.post("/{project}/bom/{index}/components/remove")
def remove_bom_component(
    project: str,
    index: str,
    payload: BomComponentRef,
    request: Request,
    principal: Annotated[Principal, Depends(projects_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
) -> dict:
    """Убрать строку, добавленную технологом (строку расчёта убирают в расчёте); её резерв ГРН снимается."""
    kitset = _run(lambda: reserve_flow.remove_row(
        project, index, payload.art, principal.actor, now, techcards_factory(request), fulfillment_factory(request),
        reference_units=flow.material_units(flow.reference_records(references_factory(request))),
    ))
    return {"bom": _bom(request, kitset, index)}

class TechcardPayload(BaseModel):
    deadline: date | None = None


@router.post("/{project}/techcards/{index}")
def open_techcard(
    project: str,
    index: str,
    payload: TechcardPayload,
    request: Request,
    principal: Annotated[Principal, Depends(projects_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
) -> dict:
    """«Генератор» сборки: карточка техкарты изделия проекта+КБ, заводится при первом открытии."""
    kitset = _kitset(request, project)
    assembly = kitset.assembly(index)
    if assembly is None:
        raise HTTPException(status_code=404, detail=f"В наборе «{kitset.project}» нет сборки {index}")
    factory = techcards_factory(request)
    with factory() as uow:
        card = uow.techcards.by_key(kitset.project, assembly.index)
    if card is None:
        card = _run(lambda: create_project_techcard(CreateProjectTechcardCommand(
            project=kitset.project, item_index=assembly.index,
            product_name=assembly.name or item_id(kitset.project, assembly.index),
            source_calculation=kitset.calc_source, deadline=payload.deadline,
            actor=principal.actor, now=now,
        ), factory()))
    return {"card_id": str(card.id)}
