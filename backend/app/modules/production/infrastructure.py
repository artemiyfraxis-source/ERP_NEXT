"""SQLAlchemy persistence for production resource planning."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, time, timezone
from decimal import Decimal
import json
import re
from typing import Callable, Sequence
from uuid import UUID, uuid4

from sqlalchemy import JSON, event, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, LargeBinary, Numeric, String, Text, UniqueConstraint, Uuid, and_, case, delete, func, or_, select, text, update, false
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, aliased, mapped_column, relationship, sessionmaker, validates

from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.fulfillment.domain import FulfillmentStatus
from app.modules.fulfillment.infrastructure import FulfillmentLineRow, FulfillmentRequestRow
from app.modules.shipping.infrastructure import FinishedGoodRow, SqlAlchemyFinishedGoodsRepository
from app.shared.advisory_lock import lock_key, lock_project_run, try_lock_project_run
from app.shared.clock import as_utc
from app.shared.persistence import (
    AuditEventRow, Base, SqlAlchemyAuditRepository, SqlAlchemyOutboxRepository, purge_allowed,
)

from .application import Absence, ConcurrentProductionUpdate, DuplicateLaunch, Operator
from .cutting_infrastructure import SqlAlchemyCuttingRepository
from .downtime_infrastructure import SqlAlchemyDowntimeRepository
from .instrument_characterization import measurement_stamps
from .instrument_serials import InstrumentSerialContext
from . import instrument_number_history
from .passport_documents import SqlAlchemyBatchPassportDocumentRepository, SqlAlchemyPassportDocumentRepository
from .domain import DEFAULT_SHIFT, MARKS_ISSUED_EVENT, MARKS_RELEASED_EVENT, RESTORED_EVENT, EtkOperation, FinishBasis, FlowMode, MarkEvent, OperationInput, OperationShare, OperatorSkill, ProductionOperation, ProductionStatus, ProductionTask, ProductionValidationError, TaskDelivery, WorkShift
from .plan import (
    KIT_STAGES, PLAN_BLOCKERS, PLAN_KINDS, PLAN_STAGE_AUTO, PROJECT_TERMINALS, PlanEvent, PlanProjectSnapshot,
    KbProgress, KB_PROGRESS_FIELDS,
    blocker_alias,
    normalize_project_number,
    stage_alias,
    terminal_alias,
)
from .genealogy import (
    BoxConsumptionSnapshot,
    BoxSnapshot,
    FinishedReceiptSnapshot,
    MaterialConsumptionSnapshot,
    SerialSnapshot,
    build_genealogy,
)
from .archive_numbers import ArchiveItem, stored_number_candidates
from .vna_session_infrastructure import VnaBenchItemRow, VnaSessionRow
from .traceability import factory_project
from .qc_pieces import BoxJournal, PieceOutcome, RejectedPiece, box_journal
from .traceability import (
    BoxStatus,
    ConsumptionEdge,
    DefectDecision,
    DefectDisposition,
    DefectRecord,
    DefectStatus,
    FinishedGoodsReceipt,
    MaterialConsumption,
    MaterialInput,
    MaterialSource,
    InstrumentCategory,
    InstrumentStatus,
    InstrumentKind,
    InstrumentFile,
    InstrumentFileKind,
    MeasurementInstrument,
    ProductionBox,
    ProductionOutput,
    QcDecision,
    QcInspection,
    SerialStatus,
    SerialUnit,
    WorkInput,
    WorkSession,
    WorkStatus,
    box_code_key,
    box_code_prefix,
    default_category,
    factory_number_key,
    issue_box_number,
    issue_defect_number,
    next_box_code,
    operator_short_code,
)
from .vswr import LossVerdict, VswrFile, VswrMeasurement, VswrTrace, VswrVerdict, readiness
from .qc_items import CHECK_KINDS as QC_CHECK_KINDS, QcReview, ReviewCheck, ReviewDefect, ReviewState, outcome_at
from .worklog import SUMMARY_KEYS, WorkEvent, WorkTimeEntry

# Закрытие задания (миграция 0239, её замороженная копия): «Выполнено» — с моментом, автором и основанием, любой
# другой статус — без них. Основание: этапы, сдача площадки или отгрузка.
TASK_FINISHED_CHECK = (
    "(status = 'Выполнено' AND finished_at IS NOT NULL AND finished_by IS NOT NULL AND finished_by <> '' "
    "AND finish_basis IS NOT NULL) "
    "OR (status <> 'Выполнено' AND finished_at IS NULL AND finished_by IS NULL AND finish_basis IS NULL)"
)
TASK_FINISH_BASIS_CHECK = "finish_basis IS NULL OR finish_basis IN ('stages', 'delivery', 'shipment')"
# Миграция 0263: недостача закрытого задания — только у «Выполнено» по этапам и не больше тиража.
TASK_SHORT_CHECK = (
    "finished_short >= 0 AND finished_short <= quantity "
    "AND (finished_short = 0 OR (status = 'Выполнено' AND finish_basis = 'stages'))"
)
# Миграция 0263: сдача после доработки — только годные, без сессии работы.
OUTPUT_REWORK_CHECK = (
    "rework_of_defect_id IS NULL OR (defect_quantity = 0 AND good_quantity > 0 AND session_id IS NULL)"
)


class ProductionTaskRow(Base):
    __tablename__ = "production_tasks"
    __table_args__ = (
        Index("ix_production_status_created_id", "status", "created_at", "id"),
        # Цель 2 (миграция 0089): план задания — ограничениями базы, не только кодом.
        CheckConstraint("flow_mode IN ('sequential', 'parallel', 'mixed')", name="ck_production_tasks_flow_mode"),
        CheckConstraint(
            "transfer_batch IS NULL OR (transfer_batch >= 1 AND transfer_batch <= quantity)",
            name="ck_production_tasks_transfer_batch",
        ),
        CheckConstraint(
            "early_quantity IS NULL OR (early_quantity >= 1 AND early_quantity < quantity)",
            name="ck_production_tasks_early_quantity",
        ),
        CheckConstraint("techcard_revision IS NULL OR techcard_revision >= 1", name="ck_production_tasks_techcard_revision"),
        # Миграция 0228: норма ОТК из ревизии ЭТК новее закреплённой — только у задания с закреплённой ревизией.
        CheckConstraint(
            "qc_norm_revision IS NULL OR (techcard_revision IS NOT NULL AND qc_norm_revision > techcard_revision)",
            name="ck_production_tasks_qc_norm_revision",
        ),
        # Миграция 0239: момент, автор и основание закрытия есть ровно у выполненного задания.
        CheckConstraint(TASK_FINISHED_CHECK, name="ck_production_tasks_finished"),
        CheckConstraint(TASK_FINISH_BASIS_CHECK, name="ck_production_tasks_finish_basis"),
        CheckConstraint(TASK_SHORT_CHECK, name="ck_production_tasks_finished_short"),
        # Миграция 0113: один номер запуска на КБ — два запуска одной КБ из одного состояния не создадут два задания.
        Index("ux_production_tasks_techcard_launch_seq", "techcard_id", "launch_seq", unique=True),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    number: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    source_idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    source_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    project: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    item: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(512), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    fulfillment_request_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True, index=True)
    deadline: Mapped[date | None] = mapped_column(Date(), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    launched_by: Mapped[str] = mapped_column(String(255), nullable=False)
    handed_to: Mapped[str] = mapped_column(String(32), nullable=False, default="", server_default="")
    # План задания (Цель 2): техкарта и ревизия норм (NULL — задание до 0089), режим передачи, передаточная партия
    # (NULL — вся партия), «первые k раньше» (NULL — нет). Без FK на техкарту: задание хранит происхождение и
    # после удаления карты вместе с проектом.
    techcard_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True, index=True)
    techcard_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # «Обновить норму ОТК» (0228): ревизия ЭТК, по которой ОТК судит изделия; NULL — по закреплённой.
    qc_norm_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    flow_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="mixed", server_default="mixed")
    transfer_batch: Mapped[int | None] = mapped_column(Integer, nullable=True)
    early_quantity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # № проекта для сравнения (`normalize_project_number`, миграция project_keys): трек проекта читает по индексу.
    # Ставится сам при записи `project`; NULL — строка вставлена мимо ORM, такие читаются и сверяются в Python.
    project_key: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    # Номер запуска КБ (1, 2, … по техкарте; launch_task); NULL — задание без техкарты.
    launch_seq: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Закрытие задания (0239): когда, кто и почему стало «Выполнено»; NULL у незакрытого (CHECK выше).
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    finish_basis: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # Недостача (0263): изделий тиража финальный этап не сдал годными, когда задание закрыли с подтверждением.
    finished_short: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}

    @validates("project")
    def _keep_project_key(self, _name: str, value: str) -> str:
        self.project_key = normalize_project_number(value)
        return value


class ProductionTaskTeamRow(Base):
    """Команда задания: люди из справочника сотрудников по id, в порядке выбора."""
    __tablename__ = "production_task_team"
    __table_args__ = (
        UniqueConstraint("task_id", "position", name="ux_production_task_team_position"),
        CheckConstraint("position >= 0", name="ck_production_task_team_position"),
    )

    task_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_tasks.id", ondelete="CASCADE"), primary_key=True)
    operator_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("identity_users.id", ondelete="RESTRICT"), primary_key=True, index=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)


class ProductionTaskDeliveryRow(Base):
    """«Сдано N шт» площадки, которой задание отдано целиком (ЖУК). Отмена — отметка, строка остаётся."""
    __tablename__ = "production_task_deliveries"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_production_task_deliveries_quantity"),
        CheckConstraint(
            "(cancelled_at IS NULL AND cancelled_by IS NULL) OR (cancelled_at IS NOT NULL AND cancelled_by IS NOT NULL)",
            name="ck_production_task_deliveries_cancel",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    task_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    site: Mapped[str] = mapped_column(String(32), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    delivered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    delivered_by: Mapped[str] = mapped_column(String(255), nullable=False)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_by: Mapped[str | None] = mapped_column(String(255), nullable=True)


class ProductionOperationRow(Base):
    __tablename__ = "production_operations"
    __table_args__ = (
        Index("ux_production_operation_position", "task_id", "position", unique=True),
        Index("ux_production_operation_task_id", "task_id", "id", unique=True),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    task_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    code: Mapped[str] = mapped_column(String(255), nullable=False)
    stage: Mapped[str] = mapped_column(String(512), nullable=False)
    description: Mapped[str] = mapped_column(Text(), nullable=False)
    seconds_per_unit: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    setup_seconds: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    norm_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    planned_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    planned_finish: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    assigned_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Блок схемы полуфабрикатов ЭТК (ARCH-TRACK-2); NULL — не известен (задания до схемы).
    stage_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # Задание по ПФ (0120): операции ЭТК полуфабриката [{position, code, stage}] в порядке ПФ; NULL — операция
    # задания и есть одна операция ЭТК (запуск без схемы, задания до 0120).
    etk_ops: Mapped[list[dict] | None] = mapped_column(JSON, nullable=True)
    # Версии карточек операций ЭТК на первом «Начать» (0126): [{position, source, changed_at}]; NULL — ещё не начинали.
    # Пишет только SqlAlchemyWorkRepository.record_card_versions (условно, один раз); add() задания её не трогает.
    # deferred: чтение задания её не выбирает (читается отдельным запросом card_versions).
    card_versions: Mapped[list[dict] | None] = mapped_column(JSON, nullable=True, deferred=True)


def _etk_ops_json(operation: ProductionOperation) -> list[dict] | None:
    return [{"position": item.position, "code": item.code, "stage": item.stage} for item in operation.etk_ops] or None


def _etk_ops_domain(value: object) -> tuple[EtkOperation, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(
        EtkOperation(int(item["position"]), str(item.get("code") or ""), str(item.get("stage") or ""))
        for item in value if isinstance(item, dict) and item.get("position")
    )


class ProductionOperationInputRow(Base):
    """Ребро сетевого графика задания: операция берёт полуфабрикат операции input_operation_id."""
    __tablename__ = "production_operation_inputs"
    __table_args__ = (UniqueConstraint("operation_id", "input_operation_id", name="ux_production_operation_inputs_edge"),)

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    operation_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_operations.id", ondelete="CASCADE"), nullable=False)
    input_operation_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_operations.id", ondelete="CASCADE"), nullable=False, index=True)
    per_unit: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False, default=Decimal(1), server_default="1")
    # Передаточная партия ребра; NULL — партия задания (решение 4).
    transfer_batch: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)


class ProductionOperationOperatorRow(Base):
    __tablename__ = "production_operation_operators"

    operation_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_operations.id", ondelete="CASCADE"), primary_key=True)
    operator_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("identity_users.id", ondelete="RESTRICT"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    # Доля монтажника: штуки (NULL — вся операция бригадой), своё плановое окно и факт «взял»/«закончил».
    quantity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    planned_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    planned_finish: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ProductionHolidayRow(Base):
    __tablename__ = "production_holidays"
    day: Mapped[date] = mapped_column(Date(), primary_key=True)


class ProductionAbsenceRow(Base):
    __tablename__ = "production_absences"
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    operator_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("identity_users.id", ondelete="CASCADE"), nullable=False, index=True)
    from_date: Mapped[date] = mapped_column(Date(), nullable=False)
    to_date: Mapped[date] = mapped_column(Date(), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    # A registered leave request (0089, identity/leave.py → workflows/leave_calendar.py); NULL — the master's own row.
    # The master's calendar save never touches these.
    leave_request_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("identity_leave_requests.id", ondelete="CASCADE", name="fk_production_absences_leave_request_id"),
        nullable=True,
    )

    __table_args__ = (Index("ux_production_absences_leave_request_id", "leave_request_id", unique=True),)


class ProductionShiftRow(Base):
    __tablename__ = "production_shift"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    weekdays: Mapped[str] = mapped_column(String(32), nullable=False)
    start_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    finish_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    breaks_json: Mapped[str] = mapped_column(Text(), nullable=False)
    effective_seconds: Mapped[int] = mapped_column(Integer, nullable=False)


class ProductionOperatorSkillRow(Base):
    __tablename__ = "production_operator_skills"
    __table_args__ = (
        Index("ix_production_operator_skills_code_allowed", "operation_code", "allowed"),
    )
    operator_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("identity_users.id", ondelete="CASCADE"), primary_key=True,
    )
    operation_code: Mapped[str] = mapped_column(String(255), primary_key=True)
    allowed: Mapped[bool] = mapped_column(Boolean(), nullable=False)
    stars: Mapped[int] = mapped_column(Integer, nullable=False)
    coefficient: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)


class ProductionSequenceRow(Base):
    __tablename__ = "production_sequences"
    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    value: Mapped[int] = mapped_column(Integer, nullable=False)


class ProductionOperatorCodeRow(Base):
    """Короткий код сотрудника в коде коробки («Б07», 0119): выдаётся при первой сдаче и больше не меняется,
    UNIQUE среди сотрудников."""
    __tablename__ = "production_operator_codes"
    __table_args__ = (
        UniqueConstraint("code", name="uq_production_operator_codes_code"),
        CheckConstraint("code <> ''", name="ck_production_operator_codes_code"),
    )
    operator_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("identity_users.id", ondelete="CASCADE"), primary_key=True,
    )
    code: Mapped[str] = mapped_column(String(16), nullable=False)


class ProductionPlanProjectRow(Base):
    __tablename__ = "production_plan_projects"

    project: Mapped[str] = mapped_column(String(255), primary_key=True)
    customer: Mapped[str] = mapped_column(String(512), nullable=False)
    opened_on: Mapped[date | None] = mapped_column(Date(), nullable=True)
    deadline: Mapped[date | None] = mapped_column(Date(), nullable=True)
    status: Mapped[str] = mapped_column(String(64), nullable=False)
    terminal: Mapped[bool] = mapped_column(Boolean(), nullable=False)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


def _sql_in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(chr(39) + value.replace(chr(39), chr(39) * 2) + chr(39) for value in values)})"


# Migration 0101_production_stage_history added these checks (and a PostgreSQL/SQLite trigger refusing UPDATE:
# the journal only grows; its rows go only with a deleted project or a rollback, under `purge_allowed`, 0273);
# 0110_stage_warehouse_accepted re-points them at the
# 8-stage ladder and the one closed-project word «Отменён» (old rows stay as written — NOT VALID — and read as the
# new words via `stage_alias` / `terminal_alias`); 0161_ladder_markers_blockers re-points the stage checks at the
# short ladder (owner 29.10) and adds the blocker check (СТОП · ОЖИД ИНФ · ОЖИД КОМПЛ; old «Этап КБ» marker words and
# ХОЛД / ПАУЗА stay as written and read via `summarize_kit_marks` / `blocker_alias`); 0164_stage_ready_qc_passed
# widens the stage checks with «Готово» and «ОТК пройден» (owner 29.10).
# The value column comes first in each check: the head-1 seeder (tests/migrations/seed_any_revision.py) fills a
# checked column with the first literal.
PLAN_EVENT_CHECKS = {
    "ck_production_plan_events_kind": _sql_in("kind", tuple(PLAN_KINDS.values())),
    "ck_production_plan_events_stage_value": (
        f"{_sql_in('value', (*KIT_STAGES, PLAN_STAGE_AUTO))} OR kind <> '{PLAN_KINDS['stage']}'"
    ),
    "ck_production_plan_events_status_value": (
        f"{_sql_in('value', (*PROJECT_TERMINALS, PLAN_STAGE_AUTO))} OR kind <> '{PLAN_KINDS['status']}'"
    ),
    "ck_production_plan_events_from_value": (
        f"from_value = '' OR (kind = '{PLAN_KINDS['stage']}' AND {_sql_in('from_value', KIT_STAGES)})"
        f" OR (kind = '{PLAN_KINDS['status']}' AND {_sql_in('from_value', PROJECT_TERMINALS)})"
    ),
    "ck_production_plan_events_blocker": f"{_sql_in('blocker', PLAN_BLOCKERS)} OR kind <> '{PLAN_KINDS['block']}'",
}

PROGRESS_CHECKS = {
    "ck_production_plan_events_progress": (
        "(kind <> 'Количество КБ' AND progress_run IS NULL AND "
        + " AND ".join(f"progress_{name} IS NULL" for name in KB_PROGRESS_FIELDS)
        + ") OR (kind = 'Количество КБ' AND item_index <> '' AND progress_run IS NOT NULL AND progress_run > 0 AND progress_run = CAST(progress_run AS INTEGER) AND ("
        + " OR ".join(f"progress_{name} IS NOT NULL" for name in KB_PROGRESS_FIELDS) + ") AND "
        + " AND ".join(
            f"(progress_{name} IS NULL OR (progress_{name} >= 0 AND progress_{name} <= progress_run "
            f"AND progress_{name} = CAST(progress_{name} AS INTEGER)))" for name in KB_PROGRESS_FIELDS
        ) + ")"
    ),
}


class ProductionPlanEventRow(Base):
    __tablename__ = "production_plan_events"
    __table_args__ = (
        Index("ix_production_plan_events_project_time", "project", "occurred_at", "id"),
        Index("ux_production_plan_events_project_sequence", "project", "sequence", unique=True),
        *(CheckConstraint(sql, name=name) for name, sql in PLAN_EVENT_CHECKS.items()),
        *(CheckConstraint(sql, name=name) for name, sql in PROGRESS_CHECKS.items()),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    project: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    who: Mapped[str] = mapped_column(String(255), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    blocker: Mapped[str] = mapped_column(String(32), nullable=False)
    text: Mapped[str] = mapped_column(Text(), nullable=False)
    deadline: Mapped[date | None] = mapped_column(Date(), nullable=True)
    item_index: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    value: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    field: Mapped[str] = mapped_column(String(32), nullable=False, default="", server_default="")
    from_value: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    reason: Mapped[str] = mapped_column(Text(), nullable=False, default="", server_default="")
    progress_run: Mapped[int | None] = mapped_column(Integer, nullable=True)
    progress_started: Mapped[int | None] = mapped_column(Integer, nullable=True)
    progress_done: Mapped[int | None] = mapped_column(Integer, nullable=True)
    progress_qc: Mapped[int | None] = mapped_column(Integer, nullable=True)
    progress_passed: Mapped[int | None] = mapped_column(Integer, nullable=True)


class ProductionBoxRow(Base):
    __tablename__ = "production_boxes"
    __table_args__ = (
        Index("ix_production_boxes_task_status", "task_id", "status"),
        Index(
            "ux_production_open_box_operator", "task_id", "operation_id", "operator_id",
            unique=True, sqlite_where=text("status = 'Открыта'"),
            postgresql_where=text("status = 'Открыта'"),
        ),
        Index("ux_production_boxes_code", "code", unique=True),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    number: Mapped[str | None] = mapped_column(String(16), unique=True, nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    task_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    operation_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_operations.id", ondelete="RESTRICT"), nullable=False, index=True)
    item: Mapped[str] = mapped_column(String(255), nullable=False)
    operation_position: Mapped[int] = mapped_column(Integer, nullable=False)
    operator_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("identity_users.id", ondelete="RESTRICT"), nullable=False, index=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    consumed: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    reserved: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    return_reason: Mapped[str] = mapped_column(Text(), nullable=False)
    rejected: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False, server_default="0")
    # Код для подписи маркером (0119): проект·КБ·дата·код сотрудника·номер, UNIQUE; NULL — коробка до 0119.
    code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}


class ProductionWorkSessionRow(Base):
    __tablename__ = "production_work_sessions"
    __table_args__ = (
        Index(
            "ux_production_active_work_operator", "operator_id", unique=True,
            sqlite_where=text("status IN ('В работе', 'Пауза')"),
            postgresql_where=text("status IN ('В работе', 'Пауза')"),
        ),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    task_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    operation_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_operations.id", ondelete="RESTRICT"), nullable=False, index=True)
    operator_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("identity_users.id", ondelete="RESTRICT"), nullable=False, index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    pause_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pause_seconds: Mapped[int] = mapped_column(Integer, nullable=False)


class ProductionWorkInputRow(Base):
    __tablename__ = "production_work_inputs"
    session_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_work_sessions.id", ondelete="CASCADE"), primary_key=True)
    box_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_boxes.id", ondelete="RESTRICT"), primary_key=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")


class ProductionWorkMaterialInputRow(Base):
    __tablename__ = "production_work_material_inputs"
    session_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_work_sessions.id", ondelete="CASCADE"), primary_key=True)
    fulfillment_line_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("fulfillment_lines.id", ondelete="RESTRICT"), primary_key=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)


class ProductionOutputRow(Base):
    __tablename__ = "production_outputs"
    # An output is replaced at most once: a correction always targets the head of its chain.
    __table_args__ = (
        Index("ux_production_outputs_correction_of_id", "correction_of_id", unique=True),
        CheckConstraint(OUTPUT_REWORK_CHECK, name="ck_production_outputs_rework"),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    session_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_work_sessions.id", ondelete="RESTRICT"), nullable=True, unique=True)
    task_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    operation_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_operations.id", ondelete="RESTRICT"), nullable=False, index=True)
    operator_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("identity_users.id", ondelete="RESTRICT"), nullable=False, index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    pause_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    good_quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    defect_quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    output_box_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_boxes.id", ondelete="RESTRICT"), nullable=False, index=True)
    correction_of_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_outputs.id", ondelete="RESTRICT"), nullable=True)
    # Сдача после доработки (0263): годные по записи брака с решением «Доработка». Брак ссылается на выход, выход —
    # на брак: ограничение отдельным ALTER (use_alter).
    rework_of_defect_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), ForeignKey(
        "production_defects.id", name="fk_production_outputs_rework_of_defect", use_alter=True,
    ), nullable=True, index=True)


WORK_TIME_EVENTS = tuple(item.value for item in WorkEvent)


class ProductionWorkTimeLogRow(Base):
    """Журнал рабочего времени (миграция 0105): строка не меняется после записи (триггер в миграции)."""
    __tablename__ = "production_work_time_log"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_production_work_time_log_idempotency_key"),
        UniqueConstraint("session_id", "sequence", name="uq_production_work_time_log_session_sequence"),
        CheckConstraint(f"event IN ({', '.join(repr(item) for item in WORK_TIME_EVENTS)})", name="ck_production_work_time_log_event"),
        CheckConstraint("sequence >= 0", name="ck_production_work_time_log_sequence"),
        CheckConstraint("seconds_per_unit >= 0", name="ck_production_work_time_log_unit"),
        CheckConstraint("setup_seconds >= 0", name="ck_production_work_time_log_setup"),
        CheckConstraint("planned_norm_seconds >= 0", name="ck_production_work_time_log_planned"),
        CheckConstraint("good_quantity IS NULL OR good_quantity >= 0", name="ck_production_work_time_log_good"),
        CheckConstraint("defect_quantity IS NULL OR defect_quantity >= 0", name="ck_production_work_time_log_defect"),
        CheckConstraint("running_seconds IS NULL OR running_seconds >= 0", name="ck_production_work_time_log_running"),
        CheckConstraint("earned_norm_seconds IS NULL OR earned_norm_seconds >= 0", name="ck_production_work_time_log_earned"),
        CheckConstraint(
            "event <> 'finish' OR (good_quantity IS NOT NULL AND defect_quantity IS NOT NULL"
            " AND running_seconds IS NOT NULL AND earned_norm_seconds IS NOT NULL)",
            name="ck_production_work_time_log_finish",
        ),
        Index("ix_production_work_time_log_occurred", "event", "occurred_at"),
        Index("ix_production_work_time_log_operator", "operator_id", "operation_id"),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    session_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_work_sessions.id", ondelete="RESTRICT"), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    event: Mapped[str] = mapped_column(String(16), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    task_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_tasks.id", ondelete="RESTRICT"), nullable=False, index=True)
    operation_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_operations.id", ondelete="RESTRICT"), nullable=False)
    operator_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("identity_users.id", ondelete="RESTRICT"), nullable=False)
    operator_name: Mapped[str] = mapped_column(String(255), nullable=False)
    actor_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("identity_users.id", ondelete="RESTRICT"), nullable=False)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    project: Mapped[str] = mapped_column(String(255), nullable=False)
    item: Mapped[str] = mapped_column(String(255), nullable=False)
    task_number: Mapped[str] = mapped_column(String(64), nullable=False)
    operation_code: Mapped[str] = mapped_column(String(255), nullable=False)
    stage: Mapped[str] = mapped_column(String(255), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    seconds_per_unit: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    setup_seconds: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    planned_norm_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    good_quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)
    defect_quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)
    running_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    earned_norm_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)


class ProductionConsumptionRow(Base):
    __tablename__ = "production_consumption"
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    source_box_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_boxes.id", ondelete="RESTRICT"), nullable=False, index=True)
    target_box_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_boxes.id", ondelete="RESTRICT"), nullable=False, index=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    output_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_outputs.id", ondelete="RESTRICT"), nullable=False, index=True)


class ProductionMaterialConsumptionRow(Base):
    __tablename__ = "production_material_consumption"
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    fulfillment_line_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("fulfillment_lines.id", ondelete="RESTRICT"), nullable=False, index=True)
    target_box_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_boxes.id", ondelete="RESTRICT"), nullable=False, index=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    output_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_outputs.id", ondelete="RESTRICT"), nullable=False, index=True)
    grn: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    package: Mapped[str] = mapped_column(String(32), nullable=False)


class ProductionFinishedGoodsReceiptRow(Base):
    __tablename__ = "production_finished_goods_receipts"
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    source_box_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_boxes.id", ondelete="RESTRICT"), nullable=False, unique=True)
    finished_good_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("finished_goods.id", ondelete="RESTRICT"), nullable=False, index=True)
    grn: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ProductionDefectRow(Base):
    __tablename__ = "production_defects"
    __table_args__ = (Index("ux_production_defects_replaced_by_output_id", "replaced_by_output_id", unique=True),)
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    number: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    version: Mapped[int] = mapped_column(Integer(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    output_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_outputs.id", ondelete="RESTRICT"), nullable=False, unique=True)
    source_box_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_boxes.id", ondelete="RESTRICT"), nullable=False, index=True)
    task_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    operation_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_operations.id", ondelete="RESTRICT"), nullable=False, index=True)
    operator_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("identity_users.id", ondelete="RESTRICT"), nullable=False, index=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    character: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text(), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    replaced_by_output_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_outputs.id", ondelete="RESTRICT"), nullable=True)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}


class ProductionDefectDecisionRow(Base):
    __tablename__ = "production_defect_decisions"
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    defect_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_defects.id", ondelete="RESTRICT"), nullable=False, unique=True)
    disposition: Mapped[str] = mapped_column(String(32), nullable=False)
    decided_by: Mapped[str] = mapped_column(String(255), nullable=False)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    act_reference: Mapped[str] = mapped_column(Text(), nullable=False)


# 0222: FRX.<проект>.<изделие>.<k> — изделие хранится отдельно, номер кончается на «.<изделие>.<k>» (k без нулей).
_K = "CAST(item_serial AS VARCHAR(12))"
FACTORY_NUMBER_CHECK = (
    "(item_serial IS NULL AND product_designation IS NULL AND factory_number IS NULL) OR "
    "(item_serial IS NOT NULL AND product_designation IS NOT NULL AND factory_number IS NOT NULL AND item_serial >= 1 "
    "AND product_designation <> '' AND product_designation NOT LIKE '% %' AND product_designation NOT LIKE '.%' "
    "AND product_designation NOT LIKE '%.' AND factory_number LIKE 'FRX._%' "
    f"AND length(factory_number) > length(product_designation) + length({_K}) + 6 "
    f"AND substr(factory_number, length(factory_number) - length(product_designation) - length({_K}) - 1) "
    f"= '.' || product_designation || '.' || {_K})"
)


SERIAL_STATUS_CHECK = "status IN ('В работе', 'Принято ОТК', 'Сдано на ГП', 'Брак', 'На доработке')"


class ProductionSerialRow(Base):
    __tablename__ = "production_serials"
    __table_args__ = (
        Index("ux_production_serial_task_position", "task_id", "position", unique=True),
        # 0222: заводской номер выдаётся при печати этикетки, один на изделие навсегда (владелец 27.11).
        Index("ux_production_serial_factory_number", "factory_number", unique=True),
        Index("ux_production_serial_task_item_serial", "task_id", "item_serial", unique=True),
        CheckConstraint(FACTORY_NUMBER_CHECK, name="ck_production_serial_factory_number"),
        # 0224: пять статусов изделия, «На доработке» — после «На доработку» ОТК или решения «Доработка» по браку.
        CheckConstraint(SERIAL_STATUS_CHECK, name="ck_production_serial_status"),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    serial_number: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    task_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    position: Mapped[int] = mapped_column(Integer(), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    current_box_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_boxes.id", ondelete="RESTRICT"), nullable=True, index=True)
    finished_goods_grn: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    item_serial: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    product_designation: Mapped[str | None] = mapped_column(String(64), nullable=True)
    factory_number: Mapped[str | None] = mapped_column(String(128), nullable=True)


# 0246: архивные заводские номера КБ, отгруженных до номеров (владелец 07.12.2026) — строка на изделие, не изделие
# задания: заданий, паспортов и `production_serials` у них нет. Форма номера — как у FACTORY_NUMBER_CHECK.
ARCHIVE_ITEM_NUMBER_CHECK = (
    "item_serial >= 1 AND product_designation <> '' AND product_designation NOT LIKE '% %' "
    "AND product_designation NOT LIKE '.%' AND product_designation NOT LIKE '%.' AND factory_number LIKE 'FRX._%' "
    f"AND length(factory_number) > length(product_designation) + length({_K}) + 6 "
    f"AND substr(factory_number, length(factory_number) - length(product_designation) - length({_K}) - 1) "
    f"= '.' || product_designation || '.' || {_K}"
)


class ProductionArchiveItemRow(Base):
    __tablename__ = "production_archive_items"
    __table_args__ = (
        UniqueConstraint("factory_number", name="ux_archive_item_factory_number"),
        UniqueConstraint("project", "product_designation", "item_serial", name="ux_archive_item_serial"),
        Index("ix_archive_item_good_serial", "finished_good_id", "item_serial"),
        CheckConstraint(ARCHIVE_ITEM_NUMBER_CHECK, name="ck_archive_item_factory_number"),
        CheckConstraint("status IN ('Сдано на ГП', 'Отгружено')", name="ck_archive_item_status"),
        CheckConstraint("reason = 'Отгружено до заводских номеров'", name="ck_archive_item_reason"),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    finished_good_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("finished_goods.id", ondelete="RESTRICT"), nullable=False)
    project: Mapped[str] = mapped_column(String(255), nullable=False)
    item_index: Mapped[str] = mapped_column(String(255), nullable=False)
    product_designation: Mapped[str] = mapped_column(String(64), nullable=False)
    item_serial: Mapped[int] = mapped_column(Integer(), nullable=False)
    factory_number: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

# 0240: категория СИ / ИО / ВО; СИ и ИО — средство измерений по виду, ВО — принадлежность или средство контроля.
INSTRUMENT_CATEGORY_CHECK = "category IN ('СИ', 'ИО', 'ВО')"
INSTRUMENT_CATEGORY_KIND_CHECK = (
    "(kind = 'Средство измерений' AND category IN ('СИ', 'ИО')) OR (kind <> 'Средство измерений' AND category = 'ВО')"
)


def _default_instrument_category(context) -> str:
    kind = context.get_current_parameters().get("kind") or InstrumentKind.MEASURING.value
    return default_category(InstrumentKind(kind)).value


class ProductionInstrumentRow(Base):
    __tablename__ = "production_instruments"
    __table_args__ = (
        CheckConstraint("status IN ('Действует', 'Не используется', 'Поверка не подтверждена')", name='ck_production_instruments_status'),
        CheckConstraint("kind <> 'Средство измерений' OR status <> 'Действует' OR (verification_number IS NOT NULL AND length(trim(verification_number)) > 0 AND verified_at IS NOT NULL AND verification_due IS NOT NULL)", name='ck_production_instruments_active_verification'),
        CheckConstraint("status <> 'Поверка не подтверждена' OR (verification_number IS NULL AND verified_at IS NULL AND verification_due IS NULL)", name='ck_production_instruments_unverified'),
        CheckConstraint('verified_at IS NULL OR verification_due IS NULL OR verification_due >= verified_at', name='ck_production_instruments_verification_dates'),
        CheckConstraint("kind IN ('Средство измерений', 'Принадлежность', 'Средство контроля')", name='ck_production_instruments_kind'),
        CheckConstraint("kind <> 'Средство контроля' OR (verification_number IS NULL AND verified_at IS NULL AND verification_due IS NULL AND status IN ('Действует', 'Не используется'))", name='ck_production_instruments_control'),
        CheckConstraint('parent_id IS NULL OR parent_id <> id', name='ck_production_instruments_parent'),
        CheckConstraint('quantity >= 1', name='ck_production_instruments_quantity'),
        CheckConstraint("kind <> 'Средство измерений' OR quantity = 1", name='ck_production_instruments_measuring_quantity'),
        CheckConstraint("kind <> 'Принадлежность' OR (verification_number IS NULL AND verified_at IS NULL AND verification_due IS NULL AND status IN ('Действует', 'Не используется'))", name='ck_production_instruments_accessory'),
        CheckConstraint("vna_app IN ('', 'S2VNA', 'Arinst VL')", name="ck_production_instruments_vna_app"),
        CheckConstraint("vna_app = '' OR kind = 'Средство измерений'", name="ck_production_instruments_vna_measuring"),
        CheckConstraint(INSTRUMENT_CATEGORY_CHECK, name="ck_production_instruments_category"),
        CheckConstraint(INSTRUMENT_CATEGORY_KIND_CHECK, name="ck_production_instruments_category_kind"),
        CheckConstraint("json_type(custom_fields) = 'object'", name="ck_production_instruments_custom_fields_object").ddl_if(dialect="sqlite"),
        CheckConstraint("json_typeof(custom_fields) = 'object'", name="ck_production_instruments_custom_fields_object").ddl_if(dialect="postgresql"),
        Index("uq_production_instruments_vna_app", "id", "vna_app", unique=True),   # the key of a control adapter: its VNA (0274)
        Index("uq_production_instruments_serial_number", "serial_number", unique=True,
              sqlite_where=text("trim(serial_number) <> ''"),
              postgresql_where=text("trim(serial_number) <> ''")),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    version: Mapped[int] = mapped_column(Integer(), nullable=False)
    inventory_number: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    instrument_type: Mapped[str] = mapped_column(String(255), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False, server_default="Средство измерений")
    parent_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_instruments.id", name="fk_production_instruments_parent", ondelete="RESTRICT"), nullable=True)
    serial_number: Mapped[str] = mapped_column(String(128), nullable=False, server_default="")
    manufacturer: Mapped[str] = mapped_column(String(255), nullable=False, server_default="")
    doc_designation: Mapped[str] = mapped_column(Text(), nullable=False, server_default="")
    quantity: Mapped[int] = mapped_column(Integer(), nullable=False, server_default="1")
    storage_location: Mapped[str] = mapped_column(String(255), nullable=False, server_default="")
    warehouse_grn: Mapped[str] = mapped_column(String(32), nullable=False, server_default="")
    warehouse_writeoff_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    vna_app: Mapped[str] = mapped_column(String(16), nullable=False, default="", server_default="")
    article: Mapped[str] = mapped_column(String(512), nullable=False, default="", server_default="")
    notes: Mapped[str] = mapped_column(Text(), nullable=False, default="", server_default="")
    measurement_category: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    custom_fields: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")
    # Без значения по умолчанию в БД: строка без категории отклоняется; ORM-вставка без неё берёт категорию по виду.
    category: Mapped[str] = mapped_column(String(2), nullable=False, default=_default_instrument_category)
    verification_number: Mapped[str | None] = mapped_column(String(255), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verification_due: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}


REFERENCE_CURVE_CHECK = "NOT is_reference OR lower(file_name) LIKE '%.s2p'"
MEASURED_LOCAL_CHECK = "lower(file_name) NOT LIKE '%.s2p' OR measured_local IS NOT NULL"


def _file_stamp(index: int):
    """Штамп замера (0) или калибровки (1) нового файла — из его же содержимого, один раз при записи (0271)."""
    def value(context):
        row = context.get_current_parameters()
        return measurement_stamps(row["file_name"], row["content"], row["uploaded_at"])[index]
    return value


class ProductionInstrumentFileRow(Base):
    __tablename__ = "production_instrument_files"
    __table_args__ = (
        CheckConstraint("kind IN ('Паспорт', 'Свидетельство о поверке', 'Руководство', 'Прочее')", name="ck_production_instrument_files_kind"),
        CheckConstraint("length(trim(file_name)) > 0", name="ck_production_instrument_files_name"),
        CheckConstraint("length(content) BETWEEN 1 AND 20971520", name="ck_production_instrument_files_size"),
        # The weekly control check compares a control standard with its reference curve (СТО ФРАК-002-2026, разд. 14):
        # at most one per instrument, and only a Touchstone measurement file (0201_instrument_reference_curve).
        CheckConstraint(REFERENCE_CURVE_CHECK, name="ck_production_instrument_files_reference"),
        CheckConstraint(MEASURED_LOCAL_CHECK, name="ck_production_instrument_files_measured_local"),
        Index("uq_production_instrument_files_reference", "instrument_id", unique=True,
              sqlite_where=text("is_reference"), postgresql_where=text("is_reference")),
        # The target of the composite FK of an owner's concession (0227): the file belongs to that instrument.
        Index("uq_production_instrument_files_owner", "instrument_id", "id", unique=True),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    instrument_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_instruments.id", ondelete="RESTRICT"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    content: Mapped[bytes] = mapped_column(LargeBinary(), nullable=False, deferred=True)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    uploaded_by: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("identity_users.id", ondelete="RESTRICT"), nullable=False)
    is_reference: Mapped[bool] = mapped_column(Boolean(), nullable=False, server_default=false())
    measured_local: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True, default=_file_stamp(0))
    calibrated_local: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True, default=_file_stamp(1))


class ProductionQcInspectionRow(Base):
    __tablename__ = "production_qc_inspections"
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    box_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_boxes.id", ondelete="RESTRICT"), nullable=False, unique=True)
    inspector_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("identity_users.id", ondelete="RESTRICT"), nullable=False, index=True)
    inspected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted: Mapped[int] = mapped_column(Integer(), nullable=False)
    rejected: Mapped[int] = mapped_column(Integer(), nullable=False)
    defect_number: Mapped[str | None] = mapped_column(String(20), nullable=True, unique=True)
    defect_character: Mapped[str] = mapped_column(String(255), nullable=False)
    defect_description: Mapped[str] = mapped_column(Text(), nullable=False)


class ProductionQcInstrumentRow(Base):
    __tablename__ = "production_qc_instruments"
    inspection_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_qc_inspections.id", ondelete="CASCADE"), primary_key=True)
    instrument_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_instruments.id", ondelete="RESTRICT"), primary_key=True)


# Автоматический вердикт сходится с нормой (0142, 0182) и с правилом решения СТО ФРАК-002-2026 п. 13.3 (0200): первый замер —
# годно ≤ нормы, брак > нормы, «на границе» в пределах ±U ВАЦ; повтор «на границе» — брак > нормы + U, иначе годно или
# ещё «на границе» (повтор не закончен). Допуск 1e-6 — только шум float в SQLite на самой границе ±U (в PG numeric точен).
# С ред. 2 СТО (12.4.1) перемер КБ строже: годно — только ниже нормы − U, снова в ±U — «на границе» до решения
# контролёра. Ограничение это допускает (оно шире); ужесточать его — отдельная миграция.
# С 04.12.2026 (0243, владелец: «убрать понятие на границе») решает один замер: годно ≤ нормы + U и у первого замера;
# «на границе» и правило повтора остаются для строк, записанных раньше.
# Затухание (0226): пик и частота вместе; нормы или пика нет — только undefined; иначе pass ⇔ пик ≤ нормы.
VSWR_LOSS_CHECK = (
    "(loss_peak_db IS NULL) = (loss_peak_mhz IS NULL) AND (loss_norm_db IS NULL OR loss_norm_db > 0) AND ("
    "(loss_verdict = 'undefined' AND (loss_norm_db IS NULL OR loss_peak_db IS NULL))"
    " OR (loss_verdict = 'pass' AND loss_peak_db IS NOT NULL AND loss_norm_db IS NOT NULL AND loss_peak_db <= loss_norm_db)"
    " OR (loss_verdict = 'fail' AND loss_peak_db IS NOT NULL AND loss_norm_db IS NOT NULL AND loss_peak_db > loss_norm_db))"
)
VSWR_AUTO_VERDICT = (
    "verdict_manual OR (complete IS FALSE AND verdict = 'fail') OR (norm_vswr_max IS NOT NULL AND ("
    "(repeat_of IS NULL AND ((verdict = 'pass' AND (max_vswr <= norm_vswr_max"
    " OR (uncertainty IS NOT NULL AND max_vswr <= norm_vswr_max + uncertainty + 0.000001)))"
    " OR (verdict = 'fail' AND max_vswr > norm_vswr_max)"
    " OR (verdict = 'border' AND uncertainty IS NOT NULL AND abs(max_vswr - norm_vswr_max) <= uncertainty + 0.000001)))"
    " OR (repeat_of IS NOT NULL AND uncertainty IS NOT NULL AND ((verdict = 'fail' AND max_vswr > norm_vswr_max + uncertainty - 0.000001)"
    " OR ((verdict = 'pass' OR verdict = 'border') AND max_vswr <= norm_vswr_max + uncertainty + 0.000001)))))"
)


VSWR_REMEASURE_TEXT = ("remeasure_reason IS NULL OR (length(trim(remeasure_reason)) BETWEEN 1 AND 500"
                       " AND remeasure_reason = trim(remeasure_reason))")
VSWR_REMEASURE_REQUIRED = ("attempt = 1 OR verdict_manual OR repeat_of IS NOT NULL"
                           " OR (remeasure_reason IS NOT NULL AND length(trim(remeasure_reason)) > 0)")


class ProductionVswrMeasurementRow(Base):
    """Замер КСВН изделия (0142): каждый замер хранится, действует последняя попытка по серийному номеру."""
    __tablename__ = "production_vswr_measurements"
    __table_args__ = (
        UniqueConstraint("serial_id", "attempt", name="uq_production_vswr_serial_attempt"),
        UniqueConstraint("serial_id", "evidence_key", name="uq_production_vswr_serial_evidence"),
        CheckConstraint("evidence_key IS NULL OR length(evidence_key) = 64", name="ck_production_vswr_evidence_key"),
        CheckConstraint(
            "complete IS NULL OR (evidence_key IS NOT NULL AND port_mapping IS NOT NULL"
            " AND required_ends IS NOT NULL AND end_results IS NOT NULL)", name="ck_production_vswr_evaluation",
        ),
        CheckConstraint("complete IS NULL OR complete OR verdict = 'fail'", name="ck_production_vswr_complete"),
        CheckConstraint("attempt >= 1", name="ck_production_vswr_attempt"),
        CheckConstraint("band_from_mhz > 0 AND band_from_mhz < band_to_mhz", name="ck_production_vswr_band"),
        CheckConstraint("max_vswr >= 1", name="ck_production_vswr_max"),
        CheckConstraint(
            "max_vswr_mhz >= band_from_mhz AND max_vswr_mhz <= band_to_mhz", name="ck_production_vswr_peak_in_band",
        ),
        CheckConstraint("norm_vswr_max IS NULL OR norm_vswr_max >= 1", name="ck_production_vswr_norm"),
        CheckConstraint("verdict IN ('pass', 'fail', 'border')", name="ck_production_vswr_verdict"),
        CheckConstraint(VSWR_AUTO_VERDICT, name="ck_production_vswr_auto_verdict"),
        CheckConstraint("repeat_set IS NULL OR repeat_of IS NOT NULL", name="ck_production_vswr_repeat_set"),
        CheckConstraint("uncertainty IS NULL OR uncertainty > 0", name="ck_production_vswr_uncertainty"),
        CheckConstraint("NOT verdict_manual OR length(trim(verdict_reason)) > 0", name="ck_production_vswr_manual_reason"),
        CheckConstraint("length(trim(file_name)) > 0", name="ck_production_vswr_file_name"),
        CheckConstraint("length(content) BETWEEN 1 AND 6291456", name="ck_production_vswr_file_size"),
        CheckConstraint("points >= 1", name="ck_production_vswr_points"),
        CheckConstraint(VSWR_LOSS_CHECK, name="ck_production_vswr_loss"),
        # 0258 (СТО ФРАК-002 п. 12.4.1): причина повторного измерения; в PostgreSQL второе — NOT VALID (старые строки без причины).
        CheckConstraint(VSWR_REMEASURE_TEXT, name="ck_production_vswr_remeasure_reason_text"),
        CheckConstraint(VSWR_REMEASURE_REQUIRED, name="ck_production_vswr_remeasure_reason"),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    serial_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_serials.id", ondelete="RESTRICT"), nullable=False)
    attempt: Mapped[int] = mapped_column(Integer(), nullable=False)
    instrument_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_instruments.id", ondelete="RESTRICT"), nullable=False, index=True)
    band_from_mhz: Mapped[Decimal] = mapped_column(Numeric(12, 3), nullable=False)
    band_to_mhz: Mapped[Decimal] = mapped_column(Numeric(12, 3), nullable=False)
    max_vswr: Mapped[Decimal] = mapped_column(Numeric(9, 4), nullable=False)
    max_vswr_mhz: Mapped[Decimal] = mapped_column(Numeric(12, 3), nullable=False)
    norm: Mapped[dict] = mapped_column(JSON, nullable=False)
    norm_vswr_max: Mapped[Decimal | None] = mapped_column(Numeric(9, 4), nullable=True)
    verdict: Mapped[str] = mapped_column(String(8), nullable=False)
    verdict_manual: Mapped[bool] = mapped_column(Boolean(), nullable=False)
    verdict_reason: Mapped[str] = mapped_column(Text(), nullable=False, default="")
    inspector_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("identity_users.id", ondelete="RESTRICT"), nullable=False, index=True)
    inspector_name: Mapped[str] = mapped_column(String(255), nullable=False)
    measured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    content: Mapped[bytes] = mapped_column(LargeBinary(), nullable=False, deferred=True)
    points: Mapped[int] = mapped_column(Integer(), nullable=False)
    file_meta: Mapped[dict] = mapped_column(JSON, nullable=False)
    trace: Mapped[list] = mapped_column(JSON, nullable=False)
    evidence_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    port_mapping: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    required_ends: Mapped[list | None] = mapped_column(JSON, nullable=True)
    end_results: Mapped[list | None] = mapped_column(JSON, nullable=True)
    complete: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    uncertainty: Mapped[Decimal | None] = mapped_column(Numeric(9, 4), nullable=True)
    repeat_of: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), ForeignKey(
        "production_vswr_measurements.id", ondelete="RESTRICT", name="fk_production_vswr_repeat_of"), nullable=True)
    repeat_set: Mapped[list | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    # Затухание сборки (0226): своё решение рядом с решением по КСВН; готовность изделия — худшее из двух.
    loss_peak_db: Mapped[Decimal | None] = mapped_column(Numeric(9, 3), nullable=True)
    loss_peak_mhz: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    loss_norm_db: Mapped[Decimal | None] = mapped_column(Numeric(9, 3), nullable=True)
    loss_verdict: Mapped[str] = mapped_column(String(16), nullable=False, default="undefined", server_default="undefined")
    # Причина «Измерить заново» (0258, СТО ФРАК-002 п. 12.4.1); NULL — первая попытка, решение контролёра, перемер старой серии.
    remeasure_reason: Mapped[str | None] = mapped_column(Text(), nullable=True)
    traces: Mapped[list[ProductionVswrTraceRow]] = relationship(lazy="selectin", order_by="ProductionVswrTraceRow.name")
    files: Mapped[list[ProductionVswrFileRow]] = relationship(lazy="selectin", order_by="ProductionVswrFileRow.end")


class ProductionVswrTraceRow(Base):
    __tablename__ = "production_vswr_traces"
    __table_args__ = (
        CheckConstraint("name IN ('S11', 'S22', 'S21', 'S12', 'A:S11', 'A:S22', 'B:S11', 'B:S22')", name="ck_production_vswr_trace_name"),
        CheckConstraint("points >= 2", name="ck_production_vswr_trace_points"),
        CheckConstraint(
            "(name IN ('S11', 'S22', 'A:S11', 'A:S22', 'B:S11', 'B:S22') AND quantity = 'vswr') OR "
            "(name IN ('S21', 'S12') AND quantity = 'magnitude')", name="ck_production_vswr_trace_quantity",
        ),
    )
    measurement_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey(
        "production_vswr_measurements.id", name="fk_production_vswr_trace_measurement", ondelete="RESTRICT",
    ), primary_key=True)
    name: Mapped[str] = mapped_column(String(8), primary_key=True)
    quantity: Mapped[str] = mapped_column(String(16), nullable=False)
    points: Mapped[int] = mapped_column(Integer, nullable=False)
    trace: Mapped[list] = mapped_column(JSON, nullable=False)
    samples: Mapped[list] = mapped_column(JSON, nullable=False, deferred=True)
    complex_samples: Mapped[list] = mapped_column(JSON, nullable=False, deferred=True)


class ProductionVswrFileRow(Base):
    __tablename__ = "production_vswr_files"
    __table_args__ = (
        CheckConstraint("assembly_end IN ('A', 'B')", name="ck_production_vswr_file_end"),
        CheckConstraint("length(trim(file_name)) > 0", name="ck_production_vswr_end_file_name"),
        CheckConstraint("length(content) BETWEEN 1 AND 2097152", name="ck_production_vswr_end_file_size"),
    )
    measurement_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey(
        "production_vswr_measurements.id", name="fk_production_vswr_file_measurement", ondelete="RESTRICT",
    ), primary_key=True)
    end: Mapped[str] = mapped_column("assembly_end", String(1), primary_key=True)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    content: Mapped[bytes] = mapped_column(LargeBinary(), nullable=False, deferred=True)
    file_meta: Mapped[dict] = mapped_column(JSON, nullable=False)


class ProductionQcDecisionRow(Base):
    __tablename__ = "production_qc_decisions"
    __table_args__ = (
        # 0269: решение по браку коробки — одно из трёх слов `DefectDisposition` (тот же список, что в миграции).
        CheckConstraint("disposition IN ({})".format(", ".join(f"'{item.value}'" for item in DefectDisposition)),
                        name="ck_production_qc_decision_disposition"),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    inspection_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_qc_inspections.id", ondelete="RESTRICT"), nullable=False, unique=True)
    disposition: Mapped[str] = mapped_column(String(64), nullable=False)
    decided_by: Mapped[str] = mapped_column(String(255), nullable=False)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    act_reference: Mapped[str] = mapped_column(Text(), nullable=False)


# 0269: журнал забракованных при приёмке коробки изделий (`qc_pieces.py`) — строка на изделие брака коробки, пока его
# судьба не решена до конца. Те же правила, что в миграции.
QC_REJECTED_PIECE_OUTCOMES = tuple(item.value for item in PieceOutcome)
QC_REJECTED_PIECE_CHECKS = {
    "ck_production_qc_rejected_piece_outcome": "outcome IS NULL OR outcome IN ({})".format(
        ", ".join(f"'{value}'" for value in QC_REJECTED_PIECE_OUTCOMES)),
    "ck_production_qc_rejected_piece_closed": "(outcome IS NULL) = (closed_at IS NULL)",
    "ck_production_qc_rejected_piece_closed_by": (
        "(outcome IS NULL AND closed_by IS NULL) OR "
        "(outcome IS NOT NULL AND closed_by IS NOT NULL AND length(trim(closed_by)) > 0)"),
    "ck_production_qc_rejected_piece_rework_box": (
        "outcome IS NULL OR outcome NOT IN ('accepted', 'rejected_again') OR rework_box_id IS NOT NULL"),
    "ck_production_qc_rejected_piece_released": "rework_box_id IS NULL OR released_at IS NOT NULL",
}


class ProductionQcRejectedPieceRow(Base):
    """Изделие брака коробки ОТК: открыто (`outcome` NULL) — ждёт решения, на доработке или сдано снова (коробка R);
    закрыто — списано, принято после доработки, допущено «как есть» или снова забраковано (новая строка той проверки).
    Открытая строка у изделия одна (частичный UNIQUE)."""
    __tablename__ = "production_qc_rejected_pieces"
    __table_args__ = (
        Index("ux_production_qc_rejected_piece_open", "serial_id", unique=True,
              sqlite_where=text("outcome IS NULL"), postgresql_where=text("outcome IS NULL")),
        Index("ix_production_qc_rejected_piece_serial", "serial_id"),
        *(CheckConstraint(rule, name=name) for name, rule in QC_REJECTED_PIECE_CHECKS.items()),
    )
    inspection_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("production_qc_inspections.id", ondelete="RESTRICT"), primary_key=True)
    serial_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("production_serials.id", ondelete="RESTRICT"), primary_key=True)
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rework_box_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("production_boxes.id", ondelete="RESTRICT"), nullable=True, index=True)
    outcome: Mapped[str | None] = mapped_column(String(32), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_by: Mapped[str | None] = mapped_column(String(255), nullable=True)


def _open_piece(serial_id_column):
    """EXISTS: у изделия открытая строка журнала брака коробки (0269)."""
    return select(ProductionQcRejectedPieceRow.serial_id).where(
        ProductionQcRejectedPieceRow.serial_id == serial_id_column,
        ProductionQcRejectedPieceRow.outcome.is_(None)).exists()


def _rejected_by_items():
    """EXISTS к строке проверки коробки: её брак ОТК решил ПО ИЗДЕЛИЯМ — у штук этого брака есть попытки ОТК изделий или
    попытка записана на коробку проверки (так закрывает коробки `qc_items.finalize_task_boxes`). Попытки у ДРУГИХ
    изделий задания не в счёт: брак, принятый числом, решается командами брака коробки всегда. Одно правило у команд
    (`qc_pieces.items_refusal`) и у списка (`by_items`)."""
    inspection, piece, review = ProductionQcInspectionRow, ProductionQcRejectedPieceRow, ProductionQcReviewRow
    own = select(piece.serial_id).where(piece.inspection_id == inspection.id).correlate(inspection)
    return select(review.id).where(or_(review.box_id == inspection.box_id, review.serial_id.in_(own))).correlate(
        inspection).exists()


def box_marks():
    """Две колонки к выборке замеров КСВН. `box_rejects` — сколько раз изделие забраковали коробкой ОТК (журнал 0269) до
    этого замера (0 — замер первой попытки, только такой покрывает группу: `qc_items.sample_vswr`). `before_rework` —
    после замера изделие переделывали, он не в счёт (`vswr.valid_now`): по браку коробки — замер не позже последней выдачи
    в доработку («как есть» прямо из брака пишет `released_at` той же минутой, что допуск, — это не выдача); по изделию —
    то же, что `qc_items.stands`: не позже открытия попытки после доработки или решения «Доработка»."""
    measurement, piece = ProductionVswrMeasurementRow, ProductionQcRejectedPieceRow
    inspection = ProductionQcInspectionRow
    rejects = select(func.count()).select_from(piece).join(inspection, inspection.id == piece.inspection_id).where(
        piece.serial_id == measurement.serial_id, inspection.inspected_at < measurement.measured_at,
    ).correlate(measurement).scalar_subquery()
    released = select(piece.serial_id).where(
        piece.serial_id == measurement.serial_id, piece.released_at >= measurement.measured_at,
        or_(piece.outcome.is_(None), piece.outcome != PieceOutcome.CONCEDED.value, piece.released_at < piece.closed_at),
    ).correlate(measurement).exists()
    review = ProductionQcReviewRow
    reworked = select(review.id).where(review.serial_id == measurement.serial_id, or_(
        and_(review.attempt > 1, review.opened_at >= measurement.measured_at),
        and_(review.state == "rework", review.decided_at >= measurement.measured_at),
        and_(review.disposition == DefectDisposition.REWORK.value, review.disposed_at >= measurement.measured_at),
    )).correlate(measurement).exists()
    return rejects.label("box_rejects"), or_(released, reworked).label("before_rework")


def _sql_values(values) -> str:
    return ", ".join(f"'{value}'" for value in values)


# 0224: ОТК по изделиям — попытка изделия и её чек-лист (qc_items.py). Те же правила, что в миграции.
QC_REVIEW_CHECKS = {
    "ck_production_qc_review_state": "state IN ('open', 'accepted', 'rework', 'rejected')",
    "ck_production_qc_review_attempt": "attempt >= 1",
    "ck_production_qc_review_version": "version >= 1",
    "ck_production_qc_review_decided": (
        "(state = 'open' AND decided_at IS NULL) OR "
        "(state <> 'open' AND decided_at IS NOT NULL AND inspector_id IS NOT NULL AND length(trim(inspector_name)) > 0)"),
    "ck_production_qc_review_rework_reason": "state <> 'rework' OR length(trim(reason)) > 0",
    "ck_production_qc_review_reject": (
        "(state = 'rejected' AND defect_number IS NOT NULL AND length(trim(defect_character)) > 0 "
        "AND length(trim(defect_description)) > 0) OR (state <> 'rejected' AND defect_number IS NULL)"),
    "ck_production_qc_review_disposition": (
        "(disposition IS NULL AND disposed_at IS NULL) OR (state = 'rejected' AND "
        f"disposition IN ({_sql_values(item.value for item in DefectDisposition)})"
        " AND disposed_at IS NOT NULL AND length(trim(disposed_by)) > 0 AND length(trim(act_reference)) > 0)"),
    "ck_production_qc_review_box": (
        "box_id IS NULL OR state = 'accepted' OR "
        "(state = 'rejected' AND disposition IN ('Списание', 'Использовать как есть'))"),
}
QC_REVIEW_CHECK_CHECKS = {
    "ck_production_qc_review_check_kind": f"kind IN ({_sql_values(QC_CHECK_KINDS)})",
    "ck_production_qc_review_check_position": "position >= 1",
    "ck_production_qc_review_check_title": "length(trim(title)) > 0",
    "ck_production_qc_review_check_result": (
        "result IS NULL OR (result IN ('ok', 'fail') AND checked_at IS NOT NULL AND length(trim(checked_by)) > 0)"),
    "ck_production_qc_review_check_vswr": "vswr_measurement_id IS NULL OR kind = 'vswr'",
}


class ProductionQcReviewRow(Base):
    __tablename__ = "production_qc_reviews"
    __table_args__ = (
        UniqueConstraint("serial_id", "attempt", name="uq_production_qc_review_serial_attempt"),
        UniqueConstraint("defect_number", name="uq_production_qc_review_defect_number"),
        Index("ux_production_qc_review_open", "serial_id", unique=True,
              sqlite_where=text("state = 'open'"), postgresql_where=text("state = 'open'")),
        *(CheckConstraint(sql, name=name) for name, sql in QC_REVIEW_CHECKS.items()),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    serial_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_serials.id", ondelete="RESTRICT"), nullable=False, index=True)
    attempt: Mapped[int] = mapped_column(Integer(), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer(), nullable=False)
    etk_revision: Mapped[int | None] = mapped_column(Integer(), nullable=True)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    box_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_boxes.id", ondelete="RESTRICT"), nullable=True, index=True)
    inspector_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), ForeignKey("identity_users.id", ondelete="RESTRICT"), nullable=True)
    inspector_name: Mapped[str] = mapped_column(String(255), nullable=False, server_default="")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reason: Mapped[str] = mapped_column(Text(), nullable=False, server_default="")
    defect_number: Mapped[str | None] = mapped_column(String(20), nullable=True)
    defect_character: Mapped[str] = mapped_column(String(255), nullable=False, server_default="")
    defect_description: Mapped[str] = mapped_column(Text(), nullable=False, server_default="")
    disposition: Mapped[str | None] = mapped_column(String(32), nullable=True)
    disposed_by: Mapped[str] = mapped_column(String(255), nullable=False, server_default="")
    disposed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    act_reference: Mapped[str] = mapped_column(Text(), nullable=False, server_default="")
    checks: Mapped[list[ProductionQcReviewCheckRow]] = relationship(
        lazy="selectin", order_by="ProductionQcReviewCheckRow.position")


class ProductionQcReviewCheckRow(Base):
    __tablename__ = "production_qc_review_checks"
    __table_args__ = tuple(CheckConstraint(sql, name=name) for name, sql in QC_REVIEW_CHECK_CHECKS.items())
    review_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_qc_reviews.id", ondelete="RESTRICT"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer(), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    criterion: Mapped[str] = mapped_column(Text(), nullable=False, server_default="")
    source: Mapped[str] = mapped_column(Text(), nullable=False, server_default="")
    tools: Mapped[str] = mapped_column(Text(), nullable=False, server_default="")
    required: Mapped[bool] = mapped_column(Boolean(), nullable=False)
    result: Mapped[str | None] = mapped_column(String(8), nullable=True)
    value: Mapped[str] = mapped_column(Text(), nullable=False, server_default="")
    instrument_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_instruments.id", ondelete="RESTRICT"), nullable=True)
    vswr_measurement_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_vswr_measurements.id", ondelete="RESTRICT"), nullable=True)
    checked_by: Mapped[str] = mapped_column(String(255), nullable=False, server_default="")
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# 0246: дефекты отсеянного при приёмке партией ОТК изделия (qc_items.accept_batch). Те же правила, что в миграции.
QC_REVIEW_DEFECT_CHECKS = {
    "ck_production_qc_review_defect_position": "position >= 1",
    "ck_production_qc_review_defect_name": "length(trim(name)) > 0",
    "ck_production_qc_review_defect_location": "length(trim(location)) > 0",
    "ck_production_qc_review_defect_code": "code IS NULL OR length(trim(code)) > 0",
}


class ProductionQcReviewDefectRow(Base):
    __tablename__ = "production_qc_review_defects"
    __table_args__ = (
        UniqueConstraint("review_id", "position", name="uq_production_qc_review_defect_position"),
        *(CheckConstraint(sql, name=name) for name, sql in QC_REVIEW_DEFECT_CHECKS.items()),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    review_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("production_qc_reviews.id", ondelete="CASCADE"), nullable=False, index=True)
    position: Mapped[int] = mapped_column(Integer(), nullable=False)
    code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    defect_class: Mapped[str | None] = mapped_column(String(32), nullable=True)
    location: Mapped[str] = mapped_column(String(500), nullable=False)


_HYDRATE_CHUNK = 500  # task ids per IN list: well under SQLite's and PostgreSQL's bound-parameter limits


class SqlAlchemyProductionRepository:
    def __init__(self, session: Session, resources=None):
        self.session = session
        self.resources = resources
        self._project_lock_scope = None

    def _domain(self, row: ProductionTaskRow) -> ProductionTask:
        return self._domains((row,))[0]

    def _domains(self, rows) -> list[ProductionTask]:
        """Tasks with their operations, shares, input edges and team — four reads per chunk of tasks, not per task
        (the cutting queue lists every running task once a minute). Same order and values as one task at a time."""
        rows = list(rows)
        if not rows:
            return []
        operation_rows: dict[UUID, list[ProductionOperationRow]] = {}
        by_operation: dict[UUID, list[OperationShare]] = {}
        inputs: dict[UUID, list[OperationInput]] = {}
        teams: dict[UUID, list[UUID]] = {}
        share_row = ProductionOperationOperatorRow
        edge, consumer, source = ProductionOperationInputRow, ProductionOperationRow, aliased(ProductionOperationRow)
        ids = [row.id for row in rows]
        for start in range(0, len(ids), _HYDRATE_CHUNK):
            chunk = ids[start:start + _HYDRATE_CHUNK]
            for operation in self.session.scalars(
                select(ProductionOperationRow).where(ProductionOperationRow.task_id.in_(chunk))
                .order_by(ProductionOperationRow.task_id, ProductionOperationRow.position)
            ):
                operation_rows.setdefault(operation.task_id, []).append(operation)
            # Колонки, а не строки ORM: add() удаляет и заново вставляет доли с теми же ключами.
            for share in self.session.execute(
                select(
                    share_row.operation_id, share_row.operator_id, share_row.quantity, share_row.planned_start,
                    share_row.planned_finish, share_row.started_at, share_row.finished_at,
                )
                .join(ProductionOperationRow, ProductionOperationRow.id == ProductionOperationOperatorRow.operation_id)
                .where(ProductionOperationRow.task_id.in_(chunk))
                .order_by(ProductionOperationOperatorRow.operation_id, ProductionOperationOperatorRow.position)
            ):
                by_operation.setdefault(share.operation_id, []).append(OperationShare(
                    share.operator_id, share.quantity, share.planned_start, share.planned_finish,
                    share.started_at, share.finished_at,
                ))
            # Входы — тоже колонками (add() переписывает рёбра), по возрастанию номера операции-входа.
            for item in self.session.execute(
                select(edge.operation_id, edge.input_operation_id, edge.per_unit, edge.transfer_batch)
                .join(consumer, consumer.id == edge.operation_id)
                .join(source, source.id == edge.input_operation_id)
                .where(consumer.task_id.in_(chunk))
                .order_by(edge.operation_id, source.position)
            ):
                inputs.setdefault(item.operation_id, []).append(
                    OperationInput(item.input_operation_id, item.per_unit, item.transfer_batch)
                )
            for task_id, operator_id in self.session.execute(
                select(ProductionTaskTeamRow.task_id, ProductionTaskTeamRow.operator_id)
                .where(ProductionTaskTeamRow.task_id.in_(chunk))
                .order_by(ProductionTaskTeamRow.task_id, ProductionTaskTeamRow.position)
            ):
                teams.setdefault(task_id, []).append(operator_id)
        return [ProductionTask(
            id=row.id, number=row.number, source_idempotency_key=row.source_idempotency_key,
            source_fingerprint=row.source_fingerprint, version=row.version, created_at=row.created_at,
            project=row.project, item=row.item, name=row.name, quantity=row.quantity,
            fulfillment_request_id=row.fulfillment_request_id, deadline=row.deadline,
            status=ProductionStatus(row.status), launched_by=row.launched_by, handed_to=row.handed_to or "",
            operations=tuple(ProductionOperation(
                id=operation.id, position=operation.position, code=operation.code,
                stage=operation.stage, description=operation.description,
                seconds_per_unit=operation.seconds_per_unit, setup_seconds=operation.setup_seconds,
                norm_seconds=operation.norm_seconds,
                assigned_by=operation.assigned_by,
                shares=tuple(by_operation.get(operation.id, ())),
                stage_key=operation.stage_key,
                inputs=tuple(inputs.get(operation.id, ())),
                etk_ops=_etk_ops_domain(operation.etk_ops),
            ) for operation in operation_rows.get(row.id, ())),
            techcard_id=row.techcard_id, techcard_revision=row.techcard_revision, qc_norm_revision=row.qc_norm_revision,
            flow_mode=FlowMode(row.flow_mode or FlowMode.MIXED.value),
            transfer_batch=row.transfer_batch, early_quantity=row.early_quantity, team=tuple(teams.get(row.id, ())),
            finished_at=row.finished_at, finished_by=row.finished_by,
            finish_basis=FinishBasis(row.finish_basis) if row.finish_basis else None,
            finished_short=row.finished_short or 0,
        ) for row in rows]

    def get(self, task_id: UUID) -> ProductionTask | None:
        row = self.session.get(ProductionTaskRow, task_id)
        return self._domain(row) if row is not None else None

    def get_many(self, task_ids) -> dict[UUID, ProductionTask]:
        """Several tasks in one batched read (missing ids are absent from the result)."""
        ids = list(dict.fromkeys(task_ids))
        rows = []
        for start in range(0, len(ids), _HYDRATE_CHUNK):
            rows.extend(self.session.scalars(select(ProductionTaskRow).where(
                ProductionTaskRow.id.in_(ids[start:start + _HYDRATE_CHUNK]))))
        return {task.id: task for task in self._domains(rows)}

    def by_idempotency_key(self, key: str) -> ProductionTask | None:
        row = self.session.scalar(select(ProductionTaskRow).where(ProductionTaskRow.source_idempotency_key == key))
        return self._domain(row) if row is not None else None

    def list(self, limit: int = 200, after_id: UUID | None = None) -> list[ProductionTask]:
        statement = select(ProductionTaskRow)
        if after_id is not None:
            cursor = self.session.get(ProductionTaskRow, after_id)
            if cursor is None:
                return []
            statement = statement.where(or_(
                ProductionTaskRow.created_at < cursor.created_at,
                and_(ProductionTaskRow.created_at == cursor.created_at, ProductionTaskRow.id < cursor.id),
            ))
        rows = self.session.scalars(
            statement.order_by(ProductionTaskRow.created_at.desc(), ProductionTaskRow.id.desc()).limit(limit)
        )
        return self._domains(rows)

    def for_project(self, project: str) -> list[ProductionTask]:
        """Все задания одного проекта (точно по `normalize_project_number`, по индексу ключа), старые первыми."""
        key = normalize_project_number(project)
        if not key:
            return []
        rows = self.session.scalars(
            select(ProductionTaskRow)
            .where(or_(ProductionTaskRow.project_key == key, ProductionTaskRow.project_key.is_(None)))
            .order_by(ProductionTaskRow.created_at, ProductionTaskRow.id)
        )
        return self._domains(row for row in rows if normalize_project_number(row.project) == key)

    def with_status(self, status: ProductionStatus) -> list[ProductionTask]:
        """Все задания в статусе (по индексу статуса), старые первыми — без общего лимита ленты."""
        rows = self.session.scalars(
            select(ProductionTaskRow).where(ProductionTaskRow.status == status.value)
            .order_by(ProductionTaskRow.created_at, ProductionTaskRow.id)
        )
        return self._domains(rows)

    def launched_kits(self) -> set[tuple[str, str]]:
        """(проект, КБ) каждого не отменённого задания — «по этому КБ задание уже есть» без чтения самих заданий
        («Цех сейчас»: ЭТК не выдана — задание не запустить)."""
        return {(project, item) for project, item in self.session.execute(
            select(ProductionTaskRow.project, ProductionTaskRow.item)
            .where(ProductionTaskRow.status != ProductionStatus.CANCELLED.value).distinct())}

    def for_operator(self, operator_id: UUID, limit: int = 300) -> list[ProductionTask]:
        """Задания, где оператор назначен хотя бы на одну операцию (экран «Мои задания»), свежие первыми."""
        ids = select(ProductionOperationRow.task_id).join(
            ProductionOperationOperatorRow, ProductionOperationOperatorRow.operation_id == ProductionOperationRow.id,
        ).where(ProductionOperationOperatorRow.operator_id == operator_id)
        rows = self.session.scalars(select(ProductionTaskRow).where(ProductionTaskRow.id.in_(ids)).order_by(
            ProductionTaskRow.created_at.desc(), ProductionTaskRow.id.desc(),
        ).limit(limit))
        return self._domains(rows)

    def planned(self, since: datetime) -> list[ProductionTask]:
        """Живые задания, где у кого-то есть окно, кончающееся не раньше since — только их двигает план по факту."""
        ids = select(ProductionOperationRow.task_id).join(
            ProductionOperationOperatorRow, ProductionOperationOperatorRow.operation_id == ProductionOperationRow.id,
        ).where(ProductionOperationOperatorRow.planned_finish >= since)
        rows = self.session.scalars(select(ProductionTaskRow).where(
            ProductionTaskRow.id.in_(ids),
            ProductionTaskRow.status == ProductionStatus.RUNNING.value,
            ProductionTaskRow.handed_to == "",
        ).order_by(ProductionTaskRow.created_at, ProductionTaskRow.id))
        return self._domains(rows)

    def lock_projects(
        self, task_ids: Sequence[UUID] = (), *, projects: Sequence[str] = (), planned_since: datetime | None = None,
    ) -> None:
        """Take every run lock before task locks/writes, in Shipping's normalized project-name order.

        PostgreSQL transaction advisory locks are reentrant: add/lock/delete can safely take them again.
        Reflow callers include all potentially shifted work before locking their initial task.
        """
        self._lock_projects(task_ids, projects=projects, planned_since=planned_since, pin_scope=True)

    def _lock_projects(
        self, task_ids: Sequence[UUID] = (), *, projects: Sequence[str] = (),
        planned_since: datetime | None = None, pin_scope: bool = False,
    ) -> None:
        with self.session.no_autoflush:
            requested = {normalize_project_number(project) for project in projects}
            scope = ProductionTaskRow.id.in_(task_ids)
            if planned_since is not None:
                planned = select(ProductionOperationRow.task_id).join(
                    ProductionOperationOperatorRow, ProductionOperationOperatorRow.operation_id == ProductionOperationRow.id,
                ).where(ProductionOperationOperatorRow.planned_finish >= planned_since)
                scope = or_(scope, and_(
                    ProductionTaskRow.id.in_(planned),
                    ProductionTaskRow.status == ProductionStatus.RUNNING.value,
                    ProductionTaskRow.handed_to == "",
                ))
            if task_ids or planned_since is not None:
                requested.update(normalize_project_number(project) for project in self.session.scalars(
                    select(ProductionTaskRow.project).where(scope),
                ))
            transaction = self.session.get_transaction() or self.session.begin()
            pinned = self._project_lock_scope
            if pinned is not None and pinned[0] is transaction:
                # A concurrent assignment/move may enlarge a reflow after discovery. Never acquire
                # its new project behind locks/writes already held: abort this transaction instead.
                if not requested <= pinned[1]:
                    raise ConcurrentProductionUpdate("Состав проектов плана изменился — обновите и повторите")
            for project in sorted(requested):
                lock_project_run(self.session, project)
            if pin_scope and (pinned is None or pinned[0] is not transaction):
                # This bounds discovery, not a lock cache; calls still reacquire reentrantly so a
                # savepoint rollback cannot leave a falsely remembered advisory lock.
                self._project_lock_scope = (self.session.get_transaction(), requested)

    def try_lock(self, task_id: UUID) -> bool:
        """`lock` без ожидания, в том же порядке (проект, потом строка задания): False — занято сейчас или задания нет."""
        project = self.session.scalar(select(ProductionTaskRow.project).where(ProductionTaskRow.id == task_id))
        if project is None or not try_lock_project_run(self.session, project):
            return False
        if self.session.scalar(select(ProductionTaskRow.id).where(ProductionTaskRow.id == task_id).with_for_update(skip_locked=True)) is None:
            return False
        self.lock(task_id)
        return True

    def lock(self, task_id: UUID) -> None:
        """Строка задания под замок до конца транзакции и свежие значения: факты двух монтажников по одному
        заданию идут по очереди (PostgreSQL; SQLite и так пишет по одному)."""
        # Match add()/delete(): waiting for a project while holding its task row would deadlock
        # against a cancellation/restoration that already holds the project and needs that row.
        self._lock_projects((task_id,))
        self.session.scalar(
            select(ProductionTaskRow).where(ProductionTaskRow.id == task_id)
            .with_for_update().execution_options(populate_existing=True)
        )
        self.session.scalars(
            select(ProductionOperationRow).where(ProductionOperationRow.task_id == task_id)
            .execution_options(populate_existing=True)
        ).all()

    def reserve_number(self) -> str:
        row = self.session.scalar(select(ProductionSequenceRow).where(ProductionSequenceRow.name == "task").with_for_update())
        if row is None:
            row = ProductionSequenceRow(name="task", value=0)
            self.session.add(row)
            self.session.flush()
        row.value += 1
        return f"ПЗ-{row.value:04d}"

    def last_launch_seqs(self, techcard_ids: Sequence[UUID]) -> dict[UUID, int]:
        """Последний номер запуска каждой из техкарт (нет заданий — техкарты нет в ответе)."""
        if not techcard_ids:
            return {}
        return {
            techcard_id: int(seq) for techcard_id, seq in self.session.execute(
                select(ProductionTaskRow.techcard_id, func.max(ProductionTaskRow.launch_seq))
                .where(ProductionTaskRow.techcard_id.in_(set(techcard_ids)))
                .group_by(ProductionTaskRow.techcard_id)
            ) if seq is not None
        }

    def add(self, task: ProductionTask, launch_seq: int | None = None) -> None:
        # Creation, cancellation and restoration change the catalog used by whole-order packing.
        # Take its transaction lock before any resource or task write; a move affects both orders.
        with self.session.no_autoflush:
            self._lock_projects((task.id,), projects=(task.project,))
            row = self.session.get(ProductionTaskRow, task.id)
            if row is not None:
                SqlAlchemyCuttingRepository(self.session).check_task_change(self.get(task.id), task)
        # The pinned revision as stored before this save: the cutting rows refuse only a save that re-pins the task.
        previous_revision = row.techcard_revision if row is not None else task.techcard_revision
        if self.resources is not None:
            self.resources.record_task(task)
        if row is None:
            # Номер запуска пишется только при создании задания; потом он не меняется.
            row = ProductionTaskRow(id=task.id, launch_seq=launch_seq)
            self.session.add(row)
        row.number = task.number
        row.source_idempotency_key = task.source_idempotency_key
        row.source_fingerprint = task.source_fingerprint
        row.version = task.version
        row.created_at = task.created_at
        row.project = task.project
        row.item = task.item
        row.name = task.name
        row.quantity = task.quantity
        row.fulfillment_request_id = task.fulfillment_request_id
        row.deadline = task.deadline
        row.status = task.status.value
        row.launched_by = task.launched_by
        row.handed_to = task.handed_to
        row.techcard_id = task.techcard_id
        row.techcard_revision = task.techcard_revision
        row.qc_norm_revision = task.qc_norm_revision
        row.flow_mode = task.flow_mode.value
        row.transfer_batch = task.transfer_batch
        row.early_quantity = task.early_quantity
        row.finished_at = task.finished_at
        row.finished_by = task.finished_by
        row.finish_basis = task.finish_basis.value if task.finish_basis else None
        row.finished_short = task.finished_short
        try:
            self.session.flush()
        except IntegrityError as error:
            # Тот же номер запуска этой КБ уже занят другим запуском из того же состояния.
            if launch_seq is not None and "launch_seq" in str(error.orig):
                raise DuplicateLaunch() from error
            raise
        stored_team = tuple(self.session.scalars(
            select(ProductionTaskTeamRow.operator_id).where(ProductionTaskTeamRow.task_id == task.id)
            .order_by(ProductionTaskTeamRow.position)
        ))
        if stored_team != task.team:
            self.session.execute(delete(ProductionTaskTeamRow).where(ProductionTaskTeamRow.task_id == task.id))
            self.session.flush()
            self.session.add_all(
                ProductionTaskTeamRow(task_id=task.id, operator_id=operator_id, position=position)
                for position, operator_id in enumerate(task.team)
            )
        existing = {item.id: item for item in self.session.scalars(select(ProductionOperationRow).where(ProductionOperationRow.task_id == task.id))}
        # Рёбра графа переписываются целиком, и только когда граф изменился (назначения его не трогают).
        edge = ProductionOperationInputRow
        owners = edge.operation_id.in_([*existing, *(operation.id for operation in task.operations)])
        stored_edges = {
            (item.operation_id, item.input_operation_id): (item.per_unit, item.transfer_batch)
            for item in self.session.execute(
                select(edge.operation_id, edge.input_operation_id, edge.per_unit, edge.transfer_batch).where(owners)
            )
        }
        wanted_edges = {
            (operation.id, item.input_operation_id): (item.per_unit, item.transfer_batch)
            for operation in task.operations for item in operation.inputs
        }
        rewrite_edges = stored_edges != wanted_edges
        if rewrite_edges:
            self.session.execute(delete(edge).where(owners))
        for operation in task.operations:
            stored = existing.pop(operation.id, None)
            if stored is None:
                stored = ProductionOperationRow(id=operation.id, task_id=task.id)
                self.session.add(stored)
            stored.position = operation.position
            stored.code = operation.code
            stored.stage = operation.stage
            stored.description = operation.description
            stored.seconds_per_unit = operation.seconds_per_unit
            stored.setup_seconds = operation.setup_seconds
            stored.norm_seconds = operation.norm_seconds
            stored.planned_start = operation.planned_start
            stored.planned_finish = operation.planned_finish
            stored.assigned_by = operation.assigned_by
            stored.stage_key = operation.stage_key
            if stored.etk_ops != _etk_ops_json(operation):
                stored.etk_ops = _etk_ops_json(operation)
            for item in operation.inputs if rewrite_edges else ():
                self.session.add(ProductionOperationInputRow(
                    id=uuid4(), operation_id=operation.id, input_operation_id=item.input_operation_id,
                    per_unit=item.per_unit, transfer_batch=item.transfer_batch,
                ))
            self.session.execute(delete(ProductionOperationOperatorRow).where(ProductionOperationOperatorRow.operation_id == operation.id))
            for position, share in enumerate(operation.shares):
                self.session.add(ProductionOperationOperatorRow(
                    operation_id=operation.id, operator_id=share.operator_id, position=position,
                    quantity=share.quantity, planned_start=share.planned_start, planned_finish=share.planned_finish,
                    started_at=share.started_at, finished_at=share.finished_at,
                ))
        for stale in existing.values():
            self.session.delete(stale)
        SqlAlchemyCuttingRepository(self.session).task_changed(task, previous_revision=previous_revision)

    def worked(self, task_ids) -> set[UUID]:
        """Задания со следом работы: короб, сессия, выработка, брак или «взял/закончил» в доле монтажника."""
        ids = list(task_ids)
        if not ids:
            return set()
        found: set[UUID] = set()
        for column in (ProductionBoxRow.task_id, ProductionWorkSessionRow.task_id,
                       ProductionOutputRow.task_id, ProductionDefectRow.task_id, ProductionTaskDeliveryRow.task_id):
            found.update(self.session.scalars(select(column).where(column.in_(ids)).distinct()))
        share = ProductionOperationOperatorRow
        found.update(self.session.scalars(
            select(ProductionOperationRow.task_id)
            .join(share, share.operation_id == ProductionOperationRow.id)
            .where(ProductionOperationRow.task_id.in_(ids), or_(share.started_at.is_not(None), share.finished_at.is_not(None)))
            .distinct()
        ))
        return found

    def marks_issued(self, task_ids) -> set[UUID]:
        """Задания, номера меток которых выданы на экран ЭТК (MARKS_ISSUED_EVENT): надписи могли напечатать."""
        ids = list(task_ids)
        if not ids:
            return set()
        return set(self.session.scalars(
            select(AuditEventRow.aggregate_id)
            .where(AuditEventRow.aggregate_id.in_(ids), AuditEventRow.event_type == MARKS_ISSUED_EVENT)
            .distinct()
        ))

    def mark_events(self, task_ids) -> list[MarkEvent]:
        """Освобождения номеров меток (отменено без работы) и возвраты в работу заданий — для mark_serial_range."""
        ids = list(task_ids)
        if not ids:
            return []
        rows = self.session.execute(
            select(AuditEventRow.aggregate_id, AuditEventRow.event_type, AuditEventRow.occurred_at, AuditEventRow.details)
            .where(AuditEventRow.aggregate_id.in_(ids),
                   AuditEventRow.event_type.in_((MARKS_RELEASED_EVENT, RESTORED_EVENT)))
        )
        return [
            MarkEvent(task_id, at, kind == MARKS_RELEASED_EVENT, str((details or {}).get("after") or ""))
            for task_id, kind, at, details in rows
        ]

    def printed_factory_numbers(self, task_ids) -> dict[UUID, str]:
        """Задания с напечатанным заводским номером → первый номер: номера хранятся и этикетки с «№ изделия» выданы
        (MARKS_ISSUED_EVENT — печать, «Отметить напечатанные вне ERP», ЭТК с надписями). 0222: такой номер не
        освобождается — задание только отменяют. Номера, выданные при запуске (01.12) заданию без выданных этикеток,
        нигде не напечатаны и уходят с удалённым заданием (решено агентом: иначе удаление проекта и откат автоплана
        перестали бы убирать задания, по которым ничего не сделано)."""
        issued = self.marks_issued(task_ids)
        if not issued:
            return {}
        rows = self.session.execute(select(ProductionSerialRow.task_id, func.min(ProductionSerialRow.factory_number)).where(
            ProductionSerialRow.task_id.in_(issued), ProductionSerialRow.factory_number.is_not(None),
        ).group_by(ProductionSerialRow.task_id))
        return {task_id: number for task_id, number in rows}

    def evidenced(self, task_ids) -> set[UUID]:
        """Задания, за изделиями которых стоят записи: замер КСВН, проверка ОТК, сеанс ВАЦ или подключение в нём. `worked` их
        не видит: ВАЦ и ОТК берут и изделие, по которому в «Заданиях» никто не нажал «Начать». Такие записи не удаляются
        (0273), значит, и задание тоже. Паспорт без замера или приёмки не выдаётся — отдельно не ищется."""
        ids = list(task_ids)
        if not ids:
            return set()
        serial = ProductionSerialRow
        found = set(self.session.scalars(select(serial.task_id).where(serial.task_id.in_(ids), or_(
            select(ProductionVswrMeasurementRow.id).where(ProductionVswrMeasurementRow.serial_id == serial.id).exists(),
            select(ProductionQcReviewRow.id).where(ProductionQcReviewRow.serial_id == serial.id).exists(),
        )).distinct()))
        for column in (VnaSessionRow.task_id, VnaBenchItemRow.task_id):
            found.update(self.session.scalars(select(column).where(column.in_(ids)).distinct()))
        return found

    def delete(self, task_id: UUID) -> None:
        """Delete an unworked task and its route under the same project lock as packing, and under the lock of its row: a
        measurement being recorded holds only that one — it is waited for and seen below."""
        self.lock(task_id)
        if SqlAlchemyCuttingRepository(self.session).preserve_task(task_id):
            raise ProductionValidationError("Задание входит в историю резки — используйте отмену")
        numbered = self.printed_factory_numbers([task_id]).get(task_id)
        if numbered is not None:
            raise ProductionValidationError(f"У задания напечатан заводской номер {numbered} — используйте отмену")
        if self.evidenced([task_id]):
            raise ProductionValidationError("По изделиям задания есть замер, проверка ОТК или сеанс ВАЦ — используйте отмену")
        if self.resources is not None:
            self.resources.remove_task(task_id)
        operations = select(ProductionOperationRow.id).where(ProductionOperationRow.task_id == task_id)
        self.session.execute(delete(ProductionOperationInputRow).where(ProductionOperationInputRow.operation_id.in_(operations)))
        self.session.execute(delete(ProductionOperationOperatorRow).where(ProductionOperationOperatorRow.operation_id.in_(operations)))
        self.session.execute(delete(ProductionSerialRow).where(ProductionSerialRow.task_id == task_id))
        self.session.execute(delete(ProductionTaskTeamRow).where(ProductionTaskTeamRow.task_id == task_id))
        self.session.execute(delete(ProductionOperationRow).where(ProductionOperationRow.task_id == task_id))
        with purge_allowed(self.session, "task_deleted"):   # строки базового плана уходят каскадом (0118)
            self.session.execute(delete(ProductionTaskRow).where(ProductionTaskRow.id == task_id))


class SqlAlchemyDeliveryRepository:
    """«Сдано N шт» площадки (ЖУК) по заданиям."""

    def __init__(self, session: Session): self.session = session

    @staticmethod
    def _domain(row: ProductionTaskDeliveryRow) -> TaskDelivery:
        return TaskDelivery(
            id=row.id, task_id=row.task_id, site=row.site, quantity=row.quantity,
            delivered_at=row.delivered_at, delivered_by=row.delivered_by,
            cancelled_at=row.cancelled_at, cancelled_by=row.cancelled_by,
        )

    def for_task(self, task_id: UUID) -> list[TaskDelivery]:
        rows = self.session.scalars(
            select(ProductionTaskDeliveryRow).where(ProductionTaskDeliveryRow.task_id == task_id)
            .order_by(ProductionTaskDeliveryRow.delivered_at, ProductionTaskDeliveryRow.id)
        )
        return [self._domain(row) for row in rows]

    def totals(self, task_ids) -> dict[UUID, int]:
        """Сдано (без отменённых) по заданиям — одним запросом для списка заданий."""
        ids = list(task_ids)
        if not ids:
            return {}
        rows = self.session.execute(
            select(ProductionTaskDeliveryRow.task_id, func.sum(ProductionTaskDeliveryRow.quantity))
            .where(ProductionTaskDeliveryRow.task_id.in_(ids), ProductionTaskDeliveryRow.cancelled_at.is_(None))
            .group_by(ProductionTaskDeliveryRow.task_id)
        )
        return {task_id: int(total or 0) for task_id, total in rows}

    def save(self, delivery: TaskDelivery) -> None:
        row = self.session.get(ProductionTaskDeliveryRow, delivery.id)
        if row is None:
            row = ProductionTaskDeliveryRow(id=delivery.id)
            self.session.add(row)
        row.task_id = delivery.task_id
        row.site = delivery.site
        row.quantity = delivery.quantity
        row.delivered_at = delivery.delivered_at
        row.delivered_by = delivery.delivered_by
        row.cancelled_at = delivery.cancelled_at
        row.cancelled_by = delivery.cancelled_by


class SqlAlchemyOperatorRepository:
    def __init__(self, session: Session): self.session = session

    @staticmethod
    def _domain(row: IdentityUserRow) -> Operator:
        return Operator(
            row.id, row.name, row.site or "", row.active, row.department or "",
            shop_worker=bool(row.shop_worker), site_master=bool(row.site_master),
        )

    def get(self, operator_id: UUID) -> Operator | None:
        row = self.session.get(IdentityUserRow, operator_id)
        return self._domain(row) if row is not None else None

    def names(self, operator_ids) -> dict[UUID, str]:
        """id → ФИО для многих сотрудников одним запросом (порциями по 500), неактивные тоже."""
        ids = list(dict.fromkeys(operator_ids))
        found: dict[UUID, str] = {}
        for start in range(0, len(ids), 500):
            rows = self.session.execute(
                select(IdentityUserRow.id, IdentityUserRow.name).where(IdentityUserRow.id.in_(ids[start:start + 500]))
            )
            found.update({row_id: name for row_id, name in rows})
        return found

    def list(self) -> list[Operator]:
        rows = self.session.scalars(select(IdentityUserRow).where(IdentityUserRow.active.is_(True)).order_by(IdentityUserRow.name))
        return [self._domain(row) for row in rows]


def _xact_lock(session: Session, name: str, value: object = "all") -> None:
    """PostgreSQL: one writer of this table set (or of one `value`, e.g. a project) at a time until commit; SQLite
    writers are already serialized."""
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock_key(name, value)})


class SqlAlchemyCalendarRepository:
    def __init__(self, session: Session): self.session = session

    def lock(self) -> None:
        _xact_lock(self.session, "production-calendar")

    def holidays(self) -> frozenset[date]:
        return frozenset(self.session.scalars(select(ProductionHolidayRow.day)))

    def holiday_on(self, day: date) -> bool:
        """Один день — запросом по дню (опрос «Моих заданий» раз в минуту не читает весь календарь)."""
        return self.session.scalar(select(ProductionHolidayRow.day).where(ProductionHolidayRow.day == day).limit(1)) is not None

    def absent_on(self, operator_id: UUID, day: date) -> bool:
        return self.session.scalar(select(ProductionAbsenceRow.id).where(
            ProductionAbsenceRow.operator_id == operator_id,
            ProductionAbsenceRow.from_date <= day, ProductionAbsenceRow.to_date >= day,
        ).limit(1)) is not None

    def absences(self) -> list[Absence]:
        rows = self.session.scalars(select(ProductionAbsenceRow).order_by(ProductionAbsenceRow.from_date, ProductionAbsenceRow.id))
        return [
            Absence(row.id, row.operator_id, row.from_date, row.to_date, row.kind, row.leave_request_id) for row in rows
        ]

    def shift(self) -> WorkShift:
        row = self.session.get(ProductionShiftRow, 1)
        if row is None:
            return DEFAULT_SHIFT
        def clock(minutes: int) -> time:
            return time(minutes // 60, minutes % 60)
        return WorkShift(
            weekdays=tuple(int(value) for value in row.weekdays.split(",") if value != ""),
            start=clock(row.start_minutes), finish=clock(row.finish_minutes),
            breaks=tuple((clock(start), clock(finish)) for start, finish in json.loads(row.breaks_json)),
            effective_seconds=row.effective_seconds,
        )

    def replace_leave_absences(self, absences: tuple[Absence, ...]) -> int:
        """The absences of registered leave requests become exactly `absences` (one row per request); the master's rows
        are untouched. Returns how many rows were added, changed or removed."""
        wanted = {item.leave_request_id: item for item in absences if item.leave_request_id is not None}
        rows = {
            row.leave_request_id: row for row in self.session.scalars(
                select(ProductionAbsenceRow).where(ProductionAbsenceRow.leave_request_id.is_not(None))
            )
        }
        changed = 0
        for request_id, row in rows.items():
            item = wanted.get(request_id)
            if item is None:
                self.session.delete(row)
                changed += 1
            elif (row.operator_id, row.from_date, row.to_date, row.kind) != (
                item.operator_id, item.from_date, item.to_date, item.kind,
            ):
                row.operator_id, row.from_date, row.to_date, row.kind = (
                    item.operator_id, item.from_date, item.to_date, item.kind,
                )
                changed += 1
        for request_id, item in wanted.items():
            if request_id not in rows:
                self.session.add(ProductionAbsenceRow(
                    id=item.id, operator_id=item.operator_id, from_date=item.from_date, to_date=item.to_date,
                    kind=item.kind, leave_request_id=request_id,
                ))
                changed += 1
        self.session.flush()
        return changed

    def replace(self, holidays: frozenset[date], absences: tuple[Absence, ...], shift: WorkShift) -> None:
        self.session.execute(delete(ProductionHolidayRow))
        # The master's rows only: the absences of registered leave requests stay as they are.
        self.session.execute(delete(ProductionAbsenceRow).where(ProductionAbsenceRow.leave_request_id.is_(None)))
        self.session.add_all(ProductionHolidayRow(day=day) for day in sorted(holidays))
        self.session.add_all(ProductionAbsenceRow(
            id=item.id, operator_id=item.operator_id, from_date=item.from_date,
            to_date=item.to_date, kind=item.kind,
        ) for item in absences if item.leave_request_id is None)
        self.replace_shift(shift)

    def replace_shift(self, shift: WorkShift) -> None:
        def minutes(value: time) -> int:
            return value.hour * 60 + value.minute
        row = self.session.get(ProductionShiftRow, 1)
        values = {
            "weekdays": ",".join(str(day) for day in shift.weekdays),
            "start_minutes": minutes(shift.start), "finish_minutes": minutes(shift.finish),
            "breaks_json": json.dumps([
                [minutes(start), minutes(finish)] for start, finish in shift.breaks
            ], separators=(",", ":")),
            "effective_seconds": shift.effective_seconds,
        }
        if row is None:
            self.session.add(ProductionShiftRow(id=1, **values))
        else:
            for key, value in values.items():
                setattr(row, key, value)


class SqlAlchemySkillRepository:
    def __init__(self, session: Session): self.session = session

    def lock(self) -> None:
        _xact_lock(self.session, "production-skills")

    def list(self) -> list[OperatorSkill]:
        rows = self.session.scalars(select(ProductionOperatorSkillRow).order_by(
            ProductionOperatorSkillRow.operation_code, ProductionOperatorSkillRow.operator_id,
        ))
        return [OperatorSkill(
            row.operator_id, row.operation_code, row.allowed, row.stars, row.coefficient,
        ) for row in rows]

    def replace_for_operator(self, operator_id: UUID, skills: tuple[OperatorSkill, ...]) -> None:
        self.session.execute(delete(ProductionOperatorSkillRow).where(
            ProductionOperatorSkillRow.operator_id == operator_id,
        ))
        self.session.add_all(ProductionOperatorSkillRow(
            operator_id=item.operator_id, operation_code=item.operation_code,
            allowed=item.allowed, stars=item.stars, coefficient=item.coefficient,
        ) for item in skills)


class SqlAlchemyPlanProjectRepository:
    def __init__(self, session: Session):
        self.session = session

    def list(self) -> list[PlanProjectSnapshot]:
        rows = self.session.scalars(select(ProductionPlanProjectRow).order_by(ProductionPlanProjectRow.project))
        return [PlanProjectSnapshot(
            project=row.project, customer=row.customer, opened_on=row.opened_on,
            deadline=row.deadline, status=row.status, terminal=row.terminal,
            imported_at=row.imported_at,
        ) for row in rows]

    def replace(self, projects: tuple[PlanProjectSnapshot, ...]) -> None:
        self.session.execute(delete(ProductionPlanProjectRow))
        self.session.add_all(ProductionPlanProjectRow(
            project=item.project, customer=item.customer, opened_on=item.opened_on,
            deadline=item.deadline, status=item.status, terminal=item.terminal,
            imported_at=item.imported_at,
        ) for item in projects)


def _read_word(kind: str, value: str) -> str:
    """An old stage / closed-project word of an immutable journal row, as the current lists read it."""
    if kind == PLAN_KINDS["stage"]:
        return stage_alias(value)
    return terminal_alias(value) if kind == PLAN_KINDS["status"] else value


class SqlAlchemyPlanEventRepository:
    def __init__(self, session: Session):
        self.session = session

    @staticmethod
    def _domain(row: ProductionPlanEventRow) -> PlanEvent:
        return PlanEvent(
            id=row.id, project=row.project, occurred_at=row.occurred_at,
            who=row.who, kind=row.kind, blocker=blocker_alias(row.blocker),
            text=row.text, deadline=row.deadline, sequence=row.sequence,
            item_index=row.item_index, field=row.field, reason=row.reason,
            # Old «Этап КБ» rows keep their word (the journal is immutable); it reads as the current ladder stage.
            value=_read_word(row.kind, row.value),
            from_value=_read_word(row.kind, row.from_value),
            progress=None if row.progress_run is None else KbProgress(run=row.progress_run, **{
                name: getattr(row, f"progress_{name}") for name in KB_PROGRESS_FIELDS
            }),
        )

    def last_sequence(self, project: str) -> int:
        """The newest sequence of the project's journal (0 — empty): the version a stage change is checked against."""
        return self.session.scalar(select(func.max(ProductionPlanEventRow.sequence)).where(
            ProductionPlanEventRow.project == project,
        )) or 0

    def list(self, project: str | None = None, limit: int = 10_000, kinds: tuple[str, ...] = ()) -> list[PlanEvent]:
        """kinds — только записи этих видов (блокеры проекта: «Блокер» / «Блокер снят»)."""
        statement = select(ProductionPlanEventRow)
        if project is not None:
            statement = statement.where(ProductionPlanEventRow.project == project)
        if kinds:
            statement = statement.where(ProductionPlanEventRow.kind.in_(kinds))
        rows = self.session.scalars(
            statement.order_by(ProductionPlanEventRow.project, ProductionPlanEventRow.sequence).limit(limit)
        )
        return [self._domain(row) for row in rows]

    def latest_progress(self, project: str, kb: str) -> PlanEvent | None:
        """The current snapshot of one KB, independent of the ordinary journal display limit."""
        row = self.session.scalar(select(ProductionPlanEventRow).where(
            ProductionPlanEventRow.project == normalize_project_number(project),
            ProductionPlanEventRow.item_index == str(kb or "").strip().upper(),
            ProductionPlanEventRow.kind == PLAN_KINDS["progress"],
        ).order_by(ProductionPlanEventRow.sequence.desc()).limit(1))
        return self._domain(row) if row is not None else None

    def list_with_latest_progress(self) -> list[PlanEvent]:
        """Capped journal plus at most one current quantity snapshot per project/KB, in two batch queries."""
        latest = select(
            ProductionPlanEventRow.project, ProductionPlanEventRow.item_index,
            func.max(ProductionPlanEventRow.sequence).label("sequence"),
        ).where(ProductionPlanEventRow.kind == PLAN_KINDS["progress"]).group_by(
            ProductionPlanEventRow.project, ProductionPlanEventRow.item_index,
        ).subquery()
        events = {event.id: event for event in self.list()}
        rows = self.session.scalars(select(ProductionPlanEventRow).join(latest, and_(
            ProductionPlanEventRow.project == latest.c.project,
            ProductionPlanEventRow.item_index == latest.c.item_index,
            ProductionPlanEventRow.sequence == latest.c.sequence,
        )))
        events.update((row.id, self._domain(row)) for row in rows)
        return sorted(events.values(), key=lambda event: (event.project, event.sequence))

    def _names(self, project: str) -> list[str]:
        """Names under which the journal holds the project: the rows keep the number as it was typed, readers
        match by `normalize_project_number`, so the delete matches the same way."""
        canon = normalize_project_number(project)
        names = self.session.scalars(select(ProductionPlanEventRow.project).distinct())
        return [name for name in names if normalize_project_number(name) == canon] if canon else []

    def of_project(self, project: str) -> list[PlanEvent]:
        names = self._names(project)
        if not names:
            return []
        rows = self.session.scalars(
            select(ProductionPlanEventRow).where(ProductionPlanEventRow.project.in_(names))
            .order_by(ProductionPlanEventRow.occurred_at, ProductionPlanEventRow.project, ProductionPlanEventRow.sequence)
        )
        return [self._domain(row) for row in rows]

    def delete_project(self, project: str) -> int:
        names = self._names(project)
        if not names:
            return 0
        with purge_allowed(self.session, "project_deleted"):
            return self.session.execute(
                delete(ProductionPlanEventRow).where(ProductionPlanEventRow.project.in_(names))
            ).rowcount or 0

    def lock_journal(self, project: str) -> None:
        """Serialize writers of one project's journal for the rest of this transaction (PostgreSQL advisory lock on a
        stable hash of the project): the sequence is read and written by one writer at a time. SQLite has one writer
        anyway. The unique (project, sequence) index stays as the backstop."""
        _xact_lock(self.session, "production-plan-journal", project)

    def latest_event(self, project: str) -> PlanEvent | None:
        """The project's newest journal record (None — empty)."""
        row = self.session.scalar(select(ProductionPlanEventRow).where(
            ProductionPlanEventRow.project == project,
        ).order_by(ProductionPlanEventRow.sequence.desc()).limit(1))
        return self._domain(row) if row is not None else None

    def actor_of(self, event_id: UUID) -> UUID | None:
        """Who wrote the record, by user id (the journal keeps only the display name; the audit row has the id)."""
        return self.session.scalar(select(AuditEventRow.actor_id).where(
            AuditEventRow.aggregate_id == event_id, AuditEventRow.event_type == "production.plan_event_added",
        ).limit(1))

    def add(self, event: PlanEvent) -> PlanEvent:
        if not (event.kind == PLAN_KINDS["progress"] and event.sequence > 0):
            self.lock_journal(event.project)
        # Progress reserves the preview's next sequence. Never renumber it past a concurrent journal write:
        # the unique index must reject that race, even if it happened after the application's version check.
        sequence = event.sequence if event.kind == PLAN_KINDS["progress"] and event.sequence > 0 else self.last_sequence(event.project) + 1
        stored = replace(event, sequence=sequence)
        self.session.add(ProductionPlanEventRow(
            id=stored.id, project=stored.project, sequence=stored.sequence,
            occurred_at=stored.occurred_at, who=stored.who, kind=stored.kind,
            blocker=stored.blocker, text=stored.text, deadline=stored.deadline,
            item_index=stored.item_index, value=stored.value, field=stored.field,
            from_value=stored.from_value, reason=stored.reason,
            progress_run=stored.progress.run if stored.progress is not None else None,
            **{f"progress_{name}": value for name, value in (
                stored.progress.counts() if stored.progress is not None else dict.fromkeys(KB_PROGRESS_FIELDS)
            ).items()},
        ))
        return stored


