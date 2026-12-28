"""HTTP contract for production resource planning."""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict
from datetime import date, datetime, time, timedelta
from decimal import ROUND_FLOOR, Decimal
from typing import Annotated, Literal, Mapping
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from app.modules.techcards.application import UnitOfWork as TechcardsUnitOfWork
from app.modules.techcards.etk_read import IssuedLots, _item_index, acceptance_only_change, card_views, issued_card_for_item, pinned_card, saved_harness, served_snapshot
from app.modules.techcards.project_cards import document_sketches
from app.workflows.etk_lots import IssuedKitLots
from app.workflows.project_kitset import closed_kb_keys
from app.modules.techcards.project_cards import TechcardStatus
from app.shared.clock import SHOP_TZ, shop_now
from app.shared.identity import Actor
from app.shared.stored_files import decode_upload, file_response
from app.shared.zoned_moment import ZonedMoment
from app.shared.http_auth import Principal, authenticated_principal, production_edit_principal, require_section, production_overview_principal, production_quality_principal, production_view_principal, production_view_work_principal, section_allowed, shipping_warehouse_principal

from .baseline import moment
from .application import (
    Absence,
    AssignProductionCommand,
    AssignShareCommand,
    AutoScheduleCommand,
    ConcurrentProductionUpdate,
    DatedVariant,
    LaunchProductionCommand,
    CalendarChanged,
    CalendarSnapshot,
    ReplaceProductionCalendarCommand,
    ReplaceOperatorSkillsCommand,
    SetProductionCancelledCommand,
    UnitOfWork,
    assign_production,
    assign_share,
    apply_auto_schedule,
    launch_production,
    preview_auto_schedule,
    replace_production_calendar,
    replace_operator_skills,
    set_production_cancelled,
    hand_over_production,
    issue_mark_serials,
    HandOverProductionCommand,
    CancelDeliveryCommand,
    FlowView,
    RecordDeliveryCommand,
    RefreshNormsCommand,
    RefreshQcNormCommand,
    SetTaskDoneCommand,
    UpdateFlowCommand,
    cancel_delivery,
    flow_view,
    record_delivery,
    refresh_norms,
    refresh_qc_norm,
    set_task_done,
    update_flow,
)
from .domain import (
    FLOW_MODE_NAMES, FinishBasis, FlowMode, OperationFlow, OperatorSkill, ProductionStatus, ProductionTask, ProductionValidationError, TaskDelivery,
    WorkShift,
    delivered_total, has_numbered_marks, reachable_units,
)
from .cutting import kind_name, recipe_kind
from .flow import EARLY_LIMIT, EARLY_NOTICE
from .today import home_site
from .launchable import (
    counted_cards, item_id, kb_runs, launch_facts, launch_operations, launch_route, operation_code, operation_codes, ready_cards,
    net_launched, norms_outdated, route_from_document, semifinished_steps, stage_name, tasks_of_cards,
)
from .plan import kit_stage_key
from .execution import (
    _card_versions,
    CorrectBoxCommand,
    DecideDefectCommand,
    ManualOutputCommand,
    ReturnBoxCommand,
    ReworkHandInCommand,
    CancelReworkCommand,
    ScrapReworkRestCommand,
    SessionCommand,
    StartWorkCommand,
    SubmitWorkCommand,
    cancel_work,
    correct_box,
    decide_defect,
    hand_in_rework,
    cancel_rework_hand_in,
    scrap_rework_rest,
    _CANCELLABLE_BOX,
    input_stages,
    material_operation,
    operation_quantity,
    pause_work,
    record_manual_output,
    resume_work,
    return_box,
    start_work,
    submit_and_continue,
)
from .marking_sources import serial_designation
from .workload import in_shift
from .traceability import TAKEABLE_BOX, BoxStatus, DefectDisposition, DefectRecord, InstrumentCategory, InstrumentFileKind, InstrumentKind, InstrumentStatus, MaterialInput, OverInputsRefused, ProductionBox, ProductionOutput, WorkSession
from .instrument_validity import day_text, shown_status, stored_day, validity_of
from .instrument_serials import InstrumentSerialContext, in_house_serial_number
from .norm_fact import COUNTED_SINCE, counted_window
from .worklog import SUMMARY_KEYS, WorkTimeEntry, percent, time_fact
from .resource_assignments import MachineBinding
from .resource_claims import ResourceConflict
from .quality import (
    DecideQcRejectionCommand,
    InspectBoxCommand,
    RegisterInstrumentCommand,
    UpdateInstrumentCommand,
    assign_instrument_serial,
    attach_instrument_file,
    delete_instrument_file,
    instrument_file_deletable,
    mark_reference_curve,
    next_instrument_numbers,
    update_instrument,
    MAX_INSTRUMENT_FILE_SIZE,
    decide_qc_rejection,
    inspect_box,
    register_instrument,
)


router = APIRouter(prefix="/api/production", tags=["production"])
NonnegativeDecimal = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=6)]


class LaunchPayload(BaseModel):
    # prodLaunch_: a task is launched only from an issued techcard — the route is its snapshot, never typed by hand.
    techcard_id: UUID
    quantity: int = Field(gt=0, le=1_000_000)
    fulfillment_request_id: UUID | None = None
    deadline: date | None = None
    issue_separately: bool = False


class FlowPayload(BaseModel):
    # План задания: режим передачи, передаточная партия (null — вся партия), «первые k раньше» (null — нет), команда.
    version: int = Field(ge=1)
    flow_mode: FlowMode
    transfer_batch: int | None = Field(default=None, ge=1, le=1_000_000)
    early_quantity: int | None = Field(default=None, ge=1, le=1_000_000)
    team: list[UUID] = Field(default_factory=list, max_length=50)


class DeliveryPayload(BaseModel):
    # «Сдано N шт»; null — весь остаток одним разом.
    version: int = Field(ge=1)
    quantity: int | None = Field(default=None, ge=1, le=1_000_000)


class TaskDonePayload(BaseModel):
    version: int = Field(ge=1)
    done: bool
    # «Выполнено» с недостачей: число из окна подтверждения (сколько изделий не сдано годными); нет — не подтверждали.
    confirm_short: int | None = Field(default=None, ge=1, le=1_000_000)


class ReworkHandInPayload(BaseModel):
    """«Сдать после доработки» по записи брака: версия записи из формы и сколько штук доработано."""
    version: int = Field(ge=1)
    quantity: Decimal = Field(gt=0, le=1_000_000)
    # Монтажник, чьи штуки (мастер сдаёт за него); без него — тот, кто нажал.
    operator_id: UUID | None = None


class ReworkReasonPayload(BaseModel):
    """«Отменить сдачу после доработки…» / «Списать остаток доработки…»: версия записи брака из формы и причина."""
    version: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=2000)


class MachineBindingPayload(BaseModel):
    etk_position: int = Field(ge=1, strict=True)
    machine_id: str = Field(min_length=1, max_length=128)


class AssignPayload(BaseModel):
    version: int = Field(ge=1)
    operator_ids: list[UUID] = Field(max_length=100)
    requested_start: ZonedMoment | None = None
    dry: bool = False
    machine_bindings: list[MachineBindingPayload] | None = Field(default=None, max_length=100)
    # None — старый клиент (сохраняется как раньше); False — при предупреждениях о старте не писать, а вернуть их;
    # True — мастер подтвердил (PB-PAST, PROD-05).
    confirm: bool | None = None


class SharePayload(BaseModel):
    # Экран мастера: доля операции монтажнику — штуки и момент, с которого ставить; remove — снять долю.
    version: int = Field(ge=1)
    operator_id: UUID
    quantity: int | None = Field(default=None, ge=1, le=1_000_000)
    requested_start: ZonedMoment | None = None
    remove: bool = False
    machine_bindings: list[MachineBindingPayload] | None = Field(default=None, max_length=100)


class HandOverPayload(BaseModel):
    version: int = Field(ge=1)
    site: str = Field(default="", max_length=32)


class CancelPayload(BaseModel):
    version: int = Field(ge=1)
    cancelled: bool


class AbsencePayload(BaseModel):
    operator_id: UUID
    from_date: date
    to_date: date
    kind: str = Field(min_length=1, max_length=32)


class ShiftPayload(BaseModel):
    weekdays: list[int] = Field(min_length=1, max_length=7)
    start: time
    finish: time
    breaks: list[tuple[time, time]] = Field(default_factory=list, max_length=20)
    effective_hours: Decimal = Field(gt=0, le=24, max_digits=5, decimal_places=2)


def shift_net_seconds(start: time, finish: time, breaks: Iterable[tuple[time, time]]) -> int:
    """Смена без перерывов, секунд: перерывы объединяются (пересекающиеся не вычитаются дважды) и обрезаются сменой."""
    def second(value: time) -> int:
        return value.hour * 3600 + value.minute * 60 + value.second

    begin, end = second(start), second(finish)
    merged: list[list[int]] = []
    for left, right in sorted((max(begin, second(a)), min(end, second(b))) for a, b in breaks):
        if right <= left:
            continue
        if merged and left <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], right)
        else:
            merged.append([left, right])
    return max(0, end - begin - sum(right - left for left, right in merged))


def check_effective_hours(shift: "ShiftPayload") -> None:
    """Чистое время не больше смены без перерывов: иначе «Загрузка людей» считает часы, которых в смене нет
    (проход 17.12, PROD-22)."""
    net = shift_net_seconds(shift.start, shift.finish, shift.breaks)
    if shift.effective_hours * 3600 > net:
        hours = (Decimal(net) / Decimal(3600)).quantize(Decimal("0.01")).normalize()
        text = format(hours, "f").replace(".", ",")
        raise HTTPException(status_code=422, detail=f"Чистое время не может быть больше смены без перерывов ({text} ч)")


class ExpectedShift(BaseModel):
    """Смена, как её отдал GET /calendar (часы — любой точности: это сверка, не ввод)."""
    weekdays: list[int] = Field(max_length=7)
    start: time
    finish: time
    breaks: list[tuple[time, time]] = Field(default_factory=list, max_length=20)
    effective_hours: Decimal


class ExpectedCalendar(BaseModel):
    """Что окно «Календарь цеха» видело при открытии: отсутствия мастера (без заявлений), праздники, смена."""
    holidays: list[date] = Field(max_length=500)
    absences: list[AbsencePayload] = Field(max_length=2000)
    shift: ExpectedShift | None = None


class CalendarPayload(BaseModel):
    holidays: list[date] = Field(max_length=500)
    absences: list[AbsencePayload] = Field(max_length=2000)
    shift: ShiftPayload | None = None
    # Есть — запись только если на сервере всё ещё то же (иначе 409, ничего не записано).
    expected: ExpectedCalendar | None = None


class SkillPayload(BaseModel):
    operation_code: str = Field(min_length=1, max_length=255)
    allowed: bool
    stars: int = Field(ge=0, le=5)
    coefficient: Decimal = Field(gt=0, le=100, max_digits=18, decimal_places=6)


class ReplaceSkillsPayload(BaseModel):
    skills: list[SkillPayload] = Field(max_length=5000)


class AutoSchedulePayload(BaseModel):
    version: int = Field(ge=1)
    replan: bool = False
    max_crew: int = Field(default=1, ge=1, le=3)  # prodAutoPlanModal_: бригада до 3


class ApplySchedulePayload(AutoSchedulePayload):
    machine_bindings: dict[UUID, list[MachineBindingPayload]] = Field(default_factory=dict, max_length=5000)
    transfer_batch: int = Field(gt=0, le=1_000_000)


class StartWorkPayload(BaseModel):
    # prodWorkStart_: номера входных коробок, как их ввёл оператор (через запятую или с новой строки).
    inputs: list[Annotated[str, Field(max_length=40)]] = Field(default_factory=list, max_length=100)
    materials: list["MaterialInputPayload"] = Field(default_factory=list, max_length=500)


class MaterialInputPayload(BaseModel):
    fulfillment_line_id: UUID
    quantity: Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=6)]


class SubmitWorkPayload(BaseModel):
    good_quantity: NonnegativeDecimal = Decimal("0")
    defect_quantity: NonnegativeDecimal = Decimal("0")
    defect_character: str = Field(default="", max_length=255)
    defect_description: str = Field(default="", max_length=5000)
    # «Продолжаю эту работу»: после сдачи сразу новая работа той же операции с оставшимися штуками входных коробок.
    continue_work: bool = False
    # Сдача больше, чем во взятых коробках, подтверждена в окне; без неё — отказ с тем, что в коробках сейчас.
    over_inputs: bool = False


class ManualOutputPayload(BaseModel):
    good_quantity: int = Field(gt=0, le=1_000_000)
    # Монтажник, чьи штуки; без него — запись мастера.
    operator_id: UUID | None = None
    fill_inputs: bool = False


class BoxVersionPayload(BaseModel):
    version: int = Field(ge=1)


class CorrectBoxPayload(BoxVersionPayload):
    output_id: UUID
    good_quantity: NonnegativeDecimal = Decimal("0")
    defect_quantity: NonnegativeDecimal = Decimal("0")
    defect_character: str = Field(default="", max_length=255)
    defect_description: str = Field(default="", max_length=5000)
    # Исправление вверх сверх входных коробок подтверждено (как `over_inputs` сдачи).
    over_inputs: bool = False


class ReturnBoxPayload(BoxVersionPayload):
    reason: str = Field(min_length=1, max_length=2000)


class HandoffBoxPayload(BoxVersionPayload):
    finished_good_id: UUID


class DecideDefectPayload(BoxVersionPayload):
    disposition: DefectDisposition
    act_reference: str = Field(min_length=1, max_length=2000)


class RegisterInstrumentPayload(BaseModel):
    inventory_number: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=255)
    instrument_type: str = Field(default="", max_length=255)
    verification_number: str | None = Field(default=None, min_length=1, max_length=255)
    verified_at: datetime | None = None
    verification_due: datetime | None = None

    @field_validator("verified_at", "verification_due")
    @classmethod
    def _dates_are_days(cls, value):
        return stored_day(value)

    status: InstrumentStatus = InstrumentStatus.ACTIVE
    kind: InstrumentKind = InstrumentKind.MEASURING
    parent_id: UUID | None = None
    serial_number: str = Field(default="", max_length=128)
    manufacturer: str = Field(default="", max_length=255)
    doc_designation: str = ""
    quantity: int = Field(default=1, ge=1, le=2_147_483_647, strict=True)
    storage_location: str = Field(default="", max_length=255)
    warehouse_grn: str = Field(default="", max_length=32)
    vna_app: Literal["", "S2VNA", "Arinst VL"] = ""
    article: str = Field(default="", max_length=512)
    notes: str = ""
    measurement_category: str = Field(default="", max_length=255)
    custom_fields: dict[str, str] = Field(default_factory=dict)
    category: InstrumentCategory | None = None  # не задана — по виду: средство измерений — СИ, прочее — ВО


class UpdateInstrumentPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)
    inventory_number: str | None = Field(default=None, min_length=1, max_length=128)
    name: str | None = Field(default=None, min_length=1, max_length=255)
    instrument_type: str | None = Field(default=None, max_length=255)
    verification_number: str | None = Field(default=None, min_length=1, max_length=255)
    verified_at: datetime | None = None
    verification_due: datetime | None = None

    @field_validator("verified_at", "verification_due")
    @classmethod
    def _dates_are_days(cls, value):
        return stored_day(value)

    status: InstrumentStatus | None = None
    kind: InstrumentKind | None = None
    parent_id: UUID | None = None
    serial_number: str | None = Field(default=None, max_length=128)
    manufacturer: str | None = Field(default=None, max_length=255)
    doc_designation: str | None = None
    quantity: int | None = Field(default=None, ge=1, le=2_147_483_647, strict=True)
    storage_location: str | None = Field(default=None, max_length=255)
    warehouse_grn: str | None = Field(default=None, max_length=32)
    vna_app: Literal["", "S2VNA", "Arinst VL"] | None = None
    article: str | None = Field(default=None, max_length=512)
    notes: str | None = None
    measurement_category: str | None = Field(default=None, max_length=255)
    custom_fields: dict[str, str] | None = None
    category: InstrumentCategory | None = None


class InstrumentFilePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: InstrumentFileKind
    file_name: str = Field(min_length=1, max_length=255)
    content_base64: str = Field(max_length=4 * ((MAX_INSTRUMENT_FILE_SIZE + 2) // 3))


class InspectBoxPayload(BoxVersionPayload):
    accepted: int = Field(ge=0)
    rejected: int = Field(ge=0)
    defect_character: str = Field(default="", max_length=255)
    defect_description: str = Field(default="", max_length=5000)
    instrument_ids: list[UUID] = Field(default_factory=list, max_length=100)


class DecideQcRejectionPayload(BaseModel):
    disposition: DefectDisposition
    act_reference: str = Field(min_length=1, max_length=2000)
    # Версия брака из GET /qc/rejections (`qc_pieces.pieces_version`); нет — без сверки (окно решения до шага T2).
    version: str | None = Field(default=None, min_length=1, max_length=64)


def production_uow_factory(request: Request) -> Callable[[], UnitOfWork]:
    factory = getattr(request.app.state, "production_uow_factory", None)
    if not callable(factory):
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    return factory


def production_read_uow_factory(request: Request) -> Callable[[], UnitOfWork]:
    """GET screens, and a POST that only asks (`READS_BY_POST` in tests/production/test_read_uow.py): a read-only unit of
    work without the production-resources lock, so a read never queues behind a writer (prod 23.11). configure_database wires it next to the writer; a test app that wires only the
    writer reads through it. Anything that writes, flushes or locks stays on production_uow_factory."""
    factory = getattr(request.app.state, "production_read_uow_factory", None)
    if callable(factory):
        return factory
    return production_uow_factory(request)


def techcards_uow_factory(request: Request) -> Callable[[], TechcardsUnitOfWork] | None:
    factory = getattr(request.app.state, "techcards_uow_factory", None)
    return factory if callable(factory) else None


def closed_kbs(request: Request) -> frozenset[str]:
    """КБ, уже принятые складом / упакованные / отгруженные (или из закрытого проекта): к запуску не предлагаются."""
    state = request.app.state
    techcards = getattr(state, "techcards_uow_factory", None)
    if not callable(techcards):
        return frozenset()
    production = getattr(state, "production_read_uow_factory", None)  # a pure read: no production-resources lock
    if not callable(production):
        production = getattr(state, "production_uow_factory", None)
    return closed_kb_keys(
        techcards, production if callable(production) else None,
        *(getattr(state, name, None) if callable(getattr(state, name, None)) else None for name in (
            "fulfillment_uow_factory", "shipping_uow_factory",
        )),
    )


def etk_issued_lots(request: Request) -> IssuedLots | None:
    """Lots handed to the shop for the КБ, so the fitter's ETK names the ГРН bound after it was issued."""
    factory = getattr(request.app.state, "fulfillment_uow_factory", None)
    return IssuedKitLots(factory) if callable(factory) else None


def _number(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _op_state(processed: Decimal, quantity: Decimal) -> str:
    # prodOpState_: the operation status is not stored — it is computed from output against the task quantity
    # (сетевой график: тираж × штук полуфабриката операции на одно изделие).
    if not processed:
        return "не начата"
    return "выполнена" if processed >= quantity else "в работе"


def _empty_fact() -> dict:
    return {"good": Decimal(0), "defect": Decimal(0), "ok": Decimal(0), "closed": Decimal(0)}


def _facts(uow, tasks, boxes=None, outputs=None) -> dict:
    """prodWorkFacts_ + prodWip_: per operation — good/scrap/processed and pieces in usable or waiting boxes.

    «ok» — штуки, которые можно брать дальше: сданные коробки операций без ОТК и принятые ОТК коробки последней
    операции; «closed» — ждут: коробки последней операции до ОТК, возвращённые на исправление, открытые.
    «reworked» — сдано после доработки (те же штуки из брака, «сделано» не растёт); «taken» — взято у этапов-входов по
    рёбрам расхода (вход → штук) и «defects» — записи брака операции с решением и доработанным (0263, PB-2a).
    boxes/outputs — уже прочитанные строки этих заданий (экран «Мои задания» читает только свои ПЗ)."""
    task_ids = {task.id for task in tasks}
    finals = set()
    for task in tasks:
        try:
            finals.add(task.final_operation.id)
        except ProductionValidationError:
            continue
    facts: dict[UUID, dict] = {}
    reworked: dict[UUID, Decimal] = {}
    hand_ins: dict[UUID, list] = {}  # запись брака → её сдачи после доработки (PB-2a-B2: «Отменить сдачу…»)
    for output in (outputs if outputs is not None else uow.outputs.active_for_tasks(tuple(task_ids))):
        fact = facts.setdefault(output.operation_id, _empty_fact())
        fact["good"] += output.good_quantity
        fact["defect"] += output.defect_quantity
        # Когда сдано в последний раз — «Выполнено» в «Моих заданиях» говорит, когда операция закрыта.
        if fact.get("last_at") is None or output.finished_at > fact["last_at"]:
            fact["last_at"] = output.finished_at
        again = output.good_quantity if output.rework_of_defect_id is not None else Decimal(0)
        if again:
            fact["reworked"] = fact.get("reworked", Decimal(0)) + again
            reworked[output.rework_of_defect_id] = reworked.get(output.rework_of_defect_id, Decimal(0)) + again
            hand_ins.setdefault(output.rework_of_defect_id, []).append(output)
        # Сдано каждым монтажником (годные + брак, в штуках операции) — для остатка его доли на доске мастера.
        by = fact.setdefault("by", {})
        by[output.operator_id] = by.get(output.operator_id, Decimal(0)) + output.good_quantity + output.defect_quantity - again
    consumption = getattr(uow, "consumption", None)
    for (source_id, target_id), quantity in (consumption.flows(tuple(task_ids)) if hasattr(consumption, "flows") else {}).items():
        facts.setdefault(target_id, _empty_fact()).setdefault("taken", {})[source_id] = quantity
    defects = getattr(uow, "defects", None)
    records = defects.for_tasks(tuple(task_ids)) if hasattr(defects, "for_tasks") else []
    decided = defects.dispositions([item.id for item in records]) if records else {}
    # Доработанное по записи, заменённой исправлением, — за действующую запись той же сдачи (ревью #1344).
    heads = defects.chain_heads(tuple(task_ids)) if reworked and hasattr(defects, "chain_heads") else {}
    by_head: dict[UUID, Decimal] = {}
    for defect_id, quantity in reworked.items():
        head = heads.get(defect_id, defect_id)
        by_head[head] = by_head.get(head, Decimal(0)) + quantity
    rows_of: dict[UUID, list] = {}
    for defect_id, items in hand_ins.items():
        rows_of.setdefault(heads.get(defect_id, defect_id), []).extend(items)
    # Коробка сдачи после доработки → (строка «hand_ins», решение всё ещё «Доработка»); коробка дозаполняет строку ниже.
    rework_boxes: dict[UUID, tuple[dict, bool]] = {}
    for record in records:
        done = by_head.get(record.id, Decimal(0))
        rows = []
        for output in sorted(rows_of.get(record.id, ()), key=lambda item: (item.finished_at, str(item.id))):
            row = {"output_id": str(output.id), "box_id": str(output.output_box_id), "box": "", "good": _number(output.good_quantity),
                   "operator_id": str(output.operator_id), "at": output.finished_at.isoformat(), "box_status": "",
                   "cancellable": False}
            rework_boxes[output.output_box_id] = (row, decided.get(record.id) is DefectDisposition.REWORK)
            rows.append(row)
        facts.setdefault(record.operation_id, _empty_fact()).setdefault("defects", []).append({
            "id": str(record.id), "number": record.number, "version": record.version,
            "quantity": _number(record.quantity), "status": record.status.value, "operator_id": str(record.operator_id),
            "disposition": decided[record.id].value if record.id in decided else None,
            "reworked": _number(done), "rework_left": _number(max(Decimal(0), record.quantity - done))
            if decided.get(record.id) is DefectDisposition.REWORK else "0",
            # Сдачи после доработки по записи; cancellable — подсказка экрану (коробку никто не брал и не проверял,
            # решение всё ещё «Доработка»), окончательно решает сервер при «Отменить сдачу…» (`holds`).
            "hand_ins": rows,
        })
    for box in (boxes if boxes is not None else uow.boxes.list(limit=100_000)):
        if box.id in rework_boxes:
            row, rework = rework_boxes[box.id]
            row["box"], row["box_status"] = box.code or box.number, box.status.value
            # Списанный остаток назад в доработку не вернуть — отмена только при решении «Доработка».
            row["cancellable"] = rework and box.status in _CANCELLABLE_BOX and not (box.consumed or box.reserved or box.rejected)
        if box.task_id not in task_ids or box.available <= 0:
            continue
        fact = facts.setdefault(box.operation_id, _empty_fact())
        if box.status is BoxStatus.CONFIRMED or (box.status is BoxStatus.OPERATOR_CLOSED and box.operation_id not in finals):
            fact["ok"] += box.available
        elif box.status in {BoxStatus.OPEN, BoxStatus.OPERATOR_CLOSED, BoxStatus.RETURNED}:
            # Решено агентом: у SUPPLYMAP нет «Открытой» коробки, её штуки тоже ждут.
            fact["closed"] += box.available
    return facts


def _processed(fact: dict) -> Decimal:
    """Сделано операцией: годные + брак − доработанное (сдача после доработки — те же штуки из брака)."""
    return fact["good"] + fact["defect"] - fact.get("reworked", Decimal(0))


def _open_defects(fact: dict | None) -> Decimal:
    """Брак операции, который ещё может вернуться годными: без решения или «Доработка» с недоработанным остатком
    («Списание» и «Использовать как есть» — решён)."""
    total = Decimal(0)
    for item in (fact or {}).get("defects", ()):
        if item["disposition"] in (None, DefectDisposition.REWORK.value):
            total += max(Decimal(0), Decimal(item["quantity"]) - Decimal(item["reworked"]))
    return total


def _waiting_rework(task: ProductionTask, facts: dict) -> dict[UUID, Decimal]:
    """Операция → брак выше по графу (все этапы-входы по цепочке), который ещё может вернуться после доработки."""
    by_id = {item.id: item for item in task.operations}
    result: dict[UUID, Decimal] = {}
    for operation in task.operations:
        seen: set[UUID] = set()
        stack = [edge.input_operation_id for edge in operation.inputs]
        total = Decimal(0)
        while stack:
            current = stack.pop()
            if current in seen or current not in by_id:
                continue
            seen.add(current)
            total += _open_defects(facts.get(current))
            stack.extend(edge.input_operation_id for edge in by_id[current].inputs)
        result[operation.id] = total
    return result


def _fact_result(fact: dict | None, quantity: Decimal, reachable: Decimal | None = None,
                 waiting: Decimal = Decimal(0)) -> dict:
    """Факт операции. reachable_quantity — сколько она может сделать, если брак выше по графу не вернётся
    (`domain.reachable_units`): «выполнена», когда сделано всё достижимое; lost — штуки, ушедшие в брак выше (решает
    мастер); defects — записи брака операции: решение, доработано и сколько ещё можно сдать после доработки.
    Достижимо 0, а брак выше ещё ждёт решения или доработки (`waiting`) — операция не «выполнена», а ждёт доработки
    (`waiting_rework`, ревью #1344): штуки могут вернуться, пока брак не списан."""
    fact = fact or _empty_fact()
    processed = _processed(fact)
    reach = quantity if reachable is None else min(quantity, reachable)
    starved = reach <= 0 < quantity
    return {
        "fact": {"good": _number(fact["good"]), "defect": _number(fact["defect"]), "processed": _number(processed),
                 "reworked": _number(fact.get("reworked", Decimal(0)))},
        # Время последней сдачи операции (null — сдач не было): «Выполнено» в «Моих заданиях» говорит, когда закрыто.
        "last_handed_at": fact["last_at"].isoformat() if fact.get("last_at") else None,
        "state": (_op_state(processed, quantity) if waiting > 0 else "выполнена") if starved else _op_state(processed, reach),
        "waiting_rework": _number(waiting if starved else Decimal(0)),
        "wip": {"ok": _number(fact["ok"]), "closed": _number(fact["closed"])},
        "reachable_quantity": _number(reach),
        "lost": _number(quantity - reach),
        "defects": list(fact.get("defects", ())),
    }


def _reachable(task: ProductionTask, facts: dict) -> dict[UUID, Decimal]:
    """Достижимое операций задания по фактам `_facts` (`domain.reachable_units`)."""
    flows = {
        operation.id: OperationFlow(good=fact["good"], processed=_processed(fact), available=fact["ok"] + fact["closed"])
        for operation in task.operations if (fact := facts.get(operation.id)) is not None
    }
    taken = {
        (source_id, operation.id): quantity
        for operation in task.operations
        for source_id, quantity in (facts.get(operation.id) or {}).get("taken", {}).items()
    }
    return reachable_units(task, flows, taken)


def _result(task: ProductionTask, facts: dict | None = None, delivered: int | None = None) -> dict:
    starts = [operation.planned_start for operation in task.operations if operation.planned_start]
    finishes = [operation.planned_finish for operation in task.operations if operation.planned_finish]
    positions = {operation.id: operation.position for operation in task.operations}
    stages = {operation.id: operation.stage for operation in task.operations}
    required = {operation.id: operation_quantity(task, operation) for operation in task.operations}
    reachable = _reachable(task, facts) if facts is not None and task.operations else {}
    waiting = _waiting_rework(task, facts) if facts is not None else {}
    final_id = task.final_operation.id if task.operations else None
    return {
        "id": str(task.id), "number": task.number, "version": task.version,
        "created_at": task.created_at.isoformat(), "project": task.project,
        "item": task.item, "name": task.name, "quantity": task.quantity,
        "fulfillment_request_id": str(task.fulfillment_request_id) if task.fulfillment_request_id else None,
        "deadline": task.deadline.isoformat() if task.deadline else None,
        "status": task.status.value, "launched_by": task.launched_by, "handed_to": task.handed_to,
        # Закрытие (0239): когда, кто и почему задание «Выполнено» — stages / delivery / shipment; null у незакрытого.
        "finished_at": task.finished_at.isoformat() if task.finished_at else None,
        "finished_by": task.finished_by,
        "finish_basis": task.finish_basis.value if task.finish_basis else None,
        # Закрыто с недостачей (0263): изделий тиража финальный этап не сдал годными; 0 — весь тираж (или не закрыто).
        "finished_short": task.finished_short,
        # План задания (Цель 2): техкарта и ревизия норм, режим передачи, партия, «первые k раньше», команда;
        # delivered — «Сдано N шт» площадки (без отменённых), null — не считалось в этом ответе.
        "techcard_id": str(task.techcard_id) if task.techcard_id else None,
        "techcard_revision": task.techcard_revision,
        "qc_norm_revision": task.qc_norm_revision,
        "flow_mode": task.flow_mode.value, "transfer_batch": task.transfer_batch,
        "early_quantity": task.early_quantity, "team": [str(value) for value in task.team],
        "delivered": delivered,
        "planned_start": min(starts).isoformat() if starts else None,
        "planned_finish": max(finishes).isoformat() if finishes else None,
        "assigned": sum(bool(operation.operator_ids) for operation in task.operations),
        "operations": [{
            "id": str(operation.id), "position": operation.position,
            "code": operation_code(operation.code), "stage": stage_name(operation.stage),
            "description": stage_name(operation.description),
            "seconds_per_unit": _number(operation.seconds_per_unit),
            "setup_seconds": _number(operation.setup_seconds),
            "norm_seconds": operation.norm_seconds,
            "operator_ids": [str(value) for value in operation.operator_ids],
            "planned_start": operation.planned_start.isoformat() if operation.planned_start else None,
            "planned_finish": operation.planned_finish.isoformat() if operation.planned_finish else None,
            "assigned_by": operation.assigned_by,
            # Сетевой график (ARCH-TRACK-2): блок схемы, этапы-входы (штук на одну, передаточная партия ребра;
            # null — партия задания), финальная ли операция (её выход идёт в ОТК и на склад ГП) и сколько штук
            # она сдаёт по заданию (тираж × штук её полуфабриката на изделие; в цепочке — тираж).
            "stage_key": operation.stage_key,
            "required_quantity": _number(required[operation.id]),
            "inputs": [{
                "operation_id": str(item.input_operation_id), "position": positions.get(item.input_operation_id),
                "stage": stage_name(stages.get(item.input_operation_id, "")),
                "per_unit": _number(item.per_unit),
                "transfer_batch": _number(item.transfer_batch) if item.transfer_batch is not None else None,
            } for item in operation.inputs],
            "final": operation.id == final_id,
            # Задание по ПФ (13.10): операции ЭТК этого полуфабриката по порядку; пусто — операция задания и есть
            # одна операция ЭТК (номер ЭТК = position).
            "etk_ops": [{
                "position": item.position, "code": operation_code(item.code), "stage": stage_name(item.stage),
            } for item in operation.etk_ops],
            # Доли по людям: штуки (None — вся операция бригадой), своё окно, факт «взял»/«закончил».
            "shares": [{
                "operator_id": str(share.operator_id), "quantity": share.quantity,
                "planned_start": share.planned_start.isoformat() if share.planned_start else None,
                "planned_finish": share.planned_finish.isoformat() if share.planned_finish else None,
                "started_at": share.started_at.isoformat() if share.started_at else None,
                "finished_at": share.finished_at.isoformat() if share.finished_at else None,
                # Сдано по доле (штуки операции): затянувшаяся доля держит монтажника на остаток (dispatch.overrun_window).
                **({"output": _number((facts.get(operation.id) or {}).get("by", {}).get(share.operator_id, Decimal(0)))}
                   if facts is not None else {}),
            } for share in operation.shares],
            **(_fact_result(facts.get(operation.id), required[operation.id], reachable.get(operation.id),
                            waiting.get(operation.id, Decimal(0)))
               if facts is not None else {}),
        } for operation in task.operations],
    }


def _shift_result(shift: WorkShift) -> dict:
    return {
        "weekdays": list(shift.weekdays),
        "start": shift.start.isoformat(timespec="minutes"),
        "finish": shift.finish.isoformat(timespec="minutes"),
        "breaks": [
            [start.isoformat(timespec="minutes"), finish.isoformat(timespec="minutes")]
            for start, finish in shift.breaks
        ],
        "effective_hours": str(Decimal(shift.effective_seconds) / Decimal(3600)),
    }


def _variant_result(variant: DatedVariant) -> dict:
    return {
        "transfer_batch": variant.transfer_batch,
        "first_ready": variant.first_ready.isoformat(),
        "start": variant.start.isoformat(),
        "finish": variant.finish.isoformat(),
        "idle_seconds": variant.idle_seconds,
        "warnings": list(variant.warnings),
        "outdated": variant.outdated,
        "stale_since": variant.stale_since.isoformat() if variant.stale_since else None,
        "operations": [{
            "operation_id": str(item.operation_id), "position": item.position,
            "operator_ids": [str(value) for value in item.operator_ids],
            "start": item.start.isoformat(), "finish": item.finish.isoformat(),
            "automatic": item.automatic,
        } for item in variant.operations],
    }


def _run(operation) -> dict:
    try:
        task = operation()
    except ProductionValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except ConcurrentProductionUpdate as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ResourceConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except (IntegrityError, StaleDataError) as error:
        raise HTTPException(status_code=409, detail="Конкурентное изменение: обновите данные") from error
    return {"task": _result(task)}


def _box_result(box: ProductionBox) -> dict:
    return {
        "id": str(box.id), "number": box.number, "code": box.code, "version": box.version,
        "task_id": str(box.task_id), "operation_id": str(box.operation_id),
        "item": box.item, "operation_position": box.operation_position,
        "operator_id": str(box.operator_id), "quantity": _number(box.quantity),
        "consumed": _number(box.consumed), "reserved": _number(box.reserved),
        "rejected": _number(box.rejected),
        "available": _number(box.available), "status": box.status.value,
        "created_at": box.created_at.isoformat(),
        "closed_at": box.closed_at.isoformat() if box.closed_at else None,
        "closed_by": box.closed_by, "confirmed_at": box.confirmed_at.isoformat() if box.confirmed_at else None,
        "confirmed_by": box.confirmed_by, "return_reason": box.return_reason,
    }


def _session_result(session: WorkSession) -> dict:
    return {
        "id": str(session.id), "task_id": str(session.task_id),
        "operation_id": str(session.operation_id), "operator_id": str(session.operator_id),
        "started_at": session.started_at.isoformat(), "status": session.status.value,
        "pause_started_at": session.pause_started_at.isoformat() if session.pause_started_at else None,
        "pause_seconds": session.pause_seconds,
    }


def _defect_result(defect: DefectRecord) -> dict:
    return {
        "id": str(defect.id), "number": defect.number, "version": defect.version,
        "created_at": defect.created_at.isoformat(), "output_id": str(defect.output_id),
        "source_box_id": str(defect.source_box_id), "task_id": str(defect.task_id),
        "operation_id": str(defect.operation_id), "operator_id": str(defect.operator_id),
        "quantity": _number(defect.quantity), "character": defect.character,
        "description": defect.description, "status": defect.status.value,
        "replaced_by_output_id": str(defect.replaced_by_output_id) if defect.replaced_by_output_id else None,
    }


def _output_result(output: ProductionOutput) -> dict:
    return {
        "id": str(output.id), "good_quantity": _number(output.good_quantity),
        "defect_quantity": _number(output.defect_quantity),
        "finished_at": output.finished_at.isoformat(),
        "correction_of_id": str(output.correction_of_id) if output.correction_of_id else None,
        "rework_of_defect_id": str(output.rework_of_defect_id) if output.rework_of_defect_id else None,
    }


def _execution(operation):
    try:
        return operation()
    except OverInputsRefused as error:
        # Разобранный отказ (как `kitset_api` `already`): окна узнают его по коду; текст — в `message`.
        raise HTTPException(status_code=422, detail={
            "code": error.code, "message": str(error),
            "available": _number(error.available), "requested": _number(error.requested),
        }) from error
    except ProductionValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except ConcurrentProductionUpdate as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ResourceConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except (IntegrityError, StaleDataError) as error:
        raise HTTPException(status_code=409, detail="Конкурентное изменение: обновите данные") from error


@router.get("/tasks")
def tasks(
    _principal: Annotated[Principal, Depends(production_overview_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    after: UUID | None = None,
    task: UUID | None = None,
) -> dict:
    with uow_factory() as uow:
        if after is not None and uow.production.get(after) is None:
            raise HTTPException(status_code=404, detail="Курсор задания не найден")
        if task is not None:
            selected = uow.production.get(task)
            if selected is None:
                raise HTTPException(status_code=404, detail="Задание не найдено")
            rows = [selected]
        else:
            rows = list(uow.production.list(limit + 1, after))
        page = rows[:limit]
        facts = _facts(uow, page)
        totals = uow.deliveries.totals(task.id for task in page) if hasattr(uow, "deliveries") else {}
    return {
        "tasks": [_result(task, facts, totals.get(task.id, 0)) for task in page],
        "next_cursor": str(page[-1].id) if len(rows) > limit else None,
    }


@router.get("/tasks/{task_id}/operations/{operation_id}/resources")
def operation_resources(
    task_id: UUID,
    operation_id: UUID,
    _principal: Annotated[Principal, Depends(production_overview_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
    operator_ids: Annotated[list[UUID] | None, Query(max_length=100)] = None,
) -> dict:
    with uow_factory() as uow:
        task = uow.production.get(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Задание не найдено")
        try:
            task.operation(operation_id)
        except (KeyError, ProductionValidationError) as error:
            raise HTTPException(status_code=404, detail="Операция не найдена") from error
        resources = getattr(uow, "resources", None)
        if resources is None:
            return {"enabled": False, "blocked_reason": "Общий учёт оборудования ещё не подключён"}
        return resources.describe(task, operation_id, operator_ids)


@router.get("/traceability")
def traceability(
    q: Annotated[str, Query(min_length=1, max_length=128)],
    _principal: Annotated[Principal, Depends(production_overview_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
) -> dict:
    with uow_factory() as uow:
        nodes, edges = uow.genealogy.search(q)
    return {
        "nodes": [{
            "key": item.key, "kind": item.kind,
            "label": item.label, "details": item.details,
        } for item in nodes],
        "edges": [{
            "source": item.source, "target": item.target,
            "quantity": _number(item.quantity), "relation": item.relation,
        } for item in edges],
    }


def _viewed_operator(uow: UnitOfWork, principal: Principal, operator_id: UUID | None) -> UUID:
    """Чьи задания показываем. Без operator_id — свои. Чужие (вид сотрудника, только чтение) — тому, кто видит
    «Ресурсное планирование»; мастер площадки — только монтажников своей площадки, полный доступ — любых."""
    if operator_id is None or operator_id == principal.actor.id:
        return principal.actor.id
    if not section_allowed(principal, ("production",), "view"):
        raise HTTPException(status_code=403, detail="Смотреть задания другого сотрудника может только планировщик.")
    target = uow.operators.get(operator_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Сотрудник не найден")
    viewer = uow.operators.get(principal.actor.id)
    if not principal.full_access and viewer is not None and viewer.site and target.site != viewer.site:
        raise HTTPException(status_code=403, detail="Задания сотрудника другой площадки недоступны.")
    return operator_id


def _may_act_for(principal: Principal, viewer, target) -> bool:
    """Работать за сотрудника (владелец, 12.10.2026: «мне нужен полный функционал от неё»): полный доступ — за любого,
    мастер (правка «Ресурсного планирования») — за монтажника своей площадки; без площадки у мастера — за любого."""
    if principal.full_access:
        return True
    if not section_allowed(principal, ("production",), "edit"):
        return False
    return viewer is None or not viewer.site or target.site == viewer.site


def _performer(uow_factory: Callable[[], UnitOfWork], principal: Principal, on_behalf_of: UUID | None) -> Actor | None:
    """За кого нажата кнопка «Заданий». Правку «Заданий» уже проверил гейт маршрута (production_view_work_principal);
    без on_behalf_of (или себя) — сам. За другого — сверх гейта право `_may_act_for`, проверенное здесь, а не на
    экране; возвращает исполнителя."""
    if on_behalf_of is None or on_behalf_of == principal.actor.id:
        return None
    with uow_factory() as uow:
        target = uow.operators.get(on_behalf_of)
        viewer = uow.operators.get(principal.actor.id)
    if target is None or not target.active:
        raise HTTPException(status_code=404, detail="Сотрудник не найден")
    if not _may_act_for(principal, viewer, target):
        raise HTTPException(status_code=403, detail="Работать за сотрудника может мастер его площадки или администратор.")
    return Actor(id=target.id, name=target.name, department=target.department)


def _replay_key(value: str | None) -> str | None:
    key = str(value or "").strip()
    if len(key) > 128:
        raise HTTPException(status_code=422, detail="Ключ повтора длиннее 128 символов")
    return key or None


def _time_result(entry: WorkTimeEntry) -> dict:
    return {
        "id": str(entry.id), "session_id": str(entry.session_id), "sequence": entry.sequence,
        "event": entry.event.value, "occurred_at": entry.occurred_at.isoformat(),
        "task_id": str(entry.task_id), "operation_id": str(entry.operation_id),
        "operator_id": str(entry.operator_id), "operator_name": entry.operator_name,
        "actor_id": str(entry.actor_id), "actor_name": entry.actor_name, "on_behalf": entry.on_behalf,
        "project": entry.project, "item": entry.item, "task_number": entry.task_number,
        "operation_code": entry.operation_code, "stage": entry.stage, "position": entry.position,
        "seconds_per_unit": _number(entry.seconds_per_unit), "setup_seconds": _number(entry.setup_seconds),
        "planned_norm_seconds": entry.planned_norm_seconds,
        "good_quantity": _number(entry.good_quantity) if entry.good_quantity is not None else None,
        "defect_quantity": _number(entry.defect_quantity) if entry.defect_quantity is not None else None,
        "running_seconds": entry.running_seconds, "earned_norm_seconds": entry.earned_norm_seconds,
    }


def _period(date_from: date, date_to: date) -> tuple[datetime, datetime]:
    """Дни периода по времени цеха включительно: [00:00 первого дня, 00:00 дня после последнего)."""
    if date_to < date_from:
        raise HTTPException(status_code=422, detail="Конец периода раньше начала")
    if (date_to - date_from).days > 731:
        raise HTTPException(status_code=422, detail="Период не длиннее двух лет")
    return (
        datetime.combine(date_from, time(0), tzinfo=SHOP_TZ),
        datetime.combine(date_to + timedelta(days=1), time(0), tzinfo=SHOP_TZ),
    )


_MY_TASK_LIMIT = 300


def _input_losses(task: ProductionTask, operation, rows: dict[str, dict]) -> str:
    """«3 шт ушли в брак на этапе 1 — решает мастер»: брак (без доработанного) на выполненных этапах выше по графу, из-за
    которого операция сделает меньше нужного (`lost`, обход 08.12, myops-01). Пусто — потерь нет."""
    lost = Decimal((rows.get(str(operation.id)) or {}).get("lost") or 0)
    if lost <= 0:
        return ""
    by_id = {item.id: item for item in task.operations}
    seen: set = set()
    stack = [edge.input_operation_id for edge in operation.inputs]
    stages: list[tuple[int, Decimal]] = []
    while stack:
        current = stack.pop()
        if current in seen or current not in by_id:
            continue
        seen.add(current)
        fact = (rows.get(str(current)) or {}).get("fact") or {}
        defect = Decimal(fact.get("defect") or 0) - Decimal(fact.get("reworked") or 0)
        if defect > 0 and (rows.get(str(current)) or {}).get("state") == "выполнена":
            stages.append((by_id[current].position, defect))
        stack.extend(edge.input_operation_id for edge in by_id[current].inputs)
    if not stages:
        return ""
    stages.sort()
    if len(stages) == 1:
        return f"{_number(lost)} шт ушли в брак на этапе {stages[0][0]} — решает мастер"
    where = ", ".join(f"{position} ({_number(defect)} шт)" for position, defect in stages)
    return f"{_number(lost)} шт ушли в брак на этапах {where} — решает мастер"


def _readiness(task: ProductionTask, operation, boxes, state: str, progress: dict[str, dict] | None = None,
               group_names: dict[UUID, str] | None = None) -> dict:
    """Готовность входов операции для карточки монтажника: можно ли начинать и какие сданные коробки
    этого ПЗ можно взять. Коробки другого ПЗ сюда не попадают.

    progress — строки операций задания из `_result` по id (сдано и сколько сдать). Готово — `available`: сколько штук
    этой операции дают коробки входов (у сборки — по самому бедному входу). Ждёт — с какого этапа и сколько тот сдал
    из нужного (владелец, 16.10: «ждёт: … не сдан» должно говорить, сколько не хватает). Нужное входа — его
    достижимое (`reachable_quantity`): закрытый с браком этап больше не сдаст; `losses` — «3 шт ушли в брак на этапе 1 —
    решает мастер», только при потере (обход 08.12, myops-01).

    group_names — название группы резки («Резка кабеля · РЗ-0001») по id операции-члена: вход, который делается в группе,
    называется в ожидании группой, как в очереди монтажника, а не «этапом» (проход 17.12, MYOPS-15); ПФ — «ПФ N «…»»."""
    rows = progress or {}
    losses = _input_losses(task, operation, rows)
    extra = {"losses": losses} if losses else {}
    if state == "выполнена":
        return {"state": "done", "text": "выполнена" + (f" — {losses}" if losses else ""), "boxes": [], **extra}
    if not operation.inputs:
        return {"state": "ready", "text": "можно начинать", "boxes": []}
    by_id = {item.id: item for item in task.operations}
    ready: list[dict] = []
    missing = []
    pieces: list[Decimal] = []
    for edge in operation.inputs:
        source = by_id.get(edge.input_operation_id)
        position = source.position if source else 0
        found = [box for box in boxes if box.operation_id == edge.input_operation_id and box.status in TAKEABLE_BOX and box.available > 0]
        if found:
            ready.extend({
                "id": str(box.id), "number": box.number, "code": box.code, "quantity": _number(box.available),
                "operation_position": box.operation_position,
                "stage": (stage_name(source.stage) if source else "") or f"этап {position}",
            } for box in sorted(found, key=lambda item: (item.created_at, item.number or "")))
            per_unit = edge.per_unit if edge.per_unit > 0 else Decimal(1)
            pieces.append((sum((box.available for box in found), Decimal(0)) / per_unit).to_integral_value(rounding=ROUND_FLOOR))
        else:
            missing.append((edge, source, position))
    if not missing:
        return {"state": "assembly" if len(operation.inputs) > 1 else "ready",
                "text": "готово к сборке" if len(operation.inputs) > 1 else "можно начинать", "boxes": ready,
                "available": _number(min(pieces)), **extra}
    edge, source, position = missing[0]
    label = (stage_name(source.stage) if source else "") or f"этап {position}"
    group = (group_names or {}).get(edge.input_operation_id)
    where = f"группу «{group}»" if group else f"ПФ {position} «{label}»" if position else label
    # Сданные коробки входа берутся сразу (подтверждения мастера больше нет); ждать можно только коробку,
    # которую монтажник ещё исправляет. Состояние «waiting_master» — прежнее имя в API.
    at_master = any(
        box.operation_id == edge.input_operation_id and box.available > 0
        and box.status in {BoxStatus.OPEN, BoxStatus.RETURNED}
        for box in boxes
    )
    row = rows.get(str(edge.input_operation_id)) or {}
    handed = Decimal(row.get("fact", {}).get("good") or 0)
    need = Decimal(row.get("reachable_quantity") or row.get("required_quantity") or 0)
    if at_master:
        text = f"ждёт {where} — коробку исправляют"
    elif need and handed < need:
        text = f"ждёт {where}: сдано {_number(handed)} из {_number(need)}"
        if handed > 0:
            text += f", не хватает {_number(need - handed)} шт"
    elif need:
        # Этап-вход сдал всё, но его коробки уже взяли в работу (напарник по операции).
        text = f"ждёт {where}: всё сданное уже взято в работу"
    else:
        text = f"ждёт {where}: не сдан"
    waiting = Decimal((rows.get(str(operation.id)) or {}).get("waiting_rework") or 0)
    if waiting > 0:
        # Всё сданное входом ушло в брак, а брак ещё может вернуться (ревью #1344): ждём доработку, а не этап.
        text = f"ждёт доработки: {_number(waiting)} шт"
        extra["waiting_rework"] = _number(waiting)
    if losses:
        text += f" · {losses}"
    return {
        "state": "waiting_master" if at_master else "waiting_stage",
        "text": text,
        "boxes": ready,
        "source_position": position or None,
        "handed": _number(handed),
        "need": _number(need),
        **extra,
    }


def _remaining(task: ProductionTask, operation, viewed: UUID, outputs, result: dict) -> str:
    """Сколько штук осталось сдать этому монтажнику: своя доля минус его сдача; без доли — остаток операции. Не больше
    достижимого операцией: брак выше по графу не придёт (обход 08.12, myops-01 — «Осталось: 3 шт» у выполненной)."""
    reachable = Decimal(result.get("reachable_quantity") or result["required_quantity"])
    left = max(Decimal(0), reachable - Decimal(result["fact"]["processed"]))
    share = operation.share_of(viewed)
    if share is not None and share.quantity is not None:
        mine = sum((
            item.good_quantity + item.defect_quantity - (item.good_quantity if item.rework_of_defect_id else Decimal(0))
            for item in outputs if item.operation_id == operation.id and item.operator_id == viewed
        ), Decimal(0))
        return _number(min(left, max(Decimal(0), Decimal(share.quantity) - mine)))
    return _number(left)


@router.get("/my")
def my_operations(
    principal: Annotated[Principal, Depends(production_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
    techcards_factory: Annotated[Callable[[], TechcardsUnitOfWork] | None, Depends(techcards_uow_factory)],
    operator_id: UUID | None = None,
) -> dict:
    with uow_factory() as uow:
        viewed = _viewed_operator(uow, principal, operator_id)
        # Только ПЗ этого монтажника (запрос по операторам операций), коробки и выпуск — только этих ПЗ.
        mine = [task for task in uow.production.for_operator(viewed, limit=_MY_TASK_LIMIT) if task.status.value != "Отменено"]
        mine_ids = {task.id for task in mine}
        # Коробки всех своих ПЗ одним запросом (не запрос на задание — прод 23.11), свежие первыми, как прежде.
        boxes = sorted(uow.boxes.for_tasks(tuple(mine_ids)), key=lambda box: (box.created_at, str(box.id)), reverse=True)
        outputs = list(uow.outputs.active_for_tasks(tuple(mine_ids)))
        facts = _facts(uow, mine, boxes, outputs)
        names = {item.id: item.name for item in uow.operators.list()}
        # «Факт / норма» сданного: сдачи исполнителя из журнала времени по его операциям.
        own_operations = tuple(operation.id for task in mine for operation in task.operations if viewed in operation.operator_ids)
        logged: dict[UUID, list[WorkTimeEntry]] = {}
        for entry in uow.work_log.entries(operator_id=viewed, operation_ids=own_operations):
            logged.setdefault(entry.operation_id, []).append(entry)
        # Версии карточек ЭТК, записанные на первом «Начать» операции.
        started_cards = uow.work.card_versions(own_operations)
        # Свои задания — сам; чужие — работает ли за него смотрящий (иначе экран остаётся только просмотром).
        # Действия идут через гейт правки «Заданий» (production_view_work_principal) — без неё только просмотр.
        can_act = section_allowed(principal, ("myops",), "edit") and (viewed == principal.actor.id or _may_act_for(
            principal, uow.operators.get(principal.actor.id), uow.operators.get(viewed),
        ))
        from .cutting_application import check_access, describe_group
        cutting_groups = []
        group_names: dict[UUID, str] = {}
        for group in uow.cutting.list(task_ids=mine_ids):
            members = uow.cutting.members(group.id)
            group_title = f"{kind_name(recipe_kind(group.recipe), group.recipe_version)} · {group.number}"
            group_names.update({m.operation_id: group_title for m in members})
            authorized = {str(m.operation_id) for m in members if m.task_id in mine_ids and viewed in
                          uow.production.get(m.task_id).operation(m.operation_id).operator_ids}
            if not authorized:
                continue
            try:
                check_access(group, uow, principal.actor)
            except PermissionError:
                continue
            view = describe_group(group, uow)
            view["rows"] = [row for row in view["rows"] if row["membership_state"] == "active" and row["operation_id"] in authorized]
            view["partial_view"] = len(authorized) != len(members)
            view["norm_seconds"] = sum(row["norm_seconds"] for row in view["rows"])
            starts = [row["planned_start"] for row in view["rows"] if row["planned_start"]]
            finishes = [row["planned_finish"] for row in view["rows"] if row["planned_finish"]]
            view["planned_start"] = min(starts) if starts else None
            view["planned_finish"] = max(finishes) if finishes else None
            cutting_groups.append(view)
    mark_stale_etk(cutting_groups, techcards_factory)
    boxes_by_task: dict[UUID, list[ProductionBox]] = {}
    for box in boxes:
        boxes_by_task.setdefault(box.task_id, []).append(box)
    etk_cards = _issued_etk_cards(techcards_factory, [
        (task.project, task.item) for task in mine if any(viewed in item.operator_ids for item in task.operations)
    ])
    etk_views = {key: view for key, (_card, view) in etk_cards.items()}
    operations = []
    for task in mine:
        result = _result(task, facts)
        kits = _pinned_kits(task, etk_cards.get((task.project, task.item), (None, None))[0])
        rows = result["operations"]
        for index, operation in enumerate(task.operations):
            if viewed in operation.operator_ids:
                # prodMyOps_: напарники по операции и первый ли это этап (вход без коробок). Сетевой график:
                # без коробок начинается любая операция без входов (начало ветки), в цепочке — только этап 1.
                share = operation.share_of(viewed)
                operations.append({**result, "operations": [{
                    **result["operations"][index],
                    # Своя доля монтажника: у раздробленной операции своё окно и свои штуки.
                    "my_share": next(item for item in result["operations"][index]["shares"] if item["operator_id"] == str(share.operator_id)) if share else None,
                    "first": not operation.inputs,
                    "mates": [names.get(item, str(item)) for item in operation.operator_ids if item != viewed],
                    "readiness": _readiness(
                        task, operation, boxes_by_task.get(task.id, ()), result["operations"][index]["state"],
                        {row["id"]: row for row in result["operations"]}, group_names,
                    ),
                    "remaining": _remaining(task, operation, viewed, outputs, result["operations"][index]),
                    # От кого получить и кому сдать: ПФ-источники и ПФ-потребители этой операции в том же задании.
                    "neighbours": _neighbours(task, operation, rows, names, kits),
                    **_kit_field(operation, kits),
                    "time_fact": _time_fact_result(logged.get(operation.id, ())),
                    # «по шаблону от 17.10» / «правлена в ТК» по операциям ЭТК этого ПФ: как сейчас и как на начале.
                    "etk_cards": {
                        "live": _card_versions(etk_views.get((task.project, task.item)), operation.etk_positions),
                        "started": started_cards.get(operation.id),
                    },
                }]})
    operations.sort(key=lambda item: (
        (item["operations"][0]["my_share"] or {}).get("planned_start") or item["operations"][0]["planned_start"] or "9999",
        item["number"], item["operations"][0]["position"],
    ))
    grouped_ids = {row["operation_id"] for group in cutting_groups for row in group["rows"] if row["membership_state"] == "active"}
    return {"tasks": [item for item in operations if item["operations"][0]["id"] not in grouped_ids],
            "cutting_groups": cutting_groups, "can_act": can_act}


def _time_fact_result(entries) -> dict | None:
    fact = time_fact(entries)
    if fact is None:
        return None
    return {"actual_seconds": fact.actual_seconds, "norm_seconds": fact.norm_seconds, "percent": fact.percent, "finishes": fact.finishes}


@router.get("/tasks/{task_id}/operations/{operation_id}/inputs")
def available_inputs(
    task_id: UUID,
    operation_id: UUID,
    principal: Annotated[Principal, Depends(production_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
    operator_id: UUID | None = None,
) -> dict:
    with uow_factory() as uow:
        # Работа за сотрудника: входы его операции — тому, кто видит его задания.
        viewed = _viewed_operator(uow, principal, operator_id)
        task = uow.production.get(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Задание не найдено")
        try:
            operation = task.operation(operation_id)
        except ProductionValidationError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        if viewed not in operation.operator_ids:
            raise HTTPException(status_code=403, detail="Операция не назначена сотруднику")
        # Сетевой график: коробки всех этапов-входов операции (у сборки — каждой ветки), не только предыдущего номера.
        sources = {item.input_operation_id for item in operation.inputs}
        rows = [box for box in uow.boxes.list(task_id=task_id) if (
            box.item == task.item
            and box.operation_id in sources
            and box.status in TAKEABLE_BOX
            and box.available > 0
        )]
        materials = []
        if operation.id == material_operation(task).id and task.fulfillment_request_id is not None:
            materials = [source for source in uow.materials.list_sources(task.fulfillment_request_id) if source.available > 0]
    return {
        "boxes": [_box_result(box) for box in rows],
        "materials": [{
            "fulfillment_line_id": str(item.fulfillment_line_id),
            "article": item.article, "name": item.name, "unit": item.unit,
            "grn": item.grn, "package": item.package,
            "issued": _number(item.issued), "consumed": _number(item.consumed),
            "reserved": _number(item.reserved), "available": _number(item.available),
        } for item in materials],
    }



def _issued_etk_cards(
    techcards_factory: Callable[[], TechcardsUnitOfWork] | None, items: list[tuple[str, str]],
) -> dict[tuple[str, str], tuple]:
    """Выданные ЭТК позиций (проект, изделие): (карта, вид с живыми карточками операций) — одно чтение шаблонов на все."""
    keys = list(dict.fromkeys(items))
    if techcards_factory is None or not keys:
        return {}
    with techcards_factory() as techcards:
        cards = {key: issued_card_for_item(techcards, *key) for key in keys}
        found = [(key, card) for key, card in cards.items() if card is not None]
        views = card_views(techcards, [card for _, card in found]) if found else []
    return {key: (card, view) for (key, card), view in zip(found, views)}


def _issued_etk_views(
    techcards_factory: Callable[[], TechcardsUnitOfWork] | None, items: list[tuple[str, str]],
) -> dict[tuple[str, str], dict]:
    """Выданные ЭТК позиций (проект, изделие) с живыми карточками операций."""
    return {key: view for key, (_card, view) in _issued_etk_cards(techcards_factory, items).items()}


def _pinned_kits(task: ProductionTask, card) -> dict[str, bool] | None:
    """Блок схемы → комплект ли он (`block.kit is True`, как читает запуск в `launchable._route_blocks`) по документу
    той ревизии карты, к которой закреплено задание. Известно точно, только когда уже прочитанная текущая выданная
    карта и есть эта ревизия; задание без ревизии или по старой ревизии — None (старый документ не читаем: это запрос
    на карту; признак не угадываем)."""
    if card is None or task.techcard_revision is None or task.techcard_id != card.id or card.revision != task.techcard_revision:
        return None
    route = (card.document or {}).get("route") if isinstance(card.document, dict) else None
    blocks = route.get("blocks") if isinstance(route, dict) else None
    if not isinstance(blocks, list):
        return None
    # Блок без ключа пропускаем: его флаг не должен лечь под «» и достаться операциям без stage_key (ревью #1456).
    return {key: block.get("kit") is True for block in blocks
            if isinstance(block, dict) and (key := str(block.get("key") or "").strip())}


def _kit_field(operation, kits: dict[str, bool] | None) -> dict:
    """`{"kit": bool}`, когда блок операции найден в схеме закреплённой ревизии; иначе поля нет."""
    key = str(operation.stage_key or "").strip()
    return {"kit": kits[key]} if key and kits is not None and key in kits else {}


def _short_name(name: str) -> str:
    """«Смирнова Елена Петровна» → «Смирнова Е.» (как `shortName` в pfProgress.ts); одно слово — как есть."""
    words = str(name or "").split()
    if not words:
        return ""
    return f"{words[0]} {words[1][0].upper()}." if len(words) > 1 else words[0]


def _neighbour_state(state: str, processed: Decimal, *, assigned: bool, started: bool) -> str:
    """done / in_work / waiting / unassigned — как блоки хода на схеме (pfProgress): выполнена; что-то сдано или кто-то
    взял; назначен, но не начат; никого нет."""
    if state == "выполнена":
        return "done"
    if state == "в работе" or processed > 0 or started:
        return "in_work"
    return "waiting" if assigned else "unassigned"


def _neighbours(task: ProductionTask, operation, rows: list[dict], names: dict, kits: dict[str, bool] | None) -> dict:
    """ПФ-источники (входы операции) и ПФ-потребители (операции, чей вход — она) того же задания: номер (номер ПФ =
    позиция операции задания по ПФ = место блока в route.blocks), ключ блока, название, состояние, сделано / нужно и
    короткие фамилии назначенных. Ни id людей, ни других операций задания. Всё — из уже прочитанного задания."""
    row_of = {row["id"]: row for row in rows}

    def item(neighbour) -> dict:
        row = row_of[str(neighbour.id)]
        # Только действующие сотрудники (`names` — активные): назначенный, но выключенный — не «назначен» (ревью #1456).
        assigned = list(dict.fromkeys([*neighbour.operator_ids, *(share.operator_id for share in neighbour.shares)]))
        people = [_short_name(names[person]) for person in assigned if names.get(person)]
        processed = Decimal(row.get("fact", {}).get("processed") or 0)
        required = Decimal(row["required_quantity"])
        state = _neighbour_state(row.get("state") or "", processed, assigned=bool(people),
                                 started=any(share.started_at for share in neighbour.shares))
        return {
            "number": neighbour.position, "key": neighbour.stage_key, "name": stage_name(neighbour.stage),
            # Сделано — сданное на деле, и у выполненной: она бывает выполнена по достижимому после списания брака выше.
            "state": state, "done": _number(min(processed, required)),
            "required": _number(required),
            "people": people,
            **_kit_field(neighbour, kits),
        }

    sources = {edge.input_operation_id for edge in operation.inputs}
    consumers = {other.id for other in task.operations if any(edge.input_operation_id == operation.id for edge in other.inputs)}
    ordered = sorted(task.operations, key=lambda other: other.position)
    return {"sources": [item(other) for other in ordered if other.id in sources],
            "consumers": [item(other) for other in ordered if other.id in consumers]}


def _start_card_versions(
    task_id: UUID, operation_id: UUID, uow_factory: Callable[[], UnitOfWork],
    techcards_factory: Callable[[], TechcardsUnitOfWork] | None,
) -> tuple[dict, ...] | None:
    """Версии карточек ЭТК для первого «Начать» операции; уже записаны или ЭТК не прочитать — None (нечего писать)."""
    if techcards_factory is None:
        return None
    with uow_factory() as uow:
        task = uow.production.get(task_id)
        operation = next((item for item in task.operations if item.id == operation_id), None) if task else None
        if operation is None or uow.work.card_versions((operation_id,)):
            return None
        member = uow.cutting.for_operation(operation_id)
        if member and member.row_snapshot.get("document"):
            return tuple(_card_versions({"document": member.row_snapshot["document"]}, operation.etk_positions))
    view = _issued_etk_views(techcards_factory, [(task.project, task.item)]).get((task.project, task.item))
    return tuple(_card_versions(view, operation.etk_positions))


def cutting_current_cards(group_id, uow_factory, techcards_factory):
    if techcards_factory is None:
        raise HTTPException(503, "База техкарт не настроена")
    with uow_factory() as uow:
        tasks = [uow.production.get(m.task_id) for m in uow.cutting.members(group_id)]
    with techcards_factory() as techcards:
        result = {}
        for task in tasks:
            card = issued_card_for_item(techcards, task.project, task.item)
            if card is not None:
                result[task.id] = (card.document, card.version)
        return result


def cutting_refresh_cards(group_id, uow_factory, techcards_factory):
    """Current issued ETK per active member task: (card id, revision, document, card version, norms) or an error text.
    norms None — a reissued ETK changed the PF composition: `refresh_group_etk` rebuilds that task in place."""
    if techcards_factory is None:
        raise HTTPException(503, "База техкарт не настроена")
    with uow_factory() as uow:
        tasks = [uow.production.get(m.task_id) for m in uow.cutting.members(group_id)]
    result = {}
    with techcards_factory() as techcards:
        for task in tasks:
            card = issued_card_for_item(techcards, task.project, task.item)
            if card is None or card.status is not TechcardStatus.ISSUED or not card.document:
                result[task.id] = "нет выданной ЭТК"
                continue
            try:
                steps = semifinished_steps(launch_route(card.document).steps)
                fresh = {step.position: [(item.position, item.code) for item in step.etk_ops] for step in steps}
                own = {op.position: [(item.position, item.code) for item in op.etk_ops] for op in task.operations}
                if fresh != own:
                    if card.revision != task.techcard_revision:
                        result[task.id] = (card.id, card.revision, card.document, card.version, None)
                        continue
                    raise ProductionValidationError("состав ПФ или коды операций в новой ЭТК изменились")
            except ProductionValidationError as error:
                result[task.id] = str(error)
                continue
            norms = {step.position: (step.code, step.seconds_per_unit, step.setup_seconds) for step in steps}
            result[task.id] = (card.id, card.revision, card.document, card.version, norms)
    return result


def mark_stale_etk(views, techcards_factory):
    """`etk_stale` on open group views: some active member is pinned to an older revision than the issued ETK."""
    if techcards_factory is None:
        return views
    open_views = [view for view in views if view.get("state") == "open"]
    for view in views:
        view["etk_stale"] = False
    projects = {row["project"] for view in open_views for row in view["rows"] if row["membership_state"] == "active"}
    if not projects:
        return views
    revisions: dict[tuple[str, str], int] = {}
    with techcards_factory() as techcards:
        # One read per project instead of one per row: issued cards by exact project and КБ index.
        for project in projects:
            for card in techcards.techcards.for_project(project):
                if card.project == project and card.status is TechcardStatus.ISSUED:
                    revisions[(project, card.item_index)] = card.revision
    for view in open_views:
        for row in view["rows"]:
            if row["membership_state"] != "active":
                continue
            index = _item_index(row["project"], row["item"])
            revision = next((revisions[key] for key in ((row["project"], index), (row["project"], index.upper()))
                             if key in revisions), None)
            if revision is not None and revision != row.get("techcard_revision"):
                view["etk_stale"] = True
                break
    return views


def _check_cutting_start(operation_id, uow_factory, techcards_factory):
    with uow_factory() as uow:
        member = uow.cutting.for_operation(operation_id)
        if not member:
            return
        group = uow.cutting.get(member.group_id)
        if group.state == "frozen":
            return  # Work continues against the immutable issued document, even after another ETK is issued.
        members = uow.cutting.members(group.id)
        expected = {m.task_id: m.row_snapshot.get("validated_card_version") for m in members}
        # A row behind its re-pinned task waits for «Обновить из ЭТК» (the card version alone is not enough).
        behind = any(uow.production.get(m.task_id).techcard_revision != m.row_snapshot.get("techcard_revision")
                     for m in members)
        group_id = group.id
    if behind:
        raise HTTPException(409, "ЭТК группы изменилась — нажмите «Обновить из ЭТК»")
    current = cutting_current_cards(group_id, uow_factory, techcards_factory)
    if any(identifier not in current or version != current[identifier][1] for identifier, version in expected.items()):
        raise HTTPException(409, "ЭТК группы изменилась — требуется повторная проверка группы резки")


def _etk_task_access(task_id: UUID, operation_id: UUID, principal: Principal, uow_factory: Callable[[], UnitOfWork]):
    """Задание и операция для ЭТК: монтажнику — своя операция, планировщику — любая."""
    with uow_factory() as uow:
        task = uow.production.get(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Задание не найдено")
        try:
            operation = task.operation(operation_id)
        except ProductionValidationError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        if principal.actor.id not in operation.operator_ids and not section_allowed(principal, ("production",), "view"):
            raise HTTPException(status_code=403, detail="Операция не назначена сотруднику")
    return task, operation


@router.get("/my/tasks/{task_id}/operations/{operation_id}/etk")
def operation_etk(
    task_id: UUID,
    operation_id: UUID,
    principal: Annotated[Principal, Depends(production_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
    techcards_factory: Annotated[Callable[[], TechcardsUnitOfWork] | None, Depends(techcards_uow_factory)],
    issued_lots: Annotated[IssuedLots | None, Depends(etk_issued_lots)],
    now: Annotated[datetime, Depends(shop_now)],
) -> dict:
    """ЭТК операции для монтажника без доступа к разделу техкарт: только выданная карта проекта и КБ этого ПЗ
    и операция, на которой её открыть. Монтажнику — своя операция, планировщику — любая."""
    task, operation = _etk_task_access(task_id, operation_id, principal, uow_factory)
    if techcards_factory is None:
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    with techcards_factory() as techcards:
        card = issued_card_for_item(techcards, task.project, task.item)
        if card is not None:
            shown, revision = pinned_card(techcards, card, task.techcard_revision)
            result = card_views(techcards, [shown], issued=issued_lots,
                                frozen=shown is not card)[0]
        else:
            result = revision = None
    if result is None:
        raise HTTPException(status_code=404, detail="Нет выданной ЭТК по этой позиции")
    with uow_factory() as uow:
        member = uow.cutting.for_operation(operation_id)
        if member and member.row_snapshot.get("document"):
            result = {**result, "document": served_snapshot(member.row_snapshot["document"], result.get("manual_operation_keys") or ())}
    # position — операция ЭТК, на которой открыть карту (у ПФ — его первая); positions — все операции ЭТК этой
    # операции задания по порядку ПФ (без ПФ — одна).
    positions = list(operation.etk_positions)
    # serial — номера изделий задания для «№ изделия» в надписях меток (сквозь задания позиции, mark_serial_range);
    # null — задание отменено без работы, его номера освобождены. Выданные с надписями «№ изделия» — след работы.
    # provisional — заводские номера ещё не выданы печатью этикетки (0222): диапазон может сдвинуться до печати.
    try:
        designation = serial_designation(result.get("document"), task)
    except ValueError:
        designation = None  # противоречивая ЭТК: экран открывается, печать откажет с причиной
    serial, provisional = issue_mark_serials(task, has_numbered_marks(result.get("document")), principal.actor, now,
                                             uow_factory(), designation)
    return {"card": result, "revision": revision, "focus": {
        "position": positions[0], "positions": positions, "code": operation_code(operation.code),
    }, "serial": {"first": serial[0], "last": serial[1], "task": task.number, "provisional": provisional}
        if serial else None}


@router.get("/my/tasks/{task_id}/harness")
def task_harness(
    task_id: UUID,
    principal: Annotated[Principal, Depends(production_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
    techcards_factory: Annotated[Callable[[], TechcardsUnitOfWork] | None, Depends(techcards_uow_factory)],
) -> dict:
    """Сохранённый чертёж жгута позиции задания — только чтение, без истории версий; раздел «Проекты» монтажнику не
    нужен. Монтажнику — задание, где он назначен на любую операцию; мастеру с правом «Производство» — любое."""
    with uow_factory() as uow:
        task = uow.production.get(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Задание не найдено")
        mine = any(principal.actor.id in operation.operator_ids for operation in task.operations)
        if not mine and not section_allowed(principal, ("production",), "view"):
            raise HTTPException(status_code=403, detail="Задание не назначено сотруднику")
        project, item = task.project, task.item
    if techcards_factory is None:
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    with techcards_factory() as techcards:
        return saved_harness(techcards, project, item)


@router.get("/my/tasks/{task_id}/operations/{operation_id}/etk/sketches")
def operation_etk_sketches(
    task_id: UUID,
    operation_id: UUID,
    principal: Annotated[Principal, Depends(production_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
    techcards_factory: Annotated[Callable[[], TechcardsUnitOfWork] | None, Depends(techcards_uow_factory)],
) -> dict:
    """Эскизы выданной ЭТК этого задания: тот же доступ, что у самой ЭТК; раздел техкарт монтажнику не нужен."""
    task, _ = _etk_task_access(task_id, operation_id, principal, uow_factory)
    if techcards_factory is None:
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    with techcards_factory() as techcards:
        card = issued_card_for_item(techcards, task.project, task.item)
        if card is None:
            raise HTTPException(status_code=404, detail="Нет выданной ЭТК по этой позиции")
        shown, _ = pinned_card(techcards, card, task.techcard_revision)
        sketches = document_sketches(techcards.techcards.sketches(card.id), card.document, shown.document)
    return {"items": [{
        "operation_key": sketch.operation_key, "file_name": sketch.file_name, "size": sketch.size,
        "uploaded_by": sketch.uploaded_by, "uploaded_at": sketch.uploaded_at.isoformat(),
    } for sketch in sketches]}


@router.get("/my/tasks/{task_id}/operations/{operation_id}/etk/sketches/{operation_key:path}")
def operation_etk_sketch(
    task_id: UUID,
    operation_id: UUID,
    operation_key: str,
    principal: Annotated[Principal, Depends(production_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
    techcards_factory: Annotated[Callable[[], TechcardsUnitOfWork] | None, Depends(techcards_uow_factory)],
) -> Response:
    """Картинка эскиза: только из выданной ЭТК этого задания, ключ ищется среди её эскизов."""
    task, _ = _etk_task_access(task_id, operation_id, principal, uow_factory)
    if techcards_factory is None:
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    with techcards_factory() as techcards:
        card = issued_card_for_item(techcards, task.project, task.item)
        found = None
        if card is not None:
            shown, _ = pinned_card(techcards, card, task.techcard_revision)
            sketches = document_sketches(techcards.techcards.sketches(card.id), card.document, shown.document)
            if operation_key in {sketch.operation_key for sketch in sketches}:
                found = techcards.techcards.sketch_content(card.id, operation_key)
    if found is None:
        raise HTTPException(status_code=404, detail="Эскиз не найден")
    sketch, content = found
    return file_response(content, sketch.file_name)


def _input_limit(uow, session: WorkSession) -> str | None:
    """Сколько штук выхода можно сдать из взятых входных коробок: по каждому входу остаток штук ÷ штук на одну
    (как take_inputs), берём наименьшее. Нет входных коробок (первая операция) — None."""
    taken = list(uow.work.inputs(session.id))
    task = uow.production.get(session.task_id)
    if not taken or task is None:
        return None
    operation = next((item for item in task.operations if item.id == session.operation_id), None)
    if operation is None:
        return None
    boxes = [box for box in (uow.boxes.get(item.box_id) for item in taken) if box is not None]
    limits = []
    for stage in input_stages(task, operation):
        have = sum((box.available for box in boxes if box.operation_position == stage.position), Decimal(0))
        limits.append(have / stage.per_unit)
    return _number(min(limits)) if limits else None


@router.get("/my/execution")
def my_execution(
    principal: Annotated[Principal, Depends(production_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
    now: Annotated[datetime, Depends(shop_now)],
    operator_id: UUID | None = None,
) -> dict:
    with uow_factory() as uow:
        viewed = _viewed_operator(uow, principal, operator_id)
        current = uow.work.current(viewed)
        cutting_work = uow.cutting.for_session(current.id) if current else None
        cutting_group_id = str(cutting_work.group_id) if cutting_work else None
        boxes = uow.boxes.list(operator_id=viewed)
        limit = _input_limit(uow, current) if current else None
        # Полоса «Сейчас» (редизайн 10.12): из каких коробок взята работа — код, который написан на коробке.
        taken = [box for item in uow.work.inputs(current.id) if (box := uow.boxes.get(item.box_id)) is not None] if current else []
        # «Продолжаю эту работу» включено по умолчанию, только если до конца смены исполнителя по календарю цеха не
        # меньше 30 минут (автопаузы по концу смены нет — оставленная идущей работа копила бы время до утра).
        on_shift = False
        if current:
            day = (now.astimezone(SHOP_TZ) if now.tzinfo is not None else now).date()
            on_shift = in_shift(now, uow.calendar.shift(), frozenset({day}) if uow.calendar.holiday_on(day) else frozenset(),
                                [(day, day)] if uow.calendar.absent_on(viewed, day) else [], margin=timedelta(minutes=30))
    return {
        "session": {**_session_result(current), "input_limit": limit, "input_boxes": [box.code or box.number for box in taken], "in_shift": on_shift,
                    "cutting_group_id": cutting_group_id} if current else None,
        "boxes": [_box_result(box) for box in boxes],
    }


@router.get("/boxes")
def boxes(
    _principal: Annotated[Principal, Depends(production_overview_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
    task_id: UUID | None = None,
    q: str = "",
) -> dict:
    """Коробки; q — поиск по коду с коробки (без учёта точек и пробелов) или по номеру. `kb_shipped` — задание коробки уехало
    с завода (`shipped_task_ids`): такую коробку «Очередь ОТК» не показывает."""
    with uow_factory() as uow:
        rows = uow.boxes.search(q) if q.strip() else uow.boxes.list(task_id=task_id)
        if q.strip() and task_id is not None:
            rows = [box for box in rows if box.task_id == task_id]
        tasks = [task for task in (uow.production.get(task_id) for task_id in {box.task_id for box in rows}) if task is not None]
        shipped = shipped_task_ids(uow, tasks)
        result = [{**_box_result(box), "qc_inspected": uow.qc.by_box(box.id) is not None,
                   "kb_shipped": box.task_id in shipped} for box in rows]
    return {"boxes": result}


def shipped_task_ids(uow: UnitOfWork, tasks, covered: dict[str, set[UUID] | None] | None = None) -> set[UUID]:
    """Задания, уехавшие с завода: КБ отгружена целиком (по ГП отгружено `sent` — отправки «Отгружена»/«Закрыта», в т. ч.
    «Отгрузить без данных» и до ERP — не меньше заказанного, заказ известен) и отгруженного хватило на это задание.
    Строка ГП одна на «проект + КБ», а заданий у КБ бывает несколько: `sent` раздаётся им по очереди сдачи в ОТК
    (`_covered_by_shipment`), и задания, на которые его не хватило, остаются в очереди ОТК и в замерах. Известный предел (так
    было и раньше): в `sent` входят и штуки не из заданий — отгруженное до ERP, переданное из запаса, принятое без задания;
    они тоже занимают место, и лежащее здесь задание может считаться уехавшим. Запуск задания `ordered` не меняет (его пишет
    карточка проекта и ручная строка ГП). Владелец 18.11: отгруженное не висит в очереди ОТК и в замерах КСВН. ГП и задания
    читаются по запросу на проект (задания — только где есть отгруженная КБ). `covered` — раздача по КБ, уже посчитанная в
    этом запросе (доска считает её дважды): КБ → уехавшие задания, None — КБ целиком не отгружена; дополняется здесь."""
    covered = {} if covered is None else covered
    goods_by_project: dict[str, dict] = {}
    tasks_by_project: dict[str, list] = {}
    shipped: set[UUID] = set()
    for task in tasks:
        key = kit_stage_key(task.project, task.item)
        if key not in covered:
            canon = kit_stage_key(task.project, "")
            if canon not in goods_by_project:
                goods_by_project[canon] = {kit_stage_key(good.project, good.item_index): good for good in uow.goods.for_project(task.project)}
            good = goods_by_project[canon].get(key)
            if good is None or not (good.ordered > 0 and good.sent >= good.ordered):
                covered[key] = None
            else:
                if canon not in tasks_by_project:
                    tasks_by_project[canon] = uow.production.for_project(task.project)
                covered[key] = _covered_by_shipment(uow, [other for other in tasks_by_project[canon]
                                                          if other.status is not ProductionStatus.CANCELLED
                                                          and kit_stage_key(other.project, other.item) == key], good.sent)
        # Отменённое задание штук не берёт и, как раньше, уезжает вместе с КБ.
        if covered[key] is not None and (task.status is ProductionStatus.CANCELLED or task.id in covered[key]):
            shipped.add(task.id)
    return shipped


def _covered_by_shipment(uow: UnitOfWork, tasks, sent: Decimal) -> set[UUID]:
    """Какие из заданий одной КБ целиком помещаются в отгруженные `sent` штук: по очереди — кто раньше сдал коробку
    финальной операции (без коробок — кто раньше «Выполнено», а закрытое самой отгрузкой — по запуску; не сдавшие ничего —
    последними, по запуску); первое не поместившееся и все после него не уехали. Тираж «Выполнено» с подтверждённой
    недостачей — без неё, списанное ОТК — тоже без него, как у запуска (`launch_facts`): списанная штука не уезжает, вместо
    неё уехала замена."""
    lost: Mapping[UUID, int] = {}

    def run(task) -> int:
        return net_launched([task], lost, 0)

    if sum(run(task) for task in tasks) <= sent:
        return {task.id for task in tasks}   # обычный случай: порядок не нужен, коробки и брак не читаются
    lost = launch_facts(uow, tasks).lost
    if sum(run(task) for task in tasks) <= sent:
        return {task.id for task in tasks}

    def turn(task):
        final = task.final_operation.id
        handed = min((moment(box.closed_at or box.created_at) for box in uow.boxes.list(task_id=task.id)
                      if box.operation_id == final and box.status not in (BoxStatus.OPEN, BoxStatus.RETURNED)), default=None)
        if handed is None and task.finished_at is not None:
            # Закрытое самой отгрузкой: `finished_at` — момент отгрузки, а не сдачи, он поставил бы задание после лежащего здесь.
            handed = moment(task.created_at if task.finish_basis == FinishBasis.SHIPMENT else task.finished_at)
        return handed is None, handed or moment(task.created_at), moment(task.created_at), str(task.id)

    left, fits = sent, set()
    for task in sorted(tasks, key=turn):
        left -= run(task)
        if left < 0:
            break
        fits.add(task.id)
    return fits


@router.get("/finished-goods-ready")
def finished_goods_ready(
    _principal: Annotated[Principal, Depends(shipping_warehouse_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
) -> dict:
    with uow_factory() as uow:
        tasks = {task.id: task for task in uow.production.list(limit=10_000)}
        rows = []
        for box in uow.boxes.list(limit=10_000):
            task = tasks.get(box.task_id)
            if task is None or box.status is not BoxStatus.CONFIRMED:
                continue
            if box.operation_id != task.final_operation.id:
                continue
            if uow.qc.by_box(box.id) is None:
                continue
            rows.append({**_box_result(box), "project": task.project, "task_item": task.item})
    return {"boxes": rows}


# «Задания»: start / pause / resume / cancel / submit / correct. Свои — по правке «Заданий»; за сотрудника
# (on_behalf_of) — по праву `_may_act_for`: исполнитель — он (факт, коробки, время), нажавший — в журналах.
# Idempotency-Key: тот же ключ второй раз отдаёт уже записанное, не делая действие дважды.
@router.post("/tasks/{task_id}/operations/{operation_id}/work/start")
def start_execution(
    task_id: UUID,
    operation_id: UUID,
    payload: StartWorkPayload,
    principal: Annotated[Principal, Depends(production_view_work_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
    techcards_factory: Annotated[Callable[[], TechcardsUnitOfWork] | None, Depends(techcards_uow_factory)],
    on_behalf_of: UUID | None = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict:
    performer = _performer(uow_factory, principal, on_behalf_of)
    _check_cutting_start(operation_id, uow_factory, techcards_factory)
    card_versions = _start_card_versions(task_id, operation_id, uow_factory, techcards_factory)
    notes: list[str] = []
    session = _execution(lambda: start_work(StartWorkCommand(
        task_id=task_id, operation_id=operation_id,
        box_numbers=tuple(payload.inputs),
        actor=principal.actor, now=now,
        materials=tuple(MaterialInput(item.fulfillment_line_id, item.quantity) for item in payload.materials),
        performer=performer, idempotency_key=_replay_key(idempotency_key), card_versions=card_versions,
    ), uow_factory(), notes))
    # warnings — закончен простой исполнителя (простой и работа не идут одновременно).
    return {"session": _session_result(session), "warnings": notes}


def _session_command(session_id: UUID, principal: Principal, now: datetime, uow_factory, on_behalf_of: UUID | None, idempotency_key: str | None) -> SessionCommand:
    return SessionCommand(
        session_id, principal.actor, now,
        performer=_performer(uow_factory, principal, on_behalf_of), idempotency_key=_replay_key(idempotency_key),
    )


@router.post("/work/{session_id}/pause")
def pause_execution(session_id: UUID, principal: Annotated[Principal, Depends(production_view_work_principal)], now: Annotated[datetime, Depends(shop_now)], uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)], on_behalf_of: UUID | None = None, idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None) -> dict:
    command = _session_command(session_id, principal, now, uow_factory, on_behalf_of, idempotency_key)
    session = _execution(lambda: pause_work(command, uow_factory()))
    return {"session": _session_result(session)}


@router.post("/work/{session_id}/resume")
def resume_execution(session_id: UUID, principal: Annotated[Principal, Depends(production_view_work_principal)], now: Annotated[datetime, Depends(shop_now)], uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)], on_behalf_of: UUID | None = None, idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None) -> dict:
    command = _session_command(session_id, principal, now, uow_factory, on_behalf_of, idempotency_key)
    session = _execution(lambda: resume_work(command, uow_factory()))
    return {"session": _session_result(session)}


@router.post("/work/{session_id}/cancel")
def cancel_execution(session_id: UUID, principal: Annotated[Principal, Depends(production_view_work_principal)], now: Annotated[datetime, Depends(shop_now)], uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)], on_behalf_of: UUID | None = None, idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None) -> dict:
    command = _session_command(session_id, principal, now, uow_factory, on_behalf_of, idempotency_key)
    session = _execution(lambda: cancel_work(command, uow_factory()))
    return {"session": _session_result(session)}


@router.post("/work/{session_id}/submit")
def submit_execution(session_id: UUID, payload: SubmitWorkPayload, principal: Annotated[Principal, Depends(production_view_work_principal)], now: Annotated[datetime, Depends(shop_now)], uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)], techcards_factory: Annotated[Callable[[], TechcardsUnitOfWork] | None, Depends(techcards_uow_factory)] = None, on_behalf_of: UUID | None = None, idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None) -> dict:
    from app.workflows.otk_sample import full_box_closer

    performer = _performer(uow_factory, principal, on_behalf_of)
    session, box, output, defect, continued = _execution(lambda: submit_and_continue(SubmitWorkCommand(
        session_id=session_id, actor=principal.actor, now=now,
        good_quantity=payload.good_quantity, defect_quantity=payload.defect_quantity,
        defect_character=payload.defect_character,
        defect_description=payload.defect_description, continue_work=payload.continue_work,
        over_inputs=payload.over_inputs, performer=performer, idempotency_key=_replay_key(idempotency_key),
        close_full_boxes=full_box_closer(techcards_factory),
    ), uow_factory()))
    return {
        "session": _session_result(session), "box": _box_result(box),
        "output_id": str(output.id), "defect": _defect_result(defect) if defect else None,
        "continued": _session_result(continued) if continued is not None else None,
    }


@router.post("/tasks/{task_id}/operations/{operation_id}/manual-output")
def manual_output(
    task_id: UUID,
    operation_id: UUID,
    payload: ManualOutputPayload,
    principal: Annotated[Principal, Depends(production_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
    techcards_factory: Annotated[Callable[[], TechcardsUnitOfWork] | None, Depends(techcards_uow_factory)],
) -> dict:
    """Ввод готовых мастером: штуки этапа, сделанные мимо терминала, и «отбить готовыми» пропущенные входы."""
    from app.workflows.otk_sample import full_box_closer

    performer = _performer(uow_factory, principal, payload.operator_id)
    if payload.operator_id is not None and performer is None:
        performer = principal.actor
    moved: list[str] = []
    box, output, filled, closed = _execution(lambda: record_manual_output(ManualOutputCommand(
        task_id=task_id, operation_id=operation_id, good_quantity=Decimal(payload.good_quantity),
        actor=principal.actor, now=now, performer=performer, fill_inputs=payload.fill_inputs,
        close_full_boxes=full_box_closer(techcards_factory),
    ), uow_factory(), moved))
    warnings = [f"Записано {_number(box.quantity)} шт на этап {box.operation_position}, коробка {box.code or box.number}."]
    if filled:
        warnings.append("Отбиты готовыми: " + ", ".join(
            f"этап {item.operation_position} — {_number(item.quantity)} шт" for item in sorted(filled, key=lambda item: item.operation_position)
        ) + ".")
    if closed:
        warnings.append("Снята открытая работа: " + ", ".join(closed) + ".")
    warnings.extend(line for line in moved if line not in warnings)
    return {"box": _box_result(box), "output_id": str(output.id), "filled": [_box_result(item) for item in filled], "warnings": warnings}


@router.get("/work-time")
def work_time_log(
    _principal: Annotated[Principal, Depends(production_overview_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
    date_from: date,
    date_to: date,
    operator_id: UUID | None = None,
) -> dict:
    """Журнал рабочего времени за дни периода (по времени цеха): каждое начало / пауза / продолжение / сдача / отмена."""
    since, until = _period(date_from, date_to)
    with uow_factory() as uow:
        rows = uow.work_log.entries(since=since, until=until, operator_id=operator_id)
    return {"entries": [_time_result(item) for item in rows]}


@router.get("/work-time/summary")
def work_time_summary(
    _principal: Annotated[Principal, Depends(production_overview_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
    date_from: date,
    date_to: date,
    by: str = "operation_code",
) -> dict:
    """Сводка «факт / норма» сдач за период: по коду операции, исполнителю или проекту. Экрана пока нет (владелец,
    12.10.2026: данные копятся, сводка — через пару месяцев)."""
    if by not in SUMMARY_KEYS:
        raise HTTPException(status_code=422, detail="Сводка группируется по коду операции, исполнителю или проекту")
    since, until = _period(date_from, date_to)
    window = counted_window(since, until)
    rows = []
    if window is not None:
        with uow_factory() as uow:
            rows = uow.work_log.summary(by, since=window[0], until=window[1])
    return {"by": by, "date_from": date_from.isoformat(), "date_to": date_to.isoformat(), "counted_since": COUNTED_SINCE, "rows": [{
        "key": str(row["key"]), "label": row["label"], "finishes": int(row["finishes"]),
        "quantity": _number(Decimal(row["quantity"])), "actual_seconds": int(row["actual_seconds"]),
        "norm_seconds": int(row["norm_seconds"]), "percent": percent(int(row["actual_seconds"]), int(row["norm_seconds"])),
    } for row in rows]}


@router.get("/boxes/{box_id}/outputs")
def box_outputs(
    box_id: UUID,
    _principal: Annotated[Principal, Depends(production_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
) -> dict:
    with uow_factory() as uow:
        rows = uow.outputs.active_for_box(box_id)
    return {"outputs": [_output_result(item) for item in rows]}


@router.post("/boxes/{box_id}/correct")
def correct_execution_box(box_id: UUID, payload: CorrectBoxPayload, principal: Annotated[Principal, Depends(production_view_work_principal)], now: Annotated[datetime, Depends(shop_now)], uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)], techcards_factory: Annotated[Callable[[], TechcardsUnitOfWork] | None, Depends(techcards_uow_factory)], on_behalf_of: UUID | None = None) -> dict:
    from app.workflows.otk_sample import full_box_closer

    performer = _performer(uow_factory, principal, on_behalf_of)
    box, output, defect = _execution(lambda: correct_box(CorrectBoxCommand(
        box_id=box_id, expected_version=payload.version, actor=principal.actor, now=now, performer=performer,
        output_id=payload.output_id, good_quantity=payload.good_quantity,
        defect_quantity=payload.defect_quantity,
        defect_character=payload.defect_character,
        defect_description=payload.defect_description, over_inputs=payload.over_inputs,
        close_full_boxes=full_box_closer(techcards_factory),
    ), uow_factory()))
    return {
        "box": _box_result(box), "output": _output_result(output),
        "defect": _defect_result(defect) if defect else None,
    }


# Подтверждения мастером нет (владелец, 13.10.2026: «ОТК подтверждает и все»): маршрута /confirm больше нет,
# «Вернуть…» — действие очереди ОТК, по правке «ОТК».
@router.post("/boxes/{box_id}/return")
def return_execution_box(box_id: UUID, payload: ReturnBoxPayload, principal: Annotated[Principal, Depends(production_quality_principal)], now: Annotated[datetime, Depends(shop_now)], uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)], techcards_factory: Annotated[Callable[[], TechcardsUnitOfWork] | None, Depends(techcards_uow_factory)]) -> dict:
    from app.workflows.otk_sample import etk_unread_why

    box = _execution(lambda: return_box(ReturnBoxCommand(
        box_id=box_id, expected_version=payload.version, actor=principal.actor,
        now=now, reason=payload.reason, etk_unread=etk_unread_why(techcards_factory),
    ), uow_factory()))
    return {"box": _box_result(box)}


@router.post("/boxes/{box_id}/handoff", deprecated=True)
def handoff_execution_box(box_id: UUID, payload: HandoffBoxPayload, principal: Annotated[Principal, Depends(shipping_warehouse_principal)]) -> dict:
    raise HTTPException(
        status_code=410,
        detail="Приёмка коробок отдельно отключена. Принимайте КБ через раздел «Приёмка с производства».",
    )


@router.get("/defects")
def defects(
    _principal: Annotated[Principal, Depends(production_overview_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
) -> dict:
    with uow_factory() as uow:
        rows = uow.defects.list()
    return {"defects": [_defect_result(item) for item in rows]}


@router.post("/defects/{defect_id}/decide")
def decide_execution_defect(
    defect_id: UUID,
    payload: DecideDefectPayload,
    principal: Annotated[Principal, Depends(production_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
) -> dict:
    defect, decision = _execution(lambda: decide_defect(DecideDefectCommand(
        defect_id=defect_id, expected_version=payload.version,
        disposition=payload.disposition, act_reference=payload.act_reference,
        actor=principal.actor, now=now,
    ), uow_factory()))
    return {"defect": _defect_result(defect), "decision_id": str(decision.id)}


@router.post("/defects/{defect_id}/rework")
def hand_in_rework_defect(
    defect_id: UUID,
    payload: ReworkHandInPayload,
    principal: Annotated[Principal, Depends(authenticated_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
    techcards_factory: Annotated[Callable[[], TechcardsUnitOfWork] | None, Depends(techcards_uow_factory)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict:
    """«Сдать после доработки» (обход 08.12, PB-2a): брак с решением «Доработка» — снова годные той же операции, новая
    коробка, без входов. Сдаёт назначенный на этап монтажник («Задания» на правку) или мастер (правка «Ресурсного
    планирования»), мастер — и за монтажника (operator_id). Idempotency-Key: повтор с теми же числами — та же сдача."""
    from app.workflows.otk_sample import full_box_closer

    master = section_allowed(principal, ("production",), "edit")
    if not master and not section_allowed(principal, ("myops",), "edit"):
        raise HTTPException(status_code=403, detail="Сдать после доработки может монтажник этапа или мастер.")
    performer = None
    if payload.operator_id is not None and payload.operator_id != principal.actor.id:
        if not master:
            raise HTTPException(status_code=403, detail="Сдать за сотрудника может мастер его площадки или администратор.")
        performer = _performer(uow_factory, principal, payload.operator_id)
    key = _replay_key(idempotency_key)
    box, output, defect = _execution(lambda: hand_in_rework(ReworkHandInCommand(
        defect_id=defect_id, expected_version=payload.version, quantity=payload.quantity,
        actor=principal.actor, now=now, performer=performer, master=master, idempotency_key=key,
        close_full_boxes=full_box_closer(techcards_factory),
    ), uow_factory()))
    return {"box": _box_result(box), "output": _output_result(output), "defect": _defect_result(defect),
            "warnings": [f"Сдано после доработки {_number(output.good_quantity)} шт по браку {defect.number}, "
                         f"коробка {box.code or box.number}."]}


@router.post("/rework-outputs/{output_id}/cancel")
def cancel_rework_output(
    output_id: UUID,
    payload: ReworkReasonPayload,
    principal: Annotated[Principal, Depends(production_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
    techcards_factory: Annotated[Callable[[], TechcardsUnitOfWork] | None, Depends(techcards_uow_factory)],
) -> dict:
    """«Отменить сдачу после доработки…» (PB-2a-B2 п. 1): сдача по ошибке уходит с коробкой, штуки — снова «осталось
    доработать». Мастер (правка производства), причина обязательна, в журнал действий."""
    from app.workflows.otk_sample import etk_unread_why

    defect, box, output = _execution(lambda: cancel_rework_hand_in(CancelReworkCommand(
        output_id=output_id, expected_version=payload.version, reason=payload.reason, actor=principal.actor, now=now,
        etk_unread=etk_unread_why(techcards_factory),
    ), uow_factory()))
    return {"defect": _defect_result(defect),
            "warnings": [f"Сдача после доработки {_number(output.good_quantity)} шт по браку {defect.number} отменена, "
                         f"коробка {box.code or box.number} удалена."]}


@router.post("/defects/{defect_id}/scrap-rest")
def scrap_defect_rework_rest(
    defect_id: UUID,
    payload: ReworkReasonPayload,
    principal: Annotated[Principal, Depends(production_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
) -> dict:
    """«Списать остаток доработки…» (PB-2a-B2 п. 3): остаток «Доработки» — «Списание». Право — как у решения по браку
    (`/defects/{id}/decide`: правка производства); причина обязательна, прежнее решение — в журнале действий."""
    defect, left = _execution(lambda: scrap_rework_rest(ScrapReworkRestCommand(
        defect_id=defect_id, expected_version=payload.version, reason=payload.reason, actor=principal.actor, now=now,
    ), uow_factory()))
    return {"defect": _defect_result(defect), "scrapped": _number(left),
            "warnings": [f"Остаток доработки по браку {defect.number} списан: {_number(left)} шт."]}


def instrument_file_result(item) -> dict:
    return {"id": str(item.id), "kind": item.kind.value, "file_name": item.file_name, "size": item.size,
            "uploaded_at": item.uploaded_at.isoformat(), "uploaded_by_name": item.uploaded_by_name,
            "is_reference": item.is_reference, "deletable": instrument_file_deletable(item.file_name, item.is_reference)}


def instrument_result(item, files=(), *, now: datetime,
                      serial_context: InstrumentSerialContext = InstrumentSerialContext(),
                      previous_numbers: Sequence[str] = ()) -> dict:
    dated = (item.kind is InstrumentKind.MEASURING and item.category is not InstrumentCategory.AUXILIARY
             and item.verification_due is not None)
    suggested_serial = None
    if not item.serial_number.strip():
        try:
            suggested_serial = in_house_serial_number(item, now=now, context=serial_context)
        except ProductionValidationError:
            pass  # Legacy inventory numbers without a numeric suffix require a manually entered serial.
    return {
        "id": str(item.id), "version": item.version,
        "inventory_number": item.inventory_number, "name": item.name,
        "instrument_type": item.instrument_type, "kind": item.kind.value, "category": item.category.value,
        "parent_id": str(item.parent_id) if item.parent_id else None,
        "serial_number": item.serial_number, "suggested_serial_number": suggested_serial,
        "manufacturer": item.manufacturer,
        "doc_designation": item.doc_designation, "quantity": item.quantity,
        "storage_location": item.storage_location, "warehouse_grn": item.warehouse_grn,
        "warehouse_writeoff_id": str(item.warehouse_writeoff_id) if item.warehouse_writeoff_id else None,
        "vna_app": item.vna_app,
        "article": item.article, "notes": item.notes,
        "measurement_category": item.measurement_category, "custom_fields": dict(item.custom_fields),
        "verification_number": item.verification_number,
        # Даты поверки — календарные дни «YYYY-MM-DD» (instrument_validity: хранятся моментом, смысл — только дата).
        "verified_at": day_text(item.verified_at),
        "verification_due": day_text(item.verification_due),
        "status": item.status.value, "files": [instrument_file_result(file) for file in files],
        # Срок по дате (по календарю цеха, включительно) — одним хелпером с проверкой ОТК; хранимый «status» не трогаем.
        "validity": validity_of(item.verification_due, now) if dated else None,
        "display_status": shown_status(item.status.value, item.verification_due, now, dated=dated),
        # Прежние номера записи (0241): «ранее СИ.045» на экране и поиск по номеру со старой этикетки.
        "previous_numbers": list(previous_numbers),
    }


@router.get("/instruments")
def instruments(
    _principal: Annotated[Principal, Depends(production_overview_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
) -> dict:
    with uow_factory() as uow:
        rows = uow.instruments.list()
        files = {}
        for file in uow.instrument_files.list():
            files.setdefault(file.instrument_id, []).append(file)
        contexts = uow.instruments.serial_contexts([item.id for item in rows if not item.serial_number.strip()])
        previous = uow.instruments.previous_numbers()
        return {"instruments": [instrument_result(item, files.get(item.id, ()), now=now,
                                                 serial_context=contexts.get(item.id, InstrumentSerialContext()),
                                                 previous_numbers=previous.get(item.id, ()))
                                for item in rows]}


@router.get("/instruments/next-number")
def next_number(
    _principal: Annotated[Principal, Depends(production_overview_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
) -> dict:
    with uow_factory() as uow:
        numbers = next_instrument_numbers(uow.instruments)  # своя последовательность у СИ, ИО и ВО (0240)
        return {"inventory_number": numbers[InstrumentCategory.MEASURING.value], "by_category": numbers}


@router.post("/instruments")
def create_instrument(
    payload: RegisterInstrumentPayload,
    principal: Annotated[Principal, Depends(production_quality_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
) -> dict:
    item = _execution(lambda: register_instrument(RegisterInstrumentCommand(
        **payload.model_dump(), actor=principal.actor, now=now,
    ), uow_factory()))
    return {"instrument": instrument_result(item, now=now, serial_context=InstrumentSerialContext(created_at=now))}


@router.patch("/instruments/{instrument_id}")
def edit_instrument(
    instrument_id: UUID,
    payload: UpdateInstrumentPayload,
    principal: Annotated[Principal, Depends(production_quality_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
) -> dict:
    item = _execution(lambda: update_instrument(UpdateInstrumentCommand(
        instrument_id=instrument_id, expected_version=payload.version,
        changes=payload.model_dump(exclude_unset=True, exclude={"version"}), actor=principal.actor, now=now,
    ), uow_factory()))
    with uow_factory() as uow:
        files = [file for file in uow.instrument_files.list() if file.instrument_id == item.id]
        context = uow.instruments.serial_contexts([item.id])[item.id]
        previous = uow.instruments.previous_numbers([item.id]).get(item.id, ())
        return {"instrument": instrument_result(item, files, now=now, serial_context=context, previous_numbers=previous)}


@router.post("/instruments/{instrument_id}/serial")
def assign_serial(
    instrument_id: UUID,
    payload: BoxVersionPayload,
    principal: Annotated[Principal, Depends(production_quality_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
) -> dict:
    item = _execution(lambda: assign_instrument_serial(
        instrument_id, payload.version, principal.actor, now, uow_factory(),
    ))
    with uow_factory() as uow:
        files = [file for file in uow.instrument_files.list() if file.instrument_id == item.id]
        previous = uow.instruments.previous_numbers([item.id]).get(item.id, ())
    return {"instrument": instrument_result(item, files, now=now, previous_numbers=previous)}


@router.post("/instruments/{instrument_id}/files")
def upload_instrument_file(
    instrument_id: UUID,
    payload: InstrumentFilePayload,
    principal: Annotated[Principal, Depends(production_quality_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
) -> dict:
    content = decode_upload(payload.content_base64, "Повреждён файл СИ")
    item = _execution(lambda: attach_instrument_file(
        instrument_id, payload.kind, payload.file_name, content, principal.actor, now, uow_factory(),
    ))
    return {"file": instrument_file_result(item)}


@router.get("/instruments/{instrument_id}/files/{file_id}")
def serve_instrument_file(
    instrument_id: UUID,
    file_id: UUID,
    _principal: Annotated[Principal, Depends(production_overview_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
) -> Response:
    with uow_factory() as uow:
        item = uow.instrument_files.get(instrument_id, file_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Документ СИ не найден")
        return file_response(item.content, item.file_name)


@router.post("/instruments/{instrument_id}/files/{file_id}/reference")
def set_instrument_reference_curve(
    instrument_id: UUID,
    file_id: UUID,
    principal: Annotated[Principal, Depends(production_quality_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
) -> dict:
    item = _execution(lambda: mark_reference_curve(instrument_id, file_id, principal.actor, now, uow_factory()))
    return {"file": instrument_file_result(item)}


@router.delete("/instruments/{instrument_id}/files/{file_id}", status_code=204)
def remove_instrument_file(
    instrument_id: UUID,
    file_id: UUID,
    principal: Annotated[Principal, Depends(production_quality_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
) -> Response:
    _execution(lambda: delete_instrument_file(instrument_id, file_id, principal.actor, now, uow_factory()))
    return Response(status_code=204)


@router.post("/boxes/{box_id}/qc")
def inspect_execution_box(
    box_id: UUID,
    payload: InspectBoxPayload,
    principal: Annotated[Principal, Depends(production_quality_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
    techcards_factory: Annotated[Callable[[], TechcardsUnitOfWork] | None, Depends(techcards_uow_factory)],
) -> dict:
    # Сборку без годного замера КСВН, которого требует ЭТК, коробкой не принять (координатор 03.12.2026) — 409.
    from app.modules.production.qc_items import VswrMissing
    from app.workflows.otk_sample import box_vswr_guard

    try:
        box, inspection, serials = _execution(lambda: inspect_box(InspectBoxCommand(
            box_id=box_id, expected_version=payload.version,
            accepted=payload.accepted, rejected=payload.rejected,
            defect_character=payload.defect_character,
            defect_description=payload.defect_description,
            instrument_ids=tuple(payload.instrument_ids), actor=principal.actor, now=now,
            accepted_guard=box_vswr_guard(techcards_factory),
        ), uow_factory()))
    except VswrMissing as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {
        "box": _box_result(box), "inspection_id": str(inspection.id),
        "defect_number": inspection.defect_number,
        "serials": [{"serial_number": item.serial_number, "factory_number": item.factory_number,
                     "status": item.status.value} for item in serials],
    }


@router.get("/qc/rejections")
def qc_rejections(
    _principal: Annotated[Principal, Depends(production_overview_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
) -> dict:
    """Браки коробок ОТК. Два запроса на весь список, сколько бы браков ни было: браки с коробкой, заданием и решением;
    журнал брака коробки (строки и коробки R с флагом «принята ОТК», шаг T2)."""
    from app.workflows.qc_batch_accept import box_use_as_is_refusal

    from .qc_pieces import pieces_version, reject_counts, rework_boxes

    with uow_factory() as uow:
        listed = uow.qc.rejection_list()
        facts = uow.qc.rejection_facts()
    rows = []
    for item in listed:
        inspection, decision = item["inspection"], item["decision"]
        pieces, boxes = facts.get(inspection.id) or ([], {})
        rows.append({
            "id": str(inspection.id), "box_id": str(inspection.box_id),
            "box_number": item["box_number"],
            "box_code": item["box_code"],
            "item": item["box_item"] or "",
            "inspected_at": inspection.inspected_at.isoformat(),
            "rejected": inspection.rejected,
            "defect_number": inspection.defect_number,
            "defect_character": inspection.defect_character,
            "defect_description": inspection.defect_description,
            "status": "Решение принято" if decision else "Ожидает решения",
            # Шаг T2: задание, версия брака для команд (та же, что у GET …/pieces) и каждая штука по состоянию
            # (`qc_pieces.piece_word`, все ключи); коробки R — «Отменить сдачу» можно, пока ОТК её не принял;
            # `by_items` — этот брак ОТК решил по изделиям: команд брака коробки у строки нет (`qc_pieces.items_refusal`).
            "task_id": str(item["task_id"]), "project": item["project"],
            "item_index": str(item["item"] or "").strip().rsplit(".", 1)[-1],
            "by_items": item["by_items"],
            # Кто забраковал коробку (решение — `decision.decided_by`) и отменено ли её задание: доска ОТК отменённых не ведёт.
            "inspector": item["inspector"], "cancelled": item["cancelled"],
            # Почему «Использовать как есть» сервер не примет (класс дефекта СТО — та же проверка, что у команд), "" —
            # можно: «Исправить решение» закрывает вариант сразу, а не после заполненной формы. Замер КСВН — только при записи.
            "use_as_is_refusal": box_use_as_is_refusal(inspection),
            "version": pieces_version(decision, pieces),
            "pieces": reject_counts(pieces),
            "rework_boxes": rework_boxes(boxes),
            "decision": ({
                "id": str(decision.id), "disposition": decision.disposition.value,
                "decided_by": decision.decided_by,
                "decided_at": decision.decided_at.isoformat(),
                "act_reference": decision.act_reference,
            } if decision else None),
        })
    return {"rejections": rows}


@router.post("/qc/rejections/{inspection_id}/decide")
def decide_qc_rejection_route(
    inspection_id: UUID,
    payload: DecideQcRejectionPayload,
    principal: Annotated[Principal, Depends(production_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
    techcards_factory: Annotated[Callable[[], TechcardsUnitOfWork] | None, Depends(techcards_uow_factory)],
) -> dict:
    """Решение по браку коробки (`quality.decide_qc_rejection`): «Доработка» выдаёт штуки монтажнику, «Использовать
    как есть» принимает их новой коробкой C — через проверку класса дефекта и годного замера КСВН (409 с причиной)."""
    from app.workflows.otk_sample import box_vswr_guard
    from app.workflows.qc_batch_accept import box_use_as_is_refusal

    decision = _execution(lambda: decide_qc_rejection(DecideQcRejectionCommand(
        inspection_id=inspection_id, disposition=payload.disposition,
        act_reference=payload.act_reference, actor=principal.actor, now=now,
        use_as_is_refusal=box_use_as_is_refusal, accepted_guard=box_vswr_guard(techcards_factory),
        version=payload.version,
    ), uow_factory()))
    return {
        "decision": {
            "id": str(decision.id), "inspection_id": str(decision.inspection_id),
            "disposition": decision.disposition.value, "decided_by": decision.decided_by,
            "decided_at": decision.decided_at.isoformat(),
            "act_reference": decision.act_reference,
        },
    }


@router.get("/tasks/{task_id}/serials")
def task_serials(
    task_id: UUID,
    _principal: Annotated[Principal, Depends(production_overview_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
) -> dict:
    with uow_factory() as uow:
        task = uow.production.get(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Задание не найдено")
        rows = uow.serials.list_for_task(task.id)
    return {"serials": [{
        "id": str(item.id), "serial_number": item.serial_number,
        "item_serial": item.item_serial, "factory_number": item.factory_number,
        "position": item.position, "status": item.status.value,
        "current_box_id": str(item.current_box_id) if item.current_box_id else None,
        "finished_goods_grn": item.finished_goods_grn,
    } for item in rows]}


@router.get("/launchable")
def launchable(
    _principal: Annotated[Principal, Depends(production_overview_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
    techcards_factory: Annotated[Callable[[], TechcardsUnitOfWork] | None, Depends(techcards_uow_factory)],
    closed: Annotated[frozenset[str], Depends(closed_kbs)],
) -> dict:
    """prodLaunchable_: kit positions with an issued techcard, with the run and what is already launched."""
    if techcards_factory is None:
        return {"items": []}
    ready = _ready(techcards_factory, closed)
    with uow_factory() as uow:
        tasks = tasks_of_cards(ready, uow.production.list(limit=10_000))
        facts = launch_facts(uow, tasks)
    # Остаток и списанное ОТК — тем же счётом, что предел запуска (`check_kb_run`): доска показывает то, что запуск пропустит.
    cards = counted_cards(ready, tasks, facts)
    items = [{
        "techcard_id": str(card.techcard_id), "project": card.project, "index": card.index,
        "item": item_id(card.project, card.index), "name": card.name, "customer": card.customer, "run": card.run,
        "deadline": card.deadline.isoformat() if card.deadline else None,
        "launched": card.launched, "written_off": card.written_off, "remainder": card.remainder,
        "operations": len(card.route.steps), "warnings": list(card.route.warnings),
    } for card in cards]
    items.sort(key=lambda value: (value["project"], value["index"]))
    return {"items": items}


def _kb_run(techcards_factory: Callable[[], TechcardsUnitOfWork], project: str, index: str) -> int | None:
    """Тираж КБ для запуска (`launchable.kb_runs`: набор, нет — партия последней выданной ЭТК); None — не задан."""
    with techcards_factory() as techcards:
        cards = [card for card in techcards.techcards.for_project(project) if card.status is TechcardStatus.ISSUED]
        kitsets = tuple(techcards.kitsets.list()) if hasattr(techcards, "kitsets") else ()
    return kb_runs(cards, kitsets).get(kit_stage_key(project, index))


def _all_kb_runs(techcards_factory: Callable[[], TechcardsUnitOfWork]) -> dict[str, int]:
    """Тиражи всех КБ (`launchable.kb_runs`) для «Вернуть в работу»: без фильтра «закрыто» и без маршрута — КБ после
    склада или закрытого проекта тоже сверяется с тиражом (ревью #1359 п. 7)."""
    with techcards_factory() as techcards:
        cards = [card for card in techcards.techcards.list() if card.status is TechcardStatus.ISSUED]
        kitsets = tuple(techcards.kitsets.list()) if hasattr(techcards, "kitsets") else ()
    return kb_runs(cards, kitsets)


def _ready(techcards_factory: Callable[[], TechcardsUnitOfWork], closed: frozenset[str] = frozenset()):
    """КБ с выданной техкартой, тиражом из набора и маршрутом (ready_cards); closed — КБ после склада, не к запуску."""
    with techcards_factory() as techcards:
        cards = [card for card in techcards.techcards.list() if card.status is TechcardStatus.ISSUED]
        kitsets = tuple(techcards.kitsets.list()) if hasattr(techcards, "kitsets") else ()
    return ready_cards(cards, kitsets, closed)


@router.get("/operators")
def operators(
    principal: Annotated[Principal, Depends(production_overview_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
) -> dict:
    with uow_factory() as uow:
        rows = uow.operators.list()
        viewer = uow.operators.get(principal.actor.id)
    return {"viewer_site": viewer.site if viewer is not None else "", "operators": [
        # Площадка — как в «Цехе сейчас» (`home_site`): монтажник без площадки — ЦАР, иначе доска, фильтруя по площадке,
        # не показывала его, а «Цех сейчас» показывал (проход 17.12, Н1). Отбор людей — `installer`, один на оба экрана.
        {"id": str(item.id), "name": item.name, "site": home_site(item.site), "department": item.department}
        for item in rows if item.installer
    ]}


def factory_number_warnings(uow_factory: Callable[[], UnitOfWork], tasks) -> list[str]:
    """«Заводские номера не выданы: ПЗ-0001 — причина» по заданиям, которым запуск номеров не выдал: отказ распределителя
    запуск не срывает (`issue_factory_numbers_at_launch`), мастер видит его в ответе любого запуска."""
    from app.shared.persistence import AuditEventRow
    from sqlalchemy import select

    from .application import FACTORY_NUMBERS_DEFERRED_EVENT
    warnings = []
    with uow_factory() as uow:
        for task in tasks:
            if all(unit.factory_number for unit in uow.serials.list_for_task(task.id)):
                continue
            details = uow.session.scalar(select(AuditEventRow.details).where(
                AuditEventRow.aggregate_id == task.id, AuditEventRow.event_type == FACTORY_NUMBERS_DEFERRED_EVENT,
            ).order_by(AuditEventRow.occurred_at.desc()).limit(1))
            reason = str((details or {}).get("reason") or "").strip()
            warnings.append(f"Заводские номера не выданы: {task.number}" + (f" — {reason}" if reason else "")
                            + ". Выдайте их кнопкой «Выдать заводские номера» в карточке задания ОТК (ОТК → КБ задания)")
    return warnings


@router.post("/tasks")
def launch(
    payload: LaunchPayload,
    principal: Annotated[Principal, Depends(production_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
    techcards_factory: Annotated[Callable[[], TechcardsUnitOfWork] | None, Depends(techcards_uow_factory)],
) -> dict:
    if techcards_factory is None:
        raise HTTPException(status_code=503, detail="База техкарт не настроена")
    with techcards_factory() as techcards:
        card = techcards.techcards.get(payload.techcard_id)
    if card is None:
        raise HTTPException(status_code=404, detail="Техкарта не найдена")
    item = item_id(card.project, card.item_index)
    planned = launch_route(card.document if card.status is TechcardStatus.ISSUED else None)
    route = planned.steps
    if not route:
        raise HTTPException(status_code=422, detail=f"Техкарта «{item}» не выдана — запускать нечего")
    try:
        operations = launch_operations(route, payload.quantity)
    except ProductionValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    run = _kb_run(techcards_factory, card.project, card.item_index)
    # Решено агентом: ERP хранит в задании изделие индексом КБ (как план и приёмка ГП), а не «проект+индекс».
    response = _run(lambda: launch_production(LaunchProductionCommand(
        idempotency_key=idempotency_key, project=card.project, item=card.item_index,
        name=card.product_name, quantity=payload.quantity,
        fulfillment_request_id=payload.fulfillment_request_id, deadline=payload.deadline,
        operations=operations, actor=principal.actor, now=now,
        techcard_id=card.id, techcard_revision=card.revision if card.revision >= 1 else None,
        cutting_document=card.document, issue_separately=payload.issue_separately,
        cutting_card_version=card.version, kb_run=run,
    ), uow_factory()))
    # Схема полуфабрикатов не подошла — задание идёт цепочкой; экран заданий показывает warnings мастеру.
    response["warnings"] = list(planned.warnings)
    if run is None:
        response["warnings"].append(f"Тираж КБ {card.project} {card.item_index} не задан — запуск не сверен с тиражом")
    from .cutting import cutting_recipes
    from .cutting_batch import machine_rows
    with uow_factory() as uow:
        task = uow.production.get(UUID(response["task"]["id"]))
    response["warnings"].extend(factory_number_warnings(uow_factory, [task]))
    with uow_factory() as uow:
        operator = uow.operators.get(principal.actor.id)
        # The recipes the launch grouped by (combined or strict, `cutting_recipes`); the first one in route order that
        # sits in a group is reported, else the first one.
        recipes, refused = cutting_recipes(task.project, operator.site if operator else "", card.document,
                                           task.operations, machine_row=machine_rows(uow))
        placed = [(recipe, uow.cutting.for_operation(recipe.operation_id)) for recipe in recipes]
        recipe, member = next(((item, found) for item, found in placed if found), placed[0] if placed else (None, None))
        reason = "" if recipe is not None else (refused[0][1] if refused else "Нет выданного снимка ЭТК")
        response["cutting"] = {"eligible": recipe is not None, "reason": reason,
                               "group_id": str(member.group_id) if member else None,
                               "recipe_key": recipe.key if recipe else None}
    return response


@router.post("/tasks/{task_id}/operations/{operation_id}/assign")
def assign(
    task_id: UUID,
    operation_id: UUID,
    payload: AssignPayload,
    principal: Annotated[Principal, Depends(production_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
) -> dict:
    result: dict = {}
    def execute():
        task, plan = assign_production(AssignProductionCommand(
            task_id=task_id, expected_version=payload.version, operation_id=operation_id,
            operator_ids=tuple(payload.operator_ids), requested_start=payload.requested_start,
            actor=principal.actor, now=now, dry=payload.dry,
            machine_bindings=tuple(MachineBinding(item.etk_position, item.machine_id) for item in payload.machine_bindings) if payload.machine_bindings is not None else None,
            allow_missing_machine=True,  # the master's screen shows `warnings` («назначено без станка»)
            confirm=payload.confirm,
        ), uow_factory())
        result["warnings"] = list(plan.warnings)
        result["plan"] = {
            "start": plan.start.isoformat() if plan.start else None,
            "finish": plan.finish.isoformat() if plan.finish else None,
            "warnings": list(plan.warnings),
            # Каждое предупреждение — текст (для старых клиентов) и те же факты полями: экран строит строку сам.
            "notices": [{key: value for key, value in asdict(item).items() if value is not None} for item in plan.notices],
            "saved": plan.saved,
        }
        return task
    response = _run(execute)
    response["warnings"] = result["warnings"]
    response["plan"] = result["plan"]
    response["dry"] = payload.dry
    return response


@router.post("/tasks/{task_id}/operations/{operation_id}/share")
def assign_operation_share(
    task_id: UUID,
    operation_id: UUID,
    payload: SharePayload,
    principal: Annotated[Principal, Depends(production_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
) -> dict:
    result: dict = {}
    def execute():
        task, plan, moved = assign_share(AssignShareCommand(
            task_id=task_id, expected_version=payload.version, operation_id=operation_id,
            operator_id=payload.operator_id, quantity=payload.quantity,
            requested_start=payload.requested_start, remove=payload.remove,
            actor=principal.actor, now=now,
            machine_bindings=tuple(MachineBinding(item.etk_position, item.machine_id) for item in payload.machine_bindings) if payload.machine_bindings is not None else None,
            allow_missing_machine=True,  # the master's screen shows `warnings` («назначено без станка»)
        ), uow_factory())
        result["plan"] = {
            "start": plan.start.isoformat() if plan.start else None,
            "finish": plan.finish.isoformat() if plan.finish else None,
            "warnings": list(plan.warnings),
        }
        # Экран мастера показывает warnings строкой уведомления: что встало и что сдвинулось.
        result["warnings"] = [*plan.warnings, *moved[:5], *([f"…и ещё сдвинуто: {len(moved) - 5}"] if len(moved) > 5 else [])]
        return task
    response = _run(execute)
    response.update(result)
    return response


@router.post("/tasks/{task_id}/cancel")
def cancel(
    task_id: UUID,
    payload: CancelPayload,
    principal: Annotated[Principal, Depends(production_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
    techcards_factory: Annotated[Callable[[], TechcardsUnitOfWork] | None, Depends(techcards_uow_factory)],
) -> dict:
    # «Вернуть в работу» — снова запуск по КБ: не больше её тиража вместе с другими заданиями (тиражи — из наборов).
    runs = None
    if not payload.cancelled and techcards_factory is not None:
        runs = _all_kb_runs(techcards_factory)
    return _run(lambda: set_production_cancelled(SetProductionCancelledCommand(
        task_id=task_id, expected_version=payload.version, cancelled=payload.cancelled,
        actor=principal.actor, now=now, kb_runs=runs,
    ), uow_factory()))


@router.post("/tasks/{task_id}/handover")
def hand_over(
    task_id: UUID,
    payload: HandOverPayload,
    principal: Annotated[Principal, Depends(production_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
) -> dict:
    return _run(lambda: hand_over_production(HandOverProductionCommand(
        task_id=task_id, expected_version=payload.version, site=payload.site,
        actor=principal.actor, now=now,
    ), uow_factory()))


@router.post("/tasks/{task_id}/schedule")
def auto_schedule(
    task_id: UUID,
    payload: AutoSchedulePayload,
    principal: Annotated[Principal, Depends(production_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
) -> dict:
    try:
        variants = preview_auto_schedule(AutoScheduleCommand(
            task_id=task_id, expected_version=payload.version,
            replan=payload.replan, max_crew=payload.max_crew,
            actor=principal.actor, now=now,
        ), uow_factory())
        return {"variants": [_variant_result(item) for item in variants]}
    except (ProductionValidationError, ConcurrentProductionUpdate) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.post("/tasks/{task_id}/schedule/apply")
def apply_schedule(
    task_id: UUID,
    payload: ApplySchedulePayload,
    principal: Annotated[Principal, Depends(production_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
) -> dict:
    try:
        task, variant = apply_auto_schedule(AutoScheduleCommand(
            task_id=task_id, expected_version=payload.version,
            replan=payload.replan, max_crew=payload.max_crew,
            actor=principal.actor, now=now,
            machine_bindings=tuple((identifier, tuple(MachineBinding(item.etk_position, item.machine_id) for item in bindings))
                for identifier, bindings in payload.machine_bindings.items()),
        ), payload.transfer_batch, uow_factory())
        return {"task": _result(task), "variant": _variant_result(variant)}
    except ResourceConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except (ProductionValidationError, ConcurrentProductionUpdate) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.get("/calendar")
def calendar(
    _principal: Annotated[Principal, Depends(production_overview_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
) -> dict:
    with uow_factory() as uow:
        holidays = uow.calendar.holidays()
        absences = uow.calendar.absences()
        shift = uow.calendar.shift()
        # A leave-request absence may belong to anyone (office staff too), not only to the operators the screen lists.
        names = {operator.id: operator.name for operator in uow.operators.list()}
    return {
        "holidays": [day.isoformat() for day in sorted(holidays)],
        "shift": _shift_result(shift),
        "absences": [{
            "id": str(item.id), "operator_id": str(item.operator_id),
            "from_date": item.from_date.isoformat(), "to_date": item.to_date.isoformat(), "kind": item.kind,
            # Set — the absence of a registered leave request: shown, never edited or saved by the calendar screen.
            "leave_request_id": str(item.leave_request_id) if item.leave_request_id else None,
            "operator_name": names.get(item.operator_id),
        } for item in absences],
    }


@router.put("/calendar", status_code=204)
def replace_calendar(
    payload: CalendarPayload,
    principal: Annotated[Principal, Depends(production_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
) -> None:
    try:
        if payload.shift is None:
            with uow_factory() as uow:
                shift = uow.calendar.shift()
        else:
            check_effective_hours(payload.shift)
            shift = WorkShift(
                weekdays=tuple(payload.shift.weekdays),
                start=payload.shift.start, finish=payload.shift.finish,
                breaks=tuple(payload.shift.breaks),
                effective_seconds=int(payload.shift.effective_hours * 3600),
            )
        replace_production_calendar(ReplaceProductionCalendarCommand(
            holidays=frozenset(payload.holidays),
            absences=tuple(Absence(uuid4(), item.operator_id, item.from_date, item.to_date, item.kind) for item in payload.absences),
            actor=principal.actor, now=now,
            shift=shift,
            expected=_expected_calendar(payload.expected),
        ), uow_factory())
    except CalendarChanged as error:
        raise HTTPException(status_code=409, detail=(
            "Календарь изменён на другом компьютере — ваши правки не записаны. Загрузите календарь заново."
        )) from error
    except ProductionValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


def _expected_calendar(expected: ExpectedCalendar | None) -> CalendarSnapshot | None:
    if expected is None:
        return None
    shift = None
    if expected.shift is not None:
        shift = WorkShift(
            weekdays=tuple(expected.shift.weekdays), start=expected.shift.start, finish=expected.shift.finish,
            breaks=tuple(expected.shift.breaks),
            effective_seconds=int((expected.shift.effective_hours * 3600).to_integral_value()),
        )
    return CalendarSnapshot(
        holidays=frozenset(expected.holidays),
        absences=tuple((item.operator_id, item.from_date, item.to_date, item.kind) for item in expected.absences),
        shift=shift,
    )


@router.get("/skills")
def skills(
    _principal: Annotated[Principal, Depends(production_overview_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
    techcards_factory: Annotated[Callable[[], TechcardsUnitOfWork] | None, Depends(techcards_uow_factory)] = None,
) -> dict:
    with uow_factory() as uow:
        rows = uow.skills.list()
    routes = []
    if techcards_factory is not None:
        with techcards_factory() as techcards:
            routes = [
                route_from_document(card.document) for card in techcards.techcards.list()
                if card.status is TechcardStatus.ISSUED
            ]
    codes = operation_codes(routes, [(item.operation_code, "") for item in rows])
    return {"operation_codes": codes, "skills": [{
        "operator_id": str(item.operator_id), "operation_code": item.operation_code,
        "allowed": item.allowed, "stars": item.stars,
        "coefficient": str(item.coefficient),
    } for item in rows]}


@router.put("/skills/{operator_id}", status_code=204)
def replace_skills(
    operator_id: UUID,
    payload: ReplaceSkillsPayload,
    principal: Annotated[Principal, Depends(production_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
) -> None:
    try:
        replace_operator_skills(ReplaceOperatorSkillsCommand(
            operator_id=operator_id,
            skills=tuple(OperatorSkill(
                operator_id=operator_id, operation_code=item.operation_code,
                allowed=item.allowed, stars=item.stars, coefficient=item.coefficient,
            ) for item in payload.skills),
            actor=principal.actor, now=now,
        ), uow_factory())
    except ProductionValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


# ── Цель 2: план задания, «Сдано N шт», «Выполнено» ─────────────────────────────────────────────────────────


def _delivery_result(item: TaskDelivery) -> dict:
    return {
        "id": str(item.id), "site": item.site, "quantity": item.quantity,
        "delivered_at": item.delivered_at.isoformat(), "delivered_by": item.delivered_by,
        "cancelled_at": item.cancelled_at.isoformat() if item.cancelled_at else None,
        "cancelled_by": item.cancelled_by,
    }


def _card_of(task: ProductionTask, techcards_factory):
    """Техкарта задания: по сохранённому id, у заданий до 0089 — выданная карта проекта и КБ."""
    if techcards_factory is None:
        return None
    with techcards_factory() as techcards:
        card = techcards.techcards.get(task.techcard_id) if task.techcard_id else None
        return card if card is not None else issued_card_for_item(techcards, task.project, task.item)


def _flow_result(view: FlowView, card) -> dict:
    task, plan = view.task, view.plan
    stages = {operation.id: operation for operation in task.operations}
    issued = card is not None and card.status is TechcardStatus.ISSUED
    current = card.revision if issued else None
    return {
        "task": _result(task, delivered=delivered_total(view.deliveries)),
        "modes": [{"value": mode.value, "name": FLOW_MODE_NAMES[mode]} for mode in FlowMode],
        "thresholds": {"notice": _number(EARLY_NOTICE * 100), "limit": _number(EARLY_LIMIT * 100)},
        "plan": {
            "anchor": view.anchor.isoformat(),
            "transfer_batch": plan.transfer_batch,
            "first_ready": view.first_ready.isoformat(), "first_quantity": plan.first_quantity,
            "finish": view.finish.isoformat(),
            "baseline_finish": view.baseline_finish.isoformat(),
            "baseline_early_ready": view.baseline_early_ready.isoformat() if view.baseline_early_ready else None,
            "delay_percent": _number((plan.delay * 100).quantize(Decimal("0.1"))) if plan.delay is not None else None,
            "level": plan.level,
            "work_seconds": int(plan.finish),
            "warnings": list(view.warnings),
            "steps": [{
                "operation_id": str(item.operation_id), "position": item.position,
                "stage": stage_name(stages[item.operation_id].stage),
                "code": operation_code(stages[item.operation_id].code),
                "people": _number(item.people),
                "operator_ids": [str(value) for value in stages[item.operation_id].operator_ids],
                "start": item.start.isoformat(), "first_out": item.first_out.isoformat(),
                "finish": item.finish.isoformat(), "wait_seconds": item.wait_seconds,
            } for item in view.steps],
        },
        "deliveries": [_delivery_result(item) for item in view.deliveries],
        "delivered": delivered_total(view.deliveries),
        "norms": {
            "techcard_id": str(card.id) if card is not None else None,
            "revision": task.techcard_revision,
            "current_revision": current,
            # Нормы задания отличаются от тех, что даёт выданная ЭТК (а не просто ревизия новее) — мастер обновляет
            # кнопкой, сами нормы не меняются. Уведомление «есть новая ревизия» — по номерам, на экране техкарты.
            "outdated": current is not None and task.techcard_revision != current and norms_outdated(task, card.document),
        },
    }


@router.get("/tasks/{task_id}/flow")
def task_flow(
    task_id: UUID,
    _principal: Annotated[Principal, Depends(production_overview_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
    techcards_factory: Annotated[Callable[[], TechcardsUnitOfWork] | None, Depends(techcards_uow_factory)],
) -> dict:
    view = _execution(lambda: flow_view(task_id, uow_factory(), now))
    return _flow_result(view, _card_of(view.task, techcards_factory))


@router.put("/tasks/{task_id}/flow")
def update_task_flow(
    task_id: UUID,
    payload: FlowPayload,
    principal: Annotated[Principal, Depends(production_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
) -> dict:
    return _run(lambda: update_flow(UpdateFlowCommand(
        task_id=task_id, expected_version=payload.version, flow_mode=payload.flow_mode,
        transfer_batch=payload.transfer_batch, early_quantity=payload.early_quantity,
        team=tuple(payload.team), actor=principal.actor, now=now,
    ), uow_factory()))


@router.post("/tasks/{task_id}/norms/refresh")
def refresh_task_norms(
    task_id: UUID,
    payload: BoxVersionPayload,
    principal: Annotated[Principal, Depends(production_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
    techcards_factory: Annotated[Callable[[], TechcardsUnitOfWork] | None, Depends(techcards_uow_factory)],
) -> dict:
    with uow_factory() as uow:
        task = uow.production.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Задание не найдено")
    card = _card_of(task, techcards_factory)
    if card is None or card.status is not TechcardStatus.ISSUED:
        raise HTTPException(status_code=422, detail=f"Техкарта «{task.project} {task.item}» не выдана — нормы брать неоткуда")
    steps = launch_route(card.document).steps
    if any(operation.etk_ops for operation in task.operations):
        # Задание по ПФ: нормы ПФ — суммы его операций; состав ПФ (операции ЭТК и их коды) должен быть прежним.
        try:
            steps = semifinished_steps(steps)
        except ProductionValidationError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        fresh ={step.position: [(item.position, item.code) for item in step.etk_ops] for step in steps}
        own = {operation.position: [(item.position, item.code) for item in operation.etk_ops] for operation in task.operations}
        if fresh != own:
            raise HTTPException(status_code=422, detail=(
                "Полуфабрикаты техкарты изменились (другой состав ПФ или коды операций) — нормы не обновлены. "
                "Запустите новое задание по выданной техкарте"
            ))
    norms = {step.position: (step.code, step.seconds_per_unit, step.setup_seconds) for step in steps}
    return _run(lambda: refresh_norms(RefreshNormsCommand(
        task_id=task_id, expected_version=payload.version, techcard_id=card.id, revision=card.revision,
        norms=norms, actor=principal.actor, now=now,
    ), uow_factory()))


# «Обновить норму ОТК» — мастер («Производство») или ОТК, правка любого из разделов.
qc_norm_principal = require_section(("production", "quality"), "edit",
                                    detail="Норму ОТК задания обновляют разделы «Производство» и «ОТК» (правка).")


@router.post("/tasks/{task_id}/qc-norm/refresh")
def refresh_task_qc_norm(
    task_id: UUID,
    payload: BoxVersionPayload,
    principal: Annotated[Principal, Depends(qc_norm_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
    techcards_factory: Annotated[Callable[[], TechcardsUnitOfWork] | None, Depends(techcards_uow_factory)],
) -> dict:
    """Норма ОТК задания из текущей выданной ревизии ЭТК (владелец 02.12.2026): задание остаётся на закреплённой
    ревизии (резка начата — `norms/refresh` её не меняет), а ОТК, ВАЦ и паспорт судят изделия по новой норме. Только
    если ревизии отличаются одной приёмкой (`acceptance_only_change`: КСВН, полоса, затухание, «Контроль КСВН»), и
    пока ОТК по изделиям задания не начат. Аудит — `production.qc_norm_refreshed`."""
    with uow_factory() as uow:
        task = uow.production.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Задание не найдено")
    card = _card_of(task, techcards_factory)
    if card is None or card.status is not TechcardStatus.ISSUED:
        raise HTTPException(status_code=422, detail=f"Техкарта «{task.project} {task.item}» не выдана — нормы брать неоткуда")
    if task.techcard_revision is None:
        raise HTTPException(status_code=422, detail=(
            f"Задание {task.number} запущено до закрепления ревизии ЭТК — ОТК и так судит по текущей"))
    if card.revision <= (task.acceptance_revision or 0):
        raise HTTPException(status_code=422, detail=(
            f"Норма ОТК задания {task.number} уже по ревизии {task.acceptance_revision} ЭТК — новой ревизии нет"))
    with techcards_factory() as techcards:
        pinned, info = pinned_card(techcards, card, task.techcard_revision)
    if info["fallback"]:
        raise HTTPException(status_code=422, detail=f"{info['fallback']} — норму ОТК не с чем сравнить")
    if not acceptance_only_change(pinned.document, card.document):
        raise HTTPException(status_code=422, detail=(
            f"Ревизия {card.revision} ЭТК меняет не только норму ОТК (операции, состав, резку или нормы времени) — "
            f"задание работает по закреплённой ревизии {task.techcard_revision}, норму ОТК к нему не применить"))
    return _run(lambda: refresh_qc_norm(RefreshQcNormCommand(
        task_id=task_id, expected_version=payload.version, techcard_id=card.id, revision=card.revision,
        actor=principal.actor, now=now,
    ), uow_factory()))


@router.post("/tasks/{task_id}/deliveries")
def deliver(
    task_id: UUID,
    payload: DeliveryPayload,
    principal: Annotated[Principal, Depends(production_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
) -> dict:
    result: dict = {}

    def execute():
        task, delivery = record_delivery(RecordDeliveryCommand(
            task_id=task_id, expected_version=payload.version, quantity=payload.quantity,
            actor=principal.actor, now=now,
        ), uow_factory())
        result["delivery"] = _delivery_result(delivery)
        return task

    response = _run(execute)
    response.update(result)
    return response


@router.post("/tasks/{task_id}/deliveries/{delivery_id}/cancel")
def cancel_task_delivery(
    task_id: UUID,
    delivery_id: UUID,
    payload: BoxVersionPayload,
    principal: Annotated[Principal, Depends(production_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
) -> dict:
    return _run(lambda: cancel_delivery(CancelDeliveryCommand(
        task_id=task_id, expected_version=payload.version, delivery_id=delivery_id,
        actor=principal.actor, now=now,
    ), uow_factory()))


@router.post("/tasks/{task_id}/status")
def set_task_status(
    task_id: UUID,
    payload: TaskDonePayload,
    principal: Annotated[Principal, Depends(production_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
    techcards_factory: Annotated[Callable[[], TechcardsUnitOfWork] | None, Depends(techcards_uow_factory)],
) -> dict:
    # «Вернуть в работу» задания с недостачей — снова запуск недостачи по КБ: не больше её тиража (как у отмены).
    runs = None
    if not payload.done and techcards_factory is not None:
        runs = _all_kb_runs(techcards_factory)
    return _run(lambda: set_task_done(SetTaskDoneCommand(
        task_id=task_id, expected_version=payload.version, done=payload.done,
        actor=principal.actor, now=now, confirm_short=payload.confirm_short, kb_runs=runs,
    ), uow_factory()))
