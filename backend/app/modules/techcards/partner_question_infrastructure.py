"""Changes of the partner's that wait for a person (migration 0285, `techcard_partner_questions`): the row and its
repository. One row — one question about one КБ; a new version of the partner's КБ closes it and is a row of its own."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import JSON, CheckConstraint, DateTime, Index, String, Text, Uuid, delete, select, text, update
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.shared.persistence import Base

from .kitset_infrastructure import _component, _component_json
from .kitsets import KitAssembly, project_key
from .partner_feed import HELD_NEW, PartnerAssembly, PartnerComponent

ACCEPTED, KEPT, WITHDRAWN = "accepted", "kept", "withdrawn"
_OPEN_OURS = text("decision IS NULL AND kind <> 'new'")
_OPEN_NEW = text("decision IS NULL AND kind = 'new'")


class PartnerQuestionRow(Base):
    __tablename__ = "techcard_partner_questions"
    __table_args__ = (
        CheckConstraint("kind IN ('changed', 'dropped', 'new')", name="ck_techcard_partner_questions_kind"),
        CheckConstraint(
            "(kind = 'dropped') = (partner IS NULL) AND (kind = 'new') = (ours IS NULL)",
            name="ck_techcard_partner_questions_sides",
        ),
        CheckConstraint(
            "decision IS NULL OR decision IN ('accepted', 'kept', 'withdrawn')", name="ck_techcard_partner_questions_decision",
        ),
        CheckConstraint(
            "(decision IS NULL AND decided_by IS NULL AND decided_at IS NULL) OR "
            "(decision IS NOT NULL AND decided_by IS NOT NULL AND decided_at IS NOT NULL)",
            name="ck_techcard_partner_questions_decided",
        ),
        CheckConstraint(
            "decided_at IS NULL OR decided_at >= asked_at", name="ck_techcard_partner_questions_decided_after",
        ),
        CheckConstraint(
            "project_key <> '' AND item_index = UPPER(item_index) AND LENGTH(TRIM(item_index)) > 0",
            name="ck_techcard_partner_questions_index",
        ),
        CheckConstraint("LENGTH(digest) = 64", name="ck_techcard_partner_questions_digest"),
        Index("ix_techcard_partner_questions_project", "project_key"),
        # At most one open question per КБ of ours, and per new КБ of his: the poll of two workers at once hits these.
        Index("ux_techcard_partner_questions_open", "project_key", "item_index", unique=True,
              sqlite_where=_OPEN_OURS, postgresql_where=_OPEN_OURS),
        Index("ux_techcard_partner_questions_open_new", "project_key", "item_index", unique=True,
              sqlite_where=_OPEN_NEW, postgresql_where=_OPEN_NEW),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    project_key: Mapped[str] = mapped_column(String(255), nullable=False)
    project: Mapped[str] = mapped_column(String(255), nullable=False)
    item_index: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    partner_number: Mapped[str] = mapped_column(String(255), nullable=False)
    partner: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    ours: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    why: Mapped[str] = mapped_column(Text(), nullable=False)
    asked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decision: Mapped[str | None] = mapped_column(String(16), nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


@dataclass(frozen=True)
class PartnerQuestion:
    id: UUID
    project: str
    index: str  # our КБ; the partner's index of a КБ that is new to us
    kind: str
    partner_number: str
    partner: PartnerAssembly | None
    ours: KitAssembly | None
    digest: str
    why: str
    asked_at: datetime
    decision: str | None = None


@dataclass(frozen=True)
class QuestionMark:
    """A question as the poll compares it: enough to know whether the same thing was asked or decided already."""

    id: UUID
    index: str
    kind: str
    digest: str
    decision: str | None


def partner_json(item: PartnerAssembly) -> dict[str, Any]:
    return {
        "index": item.index, "name": item.name, "run": str(item.run),
        "components": [{
            "art": row.art, "type": row.type, "per": None if row.per is None else str(row.per),
            "scrap": None if row.scrap is None else str(row.scrap), "name": row.name, "drawing_name": row.drawing_name,
            "link": row.link, "supplier": row.supplier, "in_kp": row.in_kp, "tolling": row.tolling,
        } for row in item.components],
    }


def partner_from_json(value: dict[str, Any]) -> PartnerAssembly:
    def number(item: Any) -> Decimal | None:
        return None if item is None else Decimal(item)

    return PartnerAssembly(
        index=value["index"], name=value["name"], run=Decimal(value["run"]),
        components=tuple(PartnerComponent(**{**row, "per": number(row["per"]), "scrap": number(row["scrap"])})
                         for row in value["components"]))


def assembly_json(item: KitAssembly) -> dict[str, Any]:
    """A КБ as the card stores it, without the calc sheet lines: no question is about them."""
    return {"index": item.index, "name": item.name, "run": str(item.run),
            "components": [_component_json(row) for row in item.components]}


def _ours(value: dict[str, Any]) -> KitAssembly:
    return KitAssembly(index=value["index"], name=value["name"], run=Decimal(value["run"]),
                       components=tuple(_component(row) for row in value["components"]))


def _domain(row: PartnerQuestionRow) -> PartnerQuestion:
    return PartnerQuestion(
        id=row.id, project=row.project, index=row.item_index, kind=row.kind, partner_number=row.partner_number,
        partner=partner_from_json(row.partner) if row.partner is not None else None,
        ours=_ours(row.ours) if row.ours is not None else None, digest=row.digest, why=row.why, asked_at=row.asked_at,
        decision=row.decision)


class SqlAlchemyPartnerQuestionRepository:
    def __init__(self, session: Session):
        self.session = session

    def marks(self, projects: Iterable[str] | None = None) -> dict[str, list[QuestionMark]]:
        """Project key → its questions, open and decided by a person, oldest first; the withdrawn ones say nothing."""
        row = PartnerQuestionRow
        statement = select(row.project_key, row.id, row.item_index, row.kind, row.digest, row.decision).where(
            row.decision.is_(None) | (row.decision != WITHDRAWN)).order_by(row.decided_at, row.asked_at, row.id)
        if projects is not None:
            statement = statement.where(row.project_key.in_({project_key(item) for item in projects}))
        found: dict[str, list[QuestionMark]] = {}
        for key, *mark in self.session.execute(statement):
            found.setdefault(key, []).append(QuestionMark(*mark))
        return found

    def open_of(self, project: str) -> list[PartnerQuestion]:
        rows = self.session.scalars(select(PartnerQuestionRow).where(
            PartnerQuestionRow.project_key == project_key(project), PartnerQuestionRow.decision.is_(None),
        ).order_by(PartnerQuestionRow.asked_at, PartnerQuestionRow.id))
        return [_domain(row) for row in rows]

    def get(self, project: str, question_id: UUID) -> PartnerQuestion | None:
        row = self.session.scalar(select(PartnerQuestionRow).where(
            PartnerQuestionRow.id == question_id, PartnerQuestionRow.project_key == project_key(project)))
        return _domain(row) if row is not None else None

    def ask(self, *, project: str, index: str, kind: str, partner_number: str, partner: PartnerAssembly | None,
            ours: KitAssembly | None, digest: str, why: str, now: datetime) -> None:
        self.session.add(PartnerQuestionRow(
            id=uuid4(), project_key=project_key(project), project=project, item_index=index.strip().upper(), kind=kind,
            partner_number=partner_number, partner=partner_json(partner) if partner is not None else None,
            ours=assembly_json(ours) if ours is not None and kind != HELD_NEW else None, digest=digest, why=why, asked_at=now))
        self.session.flush()

    def refresh(self, question_id: UUID, partner: PartnerAssembly) -> None:
        """His КБ as he sends it now, on an open question it does not make another one."""
        row = self.session.get(PartnerQuestionRow, question_id)
        if row is not None and row.decision is None and row.partner != (fresh := partner_json(partner)):
            row.partner = fresh
            self.session.flush()

    def decide(self, question_id: UUID, decision: str, who: str, now: datetime) -> bool:
        """The decision on a question still open; False — somebody else has decided it, or the partner took it back."""
        return bool(self.session.execute(
            update(PartnerQuestionRow)
            .where(PartnerQuestionRow.id == question_id, PartnerQuestionRow.decision.is_(None))
            .values(decision=decision, decided_by=who, decided_at=now)
            .execution_options(synchronize_session=False)).rowcount)

    def delete_project(self, project: str) -> None:
        self.session.execute(delete(PartnerQuestionRow).where(PartnerQuestionRow.project_key == project_key(project)))