class SqlAlchemyBoxRepository:
    def __init__(self, session: Session):
        self.session = session

    @staticmethod
    def _domain(row: ProductionBoxRow) -> ProductionBox:
        return ProductionBox(
            id=row.id, number=row.number, version=row.version,
            task_id=row.task_id, operation_id=row.operation_id, item=row.item,
            operation_position=row.operation_position, operator_id=row.operator_id,
            quantity=row.quantity, consumed=row.consumed, reserved=row.reserved,
            status=BoxStatus(row.status), created_at=row.created_at,
            closed_at=row.closed_at, closed_by=row.closed_by,
            confirmed_at=row.confirmed_at, confirmed_by=row.confirmed_by,
            return_reason=row.return_reason,
            rejected=row.rejected,
            code=row.code,
        )

    def get(self, box_id: UUID) -> ProductionBox | None:
        row = self.session.get(ProductionBoxRow, box_id)
        return self._domain(row) if row is not None else None

    def fresh(self, box_id: UUID) -> ProductionBox | None:
        """Коробка, перечитанная из базы (после замка задания): то, что успела записать другая транзакция."""
        row = self.session.scalar(select(ProductionBoxRow).where(ProductionBoxRow.id == box_id)
                                  .execution_options(populate_existing=True))
        return self._domain(row) if row is not None else None

    def by_number(self, number: str) -> ProductionBox | None:
        row = self.session.scalar(select(ProductionBoxRow).where(ProductionBoxRow.number == number).limit(1))
        return self._domain(row) if row is not None else None

    def list(self, *, task_id: UUID | None = None, operator_id: UUID | None = None, limit: int = 500) -> list[ProductionBox]:
        statement = select(ProductionBoxRow)
        if task_id is not None:
            statement = statement.where(ProductionBoxRow.task_id == task_id)
        if operator_id is not None:
            statement = statement.where(ProductionBoxRow.operator_id == operator_id)
        rows = self.session.scalars(statement.order_by(ProductionBoxRow.created_at.desc(), ProductionBoxRow.id.desc()).limit(limit))
        return [self._domain(row) for row in rows]

    def for_tasks(self, task_ids) -> list[ProductionBox]:
        """Boxes of all the given tasks in one query."""
        ids = list(task_ids)
        if not ids:
            return []
        rows = self.session.scalars(select(ProductionBoxRow).where(ProductionBoxRow.task_id.in_(ids))
                                    .order_by(ProductionBoxRow.created_at, ProductionBoxRow.id))
        return [self._domain(row) for row in rows]

    def reserve_number(self) -> str:
        row = self.session.scalar(select(ProductionSequenceRow).where(ProductionSequenceRow.name == "box").with_for_update())
        if row is None:
            row = ProductionSequenceRow(name="box", value=0)
            self.session.add(row)
            self.session.flush()
        row.value += 1
        return issue_box_number(row.value)

    def operator_code(self, operator_id: UUID) -> str:
        """Код сотрудника для коробки: выданный раньше, иначе новый (буква фамилии + табельный или свободный номер)."""
        held = self.session.get(ProductionOperatorCodeRow, operator_id)
        if held is not None:
            return held.code
        user = self.session.get(IdentityUserRow, operator_id)
        taken = self.session.scalars(select(ProductionOperatorCodeRow.code)).all()
        code = operator_short_code(user.name if user else "", user.personnel_number if user else "", taken)
        self.session.add(ProductionOperatorCodeRow(operator_id=operator_id, code=code))
        self.session.flush()
        return code

    def reserve_code(self, *, project: str, item: str, operator_id: UUID, day: date) -> str:
        """Код новой коробки. Зовётся после reserve_number: замок строки серии номеров (FOR UPDATE) держит
        выдачу кодов по очереди, а UNIQUE на коде не даст двум коробкам один код и без него."""
        prefix = box_code_prefix(project, item, day, self.operator_code(operator_id))
        existing = self.session.scalars(
            select(ProductionBoxRow.code).where(ProductionBoxRow.code.startswith(f"{prefix}·", autoescape=True))
        ).all()
        return next_box_code(prefix, (code for code in existing if code))

    def by_code(self, text: str) -> list[ProductionBox]:
        """Коробки, чей код совпадает с введённым без учёта регистра, пробелов и разделителей."""
        key = box_code_key(text)
        if not key:
            return []
        exact = self.session.scalar(select(ProductionBoxRow).where(ProductionBoxRow.code == str(text).strip()).limit(1))
        if exact is not None:
            return [self._domain(exact)]
        # Ключ не меняет цифры и их порядок — база отбирает коробки с теми же цифрами в коде (в коде всегда есть дата),
        # ключ сверяется у немногих, а не у всех коробок на каждый ненайденный скан.
        digits = re.sub(r"[^0-9]", "", key)
        if not digits:
            return []
        rows = self.session.scalars(select(ProductionBoxRow).where(ProductionBoxRow.code.like(f"%{'%'.join(digits)}%")))
        return [self._domain(row) for row in rows if box_code_key(row.code) == key]

    def search(self, text: str, limit: int = 200) -> list[ProductionBox]:
        """Поиск коробки: часть кода (без учёта разделителей) или номера."""
        key = box_code_key(text)
        if not key:
            return []
        rows = self.session.scalars(
            select(ProductionBoxRow).order_by(ProductionBoxRow.created_at.desc(), ProductionBoxRow.id.desc())
        )
        found = []
        for row in rows:
            if key in box_code_key(row.code or "") or key in box_code_key(row.number or ""):
                found.append(self._domain(row))
                if len(found) >= limit:
                    break
        return found

    def save(self, box: ProductionBox) -> None:
        row = self.session.get(ProductionBoxRow, box.id)
        if row is None:
            row = ProductionBoxRow(id=box.id)
            self.session.add(row)
        for name in (
            "number", "version", "task_id", "operation_id", "item",
            "operation_position", "operator_id", "quantity", "consumed",
            "reserved", "created_at", "closed_at", "closed_by",
            "confirmed_at", "confirmed_by", "return_reason",
            "rejected", "code",
        ):
            setattr(row, name, getattr(box, name))
        row.status = box.status.value

    def holds(self, box_id: UUID) -> list[str]:
        """Что опирается на коробку (PB-2a-B2, «Отменить сдачу после доработки»): её взял следующий этап (расход или
        вход начатой работы), её принял ОТК (проверка коробки или изделий), она сдана на склад ГП, в ней серийные номера.
        Пусто — коробку можно удалить вместе с её сдачами."""
        reasons = []
        checks = (
            (select(ProductionConsumptionRow.output_id).where(ProductionConsumptionRow.source_box_id == box_id),
             "из неё уже взяли штуки на следующий этап"),
            (select(ProductionWorkInputRow.session_id).where(ProductionWorkInputRow.box_id == box_id),
             "она введена на вход работы следующего этапа"),
            (select(ProductionQcInspectionRow.id).where(ProductionQcInspectionRow.box_id == box_id), "её принял ОТК"),
            (select(ProductionQcReviewRow.id).where(ProductionQcReviewRow.box_id == box_id), "по ней есть проверка ОТК изделий"),
            (select(ProductionFinishedGoodsReceiptRow.id).where(ProductionFinishedGoodsReceiptRow.source_box_id == box_id),
             "она сдана на склад ГП"),
            (select(ProductionSerialRow.id).where(ProductionSerialRow.current_box_id == box_id), "в ней серийные номера изделий"),
            (select(ProductionConsumptionRow.output_id).where(ProductionConsumptionRow.target_box_id == box_id),
             "в неё взяты входы"),
        )
        for query, reason in checks:
            if self.session.scalar(query.limit(1)) is not None:
                reasons.append(reason)
        return reasons

    def delete_with_outputs(self, box_id: UUID) -> None:
        """Удаляет коробку и все её сдачи (исправления — сначала связь «исправление чего»). Вызывающий проверил `holds`
        и держит замок проекта; ссылки, которых `holds` не знает, остановит RESTRICT базы."""
        outputs = ProductionOutputRow
        self.session.execute(update(outputs).where(outputs.output_box_id == box_id).values(correction_of_id=None))
        self.session.execute(delete(outputs).where(outputs.output_box_id == box_id))
        self.session.execute(delete(ProductionBoxRow).where(ProductionBoxRow.id == box_id))


