"""In what order the two port cables and the two permanent adapters of a VNA stand, as a person said (owner, 25.12.2026; 0278).

One row per VNA; no row — by inventory number, as before. Which cards stand there the registry decides, not this row; the rule
that reads it is `vna_port_adapters` (`cables_in_order`, `adapters_turned`); here is only the storage. The row is the present; who changed it, when, what was
and what is, stays in the journal (`production.vna_port_cables_stated`). Callers own the transaction and the event."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, Uuid, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.shared.clock import shop_day, shop_moment
from app.shared.identity import Actor
from app.shared.persistence import Base
from .application import ConcurrentProductionUpdate
from .vna_port_adapters import StatedPorts

TABLE = "production_vna_port_cables"
SEEN_OLD = "Расстановку кабелей изменили — проверьте схему"
# Frozen in 0278_vna_port_cables; change only through a new migration. Both adapters or none; no card in two places, nor the VNA.
PORT_CHECKS = {
    "ck_vna_port_cables_version": "version >= 1",
    "ck_vna_port_cables_stated": "length(trim(stated_by_name)) > 0",
    "ck_vna_port_cables_cables": "cable1_id <> cable2_id AND cable1_id <> vna_id AND cable2_id <> vna_id",
    "ck_vna_port_cables_adapters": "(adapter1_id IS NULL AND adapter2_id IS NULL) OR (adapter1_id IS NOT NULL AND adapter2_id IS NOT NULL "
                                   "AND adapter1_id <> adapter2_id AND adapter1_id <> vna_id AND adapter2_id <> vna_id "
                                   "AND adapter1_id <> cable1_id AND adapter1_id <> cable2_id "
                                   "AND adapter2_id <> cable1_id AND adapter2_id <> cable2_id)",
}


def _card(nullable: bool = False, **extra):
    return mapped_column(Uuid, ForeignKey("production_instruments.id", ondelete="RESTRICT"), nullable=nullable, **extra)


class VnaPortCablesRow(Base):
    __tablename__ = TABLE
    __table_args__ = tuple(CheckConstraint(sql, name=name) for name, sql in PORT_CHECKS.items())

    vna_id: Mapped[UUID] = _card(primary_key=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    cable1_id: Mapped[UUID] = _card()
    cable2_id: Mapped[UUID] = _card()
    adapter1_id: Mapped[UUID | None] = _card(nullable=True)
    adapter2_id: Mapped[UUID | None] = _card(nullable=True)
    stated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    stated_by: Mapped[UUID] = mapped_column(Uuid, ForeignKey("identity_users.id", ondelete="RESTRICT"), nullable=False)
    stated_by_name: Mapped[str] = mapped_column(String(255), nullable=False)


class PortCablesRepository:
    def __init__(self, session: Session):
        self.session = session

    def row(self, vna_id: UUID) -> VnaPortCablesRow | None:
        """As committed now, not as this unit of work has read it before."""
        return self.session.scalar(select(VnaPortCablesRow).where(VnaPortCablesRow.vna_id == vna_id)
                                   .execution_options(populate_existing=True))

    def stated(self, vna_id: UUID) -> StatedPorts | None:
        row = self.row(vna_id)
        return None if row is None else StatedPorts(
            (row.cable1_id, row.cable2_id), None if row.adapter1_id is None else (row.adapter1_id, row.adapter2_id))

    def version(self, vna_id: UUID) -> int:
        """0 — nothing is stated."""
        row = self.row(vna_id)
        return 0 if row is None else row.version

    def expect(self, vna_id: UUID, version: int, now: datetime) -> None:
        """`version` — of the statement the person had on the screen: another one is there — who said it and when."""
        row = self.row(vna_id)
        if (0 if row is None else row.version) == version:
            return
        if row is None:
            raise ConcurrentProductionUpdate(SEEN_OLD)
        when = shop_moment(row.stated_at)
        day = "" if shop_day(when) == shop_day(now) else f"{when:%d.%m} "
        raise ConcurrentProductionUpdate(f"Расстановку уже изменил {row.stated_by_name} {day}в {when:%H:%M} — проверьте схему")

    def state(self, vna_id: UUID, ports: StatedPorts, version: int, actor: Actor, now: datetime) -> VnaPortCablesRow:
        """`version` — of the row the person had on the screen, 0 — there was none."""
        self.expect(vna_id, version, now)
        row = self.row(vna_id)
        if row is None:
            row = VnaPortCablesRow(vna_id=vna_id)
            self.session.add(row)
        row.version = version + 1
        row.cable1_id, row.cable2_id = ports.cables
        row.adapter1_id, row.adapter2_id = ports.adapters or (None, None)
        row.stated_at, row.stated_by, row.stated_by_name = now, actor.id, actor.name
        self.session.flush()
        return row
