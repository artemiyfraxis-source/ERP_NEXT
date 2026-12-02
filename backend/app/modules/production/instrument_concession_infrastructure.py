"""Storage of «Допущен с отклонением» (0227): one active concession per СИ, bound to the measurement file it rests on."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, Float, ForeignKey, ForeignKeyConstraint, Index, String, Uuid, select, text
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.shared.persistence import Base
from .instrument_concessions import Concession

TABLE = "production_instrument_concessions"
# Frozen in 0227_instrument_concessions (never import app code in a migration — keep both equal).
CHECKS = {
    "ck_instrument_concession_fmax": "fmax_ghz > 0 AND fmax_ghz <= 110",
    "ck_instrument_concession_vswr": "worst_vswr >= 1 AND worst_vswr_ghz >= 0",
    "ck_instrument_concession_loss": "max_loss_db >= 0 AND max_loss_ghz >= 0",
    "ck_instrument_concession_granted_by": "granted_by_name <> ''",
    "ck_instrument_concession_withdrawn": "(withdrawn_at IS NULL AND withdrawn_by IS NULL AND withdrawn_by_name IS NULL) OR "
                                          "(withdrawn_at IS NOT NULL AND withdrawn_by IS NOT NULL AND withdrawn_by_name <> '')",
}
ACTIVE_INDEX = "ux_instrument_concession_active"
OWNER_FK = "fk_instrument_concession_file_owner"


class InstrumentConcessionRow(Base):
    __tablename__ = TABLE
    __table_args__ = (
        *(CheckConstraint(sql, name=name) for name, sql in CHECKS.items()),
        # The file must be this instrument's own (a concession can never point at another СИ's measurement).
        ForeignKeyConstraint(["instrument_id", "file_id"], ["production_instrument_files.instrument_id",
                                                           "production_instrument_files.id"], ondelete="RESTRICT",
                             name=OWNER_FK),
        Index(ACTIVE_INDEX, "instrument_id", unique=True, sqlite_where=text("withdrawn_at IS NULL"),
              postgresql_where=text("withdrawn_at IS NULL")),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    instrument_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("production_instruments.id", ondelete="RESTRICT"),
                                                nullable=False)
    # The measurement record the verdict came from: the card's `.s2p` (and the bench item that recorded it, if any).
    file_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    bench_item_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("production_vna_bench_items.id",
                                                                        ondelete="RESTRICT"))
    fmax_ghz: Mapped[float] = mapped_column(Float, nullable=False)
    worst_vswr: Mapped[float] = mapped_column(Float, nullable=False)
    worst_vswr_ghz: Mapped[float] = mapped_column(Float, nullable=False)
    max_loss_db: Mapped[float] = mapped_column(Float, nullable=False)
    max_loss_ghz: Mapped[float] = mapped_column(Float, nullable=False)
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    granted_by: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    granted_by_name: Mapped[str] = mapped_column(String(200), nullable=False)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    withdrawn_by: Mapped[UUID | None] = mapped_column(Uuid)
    withdrawn_by_name: Mapped[str | None] = mapped_column(String(200))


def domain(row: InstrumentConcessionRow) -> Concession:
    return Concession(row.fmax_ghz, row.worst_vswr, row.worst_vswr_ghz, row.max_loss_db, row.max_loss_ghz,
                      row.granted_at, row.granted_by_name, row.id, row.file_id)


def active_row(session: Session, instrument_id: UUID) -> InstrumentConcessionRow | None:
    return session.scalar(select(InstrumentConcessionRow).where(
        InstrumentConcessionRow.instrument_id == instrument_id, InstrumentConcessionRow.withdrawn_at.is_(None)))


def concession_for(session: Session | None, instrument_id: UUID, file_id: UUID | None) -> Concession | None:
    """The active concession, only while the measurement it rests on is still the card's current one: a newer
    measurement is judged on its own."""
    if session is None or file_id is None:
        return None
    row = active_row(session, instrument_id)
    return domain(row) if row is not None and row.file_id == file_id else None
