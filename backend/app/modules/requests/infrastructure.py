"""SQLAlchemy persistence adapters for Requests, audit, and outbox."""

from __future__ import annotations

from decimal import Decimal
from datetime import datetime
from typing import Any, Sequence
from uuid import UUID

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    and_,
    case,
    false,
    func,
    literal,
    or_,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column, sessionmaker, validates

from app.shared.identity import Actor
from app.shared.project_number import normalize_project_number, project_from_purpose
from app.shared.persistence import (
    AuditEventRow,
    Base,
    OutboxMessageRow,
    SqlAlchemyAuditRepository,
    SqlAlchemyOutboxRepository,
    create_schema,
)

from .domain import Request, RequestStatus
from .retransfer import PendingTransfer
from .composition import CalcComposition, CompositionConflict


class CalcCompositionRow(Base):
    __tablename__ = "requests_calc_compositions"
    __table_args__ = (
        CheckConstraint("version >= 1", name="ck_requests_calc_compositions_version"),
        CheckConstraint("length(trim(project)) > 0", name="ck_requests_calc_compositions_project"),
        CheckConstraint("length(trim(source_id)) > 0", name="ck_requests_calc_compositions_source"),
        CheckConstraint("json_array_length(rows) IS NOT NULL AND json_array_length(rows) BETWEEN 1 AND 5000",
                        name="ck_requests_calc_compositions_rows"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    project: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    source_id: Mapped[str] = mapped_column(String(255), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    imported_by: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    rows: Mapped[list[dict]] = mapped_column(JSON, nullable=False)


class SqlAlchemyCompositionRepository:
    def __init__(self, session: Session):
        self.session = session

    def get(self, project: str) -> CalcComposition | None:
        row = self.session.scalar(select(CalcCompositionRow).where(CalcCompositionRow.project == project))
        return CalcComposition(**{column.name: getattr(row, column.name)
                                  for column in CalcCompositionRow.__table__.columns}) if row else None

    def save(self, value: CalcComposition, expected_version: int) -> None:
        values = {column.name: getattr(value, column.name) for column in CalcCompositionRow.__table__.columns}
        if expected_version == 0:
            self.session.add(CalcCompositionRow(**values))
            try:
                self.session.flush()
            except IntegrityError as error:
                raise CompositionConflict("Состав ЗКП уже сохранён; обновите данные") from error
        else:
            result = self.session.execute(update(CalcCompositionRow).where(
                CalcCompositionRow.id == value.id, CalcCompositionRow.version == expected_version,
            ).values(**values).execution_options(synchronize_session=False))
            if result.rowcount != 1:
                raise CompositionConflict("Состав ЗКП изменён; обновите данные")


class RequestRow(Base):
    __tablename__ = "requests"
    __table_args__ = (
        UniqueConstraint(
            "actor_id",
            "creation_key",
            "creation_index",
            name="uq_requests_actor_creation_item",
        ),
        # 0268 (RQ-16): new rows never carry a negative price or a planned date before the deadline; rows that did
        # before 21.12.2026 are marked `legacy_unchecked` by the migration and keep moving through their statuses.
        CheckConstraint("legacy_unchecked OR (price IS NULL OR price >= 0)", name="ck_requests_price_not_negative"),
        CheckConstraint("legacy_unchecked OR (price_with_vat IS NULL OR price_with_vat >= 0)",
                        name="ck_requests_price_with_vat_not_negative"),
        CheckConstraint("legacy_unchecked OR (planned_date >= procurement_deadline)",
                        name="ck_requests_planned_not_before_deadline"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    legacy_id: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    creation_key: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    creation_index: Mapped[int] = mapped_column(Integer, nullable=False)
    creation_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    designation: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=False)
    actor_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    actor_department: Mapped[str] = mapped_column(String(255), nullable=False)
    procurement_actor_name: Mapped[str | None] = mapped_column(String(255))
    procurement_actor_department: Mapped[str | None] = mapped_column(String(255))
    procurement_actor_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    task_type: Mapped[str] = mapped_column(String(64), nullable=False)
    priority: Mapped[str] = mapped_column(String(64), nullable=False)
    line_sum: Mapped[Decimal | None] = mapped_column(Numeric(20, 2))
    purpose: Mapped[str] = mapped_column(String(128), nullable=False)
    project_reference: Mapped[str | None] = mapped_column(String(128), index=True)
    delivery_point: Mapped[str] = mapped_column(String(512), nullable=False)
    name: Mapped[str] = mapped_column(String(1024), nullable=False)
    item_type: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    design_article: Mapped[str | None] = mapped_column(String(512))
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    unit: Mapped[str] = mapped_column(String(32), nullable=False)
    link: Mapped[str | None] = mapped_column(Text)
    quality_document: Mapped[str] = mapped_column(String(8), nullable=False)
    procurement_deadline: Mapped[Any] = mapped_column(Date, nullable=False)
    planned_date: Mapped[Any] = mapped_column(Date, nullable=False)
    price: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    price_with_vat: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    comment: Mapped[str | None] = mapped_column(Text)
    # Проект заявки для сравнения — из трёх мест, как `request_matches_project`: № ПРОЕКТА (`normalize_project_number`),
    # ЦЕЛЬ и ОБОЗНАЧЕНИЕ «проект.NNN» (`project_from_purpose`); «» — проекта там нет. Заявки проекта — по индексам.
    # Ставятся при записи своих полей; NULL — строка мимо ORM (читается и сверяется в Python).
    project_key: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    purpose_project_key: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    designation_project_key: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    # Set only by migration 0268 on old rows that break a check above; `add` drops it once such a row obeys them.
    legacy_unchecked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())

    __mapper_args__ = {
        "version_id_col": version,
        "version_id_generator": False,
    }

    @validates("project_reference", "purpose", "designation")
    def _keep_project_keys(self, name: str, value: str | None) -> str | None:
        if name == "project_reference":
            self.project_key = normalize_project_number(value) if value else ""
        elif name == "purpose":
            self.purpose_project_key = project_from_purpose(value)
        else:
            self.designation_project_key = project_from_purpose(value)
        return value


def request_project_keys(project_reference: str | None, purpose: str | None, designation: str | None) -> set[str]:
    """Проекты заявки — те же три места, что у ключей RequestRow (и `request_matches_project`)."""
    return {
        normalize_project_number(project_reference) if project_reference else "",
        project_from_purpose(purpose), project_from_purpose(designation),
    } - {""}


class RequestDesignationRow(Base):
    __tablename__ = "request_designations"

    actor_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    creation_key: Mapped[str] = mapped_column(String(255), primary_key=True)
    purpose: Mapped[str] = mapped_column(String(128), primary_key=True)
    designation: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)


def _preset_conditions(base, staged: bool) -> dict:
    """The chips of «Заявки» in SQL, the same rules as `stages.presets_of` (tested against each other)."""
    from .stages import CANCELLED, DONE, PRESETS

    status = base.c.status
    zero = literal(0)
    lines = func.coalesce(base.c.lines, 0) if staged else zero
    count = (lambda column: func.coalesce(column, 0)) if staged else (lambda column: zero)
    has_lines = lines > 0
    closed = or_(and_(has_lines, count(base.c.open if staged else None) == 0),
                 and_(~has_lines, status.in_((DONE, CANCELLED))))
    done = and_(closed, or_(count(base.c.done if staged else None) > 0, and_(~has_lines, status == DONE)))
    conditions = {
        "new": status == "Новый",
        "in_work": and_(status == "В работе", ~closed),
        "awaiting_invoice": count(base.c.invoice if staged else None) > 0,
        "to_pay": count(base.c.pay if staged else None) > 0,
        "done": done,
        "cancelled": and_(closed, ~done),
    }
    assert list(conditions) == list(PRESETS)
    return conditions


def _obeys_checks(row: RequestRow) -> bool:
    """The rules of 0268 (`ck_requests_*`): prices ≥ 0, planned date ≥ deadline."""
    return ((row.price is None or row.price >= 0) and (row.price_with_vat is None or row.price_with_vat >= 0)
            and row.planned_date >= row.procurement_deadline)


def _designation_base(designation: str, purpose: str) -> str:
    head, dot, number = str(designation or "").rpartition(".")
    return head if dot and head and number.isdigit() else purpose


def _request_row(request: Request) -> RequestRow:
    procurement_actor = request.procurement_actor
    return RequestRow(
        id=request.id,
        legacy_id=request.legacy_id,
        creation_key=request.creation_key,
        creation_index=request.creation_index,
        creation_fingerprint=request.creation_fingerprint,
        designation=request.designation,
        status=request.status.value,
        version=request.version,
        created_at=request.created_at,
        actor_id=request.actor.id,
        actor_name=request.actor.name,
        actor_department=request.actor.department,
        procurement_actor_name=procurement_actor.name if procurement_actor else None,
        procurement_actor_department=procurement_actor.department if procurement_actor else None,
        procurement_actor_id=procurement_actor.id if procurement_actor else None,
        task_type=request.task_type,
        priority=request.priority,
        line_sum=request.line_sum,
        purpose=request.purpose,
        project_reference=request.project_reference,
        delivery_point=request.delivery_point,
        name=request.name,
        item_type=request.item_type,
        category=request.category,
        design_article=request.design_article,
        quantity=request.quantity,
        unit=request.unit,
        link=request.link,
        quality_document=request.quality_document,
        procurement_deadline=request.procurement_deadline,
        planned_date=request.planned_date,
        price=request.price,
        price_with_vat=request.price_with_vat,
        comment=request.comment,
    )


def _request_domain(row: RequestRow) -> Request:
    procurement_actor = None
    if row.procurement_actor_name:
        procurement_actor = Actor(
            id=row.procurement_actor_id,
            name=row.procurement_actor_name,
            department=row.procurement_actor_department or "",
        )
    return Request(
        id=row.id,
        legacy_id=row.legacy_id,
        designation=row.designation,
        status=RequestStatus(row.status),
        version=row.version,
        created_at=row.created_at,
        actor=Actor(id=row.actor_id, name=row.actor_name, department=row.actor_department),
        task_type=row.task_type,
        priority=row.priority,
        line_sum=row.line_sum,
        purpose=row.purpose,
        project_reference=row.project_reference,
        delivery_point=row.delivery_point,
        name=row.name,
        item_type=row.item_type,
        category=row.category,
        design_article=row.design_article,
        quantity=row.quantity,
        unit=row.unit,
        link=row.link,
        quality_document=row.quality_document,
        procurement_deadline=row.procurement_deadline,
        planned_date=row.planned_date,
        price=row.price,
        price_with_vat=row.price_with_vat,
        comment=row.comment,
        procurement_actor=procurement_actor,
        creation_key=row.creation_key,
        creation_index=row.creation_index,
        creation_fingerprint=row.creation_fingerprint,
    )


_SEARCH_COLUMNS = (
    RequestRow.legacy_id,
    RequestRow.designation,
    RequestRow.status,
    RequestRow.actor_name,
    RequestRow.purpose,
    RequestRow.project_reference,
    RequestRow.delivery_point,
    RequestRow.name,
    RequestRow.item_type,
    RequestRow.category,
    RequestRow.design_article,
    RequestRow.priority,
    RequestRow.comment,
)


def _search_filter(search: str) -> list:
    """Portal search box (`renderView`): a substring anywhere in the row, case-insensitive.

    ILIKE folds Cyrillic on PostgreSQL; SQLite (tests/preview) folds ASCII only.
    """
    text = search.strip()
    if not text:
        return []
    pattern = "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    return [or_(*(column.ilike(pattern, escape="\\") for column in _SEARCH_COLUMNS))]


class SqlAlchemyRequestRepository:
    def __init__(self, session: Session):
        self.session = session

    def by_creation_key(self, actor_id: UUID, creation_key: str) -> list[Request]:
        statement = (
            select(RequestRow)
            .where(
                RequestRow.actor_id == actor_id,
                RequestRow.creation_key == creation_key,
            )
            .order_by(RequestRow.creation_index)
        )
        return [_request_domain(row) for row in self.session.scalars(statement)]

    def all_legacy_ids(self) -> list[str]:
        return list(self.session.scalars(select(RequestRow.legacy_id)))

    def all_designations(self) -> list[str]:
        return list(self.session.scalars(select(RequestDesignationRow.designation)))

    def add(self, request: Request) -> None:
        row = _request_row(request)
        stored = self.session.get(RequestRow, request.id)
        if stored is None:
            self.session.add(row)
            # One allocation per designation base of the batch (RQ-15: two customer projects in one batch are two
            # bases under one purpose); the base is what precedes «.NNN» — the purpose itself for other requests.
            base = _designation_base(request.designation, request.purpose)
            allocation = self.session.get(
                RequestDesignationRow,
                (request.actor.id, request.creation_key, base),
            )
            if allocation is None:
                self.session.add(
                    RequestDesignationRow(
                        actor_id=request.actor.id,
                        creation_key=request.creation_key,
                        purpose=base,
                        designation=request.designation,
                    )
                )
            return
        for column in RequestRow.__table__.columns:
            if column.name not in ("id", "legacy_unchecked"):
                setattr(stored, column.name, getattr(row, column.name))
        if stored.legacy_unchecked and _obeys_checks(stored):
            stored.legacy_unchecked = False  # brought into line: the 0268 checks protect the row again

    def get(self, request_id: UUID) -> Request | None:
        row = self.session.get(RequestRow, request_id)
        return _request_domain(row) if row is not None else None

    def purposes_by_ids(self, request_ids: Sequence[UUID]) -> dict[UUID, str]:
        """ЦЕЛЬ заявок одним запросом (для строк листа закупки)."""
        ids = list(request_ids)
        if not ids:
            return {}
        rows = self.session.execute(select(RequestRow.id, RequestRow.purpose).where(RequestRow.id.in_(ids)))
        return {row_id: purpose for row_id, purpose in rows}

    def delete(self, request_id: UUID) -> None:
        """Заявка, ещё не взятая в закупку; выданное ей обозначение остаётся занятым (request_designations)."""
        row = self.session.get(RequestRow, request_id)
        if row is not None:
            self.session.delete(row)
            self.session.flush()

    def recent(self, limit: int, search: str = "") -> list[Request]:
        statement = (
            select(RequestRow)
            .where(*_search_filter(search))
            .order_by(RequestRow.created_at.desc(), RequestRow.creation_index)
            .limit(limit)
        )
        return [_request_domain(row) for row in self.session.scalars(statement)]

    def for_project(self, project: str) -> list[Request]:
        """Заявки одного проекта — по № ПРОЕКТА, ЦЕЛИ или ОБОЗНАЧЕНИЮ, точно по ключу (индексы трёх ключей), без
        общего лимита ленты; свежие первыми, как `recent`."""
        key = normalize_project_number(project)
        if not key:
            return []
        statement = (
            select(RequestRow)
            .where(or_(
                RequestRow.project_key == key, RequestRow.purpose_project_key == key,
                RequestRow.designation_project_key == key,
                RequestRow.project_key.is_(None), RequestRow.purpose_project_key.is_(None),
                RequestRow.designation_project_key.is_(None),
            ))
            .order_by(RequestRow.created_at.desc(), RequestRow.creation_index)
        )
        return [
            _request_domain(row) for row in self.session.scalars(statement)
            if key in request_project_keys(row.project_reference, row.purpose, row.designation)
        ]

    def by_initiator(
        self, actor_id: UUID, limit: int, offset: int, search: str = "", stages=None,
    ) -> list[Request]:
        """Newest first, the closed-without-result ones last (L21): withdrawn, and — with ``stages``, Procurement's
        per-request aggregate as in `list_page` — those whose purchase lines were all cancelled."""
        if stages is None:
            last = case((RequestRow.status == "Отменено", 1), else_=0)
            statement = select(RequestRow).where(RequestRow.actor_id == actor_id, *_search_filter(search))
        else:
            base = (select(RequestRow.id, RequestRow.status, stages.c.lines, stages.c.invoice, stages.c.pay,
                           stages.c.open, stages.c.done)
                    .outerjoin(stages, stages.c.request_id == RequestRow.id)
                    .where(RequestRow.actor_id == actor_id, *_search_filter(search))).subquery()
            last = case((_preset_conditions(base, True)["cancelled"], 1), else_=0)
            statement = select(RequestRow).join(base, base.c.id == RequestRow.id)
        statement = (
            statement.order_by(last, RequestRow.created_at.desc(), RequestRow.creation_index.desc())
            .limit(limit)
            .offset(offset)
        )
        return [_request_domain(row) for row in self.session.scalars(statement)]

    def list_page(
        self, search: str, preset: str, limit: int, offset: int, stages=None,
    ) -> tuple[list[UUID], int, dict[str, int], int]:
        """«Заявки» (RQ-02/RQ-09): the page's ids, the total under ``preset``, the chip counts and «Все» — one
        statement (window sums over the whole search, the chip filter outside them), a second one only for a page past
        the end. ``stages`` — Procurement's per-request aggregate of its lines
        (columns request_id, lines, invoice, pay, open, done; `ProcurementLineStageLookup.stage_aggregate`); None —
        nothing handed off is known, the request's own status stands."""
        columns = [RequestRow.id, RequestRow.status, RequestRow.created_at, RequestRow.creation_index]
        if stages is not None:
            base = (select(*columns, stages.c.lines, stages.c.invoice, stages.c.pay, stages.c.open, stages.c.done)
                    .outerjoin(stages, stages.c.request_id == RequestRow.id))
        else:
            base = select(*columns)
        base = base.where(*_search_filter(search)).subquery()
        conditions = _preset_conditions(base, stages is not None)
        sums = [func.count().over().label("everything"), *(
            func.sum(case((condition, 1), else_=0)).over().label(f"n_{key}") for key, condition in conditions.items())]
        chosen = conditions[preset] if preset else literal(True)
        # Cancelled and withdrawn requests last (walk 21.12.2026, L21): what still moves comes first.
        windowed = select(base.c.id, base.c.created_at, base.c.creation_index,
                          case((chosen, 1), else_=0).label("chosen"),
                          case((conditions["cancelled"], 1), else_=0).label("last"), *sums).subquery()
        rows = self.session.execute(
            select(windowed).where(windowed.c.chosen == 1)
            .order_by(windowed.c.last, windowed.c.created_at.desc(), windowed.c.creation_index, windowed.c.id)
            .limit(limit).offset(offset)
        ).all()
        if rows:
            everything = int(rows[0].everything)
            counts = {key: int(getattr(rows[0], f"n_{key}") or 0) for key in conditions}
        else:  # an empty chip or a page past the end: the totals alone
            totals = self.session.execute(select(func.count(), *(
                func.coalesce(func.sum(case((condition, 1), else_=0)), 0) for condition in conditions.values()
            )).select_from(base)).one()
            everything, counts = int(totals[0]), dict(zip(conditions, (int(value) for value in totals[1:])))
        return [row.id for row in rows], counts[preset] if preset else everything, counts, everything

    def by_ids(self, request_ids: Sequence[UUID]) -> list[Request]:
        """The requests of one list page, in the order of ``request_ids``."""
        ids = list(request_ids)
        if not ids:
            return []
        rows = {row.id: row for row in self.session.scalars(select(RequestRow).where(RequestRow.id.in_(ids)))}
        return [_request_domain(rows[item]) for item in ids if item in rows]

    def pending_procurement_transfers(self, request_ids: Sequence[UUID]) -> dict[UUID, list[PendingTransfer]]:
        """Transfers to Procurement not consumed yet (not a procurement line), per request: waiting ones and dead
        letters (the outbox gave up after its attempts), told apart. Only the keys of the asked requests are read."""
        keys = {f"request:{item}:procurement:v": item for item in request_ids}
        if not keys:
            return {}
        rows = self.session.execute(
            select(OutboxMessageRow.idempotency_key, OutboxMessageRow.created_at, OutboxMessageRow.dead_lettered_at)
            .where(
                OutboxMessageRow.topic == "procurement.requested",
                OutboxMessageRow.published_at.is_(None),
                or_(*(OutboxMessageRow.idempotency_key.startswith(prefix, autoescape=True) for prefix in keys)),
            )
        )
        found: dict[UUID, list[PendingTransfer]] = {}
        for key, created_at, dead_at in rows:
            prefix = str(key).rsplit("v", 1)[0] + "v"
            if prefix in keys:
                found.setdefault(keys[prefix], []).append(PendingTransfer(created_at, dead_at is not None))
        return found

    def close_failed_transfers(self, request_id: UUID, now) -> list[UUID]:
        """A confirmed repeat replaces the dead-lettered transfers of the request: they are locked (FOR UPDATE, so
        «повторить» in «Системный журнал» waits and then finds them closed) and closed — published_at set, the reason
        in last_error. Returns the ids closed; the caller compares them with the dead letters its plan saw."""
        rows = self.session.scalars(
            select(OutboxMessageRow).where(
                OutboxMessageRow.topic == "procurement.requested",
                OutboxMessageRow.published_at.is_(None),
                OutboxMessageRow.dead_lettered_at.is_not(None),
                OutboxMessageRow.idempotency_key.startswith(f"request:{request_id}:procurement:v", autoescape=True),
            ).with_for_update()
        ).all()
        for row in rows:
            row.published_at = now
            row.last_error = ((row.last_error or "") + " · закрыто: заявка передана в закупку повторно")[:1000]
        return [row.id for row in rows]

    def withdrawal_reasons(self, request_ids: Sequence[UUID]) -> dict[UUID, str]:
        """RQ-10: the reason of each withdrawal (`requests.request_withdrawn` in the journal), one statement."""
        ids = list(request_ids)
        if not ids:
            return {}
        rows = self.session.execute(
            select(AuditEventRow.aggregate_id, AuditEventRow.details)
            .where(AuditEventRow.event_type == "requests.request_withdrawn", AuditEventRow.aggregate_id.in_(ids))
            .order_by(AuditEventRow.occurred_at)
        )
        return {aggregate: str((details or {}).get("reason") or "") for aggregate, details in rows}

    def count_by_initiator(self, actor_id: UUID, search: str = "") -> int:
        statement = (
            select(func.count())
            .select_from(RequestRow)
            .where(RequestRow.actor_id == actor_id, *_search_filter(search))
        )
        return int(self.session.scalar(statement) or 0)


class SqlAlchemyUnitOfWork:
    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory
        self.session: Session | None = None
        self.committed = False

    def __enter__(self) -> SqlAlchemyUnitOfWork:
        self.committed = False
        self.session = self.session_factory()
        self.requests = SqlAlchemyRequestRepository(self.session)
        self.compositions = SqlAlchemyCompositionRepository(self.session)
        self.audit = SqlAlchemyAuditRepository(self.session)
        self.outbox = SqlAlchemyOutboxRepository(self.session)
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        if self.session is None:
            return
        if exc_type is not None or not self.committed:
            self.session.rollback()
        self.session.close()

    def commit(self) -> None:
        if self.session is None:
            raise RuntimeError("Unit of Work has not been entered")
        self.session.commit()
        self.committed = True