class SqlAlchemyWorkRepository:
    def __init__(self, session: Session, resources=None):
        self.session = session
        self.resources = resources

    @staticmethod
    def _domain(row: ProductionWorkSessionRow) -> WorkSession:
        return WorkSession(
            id=row.id, task_id=row.task_id, operation_id=row.operation_id,
            operator_id=row.operator_id, started_at=row.started_at,
            status=WorkStatus(row.status), pause_started_at=row.pause_started_at,
            pause_seconds=row.pause_seconds,
        )

    def get(self, session_id: UUID) -> WorkSession | None:
        row = self.session.get(ProductionWorkSessionRow, session_id)
        return self._domain(row) if row is not None else None

    def current(self, operator_id: UUID) -> WorkSession | None:
        row = self.session.scalar(select(ProductionWorkSessionRow).where(
            ProductionWorkSessionRow.operator_id == operator_id,
            ProductionWorkSessionRow.status.in_((WorkStatus.ACTIVE.value, WorkStatus.PAUSED.value)),
        ).order_by(ProductionWorkSessionRow.started_at.desc()).limit(1))
        return self._domain(row) if row is not None else None

    def open_for_tasks(self, task_ids) -> list[WorkSession]:
        """Начатые работы (в работе или на паузе) по заданиям — одним запросом."""
        ids = list(task_ids)
        if not ids:
            return []
        rows = self.session.scalars(select(ProductionWorkSessionRow).where(
            ProductionWorkSessionRow.task_id.in_(ids),
            ProductionWorkSessionRow.status.in_((WorkStatus.ACTIVE.value, WorkStatus.PAUSED.value)),
        ).order_by(ProductionWorkSessionRow.started_at, ProductionWorkSessionRow.id))
        return [self._domain(row) for row in rows]

    def inputs(self, session_id: UUID) -> list[WorkInput]:
        rows = self.session.scalars(select(ProductionWorkInputRow).where(
            ProductionWorkInputRow.session_id == session_id,
        ).order_by(ProductionWorkInputRow.position, ProductionWorkInputRow.box_id))
        return [WorkInput(row.box_id, row.quantity) for row in rows]

    def material_inputs(self, session_id: UUID) -> list[MaterialInput]:
        rows = self.session.scalars(select(ProductionWorkMaterialInputRow).where(
            ProductionWorkMaterialInputRow.session_id == session_id,
        ).order_by(ProductionWorkMaterialInputRow.fulfillment_line_id))
        return [MaterialInput(row.fulfillment_line_id, row.quantity) for row in rows]

    def save(self, session: WorkSession) -> None:
        if self.resources is not None:
            self.resources.record_session(session)
        row = self.session.get(ProductionWorkSessionRow, session.id)
        if row is None:
            row = ProductionWorkSessionRow(id=session.id)
            self.session.add(row)
        row.task_id = session.task_id
        row.operation_id = session.operation_id
        row.operator_id = session.operator_id
        row.started_at = session.started_at
        row.status = session.status.value
        row.pause_started_at = session.pause_started_at
        row.pause_seconds = session.pause_seconds

    def add_inputs(self, session_id: UUID, inputs: tuple[WorkInput, ...]) -> None:
        self.session.add_all(ProductionWorkInputRow(
            session_id=session_id, box_id=item.box_id, quantity=item.quantity, position=index,
        ) for index, item in enumerate(inputs))

    def add_material_inputs(self, session_id: UUID, inputs: tuple[MaterialInput, ...]) -> None:
        self.session.add_all(ProductionWorkMaterialInputRow(
            session_id=session_id, fulfillment_line_id=item.fulfillment_line_id,
            quantity=item.quantity,
        ) for item in inputs)

    def record_card_versions(self, operation_id: UUID, versions: Sequence[dict]) -> bool:
        """Версии карточек ЭТК операции на первом начале: пишутся, только пока их нет (условный UPDATE), — повторное
        начало, продолжение и гонка двух начал ничего не перезаписывают. True — записано сейчас."""
        result = self.session.execute(
            update(ProductionOperationRow)
            .where(ProductionOperationRow.id == operation_id, ProductionOperationRow.card_versions.is_(None))
            .values(card_versions=[dict(item) for item in versions])
        )
        return result.rowcount == 1

    def card_versions(self, operation_ids: Sequence[UUID]) -> dict[UUID, list[dict]]:
        """Записанные на первом начале версии карточек ЭТК по операциям (нет записи — нет ключа)."""
        ids = list(operation_ids)
        if not ids:
            return {}
        rows = self.session.execute(
            select(ProductionOperationRow.id, ProductionOperationRow.card_versions)
            .where(ProductionOperationRow.id.in_(ids), ProductionOperationRow.card_versions.is_not(None))
        )
        return {row.id: list(row.card_versions) for row in rows if isinstance(row.card_versions, list)}


