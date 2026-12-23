"""Append-only VNA check journal (form В.1). No update or delete path exists; CHECKs tie each verdict to its numbers. A failed
check that was annulled stays as it was: the annulment is a row of its own (0274)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (Boolean, CheckConstraint, DateTime, Float, ForeignKey, ForeignKeyConstraint, Index, String, Text,
                        Uuid, false, func, select)
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.persistence import Base
from . import vna_control_infrastructure as control   # owns the table `reference_id` points at
from .domain import ProductionValidationError
from .infrastructure import SqlAlchemyInstrumentRepository
from .vna_checks import due_items, KIND_LABELS
from .vna_control_standard import kit_check_problem, REASON_MAX

# Frozen in migrations 0195_vna_check_journal, 0221_vna_calibration_only_check and 0274_vna_control_standard; change only
# through a new one.
VNA_CHECKS = {
    "ck_vna_check_kind": "kind IN ('session','flex','control_standard','kit_standards')",
    "ck_vna_check_source": "length(trim(source)) > 0",
    "ck_vna_check_hash": "length(payload_hash) = 64",
    "ck_vna_check_temperatures": "(vna_temperature_c IS NULL OR vna_temperature_c BETWEEN -40 AND 125) AND "
                                 "(acm_temperature_c IS NULL OR acm_temperature_c BETWEEN -40 AND 125)",
    "ck_vna_check_values": "(confidence_tx_dev_db IS NULL OR confidence_tx_dev_db >= 0) AND "
                           "(confidence_rx_dev_db IS NULL OR confidence_rx_dev_db >= 0) AND "
                           "(load_p1_vswr IS NULL OR load_p1_vswr >= 1) AND (load_p2_vswr IS NULL OR load_p2_vswr >= 1) AND "
                           "(vswr_dev IS NULL OR vswr_dev >= 0) AND (vswr_limit IS NULL OR vswr_limit > 0) AND "
                           "(s21_dev_db IS NULL OR s21_dev_db >= 0) AND (s21_limit_db IS NULL OR s21_limit_db > 0) AND "
                           "(kit_ratio IS NULL OR kit_ratio >= 0)",
    "ck_vna_check_standard": "standard_inventory IS NULL OR length(trim(standard_inventory)) > 0",
    "ck_vna_check_session_only": "kind = 'session' OR (confidence_passed IS NULL AND confidence_tx_dev_db IS NULL)",
    "ck_vna_check_loads": "kind IN ('session','flex') OR (load_p1_vswr IS NULL AND load_p2_vswr IS NULL)",
    "ck_vna_check_session": "kind <> 'session' OR (confidence_passed IS NOT NULL AND confidence_tx_dev_db IS NOT NULL AND "
                            "(NOT confidence_passed OR (confidence_tx_dev_db <= 0.1 AND load_p1_vswr IS NOT NULL AND "
                            "load_p2_vswr IS NOT NULL)) AND passed = (CASE WHEN confidence_passed AND load_p1_vswr <= 1.06 "
                            "AND load_p2_vswr <= 1.06 THEN TRUE ELSE FALSE END)) OR "
                            # 0221: «только калибровка» — confidence and LOAD dropped by the owner (26.11.2026).
                            "(confidence_passed IS NULL AND confidence_tx_dev_db IS NULL AND confidence_rx_dev_db IS NULL "
                            "AND load_p1_vswr IS NULL AND load_p2_vswr IS NULL AND passed = TRUE)",
    "ck_vna_check_flex": "kind <> 'flex' OR (s21_dev_db IS NOT NULL AND vswr_dev IS NOT NULL AND load_p1_vswr IS NOT NULL AND "
                         "load_p2_vswr IS NOT NULL AND passed = (CASE WHEN s21_dev_db <= 0.05 AND load_p1_vswr <= 1.06 AND "
                         "load_p2_vswr <= 1.06 THEN TRUE ELSE FALSE END))",
    "ck_vna_check_control": "kind <> 'control_standard' OR (standard_inventory IS NOT NULL AND vswr_dev IS NOT NULL AND "
                            "vswr_limit IS NOT NULL AND s21_dev_db IS NOT NULL AND s21_limit_db IS NOT NULL AND "
                            "passed = (CASE WHEN vswr_dev <= vswr_limit AND s21_dev_db <= s21_limit_db THEN TRUE ELSE FALSE END))",
    "ck_vna_check_kit": "kind <> 'kit_standards' OR (standard_inventory IS NOT NULL AND kit_ratio IS NOT NULL AND "
                        "passed = (CASE WHEN kit_ratio <= 1 THEN TRUE ELSE FALSE END))",
    # 0274: weekly ⇔ the curve it was compared with. NOT VALID in PostgreSQL: older weekly rows stay without one.
    "ck_vna_check_reference": "(kind = 'control_standard') = (reference_id IS NOT NULL)",
}
# Frozen in 0274_vna_control_standard; change only through a new migration.
ANNULMENT_CHECKS = {
    # The constant half of the composite key to the journal: a weekly or a monthly check, and a failed one.
    "ck_vna_check_annulments_check": "kind IN ('control_standard','kit_standards') AND check_passed = FALSE",
    "ck_vna_check_annulments_annulled": "length(trim(annulled_by_name)) > 0 AND length(trim(reason)) > 0",
}
VALUE_FIELDS = ("confidence_passed", "confidence_tx_dev_db", "confidence_rx_dev_db", "load_p1_vswr", "load_p2_vswr",
                "standard_inventory", "reference", "reference_id", "vswr_dev", "vswr_limit", "s21_dev_db", "s21_limit_db",
                "kit_ratio")
NO_REFERENCE = "Еженедельная проверка не записана: у этого ВАЦ нет контрольного перехода с эталонной кривой"
OLD_REFERENCE = "Еженедельная проверка не записана: эталонную кривую заменили, пока шла проверка, — повторите проверку"


class VnaCheckRow(Base):
    __tablename__ = "production_vna_checks"
    __table_args__ = (
        *(CheckConstraint(sql, name=name) for name, sql in VNA_CHECKS.items()),
        Index("ix_vna_check_instrument_kind", "instrument_id", "kind", "performed_at"),
        # The target of a reference curve's composite keys (0274): this VNA's own check, of its kind, passed.
        Index("uq_vna_check_owner", "instrument_id", "id", "kind", "passed", unique=True),
        # The curve is this VNA's own. `use_alter`: a curve points back at the journal (its kit check and calibration).
        ForeignKeyConstraint(["reference_id", "instrument_id"],
                             ["production_vna_reference_curves.id", "production_vna_reference_curves.vna_id"],
                             ondelete="RESTRICT", name="fk_vna_check_reference", use_alter=True),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    instrument_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("production_instruments.id", ondelete="RESTRICT"), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    performed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    operator: Mapped[str] = mapped_column(String(200), nullable=False)
    actor: Mapped[str] = mapped_column(String(300), nullable=False)
    calibration_id: Mapped[str] = mapped_column(String(64), nullable=False)
    acm_serial: Mapped[str] = mapped_column(String(128), nullable=False)
    profile: Mapped[str] = mapped_column(String(300), nullable=False)
    vna_temperature_c: Mapped[float | None] = mapped_column(Float, nullable=True)
    acm_temperature_c: Mapped[float | None] = mapped_column(Float, nullable=True)
    confidence_passed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    confidence_tx_dev_db: Mapped[float | None] = mapped_column(Float, nullable=True)
    confidence_rx_dev_db: Mapped[float | None] = mapped_column(Float, nullable=True)
    load_p1_vswr: Mapped[float | None] = mapped_column(Float, nullable=True)
    load_p2_vswr: Mapped[float | None] = mapped_column(Float, nullable=True)
    standard_inventory: Mapped[str | None] = mapped_column(String(100), nullable=True)
    reference: Mapped[str] = mapped_column(String(300), nullable=False)
    vswr_dev: Mapped[float | None] = mapped_column(Float, nullable=True)
    vswr_limit: Mapped[float | None] = mapped_column(Float, nullable=True)
    s21_dev_db: Mapped[float | None] = mapped_column(Float, nullable=True)
    s21_limit_db: Mapped[float | None] = mapped_column(Float, nullable=True)
    kit_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False)
    reference_id: Mapped[UUID | None] = mapped_column(Uuid)


class VnaCheckAnnulmentRow(Base):
    """A failed weekly or monthly check that no longer stops its VNA: who decided so, when and why. One row a check (the key), never
    changed or deleted (0274: triggers). The table does not know who may decide — the command asks it (C4: a superadministrator)."""

    __tablename__ = "production_vna_check_annulments"
    __table_args__ = (
        *(CheckConstraint(sql, name=name) for name, sql in ANNULMENT_CHECKS.items()),
        ForeignKeyConstraint(["instrument_id", "check_id", "kind", "check_passed"],
                             [f"production_vna_checks.{key}" for key in ("instrument_id", "id", "kind", "passed")],
                             ondelete="RESTRICT", name="fk_vna_check_annulments_check"),
    )
    check_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    instrument_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    check_passed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    annulled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    annulled_by: Mapped[UUID] = mapped_column(Uuid, ForeignKey("identity_users.id", ondelete="RESTRICT"), nullable=False)
    annulled_by_name: Mapped[str] = mapped_column(String(255), nullable=False)
    reason: Mapped[str] = mapped_column(String(REASON_MAX), nullable=False)


def record_result(row: VnaCheckRow) -> dict:
    return {"id": str(row.id), "kind": row.kind, "kind_label": KIND_LABELS[row.kind], "passed": row.passed,
            "performed_at": row.performed_at, "recorded_at": row.recorded_at, "source": row.source, "operator": row.operator,
            "actor": row.actor, "calibration_id": row.calibration_id, "acm_serial": row.acm_serial, "profile": row.profile,
            "vna_temperature_c": row.vna_temperature_c, "acm_temperature_c": row.acm_temperature_c,
            **{name: getattr(row, name) for name in VALUE_FIELDS}, "note": row.note}


class VnaCheckRepository:
    def __init__(self, session):
        self.session = session

    def by_source(self, source: str) -> VnaCheckRow | None:
        return self.session.scalar(select(VnaCheckRow).where(VnaCheckRow.source == source))

    def calibration_profile(self, check_id: str) -> str:
        """The sweep profile text of a passed calibration row («…, 1601 т., ПЧ 1000 Гц, -5 дБм»); "" when unknown."""
        try:
            key = UUID(check_id)
        except (TypeError, ValueError):
            return ""
        row = self.session.get(VnaCheckRow, key)
        return row.profile if row is not None and row.kind == "session" and row.passed else ""

    def add(self, row: VnaCheckRow) -> VnaCheckRow:
        if row.kind == "control_standard":
            self._refuse_old_curve(row)
        self.session.add(row)
        self.session.flush()
        return row

    def _refuse_old_curve(self, row: VnaCheckRow) -> None:
        """A new weekly row names the curve in force of its own VNA. The keys hold that it names one, and of this VNA; they
        cannot hold «in force»: the row stays in the journal after its curve gives way, and rightly so. It is asked here,
        under the lock that every change of a curve takes."""
        if row.reference_id is None:
            raise ProductionValidationError(NO_REFERENCE)
        SqlAlchemyInstrumentRepository(self.session).lock_tree()
        curve = control.VnaReferenceCurveRow
        if self.session.scalar(select(curve.id).where(curve.id == row.reference_id, curve.vna_id == row.instrument_id,
                                                      curve.in_force.is_(True))) is None:
            raise ProductionValidationError(OLD_REFERENCE)

    def has_records(self, instrument_id: UUID) -> bool:
        return self.session.scalar(select(VnaCheckRow.id).where(VnaCheckRow.instrument_id == instrument_id).limit(1)) is not None

    def due(self, instrument_id: UUID, now: datetime) -> list[dict]:
        """The weekly and the monthly check of the VNA now. The last one decides, and an annulled failure does not count: the check
        before it speaks again — and stops the VNA if it failed too."""
        row, annulled = VnaCheckRow, VnaCheckAnnulmentRow
        counts = ~select(annulled.check_id).where(annulled.check_id == row.id).exists()
        latest = {}
        for kind in ("control_standard", "kit_standards"):
            last = self.session.execute(select(row.performed_at, row.passed).where(
                row.instrument_id == instrument_id, row.kind == kind, counts)
                .order_by(row.performed_at.desc(), row.recorded_at.desc()).limit(1)).first()
            if last is None:
                continue
            last_pass = self.session.scalar(select(func.max(row.performed_at)).where(
                row.instrument_id == instrument_id, row.kind == kind, row.passed.is_(True)))
            latest[kind] = (last.performed_at, bool(last.passed), last_pass)
        return due_items(latest, now)

    def reference_basis(self, instrument_id: UUID, now: datetime) -> tuple[VnaCheckRow | None, str]:
        """The VNA's last monthly kit check and why it allows no new reference curve now ('' — it does). An annulled failure counts
        here as any other: it stops nothing any more, but the VNA is not proven by it."""
        row = VnaCheckRow

        def last(kind: str) -> VnaCheckRow | None:
            return self.session.scalar(select(row).where(row.instrument_id == instrument_id, row.kind == kind)
                                       .order_by(row.performed_at.desc(), row.recorded_at.desc()).limit(1))
        kit, weekly = last("kit_standards"), last("control_standard")
        return kit, kit_check_problem(kit and (kit.performed_at, kit.passed),
                                      weekly and (weekly.performed_at, weekly.passed), now)

    def journal(self, instrument_id: UUID, limit: int = 200) -> list[dict]:
        row = VnaCheckRow
        rows = self.session.scalars(select(row).where(row.instrument_id == instrument_id)
                                    .order_by(row.performed_at.desc(), row.recorded_at.desc()).limit(limit))
        return [record_result(item) for item in rows]
