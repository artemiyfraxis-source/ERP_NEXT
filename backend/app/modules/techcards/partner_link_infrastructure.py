"""Связи проектов с ERP партнёра (migration 0242): строка `techcard_partner_projects` и её репозиторий.

Строка на проект партнёра по № для сравнения (`project_key`, как у набора). Ограничения — в базе: строка одна на
проект, счётчик пропусков не отрицательный и согласован с «нет в ленте с …», применённая версия только у проекта,
взятого на ведение."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, Date, DateTime, Integer, String, UniqueConstraint, Uuid, select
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
    last_applied_version: str | None = None


class PartnerProjectRow(Base):
    __tablename__ = "techcard_partner_projects"
    __table_args__ = (
        UniqueConstraint("project_key", name="uq_techcard_partner_projects_project_key"),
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
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


_FIELDS = (
    "project_key", "partner_number", "version", "stage", "invoiced_at", "paid_at", "last_seen_at", "missing_polls",
    "missing_since", "adopted_at", "last_applied_version", "created_at", "updated_at",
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
