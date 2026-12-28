"""ОТК «Принять партию» (владелец 07.12.2026, макет docs/design/otk-batch-accept-2026-12-07).

Одно окно на задание (КБ с заводскими номерами): все сданные в ОТК и ещё не решённые изделия принимаются одним
действием, кроме отсеянных и ждущих замера (они остаются в партии, владелец 28.12.2026); отсеянное — дефекты (СТО задания, раздел 4.13 всегда, или свой текст), где и что именно, и
решение «На доработку» / «Брак». Правило и запись — `production/qc_items.accept_batch`; паспорт — на партию принятых
(`batch_passport`): при выборке ЭТК — когда решено всё задание, при «каждое изделие» — сразу, только принятые партией.

`GET /api/production/qc/tasks/{id}/batch-accept` — окно (колонки замеров по чек-листу, изделия, дефекты СТО);
`POST` — приёмка (версия задания, отсеянные) → {accepted, rework, rejected, defect_numbers, passport}.
Маршруты добавляет `qc_items_api` на свой роутер (префикс `/api/production`).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
import re
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from app.modules.production.api import (
    _execution,
    production_read_uow_factory,
    production_uow_factory,
    techcards_uow_factory,
)
from app.modules.production.application import ConcurrentProductionUpdate
from app.modules.production.autoplan_api import references_uow_factory
from app.modules.production.qc_checklist import number_text
from app.modules.production.qc_items import (
    AcceptBatchCommand,
    ReviewDefect,
    ReviewState,
    SiftedItem,
    QcRefused,
    vswr_text,
    accept_batch,
    attempt_measurement,
    batch_block,
    batch_suggestions,
    defect_class_refusal,
    batch_candidates,
    vswr_gaps,
    vswr_witnesses,
    final_boxes,
    latest_measurements,
    measure_wait,
    missing_measurements,
    not_handed,
    task_queue,
    vswr_gaps_message,
)
from app.modules.production.traceability import SerialUnit
from app.modules.production.vswr import VswrVerdict
from app.modules.techcards.td_sto import sto_section_defects
from app.shared.clock import shop_now
from app.shared.http_auth import Principal, production_overview_principal, production_quality_principal

from .batch_passport import print_after_waiting, print_batch_when_complete
from .coax_vswr_api import _task
from .otk_sample import ETK_UNREAD_REFUSAL, OtkState, context_vswr_rule, etk_unread, vswr_requirement
from .qc_plan_api import CHECK_TITLES, ELECTRIC_SECTION, build_plan

Factory = Annotated[Callable[[], Any], Depends(production_uow_factory)]
# Окно только читает (build_plan, очередь, замеры) — без замка ресурсов производства (prod 23.11).
ReadFactory = Annotated[Callable[[], Any], Depends(production_read_uow_factory)]
Techcards = Annotated[Callable[[], Any] | None, Depends(techcards_uow_factory)]
Refs = Annotated[Callable[[], Any] | None, Depends(references_uow_factory)]
Now = Annotated[datetime, Depends(shop_now)]


def _warehouse(request: Request) -> Callable[[], Any] | None:
    """Очередь печати паспортов (склад); не настроена — приёмка без печати."""
    factory = getattr(request.app.state, "warehouse_uow_factory", None)
    return factory if callable(factory) else None


Warehouse = Annotated[Callable[[], Any] | None, Depends(_warehouse)]

# Вид проверки чек-листа — одним словом в «Контроль ОТК по ЭТК» (у размеров строка на каждый пункт ЭТК — их не перечисляем).
KIND_NAMES = {**CHECK_TITLES, "marking": "Маркировка", "insulation": "Изоляция", "passport": "Паспорт"}
COLUMNS = (("vswr", "КСВН"), ("continuity", "Прозвонка"), ("insulation", "Изоляция"))
# Частые дефекты вида изделия — быстрые кнопки окна (только те, что есть в списке задания), не больше QUICK_MAX.
QUICK_MAX = 12
QUICK_COAX = ("5.8.1", "5.8.2", "5.6.7", "5.6.1", "5.3.1", "5.3.3", "5.5.1", "5.2.3", "5.6.5", "4.1.1")
QUICK_CONTINUITY = ("4.13.1", "4.7.8", "4.9.20", "4.13.2", "4.13.3", "4.13.4", "4.3.15", "4.6.1", "4.9.19")
QUICK_OTHER = ("4.1.1", "4.3.14", "4.3.15", "4.3.5", "4.3.3", "4.6.2", "4.6.3")
BOX_MODE = "Задание ОТК принимает коробкой: «Принять партию» — для изделий с заводскими номерами"


def defect_catalogue(plan: Mapping[str, Any]) -> list[dict[str, str]]:
    """Дефекты СТО задания (`build_plan`: разделы операций ЭТК, 5.8 у коаксиальной сборки, 4.13 при прозвонке) и
    раздел 4.13 «Электроконтроль» всегда (обрыв, КЗ, ошибка схемы — у любого изделия)."""
    rows = [{"code": row["code"], "defect": row["defect"], "class": row["class"], "action": row.get("action", "")}
            for row in plan["defects"]]
    known = {row["code"] for row in rows}
    rows += [{"code": row["code"], "defect": row["defect"], "class": row["class"], "action": row["action"]}
             for row in sto_section_defects(ELECTRIC_SECTION) if row["code"] not in known]
    return rows


def default_decision(action: str) -> str:
    """Решение по умолчанию из действия СТО: «Брак, изолятор» — брак, иначе (переделать, допаять…) — доработка."""
    return "reject" if "Брак" in str(action or "") else "rework"


def _quick(coax: bool, continuity: bool, codes: set[str]) -> list[str]:
    chosen = QUICK_COAX if coax else QUICK_CONTINUITY if continuity else QUICK_OTHER
    return [code for code in chosen if code in codes][:QUICK_MAX]


def catalogue_view(catalogue: Sequence[Mapping[str, str]], quick: set[str]) -> list[dict[str, Any]]:
    """Дефекты СТО для окон выбора: решение по умолчанию и признак быстрой кнопки."""
    return [{"code": row["code"], "name": row["defect"], "class": row["class"], "action": row["action"],
             "decision": default_decision(row["action"]), "quick": row["code"] in quick} for row in catalogue]


def quick_codes(plan: Mapping[str, Any], coax: bool, continuity: bool) -> set[str]:
    return set(_quick(coax, continuity, {row["code"] for row in defect_catalogue(plan)}))


def _control_text(plan: Mapping[str, Any], context: Mapping[str, Any], otk: OtkState, checks: Sequence[Any] | None = None) -> str:
    """«КСВН ≤ 1,70 в 1–6 000 МГц — 1 из 10 · ОТК 1 шт. на партию · внешний осмотр, прозвонка»; не известно — "".
    Виды проверки — из чек-листа изделия (`checks`, тот же, что в карточке изделия, обход 21.12 Q8); нет изделий — план."""
    parts = []
    vswr = plan.get("vswr")
    if vswr is not None:
        control = context.get("control") or {}
        how = {"all": "у каждого изделия", "none": "не проверять"}.get(control.get("mode"), f"1 из {control.get('every')}")
        band = vswr.get("band_mhz")
        if vswr.get("norm_vswr_max") is not None and band and len(band) == 2 and None not in band:
            parts.append(f"КСВН ≤ {vswr_text(vswr['norm_vswr_max'])} в {number_text(band[0], 0)}–"
                         f"{number_text(band[1], 0)} МГц — {how}")
        else:
            parts.append(f"КСВН — {how}")
    if otk.sampled:
        parts.append(f"ОТК {otk.text}")
    rows = ([(check.kind, check.title) for check in checks] if checks
            else [(check["kind"], check["title"]) for check in plan.get("checks") or ()])
    others = [KIND_NAMES.get(kind, str(title)).lower() for kind, title in rows if kind != "vswr"]
    if others:
        parts.append(", ".join(dict.fromkeys(others)))
    return " · ".join(parts)


def _handed(boxes: Sequence[Any], order: Sequence[SerialUnit]) -> dict[UUID, datetime]:
    """Когда сдано изделие: места сданных коробок по порядку сдачи — изделиям очереди по порядку (`task_queue`)."""
    slots: list[datetime] = []
    for box in boxes:
        slots += [box.closed_at or box.created_at] * int(box.available)
    return {serial.id: slots[index] for index, serial in enumerate(order) if index < len(slots)}


def _missing_of(context: Mapping[str, Any]):
    """`missing_measurements` с правилом задания: КСВН — «Контроль КСВН» ЭТК (как паспорт, `vswr_requirement`),
    прозвонка/изоляция — только у изделия, которое ОТК проверяет само (`OtkState.in_sample`)."""
    otk: OtkState = context["otk"]
    required = vswr_requirement(context.get("control") if context["coax"] else None, context["document"])
    return lambda serial, checks, measurement: missing_measurements(
        checks, measurement, vswr_required=bool(required is not None and required(serial)),
        in_sample=otk.in_sample(serial.position))


def _check_value(check) -> dict[str, Any]:
    text = str(check.value or "").strip() or ("годно" if check.result == "ok" else "не годно")
    return {"text": text, "bad": check.result == "fail"}


def _prepared(task_id: UUID, now: datetime, factory, techcards, refs):
    from .qc_items_api import _checklist, items_mode

    task = _task(factory, task_id)
    plan, context = build_plan(task, now, factory, techcards, refs)
    with factory() as uow:
        serials = list(uow.serials.list_for_task(task.id))
        reviews = list(uow.qc_reviews.for_task(task.id))
        boxes = final_boxes(uow.qc_reviews.queue_boxes(task.id), task)
        measurements = list(uow.vswr.list_for_task(task.id))
    if not etk_unread(context) and not items_mode(context["document"], serials, bool(reviews)):   # (в) — по изделиям
        raise HTTPException(status_code=422, detail=BOX_MODE)
    return task, plan, context, serials, reviews, boxes, measurements, (lambda serial: _checklist(plan, context, serial))


def qc_batch_accept_view(task_id: UUID, _principal: Annotated[Principal, Depends(production_overview_principal)],
                         now: Now, factory: ReadFactory, techcards: Techcards, refs: Refs) -> dict:
    """Окно «Принять партию»: задание, контроль, сколько ещё не сдано, колонки замеров по чек-листу (КСВН, прозвонка,
    изоляция), сданные и не решённые изделия (последнее значение по колонке; негодное — `blocked` и подсказка дефекта;
    `missing` — ключи колонок, чей замер ЭТК требует от изделия, а его нет: предупреждение, не запрет) и дефекты СТО
    задания с решением по умолчанию и быстрыми кнопками."""
    task, plan, context, serials, reviews, boxes, measurements, checklist_of = _prepared(
        task_id, now, factory, techcards, refs)
    queue = task_queue(boxes, serials, reviews)
    candidates = batch_candidates(queue)
    handed = _handed(boxes, (*queue.reviewed, *queue.waiting))
    last = latest_measurements(measurements)
    catalogue = defect_catalogue(plan)
    codes = {row["code"] for row in catalogue}
    kinds: set[str] = set()
    items = []
    missing_of = _missing_of(context)
    # «Принять можно» — та же проверка, что у POST (`accept_batch`: правило свидетеля `witness_of`, 409): принимаются
    # все, кроме отсеянных автоматически (`blocked`). Экран пересчитывает «можно» сам по `items[].vswr_witness`: отказ —
    # если среди НЕ отсеянных есть изделие с `vswr_witness.passes == false`; отсев образца покрытие его группы не снимает
    # (решает замер образца). POST всё равно перепроверяет всё под замком задания.
    blocks = {serial.id: batch_block(queue.latest.get(serial.id), attempt_measurement(
        serial, queue.latest.get(serial.id), reviews, last.get(serial.id))) for serial in candidates}
    witnesses = vswr_witnesses(serials, reviews, measurements, context_vswr_rule(context).witness)
    waits = {serial.id: measure_wait(queue.latest.get(serial.id), witnesses.get(serial.id)) for serial in candidates}
    gaps = vswr_gaps([serial for serial in candidates if blocks[serial.id] is None], witnesses)
    gap_of = {gap.serial.id: gap.text for gap in gaps}
    for serial in candidates:
        latest = queue.latest.get(serial.id)
        review = latest if latest is not None and latest.state is ReviewState.OPEN else None
        checks = review.checks if review is not None else tuple(checklist_of(serial))
        kinds |= {check.kind for check in checks}
        values: dict[str, Any] = {}
        measurement = attempt_measurement(serial, latest, reviews, last.get(serial.id))
        if measurement is not None:
            values["vswr"] = {"text": vswr_text(measurement.max_vswr), "bad": measurement.outcome is VswrVerdict.FAIL}
            kinds.add("vswr")
        for check in checks if review is not None else ():
            if check.kind in ("continuity", "insulation") and check.result is not None:
                values[check.kind] = _check_value(check)
        block = blocks[serial.id]
        moment = handed.get(serial.id)
        # Отсеянное автоматически не принимается — «нет замера» у него не предупреждение.
        missing = list(missing_of(serial, checks, measurement)) if block is None else []
        kinds |= set(missing)
        items.append({
            "serial_id": str(serial.id), "number": serial.factory_number or serial.serial_number,
            "position": serial.position, "handed_at": moment.isoformat() if moment is not None else None,
            "values": values, "blocked": block.reason if block is not None else None, "missing": missing,
            # QUALITY-06/M01: почему изделие не принять по КСВН (нет своего годного замера / образец выборки не померен
            # годно или не принят); None — по КСВН принять можно. Снять с приёмки — отсеять.
            "vswr_gap": gap_of.get(serial.id),
            # «Ждёт замера» / «Ждёт подтверждения замера» / «Ждёт отметки размера» — партией не решается и остаётся в ней;
            # "" — решается сейчас.
            "waits": waits[serial.id],
            # Чей замер КСВН покрывает изделие и годен ли он: {position, number, own, outcome, passes}; None — ЭТК КСВН
            # изделия не требует и своего замера нет.
            "vswr_witness": witnesses[serial.id].as_json() if witnesses.get(serial.id) is not None else None,
            # Подсказка — только код из списка дефектов окна; кода нет в СТО задания — место без кода.
            "suggest": ({"code": block.code if block.code in codes else None, "location": block.location}
                        if block is not None and block.code is not None else None),
            # То же по каждой проверке «не годно» (КСВН, затухание, размеры…): без кода — под именем проверки.
            "suggestions": [{"code": code, "name": name, "location": place} for code, name, place in
                            (batch_suggestions(latest, measurement, codes) if block is not None else ())],
        })
    # Чек-лист первого изделия окна (или задания) — и колонки, и «Контроль ОТК по ЭТК» (как карточка изделия).
    first = min(candidates or serials, key=lambda serial: serial.position) if (candidates or serials) else None
    first_checks = tuple(checklist_of(first)) if first is not None else ()
    if not candidates:
        kinds |= {check.kind for check in first_checks}
    columns = [{"key": key, "title": title} for key, title in COLUMNS if key in kinds]
    continuity = "continuity" in kinds or any(check["kind"] == "continuity" for check in plan["checks"])
    quick = set(_quick(bool(context["coax"]), continuity, codes))
    otk: OtkState = context["otk"]
    return {
        "task": {"id": str(task.id), "number": task.number, "version": task.version, "project": task.project,
                 "kb": task.item, "name": task.name or plan["etk"]["product_name"]},
        "control_text": _control_text(plan, context, otk, first_checks),
        "not_handed": not_handed(serials, queue),
        # Текст отказа POST (409), если принять как есть (отсеяны только `blocked`); None — «Принять можно».
        "accept_refusal": ETK_UNREAD_REFUSAL if etk_unread(context) else vswr_gaps_message(gaps) if gaps else None,
        # ЭТК задания не прочитана: окно открывается, брак и доработку отсеять можно, принять — нет (POST — 409).
        "etk_unread": ETK_UNREAD_REFUSAL if etk_unread(context) else "",
        # Ждущие замера (`items[].waits`) остаются в партии: POST принимает их список (`waiting`). Старый сервер ключа не шлёт.
        "leaves_waiting": True,
        "columns": columns,
        "items": items,
        "defects": catalogue_view(catalogue, quick),
    }


class BatchDefectInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str | None = Field(default=None, max_length=200)
    name: str = Field(default="", max_length=2000)
    location: str = Field(default="", max_length=4000)


class SiftedInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    serial_id: UUID
    decision: str = Field(max_length=32)
    defects: list[BatchDefectInput] = Field(default_factory=list, max_length=100)


class BatchAcceptInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)
    sifted: list[SiftedInput] = Field(default_factory=list, max_length=5000)
    # Изделия, которые контролёр видел в окне (`items[].serial_id` из GET); другой набор — 409 «обновите окно».
    items: list[UUID] | None = Field(default=None, max_length=5000)
    # Кого окно показало ждущим замера: решения они не получают. Нет ключа — прежнее окно: без годного замера — отказ.
    waiting: list[UUID] | None = Field(default=None, max_length=5000)


def catalogued_defects(entries: Sequence[BatchDefectInput], catalogue: Mapping[str, Mapping[str, str]]) -> tuple[ReviewDefect, ...]:
    """Дефекты с кодом СТО — название и класс из СТО задания (кода нет в списке — 422); без кода — свой текст."""
    defects = []
    for position, defect in enumerate(entries, 1):
        code = str(defect.code or "").strip() or None
        if code is not None:
            row = catalogue.get(code)
            if row is None:
                raise HTTPException(status_code=422, detail=f"Дефекта {code} нет в СТО задания — выберите из списка")
            name, defect_class = row["defect"], row["class"] or None
        else:
            name, defect_class = defect.name, None
        defects.append(ReviewDefect(position=position, code=code, name=name, defect_class=defect_class,
                                    location=defect.location))
    return tuple(defects)


_STO_CODE = re.compile(r"(?<![\d.])(\d+\.\d+(?:\.\d+)+)(?![\d.])")


def box_use_as_is_refusal(inspection) -> str:
    """«Использовать как есть» брака КОРОБКИ (`quality.decide_qc_rejection`, ревью #1289 п. 7): то же правило класса,
    что у брака изделия (`qc_items.defect_class_refusal`, СТО ФРАК-001-2026 п. 5.3.7, п. 3.2). У брака коробки есть
    только текст «характер / описание»: дефекты — коды СТО в нём («4.6.16 …»), класс — из СТО; кода нет — класс не
    определён, при сомнении берётся более тяжёлый (СТО ФРАК-003-2026, разд. 5) — нельзя."""
    from app.modules.techcards.td_sto import sto_defect

    text = f"{inspection.defect_character or ''} {inspection.defect_description or ''}"
    defects = []
    for position, code in enumerate(dict.fromkeys(_STO_CODE.findall(text)), 1):
        row = sto_defect(code)
        defects.append(ReviewDefect(position=position, code=code if row else None,
                                    name=(row or {}).get("defect") or code,
                                    defect_class=(row or {}).get("class") or None, location=""))
    return defect_class_refusal(inspection.defect_number or "брак коробки", defects)


def catalogue_by_code(plan: Mapping[str, Any]) -> dict[str, dict[str, str]]:
    return {row["code"]: row for row in defect_catalogue(plan)}


def _sifted(payload: BatchAcceptInput, catalogue: Mapping[str, Mapping[str, str]]) -> tuple[SiftedItem, ...]:
    """Отсеянные с дефектами (см. `catalogued_defects`)."""
    return tuple(SiftedItem(serial_id=entry.serial_id, decision=entry.decision,
                            defects=catalogued_defects(entry.defects, catalogue)) for entry in payload.sifted)


REFUSAL_VERSION, REFUSAL_RULE = "version", "rule"


class _Coded(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def _refusal_coded(operation):
    """409 «Принять партию» с машинным кодом: устаревшее окно (`version`) или отказ по правилу (`rule`)."""
    try:
        return operation()
    except ConcurrentProductionUpdate as error:
        raise _Coded(REFUSAL_VERSION, str(error)) from error
    except QcRefused as error:   # и `VswrMissing`: ЭТК требует замер КСВН, годного нет — ничего не принято
        raise _Coded(REFUSAL_RULE, str(error)) from error


def qc_batch_accept(task_id: UUID, payload: BatchAcceptInput,
                    principal: Annotated[Principal, Depends(production_quality_principal)], now: Now,
                    factory: Factory, techcards: Techcards, refs: Refs, warehouse: Warehouse) -> dict:
    """«Принять партию»: отсеянные — «На доработку» / «Брак» с дефектами, ждущие замера (`waiting`) остаются в партии без
    решения, остальные сданные — «Годен» партией ОТК, одной транзакцией под замком задания. 409 — `detail: {code, message}`: `version` — версия задания или набор изделий окна
    изменились (окно устарело, обновить); `rule` — отказ по правилу (негодное не отсеяно, нет годного замера КСВН,
    которого требует ЭТК): окно не устарело, отсев контролёра остаётся (ревью #1289, п. 4). Отсеянное не в очереди,
    дефекта нет в СТО, нечего принимать — 422. Паспорт на партию — на принтер ОТК, если там включено «сразу» и никто не
    остался ждать (`passport: waiting` — напечатается, когда решены остальные)."""
    task, plan, context, _serials, _reviews, _boxes, _measurements, checklist_of = _prepared(
        task_id, now, factory, techcards, refs)
    sifted = _sifted(payload, catalogue_by_code(plan))
    try:
        result = _execution(lambda: _refusal_coded(lambda: accept_batch(AcceptBatchCommand(
            task_id=task.id, expected_version=payload.version, sifted=sifted, checklist_of=checklist_of,
            etk_revision=plan["etk"]["revision"], actor=principal.actor, now=now,
            expected_items=frozenset(payload.items) if payload.items is not None else None,
            waiting=frozenset(payload.waiting) if payload.waiting is not None else None,
            missing_of=_missing_of(context), vswr=context_vswr_rule(context)), factory())))
    except _Coded as error:
        raise HTTPException(status_code=409, detail={"code": error.code, "message": error.message}) from error
    passport = ""
    if result.waiting:
        passport = "waiting"   # паспорт партии сам печатается один раз — когда решены остальные
    elif not result.accepted:
        passport = "printed" if print_after_waiting(task, principal.actor, now, factory, techcards, refs, warehouse) == "printed" else ""
    else:
        otk: OtkState = context["otk"]
        status = print_batch_when_complete(task, principal.actor, now, factory, techcards, refs, warehouse,
                                           by_batch=not otk.sampled)
        passport = "printed" if status == "printed" else ""
    return {"accepted": len(result.accepted), "rework": len(result.rework), "rejected": len(result.rejected),
            "waiting": len(result.waiting), "unmeasured": len(result.unmeasured), "defect_numbers": list(result.defect_numbers), "passport": passport}
