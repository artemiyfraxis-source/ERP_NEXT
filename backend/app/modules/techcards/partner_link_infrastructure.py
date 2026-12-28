"""Связи проектов с ERP партнёра (migration 0242): строка `techcard_partner_projects` и её репозиторий.

Строка на проект партнёра по № для сравнения (`project_key`, как у набора). Ограничения — в базе: строка одна на
проект, счётчик пропусков не отрицательный и согласован с «нет в ленте с …», применённая версия только у проекта,
взятого на ведение.

Рядом — состояние ленты одной строкой (`techcard_partner_feed_state`, id = 1): размер последней непустой ленты и итог
последнего опроса."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
import hashlib
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, Date, DateTime, Integer, String, Text, UniqueConstraint, Uuid, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.shared.persistence import Base


@dataclass(frozen=True)
class PartnerProjectLink:
    """Что ERP помнит о проекте из ленты партнёра между опросами."""

    project_key: str
    partner_number: str
    version: str
    stage: str
    invoiced_at: date | None
    paid_at: datetime | None
    last_seen_at: datetime
    created_at: datetime
    updated_at: datetime
    missing_polls: int = 0
    missing_since: datetime | None = None
    adopted_at: datetime | None = None
    # The partner version the kitset holds. `skipped_version(…)` — that version went over the kitset, but not onto its КБ
    # with a history: such a value equals no partner version, so the change is still known as not applied.
    last_applied_version: str | None = None
    our_project_key: str | None = None  # OUR project (kitset key) the partner project is linked to; follows a rename

    @property
    def has_skipped(self) -> bool:
        return (self.last_applied_version or "").startswith(_SKIPPED)

    def handled(self, version: str) -> bool:
        """This partner version has already gone over the kitset, whole or without the КБ with a history."""
        return self.last_applied_version in (version, skipped_version(version))


_SKIPPED = "skipped:"


def skipped_version(version: str) -> str:
    """The mark of a partner version applied without some КБ. A digest: the mark fits the column whatever the version is."""
    return _SKIPPED + hashlib.sha256(version.encode("utf-8")).hexdigest()


class PartnerProjectRow(Base):
    __tablename__ = "techcard_partner_projects"
    __table_args__ = (
        UniqueConstraint("project_key", name="uq_techcard_partner_projects_project_key"),
        UniqueConstraint("our_project_key", name="uq_techcard_partner_projects_our_project_key"),
        CheckConstraint(
            "project_key <> '' AND partner_number <> '' AND version <> ''",
            name="ck_techcard_partner_projects_identity",
        ),
        CheckConstraint("missing_polls >= 0", name="ck_techcard_partner_projects_missing_polls"),
        CheckConstraint(
            "(missing_polls = 0 AND missing_since IS NULL) OR (missing_polls > 0 AND missing_since IS NOT NULL)",
            name="ck_techcard_partner_projects_missing_since",
        ),
        CheckConstraint(
            "last_applied_version IS NULL OR adopted_at IS NOT NULL",
            name="ck_techcard_partner_projects_applied_adopted",
        ),
        CheckConstraint(
            "adopted_at IS NULL OR (our_project_key IS NOT NULL AND our_project_key <> '')",
            name="ck_techcard_partner_projects_adopted_ours",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    project_key: Mapped[str] = mapped_column(String(255), nullable=False)
    partner_number: Mapped[str] = mapped_column(String(255), nullable=False)
    version: Mapped[str] = mapped_column(String(255), nullable=False)
    stage: Mapped[str] = mapped_column(String(255), nullable=False, server_default="")
    invoiced_at: Mapped[date | None] = mapped_column(Date(), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    missing_polls: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    missing_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    adopted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_applied_version: Mapped[str | None] = mapped_column(String(255), nullable=True)
    our_project_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


_FIELDS = (
    "project_key", "partner_number", "version", "stage", "invoiced_at", "paid_at", "last_seen_at", "missing_polls",
    "missing_since", "adopted_at", "last_applied_version", "our_project_key", "created_at", "updated_at",
)


def _domain(row: PartnerProjectRow) -> PartnerProjectLink:
    return PartnerProjectLink(**{field: getattr(row, field) for field in _FIELDS})


class SqlAlchemyPartnerProjectRepository:
    def __init__(self, session: Session):
        self.session = session

    def _row(self, project_key: str) -> PartnerProjectRow | None:
        return self.session.scalar(select(PartnerProjectRow).where(PartnerProjectRow.project_key == project_key))

    def get(self, project_key: str) -> PartnerProjectLink | None:
        row = self._row(project_key)
        return _domain(row) if row is not None else None

    def by_our_key(self, our_project_key: str) -> PartnerProjectLink | None:
        """The link that leads our project (`our_project_key` is UNIQUE), or None."""
        row = self.session.scalar(
            select(PartnerProjectRow).where(PartnerProjectRow.our_project_key == our_project_key))
        return _domain(row) if row is not None else None

    def list(self) -> list[PartnerProjectLink]:
        rows = self.session.scalars(select(PartnerProjectRow).order_by(PartnerProjectRow.project_key))
        return [_domain(row) for row in rows]

    def put(self, link: PartnerProjectLink) -> None:
        """Записать связь проекта: новую — строкой, известную (тот же `project_key`) — поверх прежних значений."""
        row = self._row(link.project_key)
        if row is None:
            self.session.add(PartnerProjectRow(id=uuid4(), **{field: getattr(link, field) for field in _FIELDS}))
            return
        for field in _FIELDS:
            setattr(row, field, getattr(link, field))

    def flush(self) -> None:
        self.session.flush()


@dataclass(frozen=True)
class PartnerFeedState:
    """Состояние ленты партнёра между опросами (одна строка)."""

    previous_size: int = 0  # проектов в последней непустой ленте
    last_poll_at: datetime | None = None
    last_status: str = ""
    last_nonempty_at: datetime | None = None


class PartnerFeedStateRow(Base):
    __tablename__ = "techcard_partner_feed_state"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_techcard_partner_feed_state_single_row"),
        CheckConstraint("previous_size >= 0", name="ck_techcard_partner_feed_state_previous_size"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    previous_size: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    last_poll_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status: Mapped[str] = mapped_column(Text(), nullable=False, server_default="")
    last_nonempty_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


_STATE_FIELDS = ("previous_size", "last_poll_at", "last_status", "last_nonempty_at")
_STATE_ID = 1


class SqlAlchemyPartnerFeedStateRepository:
    def __init__(self, session: Session):
        self.session = session

    def get(self) -> PartnerFeedState | None:
        """None — лента ещё ни разу не опрашивалась."""
        row = self.session.get(PartnerFeedStateRow, _STATE_ID)
        return PartnerFeedState(**{field: getattr(row, field) for field in _STATE_FIELDS}) if row is not None else None

    def put(self, state: PartnerFeedState) -> None:
        row = self.session.get(PartnerFeedStateRow, _STATE_ID)
        if row is None:
            self.session.add(PartnerFeedStateRow(id=_STATE_ID, **{field: getattr(state, field) for field in _STATE_FIELDS}))
            return
        for field in _STATE_FIELDS:
            setattr(row, field, getattr(state, field))