class SqlAlchemyOutputRepository:
    def __init__(self, session: Session):
        self.session = session

    def add(self, output: ProductionOutput) -> None:
        self.session.add(ProductionOutputRow(**output.__dict__))

    @staticmethod
    def _domain(row: ProductionOutputRow) -> ProductionOutput:
        return ProductionOutput(**{
            name: getattr(row, name) for name in ProductionOutput.__dataclass_fields__
        })

    @staticmethod
    def _active():
        # SUPPLYMAP `prodWorkFacts_`: an output named by another output's correction_of_id drops out of every sum.
        replacement = aliased(ProductionOutputRow)
        return ~select(replacement.id).where(replacement.correction_of_id == ProductionOutputRow.id).exists()

    def get(self, output_id: UUID) -> ProductionOutput | None:
        row = self.session.get(ProductionOutputRow, output_id)
        return self._domain(row) if row is not None else None

    def for_session(self, session_id: UUID) -> ProductionOutput | None:
        row = self.session.scalar(select(ProductionOutputRow).where(ProductionOutputRow.session_id == session_id))
        return self._domain(row) if row is not None else None

    def is_superseded(self, output_id: UUID) -> bool:
        return self.session.scalar(select(ProductionOutputRow.id).where(
            ProductionOutputRow.correction_of_id == output_id,
        ).limit(1)) is not None

    def lineage(self, output_id: UUID) -> tuple[UUID, ...]:
        chain: list[UUID] = []
        current: UUID | None = output_id
        while current is not None and current not in chain:
            chain.append(current)
            current = self.session.scalar(select(ProductionOutputRow.correction_of_id).where(
                ProductionOutputRow.id == current,
            ))
        return tuple(chain)

    def active_for_box(self, box_id: UUID) -> list[ProductionOutput]:
        rows = self.session.scalars(select(ProductionOutputRow).where(
            ProductionOutputRow.output_box_id == box_id, self._active(),
        ).order_by(ProductionOutputRow.finished_at, ProductionOutputRow.id))
        return [self._domain(row) for row in rows]

    def list_for_task(self, task_id: UUID) -> list[ProductionOutput]:
        rows = self.session.scalars(select(ProductionOutputRow).where(
            ProductionOutputRow.task_id == task_id,
        ).order_by(ProductionOutputRow.finished_at, ProductionOutputRow.id))
        return [self._domain(row) for row in rows]

    def active_for_tasks(self, task_ids: tuple[UUID, ...]) -> list[ProductionOutput]:
        if not task_ids:
            return []
        rows = self.session.scalars(select(ProductionOutputRow).where(
            ProductionOutputRow.task_id.in_(task_ids), self._active(),
        ))
        return [self._domain(row) for row in rows]

    def total_for_operation(self, operation_id: UUID) -> Decimal:
        """Сделано операцией (годные + брак) без доработанного: сдача после доработки — те же штуки из брака, а не
        новые (0263), тираж ими не превысить."""
        reworked = case((ProductionOutputRow.rework_of_defect_id.is_not(None), ProductionOutputRow.good_quantity), else_=0)
        value = self.session.scalar(select(func.coalesce(
            func.sum(ProductionOutputRow.good_quantity + ProductionOutputRow.defect_quantity - reworked), 0,
        )).where(ProductionOutputRow.operation_id == operation_id, self._active()))
        return Decimal(value or 0)

    def reworked(self, defect_id: UUID) -> Decimal:
        """Сдано после доработки по записи брака — по всей цепочке записей брака её сдачи (действующие сдачи): запись,
        заменённая исправлением, и заменившая её — один брак (ревью #1344, блокер)."""
        row = self.session.get(ProductionDefectRow, defect_id)
        if row is None:
            return Decimal(0)
        chains = defect_chains(self.session, (row.task_id,))
        own = chains.get(defect_id)
        return self._reworked_of([item for item, chain in chains.items() if chain == own] or [defect_id])

    def reworked_along(self, output_ids: tuple[UUID, ...]) -> Decimal:
        """Сдано после доработки по всем записям брака этих выработок (цепочка исправлений одной сдачи)."""
        if not output_ids:
            return Decimal(0)
        return self._reworked_of(list(self.session.scalars(select(ProductionDefectRow.id).where(
            ProductionDefectRow.output_id.in_(output_ids)))))

    def _reworked_of(self, defect_ids: list[UUID]) -> Decimal:
        if not defect_ids:
            return Decimal(0)
        value = self.session.scalar(select(func.coalesce(func.sum(ProductionOutputRow.good_quantity), 0)).where(
            ProductionOutputRow.rework_of_defect_id.in_(defect_ids), self._active()))
        return Decimal(value or 0)


