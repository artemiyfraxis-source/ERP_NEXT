"""SQLAlchemy persistence for project techcards and immutable revisions."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, LargeBinary, String, Text, Uuid, delete, exists, func, not_, or_, select,
    tuple_,
)
from sqlalchemy.orm import Mapped, Session, mapped_column, sessionmaker, validates
from sqlalchemy.orm.exc import StaleDataError

from . import card_holds
from .card_holds import Hold

from app.shared.persistence import Base, SqlAlchemyAuditRepository, SqlAlchemyOutboxRepository, wall_stamp_of
from app.shared.advisory_lock import lock_project_run
from app.shared.project_number import digit_stem, normalize_project_number

from .harness_infrastructure import (
    SqlAlchemyHarnessComponentRepository, SqlAlchemyHarnessRevisionRepository, SqlAlchemyHarnessRouteRepository,
)
from .kitset_infrastructure import SqlAlchemyKitsetRepository
from .partner_link_infrastructure import SqlAlchemyPartnerFeedStateRepository, SqlAlchemyPartnerProjectRepository
from .partner_question_infrastructure import SqlAlchemyPartnerQuestionRepository
from .std_figures_infrastructure import SqlAlchemyStdFigureRepository
from .td_issues_infrastructure import SqlAlchemyTdIssueRepository, TdIssueRow
from .project_cards import (
    OperationSketch, ProjectTechcard, TechcardRevision, TechcardStatus, TechcardValidationError,
    with_operation_fingerprints, with_override_fingerprints,
)
from .operation_cards import OperationCardTemplate, OperationRecordEdit, parse_operation_template, takes_template
from .template_sheet_service import renamed_title
from .template_sheets import DRAFT_BASE_KEY, TemplateDraft


class ProjectTechcardRow(Base):
    __tablename__ = "techcard_projects"
    __table_args__ = (
        Index("ux_techcard_projects_project_item", "project", "item_index", unique=True),
        Index("ix_techcard_projects_status_updated", "status", "updated_at"),
        CheckConstraint("(issued_at IS NULL) = (issued_local IS NULL)", name="ck_techcard_projects_issued_local"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    project: Mapped[str] = mapped_column(String(255), nullable=False)
    item_index: Mapped[str] = mapped_column(String(255), nullable=False)
    product_name: Mapped[str] = mapped_column(String(512), nullable=False)
    source_calculation: Mapped[str] = mapped_column(String(512), nullable=False)
    deadline: Mapped[date | None] = mapped_column(Date(), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    document: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    manual_operation_keys: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    issued_local: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True, default=wall_stamp_of("issued_at"))
    # № проекта для сравнения (`normalize_project_number` ≡ `kitsets.project_key`): карты проекта — по индексу.
    # Ставится при записи `project`; NULL — строка мимо ORM (читается и сверяется в Python).
    project_key: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    # Из чего собрана карта и что поправлено руками (автоматическая ревизия): конфиг генератора как пришёл — до
    # дополнения нормами справочников; правки технолога по ключу операции и ручное деление на ПФ (`route`).
    inputs: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    overrides: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text(), nullable=True)
    derived_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)

    __mapper_args__ = {"version_id_col": version, "version_id_generator": False}

    @validates("project")
    def _keep_project_key(self, _name: str, value: str) -> str:
        self.project_key = normalize_project_number(value)
        return value


class TechcardRevisionRow(Base):
    __tablename__ = "techcard_revisions"
    __table_args__ = (
        Index("ux_techcard_revisions_card_revision", "project_card_id", "revision", unique=True),
        Index("ix_techcard_revisions_card_time", "project_card_id", "occurred_at"),
        CheckConstraint("source IN ('manual', 'auto')", name="ck_techcard_revisions_source"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    project_card_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("techcard_projects.id", ondelete="RESTRICT"),
        nullable=False,
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(Text(), nullable=False)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Штамп выпущенной ревизии — стенные часы цеха, с которыми она выпущена (0271): его печатает лист ЭТК.
    issued_local: Mapped[datetime] = mapped_column(DateTime(), nullable=False, default=wall_stamp_of("occurred_at"))
    document: Mapped[dict] = mapped_column(JSON, nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="manual", server_default="manual")
    diff: Mapped[dict | None] = mapped_column(JSON, nullable=True)


def etk_issued():
    """SQL: the card's ETK was issued at least once — the status, the issue date, the revision number or a revision row.
    With `td_issued` it also keeps a server's base from being replaced (scripts/sqlite_to_postgres.py)."""
    return or_(
        ProjectTechcardRow.status == TechcardStatus.ISSUED.value,
        ProjectTechcardRow.issued_at.is_not(None),
        ProjectTechcardRow.revision > 0,
        exists().where(TechcardRevisionRow.project_card_id == ProjectTechcardRow.id).correlate(ProjectTechcardRow),
    )


def td_issued():
    """SQL: the ТД kit is past its draft — on signing, active or annulled: an issued document with a history. The ETK's own
    marks do not cover it: until 10.12.2026 a kit could be approved from a draft ETK (revision 0)."""
    return TdIssueRow.status != "draft"


