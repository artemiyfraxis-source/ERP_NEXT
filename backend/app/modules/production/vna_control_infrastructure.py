"""Storage of the VNA's control adapter and its reference curves (0270); callers own the transaction and the audit event.

Both writers take the instrument tree lock first, as every write about an instrument does: the second of two people waits,
then sees what the first one did."""

from collections.abc import Sequence
from datetime import datetime
import hashlib
from uuid import UUID, uuid4

from sqlalchemy import (Boolean, CheckConstraint, DateTime, Float, ForeignKey, ForeignKeyConstraint, Index, Integer, String,
                        UniqueConstraint, Uuid, select, text, true)
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.shared.identity import Actor
from app.shared.persistence import Base
from . import vna_check_infrastructure as journal   # a curve rests on its rows; it imports this module for `reference_id`
from . import vna_session_infrastructure as _sessions  # noqa: F401 — owns the table `session_id` points at
from .application import ConcurrentProductionUpdate
from .domain import ProductionValidationError
from .infrastructure import ProductionInstrumentFileRow, ProductionInstrumentRow, SqlAlchemyInstrumentRepository
from .mating_infrastructure import MatingRepository
from .rf_infrastructure import RfRepository
from .rf_interfaces import RfDetails
from .vna_checks import ControlStandard, journal_number
from .vna_control_standard import FIRST_CURVE, REASON_MAX, STAND_USES, Plane, eligibility_problems, is_control_shape

STANDARDS, CURVES = "production_vna_control_standards", "production_vna_reference_curves"
APPOINTED, IN_FORCE = "retired_at IS NULL", "superseded_at IS NULL"
CHANGED = "Контрольный переход изменён другим пользователем — обновите экран"
# Frozen in 0270_vna_control_standard; change only through a new migration. Every «all or none» names each column with
# IS NOT NULL: a CHECK that comes out NULL would let the half-filled row in.
STANDARD_CHECKS = {
    "ck_vna_control_standards_version": "version >= 1",
    "ck_vna_control_standards_use": "stand_use IN (" + ",".join(repr(use) for use in STAND_USES) + ")",
    "ck_vna_control_standards_pair": "vna_id <> adapter_id",
    "ck_vna_control_standards_appointed": "length(trim(appointed_by_name)) > 0 AND length(trim(reason)) > 0",
    "ck_vna_control_standards_retired": "(retired_at IS NULL AND retired_by IS NULL AND retired_by_name IS NULL AND "
                                        "retired_reason IS NULL) OR (retired_at IS NOT NULL AND retired_by IS NOT NULL AND "
                                        "retired_by_name IS NOT NULL AND length(trim(retired_by_name)) > 0 AND "
                                        "retired_reason IS NOT NULL AND length(trim(retired_reason)) > 0)",
}
CURVE_CHECKS = {
    "ck_vna_reference_curves_hash": "length(file_sha256) = 64",
    # The constant half of the composite keys to the journal: a monthly kit check, an ACM calibration, both passed.
    "ck_vna_reference_curves_checks": "kit_check_kind = 'kit_standards' AND calibration_check_kind = 'session' AND "
                                      "checks_passed = TRUE",
    "ck_vna_reference_curves_ports": "length(trim(port1_connector)) > 0 AND length(trim(port2_connector)) > 0 AND "
                                     "port1_card_id <> port2_card_id AND port1_card_id <> adapter_id AND "
                                     "port2_card_id <> adapter_id",
    # The upper bound also keeps NaN out: PostgreSQL holds it greater than any number, so «deviation <= NaN» is true.
    "ck_vna_reference_curves_agreement": "vswr_dev >= 0 AND vswr_dev <= vswr_limit AND vswr_limit > 0 AND "
                                         "vswr_limit <= 1000 AND s21_dev_db >= 0 AND s21_dev_db <= s21_limit_db AND "
                                         "s21_limit_db > 0 AND s21_limit_db <= 1000",
    "ck_vna_reference_curves_taken": "length(trim(taken_by_name)) > 0 AND length(trim(reason)) > 0",
    "ck_vna_reference_curves_superseded": "(superseded_at IS NULL AND superseded_by IS NULL AND superseded_by_name IS NULL) "
                                          "OR (superseded_at IS NOT NULL AND superseded_by IS NOT NULL AND "
                                          "superseded_by_name IS NOT NULL AND length(trim(superseded_by_name)) > 0)",
}