def defect_chains(session: Session, task_ids: Sequence[UUID]) -> dict[UUID, UUID]:
    """Цепочки записей брака заданий: id записи → первая выработка её сдачи (корень цепочки исправлений). Записи с одним
    корнем — один брак одной сдачи: исправление заменяет запись новой (`mark_replaced`), доработанное по старой
    считается и за новую (ревью #1344)."""
    ids = list(dict.fromkeys(task_ids))
    if not ids:
        return {}
    parent = dict(session.execute(select(ProductionOutputRow.id, ProductionOutputRow.correction_of_id).where(
        ProductionOutputRow.task_id.in_(ids))).all())

    def root(output_id: UUID) -> UUID:
        seen = set()
        while parent.get(output_id) is not None and output_id not in seen:
            seen.add(output_id)
            output_id = parent[output_id]
        return output_id

    return {defect_id: root(output_id) for defect_id, output_id in session.execute(
        select(ProductionDefectRow.id, ProductionDefectRow.output_id).where(ProductionDefectRow.task_id.in_(ids)))}


class SqlAlchemyWorkLogRepository:
    """Журнал рабочего времени: add и чтение; строки не меняются и не удаляются."""

    def __init__(self, session: Session):
        self.session = session

    @staticmethod
    def _domain(row: ProductionWorkTimeLogRow) -> WorkTimeEntry:
        values = {name: getattr(row, name) for name in WorkTimeEntry.__dataclass_fields__}
        return WorkTimeEntry(**{**values, "event": WorkEvent(row.event)})

    def add(self, entry: WorkTimeEntry) -> None:
        self.session.add(ProductionWorkTimeLogRow(**{**entry.__dict__, "event": entry.event.value}))
        # Сразу в базу: UNIQUE ключа повтора и номера записи срабатывает в этой транзакции, а не на commit.
        self.session.flush()

    def by_key(self, idempotency_key: str) -> WorkTimeEntry | None:
        row = self.session.scalar(select(ProductionWorkTimeLogRow).where(
            ProductionWorkTimeLogRow.idempotency_key == idempotency_key,
        ))
        return self._domain(row) if row is not None else None

    def next_sequence(self, session_id: UUID) -> int:
        value = self.session.scalar(select(func.max(ProductionWorkTimeLogRow.sequence)).where(
            ProductionWorkTimeLogRow.session_id == session_id,
        ))
        return 0 if value is None else int(value) + 1

    def entries(
        self, *, since: datetime | None = None, until: datetime | None = None,
        operator_id: UUID | None = None, operation_ids: tuple[UUID, ...] | None = None, limit: int = 5_000,
    ) -> list[WorkTimeEntry]:
        query = select(ProductionWorkTimeLogRow)
        if since is not None:
            query = query.where(ProductionWorkTimeLogRow.occurred_at >= since)
        if until is not None:
            query = query.where(ProductionWorkTimeLogRow.occurred_at < until)
        if operator_id is not None:
            query = query.where(ProductionWorkTimeLogRow.operator_id == operator_id)
        if operation_ids is not None:
            if not operation_ids:
                return []
            query = query.where(ProductionWorkTimeLogRow.operation_id.in_(operation_ids))
        rows = self.session.scalars(query.order_by(
            ProductionWorkTimeLogRow.occurred_at, ProductionWorkTimeLogRow.session_id, ProductionWorkTimeLogRow.sequence,
        ).limit(limit))
        return [self._domain(row) for row in rows]

    def summary(self, by: str, *, since: datetime, until: datetime) -> list[dict]:
        """Сдачи за период [since, until), сгруппированные по коду операции, исполнителю или проекту: факт, норма на
        сданные штуки, штуки, число сдач. Код операции подписан названием этапа (последнее по алфавиту, если их
        несколько)."""
        if by not in SUMMARY_KEYS:
            raise ProductionValidationError("Сводка группируется по коду операции, исполнителю или проекту")
        row = ProductionWorkTimeLogRow
        key = {"operation_code": row.operation_code, "operator": row.operator_id, "project": row.project}[by]
        label = {"operation_code": func.max(row.stage), "operator": func.max(row.operator_name), "project": func.max(row.project)}[by]
        query = select(
            key.label("key"), label.label("label"),
            func.count(row.id).label("finishes"),
            func.coalesce(func.sum(row.good_quantity + row.defect_quantity), 0).label("quantity"),
            func.coalesce(func.sum(row.running_seconds), 0).label("actual_seconds"),
            func.coalesce(func.sum(row.earned_norm_seconds), 0).label("norm_seconds"),
        ).where(
            row.event == WorkEvent.FINISH.value, row.occurred_at >= since, row.occurred_at < until,
        ).group_by(key).order_by(key)
        return [dict(item._mapping) for item in self.session.execute(query)]


class SqlAlchemyConsumptionRepository:
    def __init__(self, session: Session):
        self.session = session

    def add(self, edge: ConsumptionEdge) -> None:
        self.session.add(ProductionConsumptionRow(**edge.__dict__))

    def flows(self, task_ids: Sequence[UUID]) -> dict[tuple[UUID, UUID], Decimal]:
        """Нетто взятого по рёбрам графа: (операция-источник, операция-потребитель) → штук источника, которые
        потребитель взял в свои коробки (исправления — со знаком). Только коробки этих заданий."""
        ids = list(dict.fromkeys(task_ids))
        if not ids:
            return {}
        source, target = aliased(ProductionBoxRow), aliased(ProductionBoxRow)
        rows = self.session.execute(select(
            source.operation_id, target.operation_id, func.sum(ProductionConsumptionRow.quantity),
        ).join(source, source.id == ProductionConsumptionRow.source_box_id).join(
            target, target.id == ProductionConsumptionRow.target_box_id,
        ).where(target.task_id.in_(ids)).group_by(source.operation_id, target.operation_id))
        return {(source_id, target_id): Decimal(quantity or 0) for source_id, target_id, quantity in rows}

    def net_into(self, target_box_id: UUID, output_ids: tuple[UUID, ...]) -> list[WorkInput]:
        """Net pieces the given outputs took into a box, per source box, oldest source first.

        A source everything was given back to stays in the list with 0: SUPPLYMAP still tops up from it.
        """
        if not output_ids:
            return []
        rows = self.session.execute(select(
            ProductionConsumptionRow.source_box_id, func.sum(ProductionConsumptionRow.quantity),
        ).join(
            ProductionBoxRow, ProductionBoxRow.id == ProductionConsumptionRow.source_box_id,
        ).where(
            ProductionConsumptionRow.target_box_id == target_box_id,
            ProductionConsumptionRow.output_id.in_(output_ids),
        ).group_by(
            ProductionConsumptionRow.source_box_id, ProductionBoxRow.created_at, ProductionBoxRow.id,
        ).order_by(ProductionBoxRow.created_at, ProductionBoxRow.id))
        return [WorkInput(source_box_id, Decimal(quantity)) for source_box_id, quantity in rows]


class SqlAlchemyMaterialRepository:
    def __init__(self, session: Session):
        self.session = session

    def request_status(self, request_id: UUID) -> FulfillmentStatus | None:
        value = self.session.scalar(select(FulfillmentRequestRow.status).where(FulfillmentRequestRow.id == request_id))
        return FulfillmentStatus(value) if value is not None else None

    def issued_requests(self, request_ids) -> set[UUID]:
        """Из запросов на комплектацию — те, чей комплект (или его часть) уже выдан в цех и не возвращён на склад;
        одним запросом для списка заданий. «Готово» — тоже выдан: комплектация закрывает так запрос, выданный целиком
        (материал физически в цеху ЦАР)."""
        ids = list(dict.fromkeys(request_ids))
        if not ids:
            return set()
        issued = (FulfillmentStatus.PARTLY_ISSUED.value, FulfillmentStatus.ISSUED.value, FulfillmentStatus.DONE.value)
        return set(self.session.scalars(select(FulfillmentRequestRow.id).where(
            FulfillmentRequestRow.id.in_(ids), FulfillmentRequestRow.status.in_(issued),
        )))

    def list_sources(self, request_id: UUID) -> list[MaterialSource]:
        # populate_existing: one session per transaction — lines loaded earlier in it (e.g. by a previous `source()`)
        # must show what a concurrent «Вернуть на склад» committed since, not the identity map's stale copy.
        rows = self.session.scalars(select(FulfillmentLineRow).where(
            FulfillmentLineRow.request_id == request_id,
            FulfillmentLineRow.issued > 0,
        ).order_by(FulfillmentLineRow.position).execution_options(populate_existing=True))
        return [self._source_of(row) for row in rows]

    def _source_of(self, row: FulfillmentLineRow) -> MaterialSource:
        consumed = self.session.scalar(select(func.coalesce(func.sum(ProductionMaterialConsumptionRow.quantity), 0)).where(
            ProductionMaterialConsumptionRow.fulfillment_line_id == row.id,
        ))
        reserved = self.session.scalar(select(func.coalesce(func.sum(ProductionWorkMaterialInputRow.quantity), 0)).join(
            ProductionWorkSessionRow,
            ProductionWorkSessionRow.id == ProductionWorkMaterialInputRow.session_id,
        ).where(
            ProductionWorkMaterialInputRow.fulfillment_line_id == row.id,
            ProductionWorkSessionRow.status.in_((WorkStatus.ACTIVE.value, WorkStatus.PAUSED.value)),
        ))
        return MaterialSource(
            fulfillment_line_id=row.id, article=row.article, name=row.name, unit=row.unit,
            grn=row.lot_grn or "", package=row.lot_package or "",
            # Возвращённое на склад и записанное браком/недостачей цех уже не спишет: net-остаток выдачи.
            issued=row.issued - row.returned_good - row.defective_returned - row.defective_missing,
            consumed=Decimal(consumed or 0), reserved=Decimal(reserved or 0),
        )

    def source(self, request_id: UUID, line_id: UUID) -> MaterialSource | None:
        """The issued line under its row lock (the same lock «Вернуть на склад» takes), read fresh from that locked row:
        `populate_existing` overwrites a copy this transaction loaded before the lock was granted."""
        row = self.session.scalar(select(FulfillmentLineRow).where(
            FulfillmentLineRow.request_id == request_id,
            FulfillmentLineRow.id == line_id,
        ).with_for_update().execution_options(populate_existing=True))
        if row is None or row.issued <= 0:
            return None
        return self._source_of(row)

    def used(self, line_ids: Sequence[UUID]) -> dict[UUID, Decimal]:
        """Issued line → what production took from it: consumed (posted reports) + held (material of ACTIVE / PAUSED
        work sessions) — the two `MaterialSource.available` subtracts. Lines never touched are missing. Read by
        fulfillment's «Вернуть на склад» through `app.workflows.kit_consumed`, in that write transaction."""
        ids = tuple(dict.fromkeys(line_ids))
        if not ids:
            return {}
        result: dict[UUID, Decimal] = {}
        consumed = self.session.execute(select(
            ProductionMaterialConsumptionRow.fulfillment_line_id, func.sum(ProductionMaterialConsumptionRow.quantity),
        ).where(
            ProductionMaterialConsumptionRow.fulfillment_line_id.in_(ids),
        ).group_by(ProductionMaterialConsumptionRow.fulfillment_line_id)).all()
        held = self.session.execute(select(
            ProductionWorkMaterialInputRow.fulfillment_line_id, func.sum(ProductionWorkMaterialInputRow.quantity),
        ).join(
            ProductionWorkSessionRow, ProductionWorkSessionRow.id == ProductionWorkMaterialInputRow.session_id,
        ).where(
            ProductionWorkMaterialInputRow.fulfillment_line_id.in_(ids),
            ProductionWorkSessionRow.status.in_((WorkStatus.ACTIVE.value, WorkStatus.PAUSED.value)),
        ).group_by(ProductionWorkMaterialInputRow.fulfillment_line_id)).all()
        for line_id, quantity in (*consumed, *held):
            result[line_id] = result.get(line_id, Decimal("0")) + Decimal(quantity or 0)
        return result

    def add_consumption(self, item: MaterialConsumption) -> None:
        self.session.add(ProductionMaterialConsumptionRow(**item.__dict__))


class SqlAlchemyFinishedGoodsReceiptRepository:
    def __init__(self, session: Session):
        self.session = session

    def by_box(self, box_id: UUID) -> FinishedGoodsReceipt | None:
        row = self.session.scalar(select(ProductionFinishedGoodsReceiptRow).where(
            ProductionFinishedGoodsReceiptRow.source_box_id == box_id,
        ))
        return FinishedGoodsReceipt(
            id=row.id, source_box_id=row.source_box_id,
            finished_good_id=row.finished_good_id, grn=row.grn,
            quantity=row.quantity, received_at=row.received_at,
        ) if row is not None else None

    def add(self, receipt: FinishedGoodsReceipt) -> None:
        self.session.add(ProductionFinishedGoodsReceiptRow(**receipt.__dict__))


class SqlAlchemyDefectRepository:
    def __init__(self, session: Session):
        self.session = session

    @staticmethod
    def _domain(row: ProductionDefectRow) -> DefectRecord:
        return DefectRecord(
            id=row.id, number=row.number, version=row.version,
            created_at=row.created_at, output_id=row.output_id,
            source_box_id=row.source_box_id, task_id=row.task_id,
            operation_id=row.operation_id, operator_id=row.operator_id,
            quantity=row.quantity, character=row.character,
            description=row.description, status=DefectStatus(row.status),
            replaced_by_output_id=row.replaced_by_output_id,
        )

    def get(self, defect_id: UUID) -> DefectRecord | None:
        row = self.session.get(ProductionDefectRow, defect_id)
        return self._domain(row) if row is not None else None

    def active_for_outputs(self, output_ids: tuple[UUID, ...]) -> DefectRecord | None:
        if not output_ids:
            return None
        row = self.session.scalar(select(ProductionDefectRow).where(
            ProductionDefectRow.output_id.in_(output_ids),
            ProductionDefectRow.replaced_by_output_id.is_(None),
        ).limit(1))
        return self._domain(row) if row is not None else None

    def list(self, limit: int = 500) -> list[DefectRecord]:
        rows = self.session.scalars(select(ProductionDefectRow).order_by(
            ProductionDefectRow.created_at.desc(), ProductionDefectRow.id.desc(),
        ).limit(limit))
        return [self._domain(row) for row in rows]

    def for_tasks(self, task_ids: Sequence[UUID]) -> list[DefectRecord]:
        """Записи брака заданий (кроме заменённых исправлением), старые первыми."""
        ids = list(dict.fromkeys(task_ids))
        if not ids:
            return []
        rows = self.session.scalars(select(ProductionDefectRow).where(
            ProductionDefectRow.task_id.in_(ids), ProductionDefectRow.replaced_by_output_id.is_(None),
        ).order_by(ProductionDefectRow.created_at, ProductionDefectRow.number))
        return [self._domain(row) for row in rows]

    def pending_by_task(self) -> dict[UUID, int]:
        """Брак цеха, ждущий решения (кроме заменённых исправлением), — штук по заданиям; один запрос по статусу."""
        rows = self.session.execute(select(ProductionDefectRow.task_id, func.sum(ProductionDefectRow.quantity)).where(
            ProductionDefectRow.status == DefectStatus.PENDING.value, ProductionDefectRow.replaced_by_output_id.is_(None),
        ).group_by(ProductionDefectRow.task_id))
        return {task_id: int(total or 0) for task_id, total in rows}

    def chain_heads(self, task_ids: Sequence[UUID]) -> dict[UUID, UUID]:
        """Каждая запись брака заданий → действующая (не заменённая) запись её цепочки (`defect_chains`); у цепочки без
        действующей записи (исправили до нуля брака) ключей нет. Доработанное по заменённой записи — за действующую."""
        chains = defect_chains(self.session, task_ids)
        if not chains:
            return {}
        active = {chains[defect_id]: defect_id for defect_id in self.session.scalars(select(ProductionDefectRow.id).where(
            ProductionDefectRow.id.in_(list(chains)), ProductionDefectRow.replaced_by_output_id.is_(None)))}
        return {defect_id: active[chain] for defect_id, chain in chains.items() if chain in active}

    def dispositions(self, defect_ids: Sequence[UUID]) -> dict[UUID, DefectDisposition]:
        """Решения по записям брака: id → «Доработка» / «Списание» / «Использовать как есть» (нет решения — нет ключа)."""
        ids = list(dict.fromkeys(defect_ids))
        if not ids:
            return {}
        rows = self.session.execute(select(ProductionDefectDecisionRow.defect_id, ProductionDefectDecisionRow.disposition)
                                    .where(ProductionDefectDecisionRow.defect_id.in_(ids)))
        return {defect_id: DefectDisposition(value) for defect_id, value in rows}

    def decision(self, defect_id: UUID) -> DefectDecision | None:
        row = self.session.scalar(select(ProductionDefectDecisionRow).where(ProductionDefectDecisionRow.defect_id == defect_id))
        return None if row is None else DefectDecision(
            id=row.id, defect_id=row.defect_id, disposition=DefectDisposition(row.disposition),
            decided_by=row.decided_by, decided_at=row.decided_at, act_reference=row.act_reference,
        )

    def replace_decision(self, decision: DefectDecision) -> None:
        """Решение по записи брака меняется целиком (одно на запись — UNIQUE): «Списать остаток доработки». Прежнее —
        в журнале действий у вызывающего."""
        row = self.session.scalar(select(ProductionDefectDecisionRow).where(
            ProductionDefectDecisionRow.defect_id == decision.defect_id))
        if row is None:
            raise KeyError(f"Production defect decision not found: {decision.defect_id}")
        row.disposition, row.decided_by = decision.disposition.value, decision.decided_by
        row.decided_at, row.act_reference = decision.decided_at, decision.act_reference

    def reserve_number(self) -> str:
        row = self.session.scalar(select(ProductionSequenceRow).where(
            ProductionSequenceRow.name == "defect",
        ).with_for_update())
        if row is None:
            row = ProductionSequenceRow(name="defect", value=0)
            self.session.add(row)
            self.session.flush()
        row.value += 1
        return issue_defect_number(row.value)

    def save(self, defect: DefectRecord) -> None:
        row = self.session.get(ProductionDefectRow, defect.id)
        if row is None:
            row = ProductionDefectRow(id=defect.id)
            self.session.add(row)
        for field in (
            "number", "version", "created_at", "output_id", "source_box_id",
            "task_id", "operation_id", "operator_id", "quantity", "character", "description",
            "replaced_by_output_id",
        ):
            setattr(row, field, getattr(defect, field))
        row.status = defect.status.value

    def add_decision(self, decision: DefectDecision) -> None:
        self.session.add(ProductionDefectDecisionRow(
            id=decision.id, defect_id=decision.defect_id,
            disposition=decision.disposition.value,
            decided_by=decision.decided_by, decided_at=decision.decided_at,
            act_reference=decision.act_reference,
        ))


