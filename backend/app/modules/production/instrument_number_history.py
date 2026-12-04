"""Прежние инвентарные номера реестра СИ (0241): псевдонимы записи и запрет повторной выдачи.

Номер, напечатанный на этикетке, записанный в паспорте или сеансе ВАЦ, после перенумерации (ИО/ВО в свои серии)
продолжает находить свою запись, а следующий номер серии считается и по прежним номерам — «СИ.035» не достанется
другому прибору.
"""

from __future__ import annotations

from datetime import datetime
from typing import Sequence
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint, Uuid, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.shared.persistence import Base

from .traceability import instrument_number_key

TABLE = "production_instrument_number_history"
CHECKS = {
    "ck_production_instrument_number_history_changed": "old_number <> new_number",
    "ck_production_instrument_number_history_old": "trim(old_number) <> ''",
    "ck_production_instrument_number_history_new": "trim(new_number) <> ''",
    "ck_production_instrument_number_history_actor": "trim(actor) <> ''",
}


class InstrumentNumberHistoryRow(Base):
    __tablename__ = TABLE
    __table_args__ = (
        UniqueConstraint("old_number", name="uq_production_instrument_number_history_old_number"),
        *(CheckConstraint(sql, name=name) for name, sql in CHECKS.items()),
        Index("ix_production_instrument_number_history_instrument_id", "instrument_id"),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    instrument_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey(
        "production_instruments.id", name="fk_production_instrument_number_history_instrument", ondelete="RESTRICT",
    ), nullable=False)
    old_number: Mapped[str] = mapped_column(String(128), nullable=False)
    new_number: Mapped[str] = mapped_column(String(128), nullable=False)
    renamed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    actor: Mapped[str] = mapped_column(String(255), nullable=False)


def alias_owner(session: Session, number: str) -> UUID | None:
    """Запись, которой принадлежал прежний номер: точное написание, иначе тот же номер в другом регистре, с пробелами
    или без ведущих нулей («си.35» → «СИ.035»). История мала (сотня строк) — сравнение ключей в памяти."""
    exact = session.scalar(select(InstrumentNumberHistoryRow.instrument_id)
                           .where(InstrumentNumberHistoryRow.old_number == number))
    if exact is not None:
        return exact
    key = instrument_number_key(number)
    rows = session.execute(select(InstrumentNumberHistoryRow.old_number, InstrumentNumberHistoryRow.instrument_id))
    return next((instrument_id for old, instrument_id in rows if instrument_number_key(old) == key), None)


def retired_numbers(session: Session) -> list[str]:
    return list(session.scalars(select(InstrumentNumberHistoryRow.old_number)))


def previous_numbers(session: Session, instrument_ids: Sequence[UUID] | None = None) -> dict[UUID, list[str]]:
    """Прежние номера записей, от старшего переименования к младшему; None — у всех записей."""
    statement = select(InstrumentNumberHistoryRow.instrument_id, InstrumentNumberHistoryRow.old_number).order_by(
        InstrumentNumberHistoryRow.renamed_at, InstrumentNumberHistoryRow.old_number)
    if instrument_ids is not None:
        if not instrument_ids:
            return {}
        statement = statement.where(InstrumentNumberHistoryRow.instrument_id.in_(list(instrument_ids)))
    result: dict[UUID, list[str]] = {}
    for instrument_id, number in session.execute(statement):
        result.setdefault(instrument_id, []).append(number)
    return result


def record_number_change(session: Session, instrument_id: UUID, old_number: str, new_number: str, *,
                         renamed_at: datetime, actor: str) -> InstrumentNumberHistoryRow:
    row = InstrumentNumberHistoryRow(id=uuid4(), instrument_id=instrument_id, old_number=old_number,
                                     new_number=new_number, renamed_at=renamed_at, actor=actor)
    session.add(row)
    return row