def _in_force_index(name: str, column: str, where: str) -> Index:
    return Index(name, column, unique=True, sqlite_where=text(where), postgresql_where=text(where))


class VnaControlStandardRow(Base):
    """An appointment: this adapter checks this VNA. Closed by the next one, never deleted."""

    __tablename__ = STANDARDS
    __table_args__ = (
        *(CheckConstraint(sql, name=name) for name, sql in STANDARD_CHECKS.items()),
        UniqueConstraint("id", "vna_id", "adapter_id", name="uq_vna_control_standards_owner"),   # a curve's FK target
        _in_force_index("uq_vna_control_standards_vna_active", "vna_id", APPOINTED),
        _in_force_index("uq_vna_control_standards_adapter_active", "adapter_id", APPOINTED),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    vna_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("production_instruments.id", ondelete="RESTRICT"), nullable=False)
    adapter_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("production_instruments.id", ondelete="RESTRICT"),
                                             nullable=False)
    stand_use: Mapped[str] = mapped_column(String(16), nullable=False)
    appointed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    appointed_by: Mapped[UUID] = mapped_column(Uuid, ForeignKey("identity_users.id", ondelete="RESTRICT"), nullable=False)
    appointed_by_name: Mapped[str] = mapped_column(String(255), nullable=False)
    reason: Mapped[str] = mapped_column(String(REASON_MAX), nullable=False)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retired_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("identity_users.id", ondelete="RESTRICT"))
    retired_by_name: Mapped[str | None] = mapped_column(String(255))
    retired_reason: Mapped[str | None] = mapped_column(String(REASON_MAX))


class VnaReferenceCurveRow(Base):
    """What the weekly check compares with. The composite keys make a foreign or unproven curve impossible: the file is of
    the appointed adapter's card, the kit check and the calibration are this VNA's own, of their kind and passed."""

    __tablename__ = CURVES
    __table_args__ = (
        *(CheckConstraint(sql, name=name) for name, sql in CURVE_CHECKS.items()),
        ForeignKeyConstraint(["standard_id", "vna_id", "adapter_id"],
                             [f"{STANDARDS}.id", f"{STANDARDS}.vna_id", f"{STANDARDS}.adapter_id"],
                             ondelete="RESTRICT", name="fk_vna_reference_curves_standard"),
        ForeignKeyConstraint(["adapter_id", "file_id"],
                             ["production_instrument_files.instrument_id", "production_instrument_files.id"],
                             ondelete="RESTRICT", name="fk_vna_reference_curves_file"),
        *(ForeignKeyConstraint(["vna_id", f"{check}_id", f"{check}_kind", "checks_passed"],
                               [f"production_vna_checks.{key}" for key in ("instrument_id", "id", "kind", "passed")],
                               ondelete="RESTRICT", name=f"fk_vna_reference_curves_{check}")
          for check in ("kit_check", "calibration_check")),
        UniqueConstraint("id", "vna_id", name="uq_vna_reference_curves_owner"),   # the FK target of a weekly journal row
        _in_force_index("uq_vna_reference_curves_active", "standard_id", IN_FORCE),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    standard_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    vna_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    adapter_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    file_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    port1_connector: Mapped[str] = mapped_column(String(64), nullable=False)   # RfInterface.label of the plane
    port1_card_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("production_instruments.id", ondelete="RESTRICT"),
                                                nullable=False)
    port2_connector: Mapped[str] = mapped_column(String(64), nullable=False)
    port2_card_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("production_instruments.id", ondelete="RESTRICT"),
                                                nullable=False)
    session_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("production_vna_sessions.id", ondelete="RESTRICT"),
                                             nullable=False)
    calibration_check_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    calibration_check_kind: Mapped[str] = mapped_column(String(20), nullable=False, server_default="session")
    kit_check_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    kit_check_kind: Mapped[str] = mapped_column(String(20), nullable=False, server_default="kit_standards")
    checks_passed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=true())
    # Connection 2 against connection 1, within U (СТО 4.1): the worst point of each value and its limit there.
    vswr_dev: Mapped[float] = mapped_column(Float, nullable=False)
    vswr_limit: Mapped[float] = mapped_column(Float, nullable=False)
    s21_dev_db: Mapped[float] = mapped_column(Float, nullable=False)
    s21_limit_db: Mapped[float] = mapped_column(Float, nullable=False)
    reason: Mapped[str] = mapped_column(String(REASON_MAX), nullable=False)
    taken_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    taken_by: Mapped[UUID] = mapped_column(Uuid, ForeignKey("identity_users.id", ondelete="RESTRICT"), nullable=False)
    taken_by_name: Mapped[str] = mapped_column(String(255), nullable=False)
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    superseded_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("identity_users.id", ondelete="RESTRICT"))
    superseded_by_name: Mapped[str | None] = mapped_column(String(255))