class SqlAlchemyInstrumentRepository:
    def __init__(self, session: Session):
        self.session = session

    @staticmethod
    def _domain(row: ProductionInstrumentRow) -> MeasurementInstrument:
        return MeasurementInstrument(
            id=row.id, version=row.version, inventory_number=row.inventory_number,
            name=row.name, instrument_type=row.instrument_type,
            verification_number=row.verification_number,
            verified_at=row.verified_at, verification_due=row.verification_due,
            status=InstrumentStatus(row.status), kind=InstrumentKind(row.kind), parent_id=row.parent_id,
            serial_number=row.serial_number, manufacturer=row.manufacturer, doc_designation=row.doc_designation,
            quantity=row.quantity, storage_location=row.storage_location, warehouse_grn=row.warehouse_grn,
            warehouse_writeoff_id=row.warehouse_writeoff_id,
            vna_app=row.vna_app, article=row.article, notes=row.notes,
            measurement_category=row.measurement_category, custom_fields=dict(row.custom_fields),
            category=InstrumentCategory(row.category),
        )

    def lock_tree(self) -> None:
        # Serialize reparenting and kind changes, including concurrent A->B / B->A edits.
        if self.session.get_bind().dialect.name == "sqlite":
            connection = self.session.connection()
            # SQLite ignores FOR UPDATE. Reuse an existing write transaction (stock/resources)
            # or acquire its writer lock before the first instrument-tree read.
            if not connection.connection.driver_connection.in_transaction:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
        self.session.scalars(select(ProductionInstrumentRow).order_by(ProductionInstrumentRow.id)
                             .with_for_update().execution_options(populate_existing=True)).all()

    def get(self, instrument_id: UUID) -> MeasurementInstrument | None:
        row = self.session.get(ProductionInstrumentRow, instrument_id)
        return self._domain(row) if row is not None else None

    def list(self) -> list[MeasurementInstrument]:
        rows = self.session.scalars(select(ProductionInstrumentRow).order_by(ProductionInstrumentRow.inventory_number))
        return [self._domain(row) for row in rows]

    def by_inventory_number(self, number: str) -> MeasurementInstrument | None:
        """Живой номер, иначе прежний (0241): «СИ.035» с этикетки находит запись, ставшую «ВО.001»."""
        row = self.session.scalar(select(ProductionInstrumentRow).where(
            ProductionInstrumentRow.inventory_number == number,
        ))
        if row is None and (owner := instrument_number_history.alias_owner(self.session, number)) is not None:
            row = self.session.get(ProductionInstrumentRow, owner)
        return self._domain(row) if row is not None else None

    def control_adapter_number(self, instrument_id: UUID) -> str | None:
        """The adapter that checks this VNA now (0274): a key holds the VNA's card to its program as long as it does."""
        from .vna_control_infrastructure import VnaControlRepository   # it imports this module
        standard = VnaControlRepository(self.session).active(instrument_id)
        card = self.session.get(ProductionInstrumentRow, standard.adapter_id) if standard is not None else None
        return card.inventory_number if card is not None else None

    def retired_numbers(self) -> list[str]:
        return instrument_number_history.retired_numbers(self.session)

    def previous_numbers(self, instrument_ids: Sequence[UUID] | None = None) -> dict[UUID, list[str]]:
        return instrument_number_history.previous_numbers(self.session, instrument_ids)

    def record_number_change(self, instrument_id: UUID, old_number: str, new_number: str, *,
                             renamed_at: datetime, actor: str) -> None:
        instrument_number_history.record_number_change(self.session, instrument_id, old_number, new_number,
                                                       renamed_at=renamed_at, actor=actor)

    def serial_contexts(self, instrument_ids: Sequence[UUID]) -> dict[UUID, InstrumentSerialContext]:
        """Batch-load registration/first-audit dates and RF ends without changing the registry schema."""
        from .rf_infrastructure import RfRepository

        if not instrument_ids:
            return {}
        events = AuditEventRow
        first = dict(self.session.execute(select(events.aggregate_id, func.min(events.occurred_at)).where(
            events.aggregate_id.in_(instrument_ids),
        ).group_by(events.aggregate_id)).all())
        registered = dict(self.session.execute(select(events.aggregate_id, func.min(events.occurred_at)).where(
            events.aggregate_id.in_(instrument_ids), events.event_type == "production.instrument_registered",
        ).group_by(events.aggregate_id)).all())
        rf = RfRepository(self.session).list(instrument_ids[0] if len(instrument_ids) == 1 else None)
        taken = frozenset(serial.strip() for serial in self.session.scalars(
            select(ProductionInstrumentRow.serial_number)) if serial and serial.strip())
        return {item_id: InstrumentSerialContext(registered.get(item_id, first.get(item_id)), rf.get(item_id), taken)
                for item_id in instrument_ids}

    def save(self, instrument: MeasurementInstrument) -> None:
        values = {field: getattr(instrument, field) for field in (
            "version", "inventory_number", "name", "instrument_type",
            "verification_number", "verified_at", "verification_due",
            "parent_id", "serial_number", "manufacturer", "doc_designation", "quantity", "storage_location", "warehouse_grn",
            "warehouse_writeoff_id",
            "vna_app", "article", "notes", "measurement_category", "custom_fields",
        )}
        values.update(status=instrument.status.value, kind=instrument.kind.value, category=instrument.category.value)
        if instrument.version == 1:
            self.session.add(ProductionInstrumentRow(id=instrument.id, **values))
        else:
            changed = self.session.execute(update(ProductionInstrumentRow).where(
                ProductionInstrumentRow.id == instrument.id,
                ProductionInstrumentRow.version == instrument.version - 1,
            ).values(**values))
            if changed.rowcount != 1:
                raise ConcurrentProductionUpdate("СИ изменилось после загрузки формы")


class SqlAlchemyInstrumentFileRepository:
    def __init__(self, session: Session):
        self.session = session

    def _query(self):
        return select(ProductionInstrumentFileRow, func.length(ProductionInstrumentFileRow.content), IdentityUserRow.name).join(
            IdentityUserRow, IdentityUserRow.id == ProductionInstrumentFileRow.uploaded_by,
        )

    @staticmethod
    def _domain(result, *, content=False) -> InstrumentFile:
        row, size, name = result
        uploaded_at = row.uploaded_at
        if uploaded_at.tzinfo is None:
            uploaded_at = uploaded_at.replace(tzinfo=timezone.utc)
        return InstrumentFile(id=row.id, instrument_id=row.instrument_id, kind=InstrumentFileKind(row.kind),
                              file_name=row.file_name, size=size, uploaded_at=uploaded_at,
                              uploaded_by=row.uploaded_by, uploaded_by_name=name,
                              content=row.content if content else None, is_reference=bool(row.is_reference),
                              measured_local=row.measured_local, calibrated_local=row.calibrated_local)

    def list(self) -> list[InstrumentFile]:
        return [self._domain(row) for row in self.session.execute(self._query().order_by(
            ProductionInstrumentFileRow.uploaded_at, ProductionInstrumentFileRow.id,
        ))]

    def get(self, instrument_id: UUID, file_id: UUID) -> InstrumentFile | None:
        result = self.session.execute(self._query().where(
            ProductionInstrumentFileRow.id == file_id, ProductionInstrumentFileRow.instrument_id == instrument_id,
        )).first()
        return self._domain(result, content=True) if result is not None else None

    def add(self, file: InstrumentFile) -> None:
        self.session.add(ProductionInstrumentFileRow(
            id=file.id, instrument_id=file.instrument_id, kind=file.kind.value, file_name=file.file_name,
            content=file.content, uploaded_at=file.uploaded_at, uploaded_by=file.uploaded_by,
        ))

    def set_reference(self, instrument_id: UUID, file_id: UUID) -> UUID | None:
        """Moves the instrument's reference-curve mark to this file; returns the file that held it before."""
        row = ProductionInstrumentFileRow
        previous = self.session.scalar(select(row.id).where(row.instrument_id == instrument_id, row.is_reference.is_(True)))
        self.session.execute(update(row).where(row.instrument_id == instrument_id, row.is_reference.is_(True)).values(is_reference=False))
        self.session.flush()
        self.session.execute(update(row).where(row.instrument_id == instrument_id, row.id == file_id).values(is_reference=True))
        self.session.flush()
        return previous

    def delete(self, instrument_id: UUID, file_id: UUID) -> bool:
        from .instrument_concession_infrastructure import InstrumentConcessionRow
        if self.session.scalar(select(InstrumentConcessionRow.id).where(InstrumentConcessionRow.file_id == file_id).limit(1)):
            raise ProductionValidationError(
                "На замере есть решение владельца о допуске с отклонением (в том числе отозванное) — файл удалить нельзя")
        return self.session.execute(delete(ProductionInstrumentFileRow).where(
            ProductionInstrumentFileRow.id == file_id, ProductionInstrumentFileRow.instrument_id == instrument_id,
        )).rowcount == 1


class SqlAlchemySerialRepository:
    def __init__(self, session: Session):
        self.session = session

    @staticmethod
    def _domain(row: ProductionSerialRow) -> SerialUnit:
        return SerialUnit(
            id=row.id, serial_number=row.serial_number, task_id=row.task_id,
            position=row.position, status=SerialStatus(row.status),
            current_box_id=row.current_box_id, finished_goods_grn=row.finished_goods_grn,
            item_serial=row.item_serial, product_designation=row.product_designation, factory_number=row.factory_number,
        )

    def stored_ranges(self, task_ids) -> dict[UUID, tuple[int, int, str]]:
        """Выданные заводские номера заданий: (первый k, последний k, изделие) — mark_serial_range держит их навсегда."""
        ids = list(task_ids)
        if not ids:
            return {}
        rows = self.session.execute(
            select(ProductionSerialRow.task_id, func.min(ProductionSerialRow.item_serial),
                   func.max(ProductionSerialRow.item_serial), func.min(ProductionSerialRow.product_designation))
            .where(ProductionSerialRow.task_id.in_(ids), ProductionSerialRow.item_serial.is_not(None))
            .group_by(ProductionSerialRow.task_id)
        )
        return {task_id: (int(first), int(last), product) for task_id, first, last, product in rows}

    def assign_factory_numbers(self, task_id: UUID, designation: str,
                               numbers: dict[int, tuple[int, str]]) -> list[SerialUnit]:
        """Заводские номера изделиям задания: позиция → (k, номер) при изделии ``designation``; возвращает изделия,
        получившие номер сейчас.
        Выданный номер не меняется (перепечатка — тот же, ничего не возвращается).
        Замки всегда в одном порядке (как у печати, `lock`): advisory-замок проекта → строка задания → строки изделий
        по позиции; у печати первые два уже взяты (повторный захват в той же транзакции не ждёт). Вторая печать того
        же проекта ждёт первую целиком и видит её номера: чужой номер — отказ; UNIQUE (factory_number) — последняя
        защита."""
        project = self.session.scalar(select(ProductionTaskRow.project).where(ProductionTaskRow.id == task_id))
        if project is None:
            raise ProductionValidationError("Задание не найдено")
        lock_project_run(self.session, project)
        self.session.scalar(select(ProductionTaskRow.id).where(ProductionTaskRow.id == task_id).with_for_update())

        def locked():
            return list(self.session.scalars(
                select(ProductionSerialRow).where(ProductionSerialRow.task_id == task_id)
                .order_by(ProductionSerialRow.position).with_for_update().execution_options(populate_existing=True)))
        rows = locked()
        fresh = [(row, *numbers[row.position]) for row in rows if row.item_serial is None and row.position in numbers]
        if not fresh:
            return []
        wanted = [number for _row, _k, number in fresh]
        taken = self.session.execute(
            select(ProductionSerialRow.factory_number, ProductionSerialRow.serial_number, ProductionTaskRow.number)
            .join(ProductionTaskRow, ProductionTaskRow.id == ProductionSerialRow.task_id)
            .where(ProductionSerialRow.factory_number.in_(wanted), ProductionSerialRow.task_id != task_id)
        ).first()
        if taken is not None:
            raise ProductionValidationError(
                f"Заводской номер {taken[0]} уже выдан изделию {taken[1]} задания {taken[2]} — печать остановлена: "
                "номер не переиспользуется, два изделия с одним номером недопустимы")
        archived = self.session.scalar(select(ProductionArchiveItemRow.factory_number).where(
            ProductionArchiveItemRow.factory_number.in_(wanted)).limit(1))
        if archived is not None:  # 0246: the allocator counts past the archive; this is the last guard
            raise ProductionValidationError(
                f"Заводской номер {archived} уже присвоен архивному изделию (отгружено до заводских номеров) — "
                "печать остановлена: два изделия с одним номером недопустимы")
        # No savepoint: pysqlite releases a savepoint opened before any write as a commit, and a refused print must
        # leave nothing. A number taken between the check and this write (the project lock prevents it) fails the
        # whole transaction on UNIQUE — the print is refused, never stored twice. One UPDATE per item in k order (the
        # ORM flush would order them by the random row id): two writers then meet the UNIQUE index in the same order.
        for row, item_serial, number in sorted(fresh, key=lambda entry: entry[1]):
            self.session.execute(update(ProductionSerialRow).where(
                ProductionSerialRow.id == row.id, ProductionSerialRow.item_serial.is_(None),
            ).values(item_serial=item_serial, product_designation=designation, factory_number=number))
        rows = {row.id: row for row in locked()}
        fresh = [(rows[row.id], item_serial, number) for row, item_serial, number in fresh]
        return [self._domain(row) for row, _item_serial, _number in fresh]

    def ensure_task(self, task_id: UUID, task_number: str, quantity: int) -> bool:
        existing = set(self.session.scalars(select(ProductionSerialRow.position).where(
            ProductionSerialRow.task_id == task_id,
        )))
        missing = [position for position in range(1, quantity + 1) if position not in existing]
        self.session.add_all(ProductionSerialRow(
            id=uuid4(), serial_number=f"{task_number}-{position:04d}",
            task_id=task_id, position=position, status=SerialStatus.IN_PROGRESS.value,
            current_box_id=None, finished_goods_grn=None,
        ) for position in missing)
        return bool(missing)

    def list_for_task(self, task_id: UUID) -> list[SerialUnit]:
        rows = self.session.scalars(select(ProductionSerialRow).where(
            ProductionSerialRow.task_id == task_id,
        ).order_by(ProductionSerialRow.position))
        return [self._domain(row) for row in rows]

    def by_factory_number(self, factory_number: str) -> SerialUnit | None:
        """Изделие по выданному заводскому номеру FRX… (UNIQUE); не выдан или чужой текст — None."""
        if not factory_number:
            return None
        row = self.session.scalar(select(ProductionSerialRow).where(ProductionSerialRow.factory_number == factory_number))
        return self._domain(row) if row is not None else None

    @staticmethod
    def _archive(row: ProductionArchiveItemRow) -> ArchiveItem:
        return ArchiveItem(
            id=row.id, finished_good_id=row.finished_good_id, project=row.project, item_index=row.item_index,
            product_designation=row.product_designation, item_serial=row.item_serial,
            factory_number=row.factory_number, status=row.status, reason=row.reason, created_at=row.created_at,
        )

    def _archive_projects(self, project: str) -> list[str]:
        """Написания проекта у архивных изделий с тем же проектом номера (`factory_project`: «831К.» ≡ «831K»):
        различные проекты читаются «прыжками» по UNIQUE (project, изделие, k) — по одному поиску на проект, не по
        строкам."""
        own = factory_project(project)
        if not own:
            return []
        table = ProductionArchiveItemRow.__table__
        found, current = [], self.session.scalar(select(func.min(table.c.project)))
        while current is not None:
            if factory_project(current) == own:
                found.append(current)
            current = self.session.scalar(select(func.min(table.c.project)).where(table.c.project > current))
        return found

    def archive_last_serial(self, project: str, designation: str) -> int:
        """Последний архивный k (проект, изделие) — распределитель номеров заданий идёт после него (0246); нет — 0.
        Каждый max — по UNIQUE (project, изделие, k), без чтения строк."""
        table = ProductionArchiveItemRow.__table__
        last = 0
        for spelling in self._archive_projects(project):
            found = self.session.scalar(select(func.max(table.c.item_serial)).where(
                table.c.project == spelling, table.c.product_designation == designation))
            last = max(last, int(found or 0))
        return last

    def archive_by_factory_number(self, text_query: str) -> ArchiveItem | None:
        """Архивное изделие по скану или вводу заводского номера (ключ скана 0222) — точным совпадением по UNIQUE
        (factory_number); не архивный номер — None."""
        candidates = stored_number_candidates(text_query)
        if not candidates:
            return None
        row = self.session.scalar(select(ProductionArchiveItemRow).where(
            ProductionArchiveItemRow.factory_number.in_(candidates)).limit(1))
        return self._archive(row) if row is not None else None

    def archive_counts(self, finished_good_ids: Sequence[UUID]) -> dict[UUID, dict[str, int]]:
        """Архивные изделия КБ по статусам: строка finished_goods → {статус: шт} (GROUP BY, строки не читаются)."""
        ids = list(finished_good_ids)
        if not ids:
            return {}
        rows = self.session.execute(
            select(ProductionArchiveItemRow.finished_good_id, ProductionArchiveItemRow.status, func.count())
            .where(ProductionArchiveItemRow.finished_good_id.in_(ids))
            .group_by(ProductionArchiveItemRow.finished_good_id, ProductionArchiveItemRow.status))
        counts: dict[UUID, dict[str, int]] = {}
        for good_id, status, count in rows:
            counts.setdefault(good_id, {})[status] = int(count)
        return counts

    def archive_page(self, finished_good_id: UUID, offset: int, limit: int) -> list[ArchiveItem]:
        """Страница архивных изделий КБ по порядку k (индекс (finished_good_id, k))."""
        if limit <= 0:
            return []
        rows = self.session.scalars(
            select(ProductionArchiveItemRow).where(ProductionArchiveItemRow.finished_good_id == finished_good_id)
            .order_by(ProductionArchiveItemRow.item_serial).offset(max(offset, 0)).limit(limit))
        return [self._archive(row) for row in rows]

    def by_position(self, task_id: UUID, position: int) -> SerialUnit | None:
        row = self.session.scalar(select(ProductionSerialRow).where(
            ProductionSerialRow.task_id == task_id, ProductionSerialRow.position == position,
        ))
        return self._domain(row) if row is not None else None

    def assign_qc(self, task_id: UUID, box_id: UUID, accepted: int, rejected: int) -> list[SerialUnit]:
        """Свободные серийные номера в коробку ОТК. Брак берёт сначала изделия, чей последний замер КСВН «не годно»;
        годные — сначала прошедшие замер, затем не мерянные; не прошедшие замер годными не принимаются.
        Без замеров — как раньше: годные — первые по порядку номера, брак — следующие."""
        rows = list(self.session.scalars(select(ProductionSerialRow).where(
            ProductionSerialRow.task_id == task_id,
            ProductionSerialRow.current_box_id.is_(None),
            ProductionSerialRow.status == SerialStatus.IN_PROGRESS.value,
            # Изделие брака коробки (открытая строка журнала 0269) в обычную коробку не идёт: его принимают коробкой
            # после доработки (`assign_qc_rework`).
            ~_open_piece(ProductionSerialRow.id),
        ).order_by(ProductionSerialRow.position).with_for_update()))
        if len(rows) < accepted + rejected:
            raise ProductionValidationError("Недостаточно свободных серийных номеров задания")
        verdicts = SqlAlchemyVswrRepository(self.session).latest_verdicts([row.id for row in rows])
        # «На границе допуска» (замер до 04.12.2026, повтор не закончен) и «ждёт подтверждения ОТК» годными не
        # принимаются, в брак — после явного брака.
        failed = [row for row in rows if verdicts.get(row.id) is VswrVerdict.FAIL] + [
            row for row in rows if verdicts.get(row.id) in (VswrVerdict.BORDER, VswrVerdict.HELD)]
        passed = [row for row in rows if verdicts.get(row.id) is VswrVerdict.PASS]
        unmeasured = [row for row in rows if row.id not in verdicts]
        candidates = passed + unmeasured
        if len(candidates) < accepted:
            raise ProductionValidationError(
                f"Годными принимаются {accepted} шт, а свободных изделий без брака по КСВН {len(candidates)}: "
                "не прошедшие замер КСВН принимаются только в брак",
            )
        accepted_rows = candidates[:accepted]
        rejected_rows = failed[:rejected]
        rest = sorted(candidates[accepted:], key=lambda row: row.position)
        rejected_rows += rest[:rejected - len(rejected_rows)]
        for row in accepted_rows:
            row.current_box_id = box_id
            row.status = SerialStatus.QC_ACCEPTED.value
        for row in rejected_rows:
            row.current_box_id = box_id
            row.status = SerialStatus.DEFECT.value
        chosen = sorted(accepted_rows + rejected_rows, key=lambda row: row.position)
        return [self._domain(row) for row in chosen]

    def assign_qc_items(self, box_id: UUID, accepted: Sequence[UUID], rejected: Sequence[UUID]) -> list[SerialUnit]:
        """ОТК по изделиям (0224): решённые поштучно изделия — в коробку ОТК, годные «Принято ОТК», списанные «Брак».
        Изделие уже в коробке или сданное на ГП — отказ, а не перенос."""
        wanted = {**{item: SerialStatus.QC_ACCEPTED for item in accepted}, **{item: SerialStatus.DEFECT for item in rejected}}
        if len(wanted) != len(accepted) + len(rejected):
            raise ProductionValidationError("Изделие указано в коробке дважды")
        rows = list(self.session.scalars(select(ProductionSerialRow).where(
            ProductionSerialRow.id.in_(list(wanted))).order_by(ProductionSerialRow.position).with_for_update()))
        if len(rows) != len(wanted) or any(row.current_box_id is not None for row in rows):
            raise ProductionValidationError("Изделие уже в коробке ОТК или не найдено")
        for row in rows:
            row.current_box_id = box_id
            row.status = wanted[row.id].value
        return [self._domain(row) for row in rows]

    def assign_qc_rework(self, box_id: UUID, accepted: int, rejected: int, pieces: frozenset[UUID]) -> list[SerialUnit]:
        """Приёмка коробки R, сданной после доработки брака коробки (`qc_pieces`): её же изделия («В работе» в коробке R)
        — годные «Принято ОТК», брак «Брак». Как `assign_qc`: брак берёт сначала изделия, чей последний замер КСВН «не
        годно», годные — прошедшие замер, затем не мерянные; замеры до выдачи в доработку не в счёт (`latest_verdicts`)."""
        rows = list(self.session.scalars(select(ProductionSerialRow).where(
            ProductionSerialRow.current_box_id == box_id,
            ProductionSerialRow.status == SerialStatus.IN_PROGRESS.value,
        ).order_by(ProductionSerialRow.position).with_for_update()))
        if {row.id for row in rows} != pieces or len(rows) != accepted + rejected:
            raise ProductionValidationError(
                f"В коробке после доработки {len(rows)} изделий — годные и брак ОТК должны покрыть их все")
        verdicts = SqlAlchemyVswrRepository(self.session).latest_verdicts([row.id for row in rows])
        failed = [row for row in rows if verdicts.get(row.id) is VswrVerdict.FAIL] + [
            row for row in rows if verdicts.get(row.id) in (VswrVerdict.BORDER, VswrVerdict.HELD)]
        candidates = [row for row in rows if verdicts.get(row.id) is VswrVerdict.PASS] + [
            row for row in rows if row.id not in verdicts]
        if len(candidates) < accepted:
            raise ProductionValidationError(
                f"Годными принимаются {accepted} шт, а изделий без брака по КСВН после доработки {len(candidates)}: "
                "не прошедшие замер КСВН принимаются только в брак")
        accepted_rows = candidates[:accepted]
        rejected_rows = failed[:rejected]
        rest = sorted(candidates[accepted:], key=lambda row: row.position)
        rejected_rows += rest[:rejected - len(rejected_rows)]
        for row in accepted_rows:
            row.status = SerialStatus.QC_ACCEPTED.value
        for row in rejected_rows:
            row.status = SerialStatus.DEFECT.value
        return [self._domain(row) for row in sorted(accepted_rows + rejected_rows, key=lambda row: row.position)]

    def relocate(self, serial_ids: Sequence[UUID], expected: tuple[SerialStatus, UUID | None],
                 target: tuple[SerialStatus, UUID | None]) -> int:
        """Изделия брака коробки (`qc_pieces`) из места `expected` (статус, коробка; None — без коробки) в `target` —
        только те, что сейчас там; сколько передвинуто (меньше — их уже изменила другая транзакция)."""
        ids = list(dict.fromkeys(serial_ids))
        if not ids:
            return 0
        status, box_id = expected
        where = ProductionSerialRow.current_box_id.is_(None) if box_id is None else (
            ProductionSerialRow.current_box_id == box_id)
        return self.session.execute(update(ProductionSerialRow).where(
            ProductionSerialRow.id.in_(ids), ProductionSerialRow.status == status.value, where,
        ).values(status=target[0].value, current_box_id=target[1])).rowcount

    def on_rework(self, task_ids: Sequence[UUID]) -> list[SerialUnit]:
        """Изделия заданий «На доработке» по порядку номеров — одним запросом."""
        return [self._domain(row) for row in self.session.scalars(select(ProductionSerialRow).where(
            ProductionSerialRow.task_id.in_(list(task_ids)), ProductionSerialRow.status == SerialStatus.REWORK.value,
        ).order_by(ProductionSerialRow.task_id, ProductionSerialRow.position))]

    def by_number(self, text: str) -> SerialUnit | None:
        """Изделие любого задания по заводскому (ключ скана) или серийному номеру — чтобы отказ назвал чужое задание."""
        clean = str(text or "").strip()
        if not clean:
            return None
        candidates = stored_number_candidates(clean)
        row = self.session.scalar(select(ProductionSerialRow).where(or_(
            ProductionSerialRow.factory_number.in_(candidates) if candidates else false(),
            ProductionSerialRow.serial_number.in_(list(dict.fromkeys((clean, clean.upper())))),
        )).limit(1))
        return self._domain(row) if row is not None else None

    def mark_handed(self, box_id: UUID, grn: str) -> None:
        rows = self.session.scalars(select(ProductionSerialRow).where(
            ProductionSerialRow.current_box_id == box_id,
            ProductionSerialRow.status == SerialStatus.QC_ACCEPTED.value,
        ).with_for_update())
        for row in rows:
            row.status = SerialStatus.FINISHED_GOODS.value
            row.finished_goods_grn = grn