def _td_of_card():
    """SQL: the card's issued ТД kits."""
    return TdIssueRow.project_card_id == ProjectTechcardRow.id, td_issued()


def _ever_issued():
    """SQL: the card has an issued document, its ETK or a ТД kit. Such a card is never deleted, nor is its project."""
    return or_(etk_issued(), exists().where(*_td_of_card()).correlate(ProjectTechcardRow))


class RefreshRequestRow(Base):
    """Запрос на пересборку ЭТК после правки справочника или правила; обработанный помечается `processed_at`."""

    __tablename__ = "techcard_refresh_requests"
    __table_args__ = (Index("ix_techcard_refresh_requests_processed", "processed_at"),)

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    reason: Mapped[str] = mapped_column(Text(), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OperationCardTemplateRow(Base):
    """One template per operation code (0192: the (A)/(B) pairs were merged; UNIQUE(lower(code)) keeps them from coming
    back, as case-insensitive as the code checks)."""

    __tablename__ = "techcard_operation_templates"

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    code: Mapped[str] = mapped_column(String(255), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    name: Mapped[str] = mapped_column(String(512), nullable=False)
    category: Mapped[str] = mapped_column(String(255), nullable=False)
    document: Mapped[dict] = mapped_column(JSON, nullable=False)
    raw_rows: Mapped[list] = mapped_column(JSON, nullable=False)
    images: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    source_commit: Mapped[str] = mapped_column(String(40), nullable=False)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Правка записи в ERP поверх исходного шаблона (SUPPLYMAP БД.ОП-ТК: ИЗМЕНЕНО / КЕМ).
    edited: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    edited_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Шаблон-лист, сохранённый в ERP из черновика (SUPPLYMAP _TC_LIBRARY: описание, updatedAt).
    description: Mapped[str] = mapped_column(Text(), nullable=False, default="", server_default="")
    saved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    saved_by: Mapped[str | None] = mapped_column(String(255), nullable=True)


Index("ux_techcard_operation_templates_code", func.lower(OperationCardTemplateRow.code), unique=True)

class OperationCardDraftRow(Base):
    """Черновик шаблона-листа (SUPPLYMAP лист «Черновик — <название>» в файле-хранилище)."""

    __tablename__ = "techcard_operation_template_drafts"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    name: Mapped[str] = mapped_column(String(600), nullable=False, unique=True)
    existing_template_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    category: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text(), nullable=False)
    rows: Mapped[list] = mapped_column(JSON, nullable=False)
    images: Mapped[list] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_by: Mapped[str] = mapped_column(String(255), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class OperationCardSnapshotRow(Base):
    """The row «current»: written by the first load of the library (`load`), locked by a new operation
    (workflows/new_operation.py) so creations go one at a time. Its commit is the old SUPPLYMAP provenance."""

    __tablename__ = "techcard_operation_template_snapshots"

    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    source_commit: Mapped[str] = mapped_column(String(40), nullable=False)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    template_count: Mapped[int] = mapped_column(Integer, nullable=False)


class OperationSketchRow(Base):
    """A picture the technologist attached to one ETK operation (project card + operation key)."""

    __tablename__ = "techcard_operation_sketches"
    __table_args__ = (
        Index("ux_techcard_operation_sketches_card_key", "project_card_id", "operation_key", unique=True),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    project_card_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("techcard_projects.id", ondelete="RESTRICT"),
        nullable=False,
    )
    operation_key: Mapped[str] = mapped_column(String(1024), nullable=False)
    file_name: Mapped[str] = mapped_column(String(512), nullable=False)
    content_type: Mapped[str] = mapped_column(String(255), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    # The card lists sketches without the bytes; they are read only when the picture is shown.
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, deferred=True)
    uploaded_by: Mapped[str] = mapped_column(String(255), nullable=False)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


def _sketch(row: OperationSketchRow) -> OperationSketch:
    return OperationSketch(
        operation_key=row.operation_key, file_name=row.file_name, content_type=row.content_type,
        size=row.size, uploaded_by=row.uploaded_by, uploaded_at=row.uploaded_at,
    )


class SqlAlchemyTechcardRepository:
    def __init__(self, session: Session):
        self.session = session
        # The session's identity map holds rows weakly. A card read for an edit (`get`) stays referenced until the unit of work ends, so its
        # save is an UPDATE guarded by the row version — never an INSERT of a card deleted meanwhile
        # (test_a_build_that_read_the_card_before_the_delete_cannot_bring_it_back fails without it). Only the FIRST 16 rows
        # of a unit of work are pinned: a loop over many cards must keep one unit of work per card (as
        # `etk_refresh._refresh_one` does); past the bound `save` behaves as before.
        self._read: dict[UUID, ProjectTechcardRow] = {}

    @staticmethod
    def _domain(row: ProjectTechcardRow) -> ProjectTechcard:
        document = with_operation_fingerprints(row.document)
        return ProjectTechcard(
            id=row.id,
            version=row.version,
            project=row.project,
            item_index=row.item_index,
            product_name=row.product_name,
            source_calculation=row.source_calculation,
            deadline=row.deadline,
            status=TechcardStatus(row.status),
            revision=row.revision,
            document=document,
            manual_operation_keys=tuple(row.manual_operation_keys),
            created_at=row.created_at,
            updated_at=row.updated_at,
            issued_at=row.issued_at,
            issued_local=row.issued_local,
            inputs=row.inputs,
            overrides=with_override_fingerprints(row.overrides, document),
            review_note=row.review_note,
            derived_hash=row.derived_hash,
        )

    def get(self, card_id: UUID) -> ProjectTechcard | None:
        row = self.session.get(ProjectTechcardRow, card_id)
        if row is not None and len(self._read) < 16:
            self._read[card_id] = row
        return self._domain(row) if row is not None else None

    def get_under_project_lock(self, card_id: UUID) -> ProjectTechcard | None:
        """The card read UNDER the project lock (taken first): what a delete or a ТД issue decides on cannot change before it
        ends. A rename that moved the card to another project meanwhile makes it lock again."""
        for _ in range(3):
            project = self.session.scalar(select(ProjectTechcardRow.project).where(ProjectTechcardRow.id == card_id))
            if project is None:
                return None
            lock_project_run(self.session, project)
            row = self.session.get(ProjectTechcardRow, card_id)
            if row is None:
                return None
            self.session.refresh(row)
            if row.project == project:
                self._read[card_id] = row
                return self._domain(row)
        raise StaleDataError("Проект карточки менялся во время записи — повторите")

    def by_key(self, project: str, item_index: str) -> ProjectTechcard | None:
        row = self.session.scalar(
            select(ProjectTechcardRow).where(
                ProjectTechcardRow.project == project,
                ProjectTechcardRow.item_index == item_index,
            )
        )
        return self._domain(row) if row is not None else None

    def list(self) -> list[ProjectTechcard]:
        rows = self.session.scalars(
            select(ProjectTechcardRow).order_by(
                ProjectTechcardRow.deadline.is_(None),
                ProjectTechcardRow.deadline,
                ProjectTechcardRow.project,
                ProjectTechcardRow.item_index,
            )
        )
        return [self._domain(row) for row in rows]

    def for_project(self, project: str) -> list[ProjectTechcard]:
        """Карты одного проекта точно по ключу (по индексу `project_key`), в порядке `list()`."""
        key = normalize_project_number(project)
        if not key:
            return []
        rows = self.session.scalars(
            select(ProjectTechcardRow)
            .where(or_(ProjectTechcardRow.project_key == key, ProjectTechcardRow.project_key.is_(None)))
            .order_by(
                ProjectTechcardRow.deadline.is_(None),
                ProjectTechcardRow.deadline,
                ProjectTechcardRow.project,
                ProjectTechcardRow.item_index,
            )
        )
        return [self._domain(row) for row in rows if normalize_project_number(row.project) == key]

    def issued_keys(self, projects) -> set[tuple[str, str]]:
        """(проект, КБ) выданных ЭТК нескольких проектов одним запросом, по ключу проекта как `for_project` — без
        документов карт («Цех сейчас»: выдана ли ЭТК КБ участка)."""
        keys = {normalize_project_number(project) for project in projects} - {""}
        if not keys:
            return set()
        rows = self.session.execute(
            select(ProjectTechcardRow.project, ProjectTechcardRow.item_index).where(
                or_(ProjectTechcardRow.project_key.in_(keys), ProjectTechcardRow.project_key.is_(None)),
                ProjectTechcardRow.status == TechcardStatus.ISSUED.value,
            )
        )
        return {(project, item) for project, item in rows if normalize_project_number(project) in keys}

    def save(self, card: ProjectTechcard) -> None:
        lock_project_run(self.session, card.project)
        row = self.session.get(ProjectTechcardRow, card.id)
        if row is None:
            row = ProjectTechcardRow(id=card.id)
            self.session.add(row)
        for field in (
            "version",
            "project",
            "item_index",
            "product_name",
            "source_calculation",
            "deadline",
            "revision",
            "document",
            "created_at",
            "updated_at",
            "issued_at",
            "issued_local",
            "inputs",
            "overrides",
            "review_note",
            "derived_hash",
        ):
            setattr(row, field, getattr(card, field))
        row.status = card.status.value
        row.manual_operation_keys = list(card.manual_operation_keys)

    def add_revision(self, revision: TechcardRevision) -> None:
        self.session.add(
            TechcardRevisionRow(
                id=revision.id,
                project_card_id=revision.project_card_id,
                revision=revision.revision,
                reason=revision.reason,
                actor_name=revision.actor_name,
                occurred_at=revision.occurred_at,
                document=revision.document,
                source=revision.source,
                diff=revision.diff,
                issued_local=revision.issued_local,
            )
        )

    def _project_rows(self, project: str, *columns, where=()) -> list:
        """These columns of the project's cards, by the project key like `for_project`, without their documents."""
        key = normalize_project_number(project)
        rows = self.session.execute(
            select(ProjectTechcardRow.project, *columns)
            .where(or_(ProjectTechcardRow.project_key == key, ProjectTechcardRow.project_key.is_(None)), *where)
        )
        return [tuple(row[1:]) for row in rows if normalize_project_number(row[0]) == key]

    def issued_items(self, project: str) -> set[str]:
        """КБ of the project with an issued document: an ЭТК issued at least once or a ТД kit past its draft."""
        return {item for (item,) in self._project_rows(project, ProjectTechcardRow.item_index, where=(_ever_issued(),))}

    def project_holds(self, project: str) -> list[Hold]:
        """Why the project is not deleted whole: the issued ETKs of its КБ and its ТД kits past their draft, in one
        statement. A КБ taken off the order or dropped from the calculation counts too: its documents are still there.
        `delete_kitset` decides by it under the project lock, the project card shows it in advance."""
        kits = select(func.count()).where(*_td_of_card()).correlate(ProjectTechcardRow).scalar_subquery()
        rows = self._project_rows(project, ProjectTechcardRow.item_index, etk_issued(), kits, where=(_ever_issued(),))
        return card_holds.project_holds(
            [item for item, etk, _ in rows if etk], [item for item, _, count in rows for _ in range(count)])

    def delete_project(self, project: str) -> tuple[int, int]:
        """«Удалить проект…»: the project's cards without an issued document, with their sketches and draft ТД issues.
        Return (cards, td_issues). Revisions and ТД kits past their draft are not deleted here, nor anywhere in the app.
        The caller refuses a project that has them first (`project_holds`); a card issued meanwhile does not match the
        DELETE, and then nothing of the project is deleted (StaleDataError → 409)."""
        lock_project_run(self.session, project)
        ids = [card_id for (card_id,) in self._project_rows(project, ProjectTechcardRow.id)]
        if not ids:
            return 0, 0
        td_issues = self.session.execute(
            delete(TdIssueRow).where(TdIssueRow.project_card_id.in_(ids), TdIssueRow.status == "draft")
        ).rowcount or 0
        self.session.execute(delete(OperationSketchRow).where(OperationSketchRow.project_card_id.in_(ids)))
        cards = self.session.execute(
            delete(ProjectTechcardRow).where(ProjectTechcardRow.id.in_(ids), not_(_ever_issued())),
            execution_options={"synchronize_session": False},
        ).rowcount or 0
        if cards != len(ids):
            raise StaleDataError("Документы проекта выдали, пока его удаляли")
        return cards, td_issues

    def own_holds(self, cards: list[ProjectTechcard]) -> dict[UUID, list[Hold]]:
        """What of the cards' own children keeps them — revisions, ТД issues, sketches, a final assembly result (the
        learning corpus) — in four statements for all the cards. Leftover generator / assembly DRAFTS do not hold here."""
        from app.modules.fulfillment.domain import item_index_key

        from .assembly_drafts_infrastructure import AssemblyDraftRow

        ids = [card.id for card in cards]
        have = {
            hold: set(self.session.scalars(select(model.project_card_id).where(model.project_card_id.in_(ids))))
            for hold, model in ((card_holds.REVISIONS, TechcardRevisionRow), (card_holds.TD_ISSUES, TdIssueRow),
                                (card_holds.SKETCHES, OperationSketchRow))
        }
        stems = {digit_stem(normalize_project_number(card.project)) for card in cards}
        final: set[tuple[str, str]] = set()
        query = select(AssemblyDraftRow.project, AssemblyDraftRow.item_index).where(AssemblyDraftRow.status == "final")
        if "" not in stems:
            query = query.where(or_(*[AssemblyDraftRow.project.like(f"%{stem}%") for stem in sorted(stems)]))
        for project, item in self.session.execute(query):
            final.add((normalize_project_number(project), item_index_key(item)))
        result: dict[UUID, list[Hold]] = {}
        for card in cards:
            holds = [hold for hold, owners in have.items() if card.id in owners]
            if (normalize_project_number(card.project), item_index_key(card.item_index)) in final:
                holds.append(card_holds.FINAL_ASSEMBLY)
            result[card.id] = holds
        return result

    def _position_rows(self, model, card: ProjectTechcard, *conditions) -> list:
        """Rows of `model` (project + item_index as text) that name this card's project and КБ, normalised."""
        from app.modules.fulfillment.domain import item_index_key

        key, wanted = normalize_project_number(card.project), item_index_key(card.item_index)
        return [
            row for row in self.session.scalars(select(model).where(*conditions))
            if normalize_project_number(row.project) == key and item_index_key(row.item_index) == wanted
        ]

    def delete_card(self, card: ProjectTechcard) -> dict[str, int]:
        """Delete one card under the project lock; the row's version guards against a concurrent writer (a build that
        saved first makes this DELETE match no row → StaleDataError → 409). The card's leftover generator and assembly
        drafts go with it, so a card made again for the КБ starts clean. Returns what was removed besides the card."""
        from .assembly_drafts_infrastructure import AssemblyDraftRow
        from .generator_drafts_infrastructure import GeneratorDraftRow

        lock_project_run(self.session, card.project)
        removed = self.session.execute(delete(ProjectTechcardRow).where(
            ProjectTechcardRow.id == card.id, ProjectTechcardRow.version == card.version,
        )).rowcount
        if removed != 1:
            raise StaleDataError("Карточка проекта изменена конкурентно")
        generator = self._position_rows(GeneratorDraftRow, card)
        assembly = self._position_rows(AssemblyDraftRow, card, AssemblyDraftRow.status == "draft")
        for row in (*generator, *assembly):
            self.session.delete(row)
        self.session.flush()
        return {"generator_drafts": len(generator), "assembly_drafts": len(assembly)}

    def revisions(self, card_id: UUID) -> list[TechcardRevision]:
        rows = self.session.scalars(
            select(TechcardRevisionRow)
            .where(TechcardRevisionRow.project_card_id == card_id)
            .order_by(TechcardRevisionRow.revision)
        )
        return [
            TechcardRevision(
                id=row.id,
                project_card_id=row.project_card_id,
                revision=row.revision,
                reason=row.reason,
                actor_name=row.actor_name,
                occurred_at=row.occurred_at,
                document=row.document,
                source=row.source,
                diff=row.diff,
                issued_local=row.issued_local,
            )
            for row in rows
        ]

    def revision_stamps(self, cards: Sequence[ProjectTechcard]) -> dict[UUID, datetime]:
        """Время, с которым выпущена текущая ревизия каждой карты (`issued_local`), — одним запросом, без документов;
        у черновика (ревизия 0) записи нет."""
        current = [(card.id, card.revision) for card in cards if card.revision > 0]
        found: dict[UUID, datetime] = {}
        for start in range(0, len(current), 400):
            rows = self.session.execute(select(TechcardRevisionRow.project_card_id, TechcardRevisionRow.issued_local).where(
                tuple_(TechcardRevisionRow.project_card_id, TechcardRevisionRow.revision).in_(current[start:start + 400])))
            found.update({card_id: stamp for card_id, stamp in rows})
        return found

    def last_revision(self, card_id: UUID) -> TechcardRevision | None:
        """The latest revision's header — number, reason, who, when, source, diff — without its document (a refusal or
        a retry check reads only this; a document is the whole ETK)."""
        row = self.session.execute(
            select(TechcardRevisionRow.id, TechcardRevisionRow.revision, TechcardRevisionRow.reason,
                   TechcardRevisionRow.actor_name, TechcardRevisionRow.occurred_at, TechcardRevisionRow.source,
                   TechcardRevisionRow.diff, TechcardRevisionRow.issued_local)
            .where(TechcardRevisionRow.project_card_id == card_id)
            .order_by(TechcardRevisionRow.revision.desc())
            .limit(1)
        ).first()
        if row is None:
            return None
        return TechcardRevision(
            id=row.id, project_card_id=card_id, revision=row.revision, reason=row.reason, actor_name=row.actor_name,
            occurred_at=row.occurred_at, document={}, source=row.source, diff=row.diff, issued_local=row.issued_local,
        )

    def sketches(self, card_id: UUID) -> list[OperationSketch]:
        rows = self.session.scalars(
            select(OperationSketchRow).where(OperationSketchRow.project_card_id == card_id)
            .order_by(OperationSketchRow.operation_key)
        )
        return [_sketch(row) for row in rows]

    def sketch_content(self, card_id: UUID, operation_key: str) -> tuple[OperationSketch, bytes] | None:
        row = self._sketch_row(card_id, operation_key)
        return (_sketch(row), row.content) if row is not None else None

    def put_sketch(self, card_id: UUID, sketch: OperationSketch, content: bytes) -> None:
        """One picture per operation: a new upload replaces the old one."""
        row = self._sketch_row(card_id, sketch.operation_key)
        if row is None:
            row = OperationSketchRow(id=uuid4(), project_card_id=card_id, operation_key=sketch.operation_key)
            self.session.add(row)
        row.file_name, row.content_type, row.size = sketch.file_name, sketch.content_type, sketch.size
        row.content, row.uploaded_by, row.uploaded_at = content, sketch.uploaded_by, sketch.uploaded_at

    def delete_sketch(self, card_id: UUID, operation_key: str) -> int:
        found = self._sketch_row(card_id, operation_key)
        if found is None:
            return 0
        return self.session.execute(delete(OperationSketchRow).where(
            OperationSketchRow.id == found.id,
        )).rowcount or 0

    def _sketch_row(self, card_id: UUID, operation_key: str) -> OperationSketchRow | None:
        card = self.session.get(ProjectTechcardRow, card_id)
        aliases = ((card.document or {}).get("operation_key_aliases") or {}) if card else {}
        target = aliases.get(operation_key, operation_key)
        keys = {operation_key, target, *(key for key, value in aliases.items() if value == target)}
        rows = list(self.session.scalars(select(OperationSketchRow).where(
            OperationSketchRow.project_card_id == card_id, OperationSketchRow.operation_key.in_(keys),
        )))
        if len(rows) > 1:
            raise TechcardValidationError("Несколько эскизов сопоставлены с одной операцией — требуется проверка технолога")
        return rows[0] if rows else None


class SqlAlchemyOperationCardRepository:
    def __init__(self, session: Session):
        self.session = session

    @staticmethod
    def _domain(row: OperationCardTemplateRow) -> OperationCardTemplate:
        card = parse_operation_template(
            source_id=row.id,
            title=row.title,
            category=row.category,
            rows=row.raw_rows,
            images=row.images,
        )
        if row.edited and row.edited_at is not None:
            card = card.with_edit(
                OperationRecordEdit.from_json(row.edited),
                changed_at=row.edited_at, changed_by=row.edited_by or "",
            )
        return card

    def list(self) -> list[OperationCardTemplate]:
        rows = self.session.scalars(
            select(OperationCardTemplateRow).order_by(
                OperationCardTemplateRow.category,
                OperationCardTemplateRow.code,
                OperationCardTemplateRow.id,
            )
        )
        return [self._domain(row) for row in rows]

    def names(self) -> dict[str, str]:
        """Код карты → её название (с правкой ERP поверх шаблона) одним запросом, без разбора карточек."""
        result: dict[str, str] = {}
        rows = self.session.execute(select(
            OperationCardTemplateRow.code, OperationCardTemplateRow.name,
            OperationCardTemplateRow.edited, OperationCardTemplateRow.edited_at,
        ).order_by(OperationCardTemplateRow.code, OperationCardTemplateRow.id))
        for code, name, edited, edited_at in rows:
            if edited and edited_at is not None:
                name = OperationRecordEdit.from_json(edited).name
            if code and str(name or "").strip() and code not in result:
                result[code] = str(name).strip()
        return result

    def get(self, source_id: str) -> OperationCardTemplate | None:
        row = self.session.get(OperationCardTemplateRow, source_id)
        return self._domain(row) if row is not None else None

    def matching(self, ids: Iterable[str], codes: Iterable[str]) -> list[OperationCardTemplate]:
        """The templates with one of the ids or codes, in the order of `list` (how a build picks a card by code) —
        what the live cards of the ETKs being read need, without parsing the whole library."""
        ids, codes = list(ids), list(codes)
        if not ids and not codes:
            return []
        rows = self.session.scalars(
            select(OperationCardTemplateRow)
            .where(or_(OperationCardTemplateRow.id.in_(ids), OperationCardTemplateRow.code.in_(codes)))
            .order_by(
                OperationCardTemplateRow.category,
                OperationCardTemplateRow.code,
                OperationCardTemplateRow.id,
            )
        )
        return [self._domain(row) for row in rows]

    def edit(self, code: str, edit: OperationRecordEdit, *, changed_at: datetime, changed_by: str,
             over: OperationCardTemplate | None = None) -> int:
        """One record = one operation code = one template (SUPPLYMAP tcRecordSave_). Returns how many templates were
        changed (0 — no such code). `over` — the template the edit was made over: the row is read anew and locked, and an
        edit over other contents changes nothing (0), so of two saves at once the second is refused, not the first lost."""
        query = select(OperationCardTemplateRow).where(OperationCardTemplateRow.code == code)
        if over is not None:
            query = query.with_for_update().execution_options(populate_existing=True)
        row = self.session.scalars(query).first()
        if row is None or (over is not None and self._domain(row).document() != over.document()):
            return 0
        row.edited = edit.as_json()
        row.edited_at = changed_at
        row.edited_by = changed_by
        row.name = edit.name
        # One name per operation (TCT-1 tct-02): the sheet title «КОД | Наименование» and its first cell follow the
        # rename, so the catalog of sheets and a draft opened from it show the name in effect.
        title = renamed_title(row.title, row.code, edit.name)
        if title != row.title:
            rows = [list(item) for item in row.raw_rows]
            if rows and rows[0] and str(rows[0][0]).strip() == row.title.strip():
                rows[0][0] = title
                row.raw_rows = rows
            row.title = title
        row.document = self._domain(row).document()
        return 1

    def load(self, cards: tuple[OperationCardTemplate, ...], *, imported_at: datetime) -> None:
        """The base templates of a fresh database (`seed_library`), added as they are; the caller loads them only
        into an empty library."""
        self.session.add_all(OperationCardTemplateRow(
            id=card.source_id,
            code=card.code,
            title=card.title,
            name=card.name,
            category=card.category,
            document=card.document(),
            raw_rows=[list(row) for row in card.raw_rows],
            images=[
                {
                    "row": image.row, "col": image.col, "driveFileId": image.drive_file_id,
                    "width": image.width, "height": image.height,
                }
                for image in card.images
            ],
            source_commit="",
            imported_at=imported_at,
        ) for card in cards)
        if self.session.get(OperationCardSnapshotRow, "current") is None:
            self.session.add(OperationCardSnapshotRow(
                name="current", source_commit="", imported_at=imported_at, template_count=len(cards),
            ))

    # ── Шаблоны-листы: каталог и черновики (SUPPLYMAP TcTemplates.gs) ──

    def sheets(self) -> list[OperationCardTemplateRow]:
        """Каталог шаблонов-листов (SUPPLYMAP readCatalog_ → tcTemplateCatalogForPortal)."""
        return list(self.session.scalars(select(OperationCardTemplateRow).order_by(
            OperationCardTemplateRow.category, OperationCardTemplateRow.title, OperationCardTemplateRow.id,
        )))

    def sheet(self, source_id: str) -> OperationCardTemplateRow | None:
        return self.session.get(OperationCardTemplateRow, source_id)

    def save_sheet(
        self, card: OperationCardTemplate, *, description: str, saved_at: datetime, saved_by: str,
    ) -> bool:
        """SUPPLYMAP upsertCatalogRecord_ + writeRangeToStore_: блок и строка каталога пишутся целиком.
        Шаблон с правкой из карточки (ИЗМЕНЕНО): лист открывался вместе с ней (template_sheet_service.sheet_in_effect),
        поэтому теперь действует то, что в листе, — правка заменяется содержимым листа (а не накрывает его, как
        раньше, из-за чего правка листа молча пропадала); отметка «Изменено» — это сохранение. Один шаблон на код
        операции: код другого шаблона — ошибка проверки. Returns True when the template was created."""
        twin = self.session.scalars(select(OperationCardTemplateRow).where(
            func.lower(OperationCardTemplateRow.code) == card.code.lower(),
            OperationCardTemplateRow.id != card.source_id,
        )).first()
        if twin is not None:
            raise TechcardValidationError(
                f"Операция «{card.code}» уже есть в шаблоне «{twin.title}» — у кода операции один шаблон")
        row = self.session.get(OperationCardTemplateRow, card.source_id)
        created = row is None
        if row is None:
            row = OperationCardTemplateRow(id=card.source_id, source_commit="", imported_at=saved_at)
            self.session.add(row)
        row.code = card.code
        row.title = card.title
        row.name = card.name
        row.category = card.category
        row.description = description
        row.raw_rows = [list(item) for item in card.raw_rows]
        row.images = [
            {"row": image.row, "col": image.col, "driveFileId": image.drive_file_id,
             "width": image.width, "height": image.height}
            for image in card.images
        ]
        row.saved_at = saved_at
        row.saved_by = saved_by
        if row.edited and row.edited_at is not None:
            row.edited = OperationRecordEdit(
                name=card.name, safety=card.safety, defects=card.defects, revision=card.revision,
                steps=card.steps, tooling=card.tooling,
            ).as_json()
            row.edited_at = saved_at
            row.edited_by = saved_by
        domain = self._domain(row)
        row.name = domain.name
        row.document = domain.document()
        return created

    def delete_sheet(self, source_id: str) -> OperationCardTemplateRow | None:
        """SUPPLYMAP deleteTemplateImpl_: строка каталога и блок уходят целиком."""
        row = self.session.get(OperationCardTemplateRow, source_id)
        if row is not None:
            self.session.delete(row)
        return row

    @staticmethod
    def _draft(row: OperationCardDraftRow) -> TemplateDraft:
        # The fingerprint of the template the draft was opened from rides in the draft's JSON `images` as a reserved
        # entry (no schema change): it is taken out here, so it never reaches the screen, a saved template or an ETK.
        images = [dict(item) for item in row.images if not (isinstance(item, dict) and DRAFT_BASE_KEY in item)]
        base = next((str(item[DRAFT_BASE_KEY]) for item in row.images if isinstance(item, dict) and DRAFT_BASE_KEY in item), "")
        return TemplateDraft(
            id=row.id, name=row.name, existing_template_id=row.existing_template_id or "",
            title=row.title, category=row.category, description=row.description,
            rows=tuple(tuple(str(cell) for cell in item) for item in row.rows),
            images=tuple(images),
            created_at=row.created_at, created_by=row.created_by, updated_at=row.updated_at,
            base_version=base,
        )

    def drafts(self) -> list[TemplateDraft]:
        return [self._draft(row) for row in self.session.scalars(
            select(OperationCardDraftRow).order_by(OperationCardDraftRow.created_at, OperationCardDraftRow.name)
        )]

    def draft(self, draft_id: UUID, *, for_update: bool = False) -> TemplateDraft | None:
        """`for_update` — the row stays locked until the commit (PostgreSQL): a compare-then-write on the draft (its
        «Изменён», the save into the template) cannot interleave with another window's write."""
        row = self.session.get(OperationCardDraftRow, draft_id, with_for_update=True if for_update else None)
        return self._draft(row) if row is not None else None

    def draft_by_name(self, name: str) -> TemplateDraft | None:
        row = self.session.scalars(select(OperationCardDraftRow).where(OperationCardDraftRow.name == name)).first()
        return self._draft(row) if row is not None else None

    def draft_for_template(self, template_id: str) -> TemplateDraft | None:
        """The open draft of an existing template (the first one opened, if an old screen left two)."""
        row = self.session.scalars(select(OperationCardDraftRow).where(
            OperationCardDraftRow.existing_template_id == template_id,
        ).order_by(OperationCardDraftRow.created_at, OperationCardDraftRow.name)).first()
        return self._draft(row) if row is not None else None

    def cards_using(self, template_id: str, code: str) -> list[tuple[str, str, str, str]]:
        """(project, item, status, card id) of the ETKs whose operations take this template — by its id, a former (A)/(B)
        side's id (0192) or the operation code, as `etk_live.template_for` and a rebuild pick it. Reads every ETK
        document: fine for a delete window opened by hand; an index of used templates is a follow-up if it grows."""
        found: list[tuple[str, str, str, str]] = []
        rows = self.session.execute(select(
            ProjectTechcardRow.project, ProjectTechcardRow.item_index, ProjectTechcardRow.status,
            ProjectTechcardRow.document, ProjectTechcardRow.id,
        ).where(ProjectTechcardRow.document.is_not(None)).order_by(
            ProjectTechcardRow.project, ProjectTechcardRow.item_index, ProjectTechcardRow.id,
        ))
        for project, item, status, document, card_id in rows:
            operations = document.get("operations") if isinstance(document, dict) else None
            if any(isinstance(op, dict) and takes_template(op, template_id, code) for op in operations or []):
                found.append((project, item, status, str(card_id)))
        return found

    def card_documents_using(self, template_id: str, code: str) -> list[tuple[UUID, str, str, str, str, int, list[str], dict, bool]]:
        """(id, project, item, product, status, revision, manual operation keys, document, has inputs) of the ETKs whose
        operations MAY take this template (`takes_template`, a wide pre-filter: the caller narrows it with
        `etk_live.template_for`) — «Где используется» карточки операции. One statement; the document is read here only
        to find the operations, nothing is handed on as a domain card."""
        found: list[tuple[UUID, str, str, str, str, int, list[str], dict, bool]] = []
        rows = self.session.execute(select(
            ProjectTechcardRow.id, ProjectTechcardRow.project, ProjectTechcardRow.item_index, ProjectTechcardRow.product_name,
            ProjectTechcardRow.status, ProjectTechcardRow.revision, ProjectTechcardRow.manual_operation_keys,
            ProjectTechcardRow.document, ProjectTechcardRow.inputs,
        ).where(ProjectTechcardRow.document.is_not(None)).order_by(
            ProjectTechcardRow.project, ProjectTechcardRow.item_index, ProjectTechcardRow.id,
        ))
        for card_id, project, item, product, status, revision, manual, document, inputs in rows:
            operations = document.get("operations") if isinstance(document, dict) else None
            if any(isinstance(op, dict) and takes_template(op, template_id, code) for op in operations or []):
                found.append((card_id, project, item, product, status, revision, list(manual or []), document, bool(inputs)))
        return found

    def put_draft(self, draft: TemplateDraft) -> None:
        row = self.session.get(OperationCardDraftRow, draft.id)
        if row is None:
            row = OperationCardDraftRow(id=draft.id)
            self.session.add(row)
        row.name = draft.name
        row.existing_template_id = draft.existing_template_id or None
        row.title = draft.title
        row.category = draft.category
        row.description = draft.description
        row.rows = [list(item) for item in draft.rows]
        row.images = [*(dict(item) for item in draft.images if DRAFT_BASE_KEY not in item),
                      *([{DRAFT_BASE_KEY: draft.base_version}] if draft.base_version else [])]
        row.created_at = draft.created_at
        row.created_by = draft.created_by
        row.updated_at = draft.updated_at

    def delete_draft(self, draft_id: UUID) -> bool:
        row = self.session.get(OperationCardDraftRow, draft_id)
        if row is None:
            return False
        self.session.delete(row)
        self.session.flush()
        return True

    def metadata(self) -> dict | None:
        """None — the library has no templates (nothing to build an ETK from)."""
        count = self.session.scalar(select(func.count()).select_from(OperationCardTemplateRow)) or 0
        return {"template_count": count} if count else None


class SqlAlchemyTechcardsUnitOfWork:
    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory
        self.session: Session | None = None
        self.committed = False

    def __enter__(self):
        self.committed = False
        self.session = self.session_factory()
        self.techcards = SqlAlchemyTechcardRepository(self.session)
        self.operation_cards = SqlAlchemyOperationCardRepository(self.session)
        self.kitsets = SqlAlchemyKitsetRepository(self.session)
        self.partner_projects = SqlAlchemyPartnerProjectRepository(self.session)
        self.partner_questions = SqlAlchemyPartnerQuestionRepository(self.session)
        self.partner_feed_state = SqlAlchemyPartnerFeedStateRepository(self.session)
        self.harness_revisions = SqlAlchemyHarnessRevisionRepository(self.session)
        self.harness_components = SqlAlchemyHarnessComponentRepository(self.session)
        self.harness_routes = SqlAlchemyHarnessRouteRepository(self.session)
        self.td_issues = SqlAlchemyTdIssueRepository(self.session)
        self.std_figures = SqlAlchemyStdFigureRepository(self.session)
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