def _reason(value: str) -> str:
    value = value.strip()
    if not 1 <= len(value) <= REASON_MAX:
        raise ProductionValidationError(f"Укажите причину — до {REASON_MAX} знаков")
    return value


class VnaControlRepository:
    def __init__(self, session: Session):
        self.session = session

    def _lock(self) -> None:
        SqlAlchemyInstrumentRepository(self.session).lock_tree()

    def _appointment(self, match) -> VnaControlStandardRow | None:
        row = VnaControlStandardRow
        return self.session.scalar(select(row).where(match, row.retired_at.is_(None))
                                   .execution_options(populate_existing=True))

    def active(self, vna_id: UUID) -> VnaControlStandardRow | None:
        return self._appointment(VnaControlStandardRow.vna_id == vna_id)

    def by_adapter(self, adapter_id: UUID) -> VnaControlStandardRow | None:
        return self._appointment(VnaControlStandardRow.adapter_id == adapter_id)

    def reference(self, standard_id: UUID) -> VnaReferenceCurveRow | None:
        """The curve in force of an appointment."""
        row = VnaReferenceCurveRow
        return self.session.scalar(select(row).where(row.standard_id == standard_id, row.superseded_at.is_(None))
                                   .execution_options(populate_existing=True))

    def candidates(self, vna_id: UUID) -> list[tuple[ProductionInstrumentRow, tuple[str, ...]]]:
        """Every 3,5 мм розетка – розетка adapter of the registry and why it may not be appointed; () — it may."""
        details = {key: rf for key, rf in RfRepository(self.session).list().items() if is_control_shape(rf)}
        cards = self.session.scalars(select(ProductionInstrumentRow).where(ProductionInstrumentRow.id.in_(list(details)))
                                     .order_by(ProductionInstrumentRow.inventory_number)).all()
        return [(card, self._problems(card, details[card.id], vna_id)) for card in cards]

    def _problems(self, card: ProductionInstrumentRow, rf: RfDetails, vna_id: UUID) -> tuple[str, ...]:
        matings = MatingRepository(self.session).snapshot(card.id)
        problems = eligibility_problems(rf, quantity=card.quantity, serial_number=card.serial_number, status=card.status,
                                        used=max(end["total"] for end in matings["ends"]), resource=matings["resource"])
        taken = self.by_adapter(card.id)
        if taken is not None and taken.vna_id != vna_id:
            other = self.session.get(ProductionInstrumentRow, taken.vna_id)
            problems += (f"уже контрольный переход ВАЦ {other.inventory_number}",)
        return problems

    def appoint(self, vna_id: UUID, adapter_id: UUID, *, stand_use: str, reason: str, actor: Actor, now: datetime,
                current: tuple[UUID, int] | None) -> VnaControlStandardRow:
        """Appoint the adapter in place of the appointment the person saw: `current` — its (id, version), None — none yet.

        Another adapter closes the old appointment together with its curve. The same adapter with another use keeps its
        appointment and curve — nothing physical changed (`reason` is then for the caller's audit event). Nothing to change
        — nothing is written."""
        self._lock()
        active = self.active(vna_id)
        if (None if active is None else (active.id, active.version)) != current:
            raise ConcurrentProductionUpdate(CHANGED)
        if stand_use not in STAND_USES:
            raise ProductionValidationError("Укажите, стоит ли контрольный переход ещё и на стенде")
        if active is not None and (active.adapter_id, active.stand_use) == (adapter_id, stand_use):
            return active
        reason = _reason(reason)
        card = self.session.get(ProductionInstrumentRow, adapter_id)
        if card is None:
            raise KeyError("СИ не найдено")
        if problems := self._problems(card, RfRepository(self.session).get(card.id), vna_id):
            raise ProductionValidationError(f"{card.inventory_number} нельзя назначить контрольным переходом: "
                                            + "; ".join(problems))
        if active is not None and active.adapter_id == adapter_id:
            active.stand_use, active.version = stand_use, active.version + 1
            self.session.flush()
            return active
        if active is not None:
            self._supersede(active.id, actor, now)
            active.retired_at, active.retired_by, active.retired_by_name = now, actor.id, actor.name
            active.retired_reason, active.version = reason, active.version + 1
            self.session.flush()   # one appointment in force: the old one is closed before the new row goes in
        row = VnaControlStandardRow(id=uuid4(), version=1, vna_id=vna_id, adapter_id=adapter_id, stand_use=stand_use,
                                    appointed_at=now, appointed_by=actor.id, appointed_by_name=actor.name, reason=reason)
        self.session.add(row)
        self.session.flush()
        return row

    def _supersede(self, standard_id: UUID, actor: Actor, now: datetime) -> None:
        curve = self.reference(standard_id)
        if curve is not None:
            curve.superseded_at, curve.superseded_by, curve.superseded_by_name = now, actor.id, actor.name
            self.session.flush()

    def take_reference(self, standard_id: UUID, *, file_id: UUID, ports: Sequence[Plane], session_id: UUID,
                       calibration_check_id: UUID, agreement: ControlStandard, reason: str, actor: Actor,
                       now: datetime) -> VnaReferenceCurveRow:
        """«Снять эталонную кривую» — the only way a curve appears or gives way to another one. `file_id` — the mean of two
        connections, already on the adapter's card; `agreement` — connection 2 against connection 1; `ports` — the planes of
        ports 1 and 2. A curve that replaces another one needs its reason. Any refusal leaves the old curve in force."""
        self._lock()
        standard = self._appointment(VnaControlStandardRow.id == standard_id)
        if standard is None:
            raise ProductionValidationError("Контрольный переход заменён, пока снимали кривую, — начните съёмку заново")
        kit, problem = journal.VnaCheckRepository(self.session).reference_basis(standard.vna_id, now)
        if problem:
            raise ProductionValidationError(f"Эталонную кривую снять нельзя: {problem}")
        if not agreement.passed:
            raise ProductionValidationError("Подключения 1 и 2 расходятся больше погрешности ВАЦ — эталонная кривая не записана")
        file = self.session.get(ProductionInstrumentFileRow, file_id)
        if file is None or file.instrument_id != standard.adapter_id:
            raise ProductionValidationError("Файл эталонной кривой — не из карточки контрольного перехода")
        first = self.session.scalar(select(VnaReferenceCurveRow.id).where(
            VnaReferenceCurveRow.standard_id == standard.id).limit(1)) is None
        reason = _reason(reason.strip() or (FIRST_CURVE if first else ""))
        self._supersede(standard.id, actor, now)
        port1, port2 = ports
        row = VnaReferenceCurveRow(
            id=uuid4(), standard_id=standard.id, vna_id=standard.vna_id, adapter_id=standard.adapter_id, file_id=file.id,
            file_sha256=hashlib.sha256(file.content).hexdigest(), port1_connector=port1.connector,
            port1_card_id=port1.card_id, port2_connector=port2.connector, port2_card_id=port2.card_id,
            session_id=session_id, calibration_check_id=calibration_check_id, kit_check_id=kit.id,
            **{name: journal_number(getattr(agreement, name)) for name in ("vswr_dev", "vswr_limit", "s21_dev_db",
                                                                           "s21_limit_db")},
            reason=reason, taken_at=now, taken_by=actor.id, taken_by_name=actor.name)
        self.session.add(row)
        self.session.flush()
        return row