class SqlAlchemyVswrRepository:
    def __init__(self, session: Session):
        self.session = session

    @staticmethod
    def _domain(row: ProductionVswrMeasurementRow, serial_number: str, box_rejects: int,
                before_rework: bool) -> VswrMeasurement:
        return VswrMeasurement(
            box_rejects=box_rejects, before_rework=bool(before_rework),
            id=row.id, serial_id=row.serial_id, attempt=row.attempt, instrument_id=row.instrument_id,
            band_from_mhz=row.band_from_mhz, band_to_mhz=row.band_to_mhz,
            max_vswr=row.max_vswr, max_vswr_mhz=row.max_vswr_mhz,
            norm=dict(row.norm or {}), norm_vswr_max=row.norm_vswr_max,
            verdict=VswrVerdict(row.verdict), verdict_manual=row.verdict_manual,
            verdict_reason=row.verdict_reason, inspector_id=row.inspector_id,
            inspector_name=row.inspector_name, measured_at=row.measured_at,
            file_name=row.file_name, points=row.points, file_meta=dict(row.file_meta or {}),
            trace=tuple((float(point[0]), float(point[1])) for point in row.trace or ()),
            serial_number=serial_number,
            evidence_key=row.evidence_key, port_mapping=row.port_mapping,
            required_ends=tuple(row.required_ends or ()), end_results=tuple(row.end_results or ()), complete=row.complete,
            traces=tuple(VswrTrace(
                name=item.name, quantity=item.quantity, points=item.points,
                trace=tuple((float(p[0]), float(p[1])) for p in item.trace),
            ) for item in row.traces),
            files=tuple(VswrFile(item.end, item.file_name, dict(item.file_meta)) for item in row.files),
            uncertainty=row.uncertainty, repeat_of=row.repeat_of, repeat_set=tuple(row.repeat_set or ()),
            loss_peak_db=row.loss_peak_db, loss_peak_mhz=row.loss_peak_mhz, loss_norm_db=row.loss_norm_db,
            loss_verdict=LossVerdict(row.loss_verdict or "undefined"), remeasure_reason=row.remeasure_reason,
        )

    def _select(self):
        return select(ProductionVswrMeasurementRow, ProductionSerialRow.serial_number, *box_marks()).join(
            ProductionSerialRow, ProductionSerialRow.id == ProductionVswrMeasurementRow.serial_id,
        )

    def next_attempt(self, serial_id: UUID) -> int:
        current = self.session.scalar(select(func.max(ProductionVswrMeasurementRow.attempt)).where(
            ProductionVswrMeasurementRow.serial_id == serial_id,
        ))
        return int(current or 0) + 1

    def lock_task(self, task_id: UUID) -> None:
        self.session.execute(select(ProductionTaskRow.id).where(ProductionTaskRow.id == task_id).with_for_update()).all()

    def by_evidence(self, serial_id: UUID, evidence_key: str) -> VswrMeasurement | None:
        found = self.session.execute(self._select().where(
            ProductionVswrMeasurementRow.serial_id == serial_id,
            ProductionVswrMeasurementRow.evidence_key == evidence_key,
        )).first()
        return self._domain(*found) if found is not None else None

    def add(self, measurement: VswrMeasurement, content: bytes) -> None:
        self.session.add(ProductionVswrMeasurementRow(
            id=measurement.id, serial_id=measurement.serial_id, attempt=measurement.attempt,
            instrument_id=measurement.instrument_id,
            band_from_mhz=measurement.band_from_mhz, band_to_mhz=measurement.band_to_mhz,
            max_vswr=measurement.max_vswr, max_vswr_mhz=measurement.max_vswr_mhz,
            norm=measurement.norm, norm_vswr_max=measurement.norm_vswr_max,
            verdict=measurement.verdict.value, verdict_manual=measurement.verdict_manual,
            verdict_reason=measurement.verdict_reason, inspector_id=measurement.inspector_id,
            inspector_name=measurement.inspector_name, measured_at=measurement.measured_at,
            file_name=measurement.file_name, content=content, points=measurement.points,
            file_meta=measurement.file_meta,
            trace=[list(point) for point in measurement.trace],
            evidence_key=measurement.evidence_key, port_mapping=measurement.port_mapping,
            required_ends=list(measurement.required_ends) if measurement.complete is not None else None,
            end_results=list(measurement.end_results) if measurement.complete is not None else None,
            complete=measurement.complete,
            uncertainty=measurement.uncertainty, repeat_of=measurement.repeat_of,
            repeat_set=list(measurement.repeat_set) or None,
            loss_peak_db=measurement.loss_peak_db, loss_peak_mhz=measurement.loss_peak_mhz,
            loss_norm_db=measurement.loss_norm_db, loss_verdict=measurement.loss_verdict.value,
            remeasure_reason=measurement.remeasure_reason,
            traces=[ProductionVswrTraceRow(
                name=item.name, quantity=item.quantity, points=item.points,
                trace=[list(point) for point in item.trace], samples=[list(point) for point in item.samples],
                complex_samples=[list(point) for point in item.complex_samples],
            ) for item in measurement.traces],
            files=[ProductionVswrFileRow(
                end=item.end, file_name=item.file_name, content=item.content, file_meta=item.file_meta,
            ) for item in measurement.files],
        ))

    def list_for_task(self, task_id: UUID) -> list[VswrMeasurement]:
        rows = self.session.execute(self._select().where(ProductionSerialRow.task_id == task_id).order_by(
            ProductionSerialRow.position, ProductionVswrMeasurementRow.attempt,
        ))
        return [self._domain(*found) for found in rows]

    def list_for_serial(self, serial_id: UUID) -> list[VswrMeasurement]:
        rows = self.session.execute(self._select().where(
            ProductionVswrMeasurementRow.serial_id == serial_id,
        ).order_by(ProductionVswrMeasurementRow.attempt))
        return [self._domain(*found) for found in rows]

    def latest_for_serial(self, serial_id: UUID) -> VswrMeasurement | None:
        found = self.session.execute(self._select().where(
            ProductionVswrMeasurementRow.serial_id == serial_id,
        ).order_by(ProductionVswrMeasurementRow.attempt.desc()).limit(1)).first()
        return self._domain(*found) if found is not None else None

    def outcomes(self, *, task_id: UUID | None = None, serial_ids: Sequence[UUID] = ()) -> list["VswrOutcome"]:
        """Замеры задания (или изделий) без трасс и файлов — для правила свидетеля КСВН одним запросом."""
        from .vswr import VswrOutcome, is_incomplete

        row = ProductionVswrMeasurementRow
        query = select(row.serial_id, row.attempt, row.measured_at, row.verdict, row.loss_verdict, row.verdict_manual,
                       row.file_meta, row.max_vswr, row.norm_vswr_max, *box_marks())
        if task_id is not None:
            query = query.join(ProductionSerialRow, ProductionSerialRow.id == row.serial_id).where(
                ProductionSerialRow.task_id == task_id)
        else:
            ids = list(serial_ids)
            if not ids:
                return []
            query = query.where(row.serial_id.in_(ids))
        return [VswrOutcome(serial_id=serial_id, attempt=attempt, measured_at=at,
                            outcome=VswrVerdict(readiness(verdict, loss or "undefined", manual, meta)),
                            incomplete=is_incomplete(verdict, top, norm, manual=manual), box_rejects=rejects,
                            before_rework=bool(stale))
                for (serial_id, attempt, at, verdict, loss, manual, meta, top, norm, rejects,
                     stale) in self.session.execute(query)]

    def latest_verdicts(self, serial_ids: Sequence[UUID]) -> dict[UUID, VswrVerdict]:
        """serial_id → готовность по последнему замеру — худшее из КСВН и затухания (0226); не мерянных изделий в
        ответе нет, как и мерянных только до выдачи в доработку по браку коробки (`vswr.valid_now`: нужен новый замер)."""
        if not serial_ids:
            return {}
        rows = self.session.execute(select(
            ProductionVswrMeasurementRow.serial_id, ProductionVswrMeasurementRow.attempt,
            ProductionVswrMeasurementRow.verdict, ProductionVswrMeasurementRow.loss_verdict,
            ProductionVswrMeasurementRow.verdict_manual, ProductionVswrMeasurementRow.file_meta, box_marks()[1],
        ).where(ProductionVswrMeasurementRow.serial_id.in_(list(serial_ids))))
        latest: dict[UUID, tuple[int, str]] = {}
        for serial_id, attempt, verdict, loss, manual, meta, before_rework in rows:
            if not before_rework and (serial_id not in latest or attempt > latest[serial_id][0]):
                # A pass waiting for the controller's confirmation (`vswr.readiness`) is not ready yet — «held».
                latest[serial_id] = (attempt, readiness(verdict, loss, manual, meta))
        return {serial_id: VswrVerdict(verdict) for serial_id, (_attempt, verdict) in latest.items()}

    def samples(self, measurement_id: UUID) -> dict[str, tuple[tuple[float, float], ...]]:
        """{trace: every point (Гц, value) its file holds}; the `trace` of a record is a picture of them (`vswr.downsample`).
        Empty — a record without curves of its own: a decision of the controller, a record from before 0182."""
        rows = self.session.execute(select(ProductionVswrTraceRow.name, ProductionVswrTraceRow.samples).where(
            ProductionVswrTraceRow.measurement_id == measurement_id))
        return {name: tuple((float(hz), float(value)) for hz, value in points) for name, points in rows}

    def file(self, measurement_id: UUID, end: str | None = None) -> tuple[str, bytes] | None:
        if end is not None:
            found = self.session.execute(select(ProductionVswrFileRow.file_name, ProductionVswrFileRow.content).where(
                ProductionVswrFileRow.measurement_id == measurement_id, ProductionVswrFileRow.end == end,
            )).first()
            return (found[0], bytes(found[1])) if found is not None else None
        found = self.session.execute(select(
            ProductionVswrMeasurementRow.file_name, ProductionVswrMeasurementRow.content,
        ).where(ProductionVswrMeasurementRow.id == measurement_id)).first()
        return (found[0], bytes(found[1])) if found is not None else None


@dataclass(frozen=True)
class BoxInspectionRecord:
    """Приёмка коробки для доски ОТК: задание, код коробки, принято/брак, контролёр и время. `decided_at` — у коробки, чьи изделия
    ОТК решал по номерам: последнее решение по ним (`qc_items.outcome_at`). Сама приёмка тогда — только закрытие (его делает и сдача, и проверка воркера,
    хоть через день), а не решение контролёра; None — коробку приняли числом."""
    id: UUID
    task_id: UUID
    box: str
    accepted: int
    rejected: int
    inspector: str
    inspected_at: datetime
    handed_at: datetime | None = None
    decided_at: datetime | None = None
    box_id: UUID | None = None


@dataclass(frozen=True)
class ReworkTask:
    """Задание в списке доработки монтажника («Мои задания») — без документа и операций."""
    id: UUID
    project: str
    item: str


class SqlAlchemyQcRepository:
    def __init__(self, session: Session):
        self.session = session

    def _domain(self, row: ProductionQcInspectionRow) -> QcInspection:
        instrument_ids = tuple(self.session.scalars(select(ProductionQcInstrumentRow.instrument_id).where(
            ProductionQcInstrumentRow.inspection_id == row.id,
        )))
        return QcInspection(
            id=row.id, box_id=row.box_id, inspector_id=row.inspector_id,
            inspected_at=row.inspected_at, accepted=row.accepted,
            rejected=row.rejected, defect_number=row.defect_number,
            defect_character=row.defect_character,
            defect_description=row.defect_description,
            instrument_ids=instrument_ids,
        )

    def by_box(self, box_id: UUID) -> QcInspection | None:
        row = self.session.scalar(select(ProductionQcInspectionRow).where(
            ProductionQcInspectionRow.box_id == box_id,
        ))
        return self._domain(row) if row is not None else None

    def get(self, inspection_id: UUID) -> QcInspection | None:
        row = self.session.get(ProductionQcInspectionRow, inspection_id)
        return self._domain(row) if row is not None else None

    def inspected_box_ids(self) -> set[UUID]:
        """Boxes ОТК has inspected (the stage ladder: a final-operation box inspected → «ОТК»)."""
        return set(self.session.scalars(select(ProductionQcInspectionRow.box_id)))

    def list_rejections(self) -> list[QcInspection]:
        rows = self.session.scalars(select(ProductionQcInspectionRow).where(
            ProductionQcInspectionRow.rejected > 0,
        ).order_by(ProductionQcInspectionRow.inspected_at.desc(), ProductionQcInspectionRow.id.desc()))
        return [self._domain(row) for row in rows]

    def box_inspections(self, *, since: datetime | None = None, task_ids=None) -> list[BoxInspectionRecord]:
        """Приёмки коробок одним запросом (с именем контролёра и кодом коробки): с `since` и/или по заданиям."""
        query = (select(ProductionQcInspectionRow, ProductionBoxRow.task_id, ProductionBoxRow.code, ProductionBoxRow.number, ProductionBoxRow.closed_at,
                        IdentityUserRow.name)
                 .join(ProductionBoxRow, ProductionBoxRow.id == ProductionQcInspectionRow.box_id)
                 .join(IdentityUserRow, IdentityUserRow.id == ProductionQcInspectionRow.inspector_id))
        if since is not None:
            query = query.where(ProductionQcInspectionRow.inspected_at >= since)
        if task_ids is not None:
            query = query.where(ProductionBoxRow.task_id.in_(list(task_ids)))
        rows = self.session.execute(query.order_by(ProductionQcInspectionRow.inspected_at, ProductionQcInspectionRow.id)).all()
        # Коробки, чьи изделия решали по номерам: последнее решение по ним (`qc_items.outcome_at`).
        decided: dict[UUID, datetime] = {}
        review, boxes = ProductionQcReviewRow, [row.box_id for row, *_rest in rows]
        for begin in range(0, len(boxes), 500):
            for item in self.session.execute(select(review.box_id, review.disposition, review.decided_at, review.disposed_at).where(
                    review.box_id.in_(boxes[begin:begin + 500]))):
                if (moment := outcome_at(item)) is not None and (item.box_id not in decided or as_utc(moment) > as_utc(decided[item.box_id])):
                    decided[item.box_id] = moment
        return [BoxInspectionRecord(id=row.id, task_id=task_id, box=code or number or "", accepted=row.accepted,
                                    rejected=row.rejected, inspector=" ".join(str(name or "").split()),
                                    inspected_at=row.inspected_at, handed_at=closed_at, box_id=row.box_id, decided_at=decided.get(row.box_id))
                for row, task_id, code, number, closed_at, name in rows]

    def decision_for(self, inspection_id: UUID) -> QcDecision | None:
        row = self.session.scalar(select(ProductionQcDecisionRow).where(
            ProductionQcDecisionRow.inspection_id == inspection_id,
        ))
        if row is None:
            return None
        return QcDecision(
            id=row.id, inspection_id=row.inspection_id,
            disposition=DefectDisposition(row.disposition), decided_by=row.decided_by,
            decided_at=row.decided_at, act_reference=row.act_reference,
        )

    def add(self, inspection: QcInspection) -> None:
        """Приёмка пишется отдельным flush: после своей коробки (у допуска «как есть» она новая) и раньше строк, которые на неё
        ссылаются (средства измерений, журнал брака, решение). relationship между ними нет, и порядок вставки SQLAlchemy не
        обещает: «Списание», закрывающее коробку, PostgreSQL отвергал по внешнему ключу (28.12.2026)."""
        self.session.flush()
        self.session.add(ProductionQcInspectionRow(
            id=inspection.id, box_id=inspection.box_id,
            inspector_id=inspection.inspector_id, inspected_at=inspection.inspected_at,
            accepted=inspection.accepted, rejected=inspection.rejected,
            defect_number=inspection.defect_number,
            defect_character=inspection.defect_character,
            defect_description=inspection.defect_description,
        ))
        self.session.flush()
        self.session.add_all(ProductionQcInstrumentRow(
            inspection_id=inspection.id, instrument_id=instrument_id,
        ) for instrument_id in inspection.instrument_ids)

    def add_decision(self, decision: QcDecision) -> None:
        """Решение по браку коробки. «Списание» закрывает открытые строки журнала брака (0269) этой проверки исходом
        `scrapped` здесь же — у любого, кто пишет решение (окно решения, коробка, решённая по изделиям)."""
        self.session.add(ProductionQcDecisionRow(
            id=decision.id, inspection_id=decision.inspection_id,
            disposition=decision.disposition.value, decided_by=decision.decided_by,
            decided_at=decision.decided_at, act_reference=decision.act_reference,
        ))
        if decision.disposition is DefectDisposition.SCRAP:
            self.session.flush()
            self.session.execute(update(ProductionQcRejectedPieceRow).where(
                ProductionQcRejectedPieceRow.inspection_id == decision.inspection_id,
                ProductionQcRejectedPieceRow.outcome.is_(None),
            ).values(outcome=PieceOutcome.SCRAPPED.value, closed_at=decision.decided_at,
                     closed_by=decision.decided_by[:255]))

    def amend_decision_act(self, decision_id: UUID, before: str, after: str) -> bool:
        """Основание решения дописывается («Списать остаток доработки»), если его не изменили с момента чтения."""
        result = self.session.execute(update(ProductionQcDecisionRow).where(
            ProductionQcDecisionRow.id == decision_id, ProductionQcDecisionRow.act_reference == before,
        ).values(act_reference=after))
        return result.rowcount == 1

    # --- журнал брака коробки (0269, `qc_pieces.py`) ---

    def add_rejected_pieces(self, inspection_id: UUID, serial_ids: Sequence[UUID]) -> None:
        self.session.add_all(ProductionQcRejectedPieceRow(inspection_id=inspection_id, serial_id=serial_id)
                             for serial_id in serial_ids)

    def _pieces(self, condition) -> list[RejectedPiece]:
        rows =self.session.execute(
            select(ProductionQcRejectedPieceRow, ProductionBoxRow.task_id, ProductionQcDecisionRow.disposition)
            .join(ProductionQcInspectionRow, ProductionQcInspectionRow.id == ProductionQcRejectedPieceRow.inspection_id)
            .join(ProductionBoxRow, ProductionBoxRow.id == ProductionQcInspectionRow.box_id)
            .outerjoin(ProductionQcDecisionRow,
                       ProductionQcDecisionRow.inspection_id == ProductionQcRejectedPieceRow.inspection_id)
            .where(condition)
            .order_by(ProductionQcRejectedPieceRow.inspection_id, ProductionQcRejectedPieceRow.serial_id)
            .execution_options(populate_existing=True))
        return [self._piece(row, task_id, disposition) for row, task_id, disposition in rows]

    @staticmethod
    def _piece(row: ProductionQcRejectedPieceRow, task_id: UUID, disposition: str | None) -> RejectedPiece:
        return RejectedPiece(
            inspection_id=row.inspection_id, serial_id=row.serial_id, task_id=task_id,
            disposition=DefectDisposition(disposition) if disposition else None,
            outcome=PieceOutcome(row.outcome) if row.outcome else None, released_at=row.released_at,
            rework_box_id=row.rework_box_id, closed_at=row.closed_at, closed_by=row.closed_by)

    def rejected_pieces(self, task_ids: Sequence[UUID]) -> list[RejectedPiece]:
        """Строки журнала брака коробок заданий — один запрос на 500 заданий."""
        ids = list(task_ids)
        found: list[RejectedPiece] = []
        for start in range(0, len(ids), 500):
            found += self._pieces(ProductionBoxRow.task_id.in_(ids[start:start + 500]))
        return found

    def owed_task_ids(self) -> set[UUID]:
        """Задания, которым ОТК ещё должен по браку коробки: открытая строка журнала без решения или с «Доработкой»
        (одним запросом). «Как есть» до шага T2 считается выбывшим — его здесь нет."""
        return set(self.session.scalars(
            select(ProductionBoxRow.task_id).distinct()
            .join(ProductionQcInspectionRow, ProductionQcInspectionRow.box_id == ProductionBoxRow.id)
            .join(ProductionQcRejectedPieceRow,
                  ProductionQcRejectedPieceRow.inspection_id == ProductionQcInspectionRow.id)
            .outerjoin(ProductionQcDecisionRow, ProductionQcDecisionRow.inspection_id == ProductionQcInspectionRow.id)
            .where(ProductionQcRejectedPieceRow.outcome.is_(None),
                   or_(ProductionQcDecisionRow.id.is_(None),
                       ProductionQcDecisionRow.disposition == DefectDisposition.REWORK.value))))

    def rejected_pieces_of(self, inspection_id: UUID) -> list[RejectedPiece]:
        return self._pieces(ProductionQcRejectedPieceRow.inspection_id == inspection_id)

    def rejection_facts(self, task_ids: Sequence[UUID] | None = None) -> dict[UUID, tuple[list[RejectedPiece], dict]]:
        """Журнал всех браков коробок (или этих заданий) — одним запросом, сколько бы браков ни было: проверка →
        (строки журнала с решением по браку, коробки R с флагом «принята ОТК»: {коробка: (номер, код, версия,
        принята)}). Коробки C («как есть») здесь нет — это не сдача после доработки."""
        rework = aliased(ProductionBoxRow)
        checked = aliased(ProductionQcInspectionRow)
        inspected = select(checked.id).where(checked.box_id == rework.id).exists()
        query = (select(ProductionQcRejectedPieceRow, ProductionBoxRow.task_id, ProductionQcDecisionRow.disposition,
                        rework.number, rework.code, rework.version, inspected)
                 .join(ProductionQcInspectionRow,
                       ProductionQcInspectionRow.id == ProductionQcRejectedPieceRow.inspection_id)
                 .join(ProductionBoxRow, ProductionBoxRow.id == ProductionQcInspectionRow.box_id)
                 .outerjoin(ProductionQcDecisionRow,
                            ProductionQcDecisionRow.inspection_id == ProductionQcRejectedPieceRow.inspection_id)
                 .outerjoin(rework, rework.id == ProductionQcRejectedPieceRow.rework_box_id)
                 .order_by(ProductionQcRejectedPieceRow.inspection_id, ProductionQcRejectedPieceRow.serial_id)
                 .execution_options(populate_existing=True))
        if task_ids is not None:
            query = query.where(ProductionBoxRow.task_id.in_(list(task_ids)))
        found: dict[UUID, tuple[list[RejectedPiece], dict]] = {}
        for row, task, disposition, number, code, version, accepted in self.session.execute(query):
            pieces, boxes = found.setdefault(row.inspection_id, ([], {}))
            piece = self._piece(row, task, disposition)
            pieces.append(piece)
            if piece.rework_box_id is not None and piece.outcome is not PieceOutcome.CONCEDED:
                boxes[piece.rework_box_id] = (number, code, version, bool(accepted))
        return found

    def box_rejects(self, task_id: UUID) -> list[tuple[UUID, datetime, str]]:
        """Каждый брак изделия задания коробкой ОТК: (изделие, когда, № брака) — для сплошного контроля
        (`qc_items.escalation`), одним запросом."""
        rows = self.session.execute(
            select(ProductionQcRejectedPieceRow.serial_id, ProductionQcInspectionRow.inspected_at,
                   ProductionQcInspectionRow.defect_number)
            .join(ProductionQcInspectionRow,
                  ProductionQcInspectionRow.id == ProductionQcRejectedPieceRow.inspection_id)
            .join(ProductionSerialRow, ProductionSerialRow.id == ProductionQcRejectedPieceRow.serial_id)
            .where(ProductionSerialRow.task_id == task_id))
        return [(serial_id, at, number or "") for serial_id, at, number in rows]

    def concessions(self, serial_ids: Sequence[UUID]) -> dict[UUID, tuple[QcInspection, QcDecision]]:
        """Изделия, допущенные «как есть» по браку коробки (строка `conceded`), → (проверка с браком, решение) — для
        паспорта («Допущено с отклонением…»)."""
        ids = list(serial_ids)
        if not ids:
            return {}
        row = ProductionQcRejectedPieceRow
        found: dict[UUID, tuple[QcInspection, QcDecision]] = {}
        known: dict[UUID, tuple[QcInspection | None, QcDecision | None]] = {}
        for serial_id, inspection_id in self.session.execute(select(row.serial_id, row.inspection_id).where(
                row.serial_id.in_(ids), row.outcome == PieceOutcome.CONCEDED.value)).all():
            if inspection_id not in known:
                known[inspection_id] = self.get(inspection_id), self.decision_for(inspection_id)
            inspection, decision = known[inspection_id]
            if inspection is not None and decision is not None:
                found[serial_id] = inspection, decision
        return found

    def box_journal(self) -> BoxJournal:
        """Коробки журнала брака коробки для счёта штук по коробкам (`qc_pieces.BoxJournal`) — одним запросом."""
        return box_journal(self.session.execute(
            select(ProductionQcRejectedPieceRow.serial_id, ProductionQcInspectionRow.box_id,
                   ProductionQcRejectedPieceRow.rework_box_id, ProductionQcRejectedPieceRow.outcome,
                   ProductionQcDecisionRow.disposition)
            .join(ProductionQcInspectionRow,
                  ProductionQcInspectionRow.id == ProductionQcRejectedPieceRow.inspection_id)
            .outerjoin(ProductionQcDecisionRow,
                       ProductionQcDecisionRow.inspection_id == ProductionQcRejectedPieceRow.inspection_id)).all())

    def rejection_list(self, task_ids: Sequence[UUID] | None = None) -> list[dict]:
        """Браки коробок для `GET /qc/rejections` (и этих заданий — «Мои задания») — одним запросом: проверка, её
        коробка B, задание, решение по браку и `by_items` — брак решён по изделиям (`_rejected_by_items`, та же
        проверка, что у команд). Средства измерений списку не нужны. Свежие первыми."""
        query = (select(ProductionQcInspectionRow, ProductionBoxRow.number, ProductionBoxRow.code, ProductionBoxRow.item,
                        ProductionBoxRow.task_id, ProductionTaskRow.project, ProductionTaskRow.item,
                        ProductionQcDecisionRow, _rejected_by_items(), ProductionTaskRow.status, IdentityUserRow.name)
                 .join(ProductionBoxRow, ProductionBoxRow.id == ProductionQcInspectionRow.box_id)
                 .join(ProductionTaskRow, ProductionTaskRow.id == ProductionBoxRow.task_id)
                 .outerjoin(IdentityUserRow, IdentityUserRow.id == ProductionQcInspectionRow.inspector_id)
                 .outerjoin(ProductionQcDecisionRow, ProductionQcDecisionRow.inspection_id == ProductionQcInspectionRow.id)
                 .where(ProductionQcInspectionRow.rejected > 0)
                 .order_by(ProductionQcInspectionRow.inspected_at.desc(), ProductionQcInspectionRow.id.desc()))
        if task_ids is not None:
            query = query.where(ProductionBoxRow.task_id.in_(list(task_ids)))
        return [{
            "inspection": QcInspection(
                id=row.id, box_id=row.box_id, inspector_id=row.inspector_id, inspected_at=row.inspected_at,
                accepted=row.accepted, rejected=row.rejected, defect_number=row.defect_number,
                defect_character=row.defect_character, defect_description=row.defect_description, instrument_ids=()),
            "box_number": number, "box_code": code, "box_item": box_item, "task_id": task, "project": project,
            "item": item, "by_items": bool(by_items), "cancelled": status == ProductionStatus.CANCELLED.value, "inspector": inspector or "",
            "decision": QcDecision(
                id=decision.id, inspection_id=decision.inspection_id,
                disposition=DefectDisposition(decision.disposition), decided_by=decision.decided_by,
                decided_at=decision.decided_at, act_reference=decision.act_reference) if decision is not None else None,
        } for row, number, code, box_item, task, project, item, decision, by_items, status, inspector in self.session.execute(query)]

    def rework_tasks(self, member_id: UUID) -> list[ReworkTask]:
        """Задания, где человек — участник (`qc_items.task_members`: команда или исполнитель операции) и есть доработка:
        изделие «На доработке» или штука брака коробки, выданная в доработку и ещё не решённая (на доработке или ждёт ОТК
        в коробке R). Одним запросом; отменённые — нет."""
        task, serial, piece = ProductionTaskRow, ProductionSerialRow, ProductionQcRejectedPieceRow
        member = or_(
            select(ProductionTaskTeamRow.task_id).where(ProductionTaskTeamRow.task_id == task.id,
                                                        ProductionTaskTeamRow.operator_id == member_id).exists(),
            select(ProductionOperationOperatorRow.operation_id)
            .join(ProductionOperationRow, ProductionOperationRow.id == ProductionOperationOperatorRow.operation_id)
            .where(ProductionOperationRow.task_id == task.id,
                   ProductionOperationOperatorRow.operator_id == member_id).exists())
        owed = or_(
            select(serial.id).where(serial.task_id == task.id, serial.status == SerialStatus.REWORK.value).exists(),
            select(piece.serial_id).join(serial, serial.id == piece.serial_id).where(
                serial.task_id == task.id, piece.outcome.is_(None), piece.released_at.is_not(None)).exists())
        return [ReworkTask(*row) for row in self.session.execute(
            select(task.id, task.project, task.item)
            .where(task.status != ProductionStatus.CANCELLED.value, member, owed).order_by(task.created_at, task.number))]

    def rejected_by_items(self, inspection_id: UUID) -> bool:
        """Этот брак коробки ОТК решил по изделиям (`_rejected_by_items`) — командами брака коробки не решается."""
        return bool(self.session.scalar(select(_rejected_by_items()).select_from(ProductionQcInspectionRow).where(
            ProductionQcInspectionRow.id == inspection_id)))

    def pieces_in_rework_box(self, box_id: UUID) -> list[RejectedPiece]:
        """Изделия, сданные после доработки в коробку R и ещё не решённые её приёмкой (шаг T2)."""
        return self._pieces(and_(ProductionQcRejectedPieceRow.rework_box_id == box_id,
                                 ProductionQcRejectedPieceRow.outcome.is_(None)))

    def rework_box_defects(self, box_ids: Sequence[UUID]) -> dict[UUID, list[dict[str, str]]]:
        """Коробка R → браки, по которым в ней сдано после доработки: номер, характер и описание — контролёр видит, что
        было не так (одним запросом; доска ОТК)."""
        ids = list(box_ids)
        if not ids:
            return {}
        result: dict[UUID, list[dict[str, str]]] = {}
        for box_id, number, character, description in self.session.execute(
                select(ProductionQcRejectedPieceRow.rework_box_id, ProductionQcInspectionRow.defect_number,
                       ProductionQcInspectionRow.defect_character, ProductionQcInspectionRow.defect_description).distinct()
                .join(ProductionQcInspectionRow,
                      ProductionQcInspectionRow.id == ProductionQcRejectedPieceRow.inspection_id)
                .where(ProductionQcRejectedPieceRow.rework_box_id.in_(ids))
                .order_by(ProductionQcInspectionRow.defect_number)):
            result.setdefault(box_id, []).append(
                {"number": number or "", "character": character or "", "description": description or ""})
        return result

    def _change_pieces(self, *conditions, **values) -> int:
        self.session.flush()
        return self.session.execute(update(ProductionQcRejectedPieceRow).where(*conditions).values(**values)).rowcount

    def release_pieces(self, inspection_id: UUID, serial_ids: Sequence[UUID], released_at: datetime) -> int:
        """«Доработка»: строки брака без коробки R — открыты (списанная — снова, исправлением решения) с `released_at`."""
        row = ProductionQcRejectedPieceRow
        return self._change_pieces(
            row.inspection_id == inspection_id, row.serial_id.in_(list(serial_ids)), row.rework_box_id.is_(None),
            or_(row.outcome.is_(None), row.outcome == PieceOutcome.SCRAPPED.value),
            released_at=released_at, outcome=None, closed_at=None, closed_by=None)

    def set_rework_box(self, inspection_id: UUID, serial_ids: Sequence[UUID], box_id: UUID) -> int:
        """«Сдать после доработки»: выданные в доработку строки — в коробку R."""
        row = ProductionQcRejectedPieceRow
        return self._change_pieces(
            row.inspection_id == inspection_id, row.serial_id.in_(list(serial_ids)), row.outcome.is_(None),
            row.rework_box_id.is_(None), row.released_at.is_not(None), rework_box_id=box_id)

    def close_rework_pieces(self, box_id: UUID, serial_ids: Sequence[UUID], outcome: PieceOutcome,
                            closed_at: datetime, closed_by: str) -> int:
        """Приёмка коробки R: её открытые строки — принято / снова брак."""
        row = ProductionQcRejectedPieceRow
        return self._change_pieces(
            row.rework_box_id == box_id, row.serial_id.in_(list(serial_ids)), row.outcome.is_(None),
            outcome=PieceOutcome(outcome).value, closed_at=closed_at, closed_by=closed_by)

    def concede_pieces(self, inspection_id: UUID, serial_ids: Sequence[UUID], box_id: UUID, conceded_at: datetime,
                       closed_by: str) -> int:
        """«Как есть»: строки брака без коробки R (ждут решения, на доработке или списаны) — `conceded` с коробкой C
        (`rework_box_id`; `released_at` — когда изделие ушло из коробки B, если раньше не выдавалось в доработку)."""
        row = ProductionQcRejectedPieceRow
        return self._change_pieces(
            row.inspection_id == inspection_id, row.serial_id.in_(list(serial_ids)), row.rework_box_id.is_(None),
            or_(row.outcome.is_(None), row.outcome == PieceOutcome.SCRAPPED.value),
            outcome=PieceOutcome.CONCEDED.value, rework_box_id=box_id,
            released_at=func.coalesce(row.released_at, conceded_at), closed_at=conceded_at, closed_by=closed_by)

    def clear_rework_box(self, box_id: UUID, serial_ids: Sequence[UUID], released_at: datetime) -> int:
        """«Отменить сдачу после доработки»: открытые строки коробки R — снова на доработке (без коробки), выданы с этой
        минуты: изделие вернулось к монтажнику, и замер, сделанный, пока оно лежало в R, больше не в счёт."""
        row = ProductionQcRejectedPieceRow
        return self._change_pieces(
            row.rework_box_id == box_id, row.serial_id.in_(list(serial_ids)), row.outcome.is_(None),
            rework_box_id=None, released_at=released_at)

    def replace_decision(self, before: QcDecision, after: QcDecision) -> bool:
        """«Исправить решение»: одно решение на брак (UNIQUE) — то же строкой, новым словом и актом, если его не
        изменили с момента чтения."""
        result = self.session.execute(update(ProductionQcDecisionRow).where(
            ProductionQcDecisionRow.id == before.id,
            ProductionQcDecisionRow.disposition == before.disposition.value,
            ProductionQcDecisionRow.act_reference == before.act_reference,
        ).values(disposition=after.disposition.value, decided_by=after.decided_by[:255], decided_at=after.decided_at,
                 act_reference=after.act_reference))
        return result.rowcount == 1

    def close_pieces(self, inspection_id: UUID, serial_ids: Sequence[UUID], outcome: PieceOutcome,
                     closed_at: datetime, closed_by: str) -> int:
        """Закрыть открытые строки брака, ещё не сданные после доработки; сколько закрыто (меньше — их уже изменили)."""
        self.session.flush()
        result = self.session.execute(update(ProductionQcRejectedPieceRow).where(
            ProductionQcRejectedPieceRow.inspection_id == inspection_id,
            ProductionQcRejectedPieceRow.serial_id.in_(list(serial_ids)),
            ProductionQcRejectedPieceRow.outcome.is_(None),
            ProductionQcRejectedPieceRow.rework_box_id.is_(None),
        ).values(outcome=PieceOutcome(outcome).value, closed_at=closed_at, closed_by=closed_by))
        return result.rowcount

    def undecided_rejections(self) -> list[tuple[QcInspection, ProductionBox]]:
        """Брак коробок без решения с их коробками — два запроса на всю доску (а не три на каждый брак)."""
        rows = list(self.session.execute(
            select(ProductionQcInspectionRow, ProductionBoxRow)
            .join(ProductionBoxRow, ProductionBoxRow.id == ProductionQcInspectionRow.box_id)
            .outerjoin(ProductionQcDecisionRow, ProductionQcDecisionRow.inspection_id == ProductionQcInspectionRow.id)
            .where(ProductionQcInspectionRow.rejected > 0, ProductionQcDecisionRow.id.is_(None))
            .order_by(ProductionQcInspectionRow.inspected_at.desc(), ProductionQcInspectionRow.id.desc())))
        instruments: dict[UUID, list[UUID]] = {}
        if rows:
            for inspection_id, instrument_id in self.session.execute(
                    select(ProductionQcInstrumentRow.inspection_id, ProductionQcInstrumentRow.instrument_id).where(
                        ProductionQcInstrumentRow.inspection_id.in_([row.id for row, _box in rows]))):
                instruments.setdefault(inspection_id, []).append(instrument_id)
        return [(QcInspection(
            id=row.id, box_id=row.box_id, inspector_id=row.inspector_id, inspected_at=row.inspected_at,
            accepted=row.accepted, rejected=row.rejected, defect_number=row.defect_number,
            defect_character=row.defect_character, defect_description=row.defect_description,
            instrument_ids=tuple(instruments.get(row.id, ())),
        ), SqlAlchemyBoxRepository._domain(box)) for row, box in rows]


class SqlAlchemyQcReviewRepository:
    """Попытки ОТК изделий (0224) и коробки, сданные в ОТК и ещё не принятые."""

    def __init__(self, session: Session):
        self.session = session

    @staticmethod
    def _domain(row: ProductionQcReviewRow) -> QcReview:
        return QcReview(
            id=row.id, serial_id=row.serial_id, attempt=row.attempt, state=ReviewState(row.state), version=row.version,
            etk_revision=row.etk_revision, opened_at=row.opened_at, box_id=row.box_id, inspector_id=row.inspector_id,
            inspector_name=row.inspector_name, decided_at=row.decided_at, reason=row.reason,
            defect_number=row.defect_number, defect_character=row.defect_character,
            defect_description=row.defect_description,
            disposition=DefectDisposition(row.disposition) if row.disposition else None,
            disposed_by=row.disposed_by, disposed_at=row.disposed_at, act_reference=row.act_reference,
            checks=tuple(ReviewCheck(
                position=item.position, kind=item.kind, title=item.title, criterion=item.criterion, source=item.source,
                tools=item.tools, required=item.required, result=item.result, value=item.value,
                instrument_id=item.instrument_id, vswr_measurement_id=item.vswr_measurement_id,
                checked_by=item.checked_by, checked_at=item.checked_at,
            ) for item in row.checks),
        )

    def serial(self, serial_id: UUID) -> SerialUnit | None:
        row = self.session.scalar(select(ProductionSerialRow).where(ProductionSerialRow.id == serial_id)
                                  .execution_options(populate_existing=True))
        return SqlAlchemySerialRepository._domain(row) if row is not None else None

    def serials(self, serial_ids: Sequence[UUID]) -> list[SerialUnit]:
        if not serial_ids:
            return []
        rows = self.session.scalars(select(ProductionSerialRow).where(ProductionSerialRow.id.in_(list(serial_ids))))
        return [SqlAlchemySerialRepository._domain(row) for row in rows]

    def find_serials(self, query: str) -> list[SerialUnit]:
        """Скан или ввод: серийный номер ERP «ПЗ-0001-0003» или заводской FRX… (ключ скана 0222: регистр, «K/К», нули k);
        набранное латиницей «KB1» пробует и «КБ1»."""
        text_query = str(query or "").strip()
        if not text_query:
            return []
        rows = list(self.session.scalars(select(ProductionSerialRow).where(
            func.upper(ProductionSerialRow.serial_number) == text_query.upper())))
        if not rows and (key := factory_number_key(text_query)) is not None:
            keys = {key}
            if re.search(r"KB(?=\d)", text_query, re.IGNORECASE):
                keys.add(factory_number_key(re.sub(r"KB(?=\d)", "КБ", text_query, flags=re.IGNORECASE)))
            rows = [row for row in self.session.scalars(select(ProductionSerialRow).where(
                ProductionSerialRow.item_serial == key[1], ProductionSerialRow.factory_number.is_not(None)))
                if factory_number_key(row.factory_number) in keys]
        return [SqlAlchemySerialRepository._domain(row) for row in rows]

    def _select(self):
        return select(ProductionQcReviewRow).execution_options(populate_existing=True)

    def for_serial(self, serial_id: UUID) -> list[QcReview]:
        rows = self.session.scalars(self._select().where(ProductionQcReviewRow.serial_id == serial_id)
                                    .order_by(ProductionQcReviewRow.attempt))
        return [self._domain(row) for row in rows]

    def rejected_by_task(self, task_ids) -> dict[UUID, int]:
        """Изделия заданий, чья последняя проверка ОТК — «Брак» (колонка «Брак» карточки проекта), одним запросом: брак
        ждёт решения или списан. Не брак: решено «Доработка» (изделие на доработке) и «как есть» (принято); списанное,
        уже принятое коробкой ОТК, считает журнал брака коробки (0269, `qc_pieces.box_reject_counts`) — здесь его нет,
        чтобы не считать дважды."""
        ids = list(task_ids)
        if not ids:
            return {}
        journaled = select(ProductionQcRejectedPieceRow.serial_id).where(
            ProductionQcRejectedPieceRow.serial_id == ProductionQcReviewRow.serial_id).exists()
        rows = self.session.execute(select(
            ProductionSerialRow.task_id, ProductionQcReviewRow.serial_id, ProductionQcReviewRow.attempt,
            ProductionQcReviewRow.state, ProductionQcReviewRow.disposition, journaled,
        ).join(ProductionSerialRow, ProductionSerialRow.id == ProductionQcReviewRow.serial_id)
            .where(ProductionSerialRow.task_id.in_(ids)))
        latest: dict[UUID, tuple[UUID, int, str, str | None, bool]] = {}
        for task_id, serial_id, attempt, state, disposition, in_journal in rows:
            if serial_id not in latest or attempt > latest[serial_id][1]:
                latest[serial_id] = (task_id, attempt, state, disposition, bool(in_journal))
        result: dict[UUID, int] = {}
        for task_id, _attempt, state, disposition, in_journal in latest.values():
            if state == ReviewState.REJECTED.value and (
                    disposition is None or (disposition == DefectDisposition.SCRAP.value and not in_journal)):
                result[task_id] = result.get(task_id, 0) + 1
        return result

    def written_off_by_task(self, task_ids) -> dict[UUID, int]:
        """Изделия заданий, списанные своей проверкой: последняя попытка — «Брак» с решением «Списание», а в журнале брака
        коробки (0269) изделия нет — там его считает `qc_pieces.count_pieces`. Один запрос на 500 заданий."""
        later, ids, found = aliased(ProductionQcReviewRow), list(task_ids), {}
        for start in range(0, len(ids), 500):
            found.update((task_id, pieces) for task_id, pieces in self.session.execute(
                select(ProductionSerialRow.task_id, func.count())
                .join(ProductionQcReviewRow, ProductionQcReviewRow.serial_id == ProductionSerialRow.id)
                .where(ProductionSerialRow.task_id.in_(ids[start:start + 500]),
                       ProductionQcReviewRow.state == ReviewState.REJECTED.value,
                       ProductionQcReviewRow.disposition == DefectDisposition.SCRAP.value,
                       ~select(later.id).where(later.serial_id == ProductionQcReviewRow.serial_id,
                                               later.attempt > ProductionQcReviewRow.attempt).exists(),
                       ~select(ProductionQcRejectedPieceRow.serial_id).where(
                           ProductionQcRejectedPieceRow.serial_id == ProductionQcReviewRow.serial_id).exists())
                .group_by(ProductionSerialRow.task_id)))
        return found

    def for_task(self, task_id: UUID) -> list[QcReview]:
        rows = self.session.scalars(self._select().join(
            ProductionSerialRow, ProductionSerialRow.id == ProductionQcReviewRow.serial_id,
        ).where(ProductionSerialRow.task_id == task_id).order_by(ProductionQcReviewRow.serial_id, ProductionQcReviewRow.attempt))
        return [self._domain(row) for row in rows]

    def board(self, since: datetime) -> list[QcReview]:
        """Попытки для доски ОТК: не принятые в коробку, брак без решения и решённые с `since` (колонка «Принято»)."""
        rows = self.session.scalars(self._select().join(
            ProductionSerialRow, ProductionSerialRow.id == ProductionQcReviewRow.serial_id,
        ).where(or_(
            ProductionSerialRow.current_box_id.is_(None),
            and_(ProductionQcReviewRow.state == ReviewState.REJECTED.value, ProductionQcReviewRow.disposition.is_(None)),
            ProductionQcReviewRow.decided_at >= since,
        )).order_by(ProductionQcReviewRow.serial_id, ProductionQcReviewRow.attempt))
        return [self._domain(row) for row in rows]

    def rework_reasons(self, serial_ids: Sequence[UUID]) -> dict[UUID, tuple[str, int]]:
        """Изделие → (что доработать, попытка) по последней попытке ОТК — одним запросом, без чек-листов."""
        ids = list(serial_ids)
        if not ids:
            return {}
        row = ProductionQcReviewRow
        return {serial_id: (reason or description or "", attempt) for serial_id, attempt, reason, description in
                self.session.execute(select(row.serial_id, row.attempt, row.reason, row.defect_description)
                                     .where(row.serial_id.in_(ids)).order_by(row.serial_id, row.attempt))}

    def left_others_waiting(self, serial_ids: Sequence[UUID]) -> set[tuple[UUID, int]]:
        """(изделие, попытка), принятые «Принять партию», часть которой осталась ждать, — по записи `waiting` журнала."""
        found: set[tuple[UUID, int]] = set()
        for begin in range(0, len(serial_ids), 500):
            for serial_id, details in self.session.execute(select(AuditEventRow.aggregate_id, AuditEventRow.details).where(
                    AuditEventRow.aggregate_id.in_(serial_ids[begin:begin + 500]),
                    AuditEventRow.event_type == "production.qc_item_accepted_by_batch")):
                if details.get("waiting"):
                    found.add((serial_id, int(details["attempt"])))
        return found

    def items_in_progress(self, task_id: UUID) -> bool:
        """У задания есть изделия в ОТК по номерам, чья коробка ещё не принята."""
        return self.session.scalar(select(func.count()).select_from(ProductionQcReviewRow).join(
            ProductionSerialRow, ProductionSerialRow.id == ProductionQcReviewRow.serial_id,
        ).where(ProductionSerialRow.task_id == task_id, ProductionSerialRow.current_box_id.is_(None))) > 0

    def add(self, review: QcReview) -> None:
        row = ProductionQcReviewRow(id=review.id, serial_id=review.serial_id, attempt=review.attempt)
        self._write(row, review)
        self.session.add(row)
        self.session.flush()

    def save(self, review: QcReview, expected_version: int) -> None:
        row = self.session.get(ProductionQcReviewRow, review.id, populate_existing=True)
        if row is None or row.version != expected_version:
            raise ConcurrentProductionUpdate("Попытка ОТК изделия изменилась — обновите карточку")
        changed = self.session.execute(update(ProductionQcReviewRow).where(
            ProductionQcReviewRow.id == review.id, ProductionQcReviewRow.version == expected_version,
        ).values(version=review.version).execution_options(synchronize_session=False)).rowcount
        if changed != 1:
            raise ConcurrentProductionUpdate("Попытка ОТК изделия изменилась — обновите карточку")
        self.session.refresh(row)
        self._write(row, review)
        self.session.flush()

    @staticmethod
    def _write(row: ProductionQcReviewRow, review: QcReview) -> None:
        for name in ("version", "etk_revision", "opened_at", "box_id", "inspector_id", "inspector_name", "decided_at",
                     "reason", "defect_number", "defect_character", "defect_description", "disposed_by",
                     "disposed_at", "act_reference"):
            setattr(row, name, getattr(review, name))
        row.state = review.state.value
        row.disposition = review.disposition.value if review.disposition else None
        existing = {item.position: item for item in row.checks}
        for check in review.checks:
            item = existing.get(check.position)
            if item is None:
                item = ProductionQcReviewCheckRow(review_id=review.id, position=check.position)
                row.checks.append(item)
            for name in ("kind", "title", "criterion", "source", "tools", "required", "result", "value",
                         "instrument_id", "vswr_measurement_id", "checked_by", "checked_at"):
                setattr(item, name, getattr(check, name))

    def queue_boxes(self, task_id: UUID | None = None) -> list[ProductionBox]:
        """Сданные коробки, которых ОТК ещё не принимал (финальная ли операция — решает вызывающий по заданию).
        С `task_id` — места для изделий, которые ОТК проверяет по номерам (очередь изделий, «Принять партию», закрытие
        коробок решёнными изделиями): без коробок R, сданных после доработки брака коробки (`qc_pieces`), — их места
        заняты своими штуками, и принимаются они только коробкой. Без `task_id` — все, для доски."""
        query = select(ProductionBoxRow).where(
            ProductionBoxRow.status.in_((BoxStatus.OPERATOR_CLOSED.value, BoxStatus.CONFIRMED.value)),
            ~select(ProductionQcInspectionRow.id).where(ProductionQcInspectionRow.box_id == ProductionBoxRow.id).exists(),
        )
        if task_id is not None:
            query = query.where(ProductionBoxRow.task_id == task_id, ~select(ProductionQcRejectedPieceRow.serial_id).where(
                ProductionQcRejectedPieceRow.rework_box_id == ProductionBoxRow.id).exists())
        rows = self.session.scalars(query.order_by(ProductionBoxRow.created_at, ProductionBoxRow.id)
                                    .execution_options(populate_existing=True))
        return [SqlAlchemyBoxRepository._domain(row) for row in rows]

    def set_serial_status(self, serial_id: UUID, status: SerialStatus, expected: SerialStatus) -> None:
        changed = self.session.execute(update(ProductionSerialRow).where(
            ProductionSerialRow.id == serial_id, ProductionSerialRow.status == expected.value,
            ProductionSerialRow.current_box_id.is_(None),
            # Изделие брака коробки (открытая строка журнала 0269) решается по коробке (`qc_pieces`), не по изделию.
            ~_open_piece(ProductionSerialRow.id),
        ).values(status=status.value).execution_options(synchronize_session=False)).rowcount
        if changed != 1:
            raise ConcurrentProductionUpdate("Изделие изменилось — обновите карточку")

    def add_defects(self, review_id: UUID, defects: Sequence[ReviewDefect]) -> None:
        """Дефекты отсеянного изделия (0246) — по порядку, как их указал контролёр."""
        self.session.add_all(ProductionQcReviewDefectRow(
            id=uuid4(), review_id=review_id, position=defect.position, code=defect.code, name=defect.name,
            defect_class=defect.defect_class, location=defect.location) for defect in defects)
        self.session.flush()

    def defects(self, review_ids: Sequence[UUID]) -> dict[UUID, list[ReviewDefect]]:
        """Дефекты попыток ОТК по id попытки, по порядку."""
        if not review_ids:
            return {}
        found: dict[UUID, list[ReviewDefect]] = {}
        for row in self.session.scalars(select(ProductionQcReviewDefectRow).where(
                ProductionQcReviewDefectRow.review_id.in_(list(review_ids))).order_by(
                ProductionQcReviewDefectRow.review_id, ProductionQcReviewDefectRow.position)):
            found.setdefault(row.review_id, []).append(ReviewDefect(
                position=row.position, code=row.code, name=row.name, defect_class=row.defect_class,
                location=row.location))
        return found


class SqlAlchemyGenealogyRepository:
    def __init__(self, session: Session):
        self.session = session

    def search(self, query: str):
        boxes = tuple(BoxSnapshot(
            id=row.id, number=row.number, item=row.item,
            operation_position=row.operation_position, status=row.status,
        ) for row in self.session.scalars(select(ProductionBoxRow)))
        box_consumption = tuple(BoxConsumptionSnapshot(
            source_box_id=row.source_box_id, target_box_id=row.target_box_id,
            quantity=row.quantity,
        ) for row in self.session.scalars(select(ProductionConsumptionRow)))
        material_consumption = tuple(MaterialConsumptionSnapshot(
            fulfillment_line_id=row.fulfillment_line_id,
            target_box_id=row.target_box_id, grn=row.grn,
            package=row.package, quantity=row.quantity,
        ) for row in self.session.scalars(select(ProductionMaterialConsumptionRow)))
        finished_receipts = tuple(FinishedReceiptSnapshot(
            source_box_id=row.source_box_id, finished_good_id=row.finished_good_id,
            grn=row.grn, quantity=row.quantity,
        ) for row in self.session.scalars(select(ProductionFinishedGoodsReceiptRow)))
        serials = tuple(SerialSnapshot(
            serial_number=row.serial_number, current_box_id=row.current_box_id,
            finished_goods_grn=row.finished_goods_grn, status=row.status,
        ) for row in self.session.scalars(select(ProductionSerialRow)))
        return build_genealogy(
            query, boxes=boxes, box_consumption=box_consumption,
            material_consumption=material_consumption,
            finished_receipts=finished_receipts, serials=serials,
        )


class SqlAlchemyProductionUnitOfWork:
    def __init__(self, session_factory: sessionmaker[Session], resource_factory=None):
        self.session_factory = session_factory
        self.resource_factory = resource_factory
        self.session: Session | None = None
        self.committed = False

    def __enter__(self):
        self.committed = False
        self.session = self.session_factory()
        self.resources = self.resource_factory(self.session) if self.resource_factory is not None else None
        if self.resources is not None:
            try:
                if self.session.get_bind().dialect.name == "sqlite":
                    self.session.execute(text("BEGIN IMMEDIATE"))
                self.resources.acquire()
            except Exception:
                self.session.rollback()
                self.session.close()
                raise
        self._bind_repositories()
        return self

    def _bind_repositories(self) -> None:
        self.production = SqlAlchemyProductionRepository(self.session, self.resources)
        self.cutting = SqlAlchemyCuttingRepository(self.session)
        # Простои (0117): «Начать» заканчивает открытый простой исполнителя (execution.end_own_downtime).
        self.downtimes = SqlAlchemyDowntimeRepository(self.session)
        self.operators = SqlAlchemyOperatorRepository(self.session)
        self.calendar = SqlAlchemyCalendarRepository(self.session)
        self.skills = SqlAlchemySkillRepository(self.session)
        self.plan_projects = SqlAlchemyPlanProjectRepository(self.session)
        self.plan_events = SqlAlchemyPlanEventRepository(self.session)
        self.boxes = SqlAlchemyBoxRepository(self.session)
        self.work = SqlAlchemyWorkRepository(self.session, self.resources)
        self.outputs = SqlAlchemyOutputRepository(self.session)
        self.work_log = SqlAlchemyWorkLogRepository(self.session)
        self.consumption = SqlAlchemyConsumptionRepository(self.session)
        self.materials = SqlAlchemyMaterialRepository(self.session)
        self.goods = SqlAlchemyFinishedGoodsRepository(self.session)
        self.finished_goods_receipts = SqlAlchemyFinishedGoodsReceiptRepository(self.session)
        self.defects = SqlAlchemyDefectRepository(self.session)
        self.instruments = SqlAlchemyInstrumentRepository(self.session)
        self.instrument_files = SqlAlchemyInstrumentFileRepository(self.session)
        self.serials = SqlAlchemySerialRepository(self.session)
        self.deliveries = SqlAlchemyDeliveryRepository(self.session)
        self.qc = SqlAlchemyQcRepository(self.session)
        self.qc_reviews = SqlAlchemyQcReviewRepository(self.session)
        self.vswr = SqlAlchemyVswrRepository(self.session)
        self.passport_documents = SqlAlchemyPassportDocumentRepository(self.session)
        self.batch_passport_documents = SqlAlchemyBatchPassportDocumentRepository(self.session)
        self.genealogy = SqlAlchemyGenealogyRepository(self.session)
        self.audit = SqlAlchemyAuditRepository(self.session)
        # Годный замер КСВН → приёмка по замеру и паспорт (vswr.publish_passed), в той же транзакции.
        self.outbox = SqlAlchemyOutboxRepository(self.session)

    def __exit__(self, exc_type, exc, traceback) -> None:
        if self.session is None: return
        if exc_type is not None or not self.committed: self.session.rollback()
        self.session.close()

    def commit(self) -> None:
        if self.session is None: raise RuntimeError("Unit of Work has not been entered")
        if self.resources is not None:
            self.resources.flush()
        self.session.commit()
        self.committed = True


class ReadOnlyProductionUnitOfWork(RuntimeError):
    """A write, flush, commit or lock tried through the read-only production unit of work: a programming error."""


# Row locks and advisory locks are writer business: a read that takes one queues behind writers again (prod 23.11).
_LOCKING_SQL = re.compile(r"pg_advisory|\bfor\s+(?:no\s+key\s+|key\s+)?(?:update|share)\b", re.IGNORECASE)
_QUERY_ONLY = "erp_production_query_only"  # pool-record flag: this SQLite connection was switched to query_only
# Execution option of a read session's own Connection: its statements run query_only, every other Connection's do not.
_READ_ONLY_OPTION = "erp_production_read_only"


def _refuse_flush(session, flush_context, instances) -> None:
    raise ReadOnlyProductionUnitOfWork("Чтение производства не пишет: изменения в сессии только для чтения")


def _refuse_locks(state) -> None:
    """SQLite ignores FOR UPDATE and has no advisory locks — refuse them here so tests on SQLite catch what PostgreSQL
    would queue on (FOR UPDATE is also refused by a READ ONLY transaction; pg_advisory_xact_lock is not)."""
    statement = state.statement
    if state.is_insert or state.is_update or state.is_delete:
        raise ReadOnlyProductionUnitOfWork("Чтение производства не пишет")
    if getattr(statement, "_for_update_arg", None) is not None:  # select(...).with_for_update(), get(with_for_update=)
        raise ReadOnlyProductionUnitOfWork("Чтение производства не берёт строки под замок (FOR UPDATE)")
    if not getattr(statement, "is_select", False) and _LOCKING_SQL.search(str(statement)):
        raise ReadOnlyProductionUnitOfWork("Чтение производства не берёт замки")


def _read_only_transaction(session, transaction, connection) -> None:
    """Every transaction of a read session: PostgreSQL — a consistent read-only snapshot as its first statement;
    SQLite — query_only on the connection until it returns to the pool."""
    if connection.dialect.name == "postgresql":
        connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    elif connection.dialect.name == "sqlite":
        connection.execution_options(**{_READ_ONLY_OPTION: True})   # this Connection only (in place, SQLAlchemy 2)
        connection.exec_driver_sql("PRAGMA query_only = 1")


def _sqlite_mode(connection, cursor, statement, parameters, context, executemany) -> None:
    """Engine `before_cursor_execute` (SQLite): query_only is a property of the DBAPI connection, and StaticPool (the
    in-memory tests) gives that ONE connection to a read session and to any writer open meanwhile — so the mode follows
    the Connection issuing the statement, not the session that last set it (CI f3f998c: a writer saw query_only = 1)."""
    read_only = bool(connection.get_execution_options().get(_READ_ONLY_OPTION))
    proxied = connection.connection
    if bool(proxied.info.get(_QUERY_ONLY)) != read_only:
        proxied.dbapi_connection.execute(f"PRAGMA query_only = {int(read_only)}")
        if read_only:
            proxied.info[_QUERY_ONLY] = True
        else:
            proxied.info.pop(_QUERY_ONLY, None)


def _writable_again(dbapi_connection, connection_record) -> None:
    """Pool check-in: a pooled SQLite connection must not stay read-only for the next (writing) user."""
    if connection_record is not None and connection_record.info.pop(_QUERY_ONLY, False) and dbapi_connection is not None:
        dbapi_connection.execute("PRAGMA query_only = 0")


def open_read_only_session(session_factory: Callable[[], Session], prepare: Callable[[Session], None] | None = None) -> Session:
    """A session for GET reads: PostgreSQL READ ONLY snapshot / SQLite query_only, flush and row locks refused, the
    transaction begun at once. `prepare(session)` runs inside the same guard; any failure closes the session.
    Shared by SqlAlchemyProductionReadUnitOfWork and the stage cascade's read unit of work."""
    session = session_factory()
    try:
        engine = session.get_bind().engine
        if engine.dialect.name == "sqlite" and not event.contains(engine.pool, "checkin", _writable_again):
            event.listen(engine.pool, "checkin", _writable_again)
        if engine.dialect.name == "sqlite" and not event.contains(engine, "before_cursor_execute", _sqlite_mode):
            event.listen(engine, "before_cursor_execute", _sqlite_mode)
        event.listen(session, "after_begin", _read_only_transaction)
        event.listen(session, "before_flush", _refuse_flush)
        event.listen(session, "do_orm_execute", _refuse_locks)
        session.connection()  # begin now: the snapshot is the screen's, and SQLite is query_only before any read
        if prepare is not None:
            prepare(session)
    except Exception:
        session.close()
        raise
    return session


class SqlAlchemyProductionReadUnitOfWork(SqlAlchemyProductionUnitOfWork):
    """Production reads for GET screens (VNA bench polls every 2 s; prod 23.11 a pool drained behind one lock).

    No production-resources lock, no BEGIN IMMEDIATE: PostgreSQL runs a REPEATABLE READ, READ ONLY transaction (one
    snapshot for the whole screen, refused writes and FOR UPDATE), SQLite runs with PRAGMA query_only. commit() and
    any flush raise; exit always rolls back. `resources` stays for describing assignments — reading them takes no lock.
    """

    def __enter__(self):
        self.committed = False

        def resources(session):
            self.resources = self.resource_factory(session) if self.resource_factory is not None else None

        self.session = open_read_only_session(self.session_factory, resources)
        self._bind_repositories()
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        if self.session is None: return
        try:
            self.session.rollback()
        finally:
            self.session.close()

    def commit(self) -> None:
        raise ReadOnlyProductionUnitOfWork("Чтение производства не фиксирует изменений — нужна пишущая единица работы")
