"""Storage of the VNA's control adapter, of how it is used and of its reference curves (0274); callers own the transaction and
the audit event.

The keys hold every state that must never exist, whoever writes. The writers also take the instrument tree lock first, as
every write about an instrument does: the second of two people waits, then sees what the first one did and gets a sentence
instead of a broken key."""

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
from .application import ConcurrentProductionUpdate
from .domain import ProductionValidationError
from .infrastructure import ProductionInstrumentFileRow, ProductionInstrumentRow, SqlAlchemyInstrumentRepository
from .mating_infrastructure import MatingRepository
from .rf_infrastructure import RfRepository
from .rf_interfaces import RfDetails
from .vna_checks import ControlStandard, journal_number
from .vna_control_standard import (FIRST_CURVE, OTHER_SESSION, REASON_MAX, STAND_USES, VNA_APP, Plane,
                                   eligibility_problems, is_control_shape)
from .vna_session_infrastructure import VnaCommandRow, VnaSessionRow

STANDARDS, USES, CURVES = ("production_vna_control_standards", "production_vna_control_uses",
                           "production_vna_reference_curves")
APPOINTED, IN_FORCE = "retired_at IS NULL", "superseded_at IS NULL"
CHANGED = "Контрольный переход изменён другим пользователем — обновите экран"
_USE = "stand_use IN (" + ",".join(repr(use) for use in STAND_USES) + ")"
# Frozen in 0274_vna_control_standard; change only through a new migration. Every «all or none» names each column with
# IS NOT NULL: a CHECK that comes out NULL would let the half-filled row in. `in_force` is TRUE until the row is closed and
# NULL after: a key with a NULL in it is not checked, so only a curve in force must find its appointment in force.
STANDARD_CHECKS = {
    "ck_vna_control_standards_version": "version >= 1",
    "ck_vna_control_standards_use": _USE,
    "ck_vna_control_standards_pair": "vna_id <> adapter_id",
    "ck_vna_control_standards_vna": f"(in_force IS NOT NULL AND vna_app IS NOT NULL AND vna_app = '{VNA_APP}') OR "
                                    "(in_force IS NULL AND vna_app IS NULL)",
    "ck_vna_control_standards_appointed": "length(trim(appointed_by_name)) > 0 AND length(trim(reason)) > 0",
    "ck_vna_control_standards_retired": "(in_force IS NOT NULL AND in_force = TRUE AND retired_at IS NULL AND "
                                        "retired_by IS NULL AND retired_by_name IS NULL AND retired_reason IS NULL) OR "
                                        "(in_force IS NULL AND retired_at IS NOT NULL AND retired_by IS NOT NULL AND "
                                        "retired_by_name IS NOT NULL AND length(trim(retired_by_name)) > 0 AND "
                                        "retired_reason IS NOT NULL AND length(trim(retired_reason)) > 0)",
}
USE_CHECKS = {
    "ck_vna_control_uses_version": "version >= 1",
    "ck_vna_control_uses_use": _USE,
    "ck_vna_control_uses_set": "length(trim(set_by_name)) > 0 AND length(trim(reason)) > 0",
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
    "ck_vna_reference_curves_superseded": "(in_force IS NOT NULL AND in_force = TRUE AND superseded_at IS NULL AND "
                                          "superseded_by IS NULL AND superseded_by_name IS NULL) OR (in_force IS NULL AND "
                                          "superseded_at IS NOT NULL AND superseded_by IS NOT NULL AND "
                                          "superseded_by_name IS NOT NULL AND length(trim(superseded_by_name)) > 0)",
}


def _in_force_index(name: str, column: str, where: str) -> Index:
    return Index(name, column, unique=True, sqlite_where=text(where), postgresql_where=text(where))


class VnaControlStandardRow(Base):
    """An appointment: this adapter checks this VNA. Closed by the next one, never deleted or rewritten (0274: triggers).
    `version` counts the decisions about its use (`VnaControlUseRow`); `stand_use` is the last of them."""

    __tablename__ = STANDARDS
    __table_args__ = (
        *(CheckConstraint(sql, name=name) for name, sql in STANDARD_CHECKS.items()),
        # The targets of a curve's keys: any curve is of the appointed pair, a curve in force of an appointment in force.
        UniqueConstraint("id", "vna_id", "adapter_id", name="uq_vna_control_standards_owner"),
        UniqueConstraint("id", "in_force", name="uq_vna_control_standards_in_force"),
        # The card is a VNA, as long as the appointment is in force: `vna_app` is the card's own (NULL after — not checked).
        ForeignKeyConstraint(["vna_id", "vna_app"], ["production_instruments.id", "production_instruments.vna_app"],
                             ondelete="RESTRICT", name="fk_vna_control_standards_vna"),
        # The use cannot change without the row that says who changed it and why. The two point at each other: checked at COMMIT.
        ForeignKeyConstraint(["id", "version", "stand_use"], [f"{USES}.standard_id", f"{USES}.version", f"{USES}.stand_use"],
                             name="fk_vna_control_standards_use", deferrable=True, initially="DEFERRED", use_alter=True),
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
    in_force: Mapped[bool | None] = mapped_column(Boolean, server_default=true())
    vna_app: Mapped[str | None] = mapped_column(String(16), server_default=VNA_APP)


class VnaControlUseRow(Base):
    """How an appointed adapter is used, one row per decision: who, when and why. A row never changes and never comes before
    the decision itself (0274: triggers)."""

    __tablename__ = USES
    __table_args__ = (
        *(CheckConstraint(sql, name=name) for name, sql in USE_CHECKS.items()),
        UniqueConstraint("standard_id", "version", "stand_use", name="uq_vna_control_uses_current"),
    )
    standard_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey(f"{STANDARDS}.id", ondelete="RESTRICT"), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    stand_use: Mapped[str] = mapped_column(String(16), nullable=False)
    set_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    set_by: Mapped[UUID] = mapped_column(Uuid, ForeignKey("identity_users.id", ondelete="RESTRICT"), nullable=False)
    set_by_name: Mapped[str] = mapped_column(String(255), nullable=False)
    reason: Mapped[str] = mapped_column(String(REASON_MAX), nullable=False)


class VnaReferenceCurveRow(Base):
    """What the weekly check compares with. The composite keys make a foreign or unproven curve impossible: the file is of
    the appointed adapter's card; the session, the kit check and the calibration are this VNA's own, the checks of their kind
    and passed; a curve in force is of an appointment in force. A curve only gives way to the next one, nothing else in its
    row changes (0274: triggers)."""

    __tablename__ = CURVES
    __table_args__ = (
        *(CheckConstraint(sql, name=name) for name, sql in CURVE_CHECKS.items()),
        ForeignKeyConstraint(["standard_id", "vna_id", "adapter_id"],
                             [f"{STANDARDS}.id", f"{STANDARDS}.vna_id", f"{STANDARDS}.adapter_id"],
                             ondelete="RESTRICT", name="fk_vna_reference_curves_standard"),
        ForeignKeyConstraint(["standard_id", "in_force"], [f"{STANDARDS}.id", f"{STANDARDS}.in_force"], ondelete="RESTRICT",
                             name="fk_vna_reference_curves_in_force"),
        ForeignKeyConstraint(["session_id", "vna_id"],
                             ["production_vna_sessions.id", "production_vna_sessions.instrument_id"],
                             ondelete="RESTRICT", name="fk_vna_reference_curves_session"),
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
    session_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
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
    in_force: Mapped[bool | None] = mapped_column(Boolean, server_default=true())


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
        return self._judged(vna_id, cards, details)

    def problems(self, standard: VnaControlStandardRow) -> tuple[str, ...]:
        """Why the appointed adapter may not check its VNA now: its card has changed since, or its resource is used up. The
        appointment stands all the same — another one closes it."""
        card = self.session.get(ProductionInstrumentRow, standard.adapter_id)
        (_, problems), = self._judged(standard.vna_id, [card], {card.id: RfRepository(self.session).get(card.id)})
        return problems

    def closed(self, vna_id: UUID) -> tuple[list[VnaControlStandardRow], list[VnaReferenceCurveRow]]:
        """What this VNA was checked with before: its appointments and its curves that gave way, the latest first."""
        standard, curve = VnaControlStandardRow, VnaReferenceCurveRow
        return (list(self.session.scalars(select(standard).where(standard.vna_id == vna_id, standard.retired_at.is_not(None))
                                          .order_by(standard.retired_at.desc()))),
                list(self.session.scalars(select(curve).where(curve.vna_id == vna_id, curve.superseded_at.is_not(None))
                                          .order_by(curve.superseded_at.desc()))))

    def calibration_problem(self, session_id: UUID, check_id: UUID | None) -> str:
        """Why no curve may be taken under this calibration in this session; '' — it may. 14.3.2 wants one made in the same
        session: the journal names the command of a calibration, and a command is of one session. So a calibration kept from
        another session is not this one's, and one that was replaced afterwards still is."""
        check = self.session.get(journal.VnaCheckRow, check_id) if check_id is not None else None
        try:
            command = UUID(check.source.removeprefix(journal.BENCH_SOURCE)) if check is not None else None
        except ValueError:   # written by the program, not by the bench
            command = None
        made = self.session.get(VnaCommandRow, command) if command is not None else None
        return "" if made is not None and made.session_id == session_id else OTHER_SESSION

    def _judged(self, vna_id: UUID, cards: Sequence[ProductionInstrumentRow],
                details: dict[UUID, RfDetails]) -> list[tuple[ProductionInstrumentRow, tuple[str, ...]]]:
        usage = MatingRepository(self.session).usage([card.id for card in cards], {card.id: card for card in cards}, details)
        judged = []
        for card in cards:
            used, resource = usage[card.id]
            problems = eligibility_problems(details[card.id], quantity=card.quantity, serial_number=card.serial_number,
                                            status=card.status, used=used, resource=resource)
            taken = self.by_adapter(card.id)
            if taken is not None and taken.vna_id != vna_id:
                other = self.session.get(ProductionInstrumentRow, taken.vna_id)
                problems += (f"уже контрольный переход ВАЦ {other.inventory_number}",)
            judged.append((card, problems))
        return judged

    def appoint(self, vna_id: UUID, adapter_id: UUID, *, stand_use: str, reason: str, actor: Actor, now: datetime,
                current: tuple[UUID, int] | None) -> VnaControlStandardRow:
        """Appoint the adapter in place of the appointment the person saw: `current` — its (id, version), None — none yet.

        Another adapter closes the old appointment together with its curve. The same adapter with another use keeps its
        appointment and curve — nothing physical changed — and adds the decision to its history. Nothing to change —
        nothing is written."""
        self._lock()
        active = self.active(vna_id)
        if (None if active is None else (active.id, active.version)) != current:
            raise ConcurrentProductionUpdate(CHANGED)
        vna = self.session.get(ProductionInstrumentRow, vna_id)
        if vna is None:
            raise KeyError("ВАЦ не найден")
        if vna.vna_app != VNA_APP:
            raise ProductionValidationError(f"{vna.inventory_number}: контрольный переход назначают только ВАЦ с программой "
                                            f"{VNA_APP} — поле «Программа ВАЦ» его карточки")
        if stand_use not in STAND_USES:
            raise ProductionValidationError("Укажите, стоит ли контрольный переход ещё и на стенде")
        if active is not None and (active.adapter_id, active.stand_use) == (adapter_id, stand_use):
            return active
        reason = _reason(reason)
        card = self.session.get(ProductionInstrumentRow, adapter_id)
        if card is None:
            raise KeyError("СИ не найдено")
        (_, problems), = self._judged(vna_id, [card], {card.id: RfRepository(self.session).get(card.id)})
        if problems:
            raise ProductionValidationError(f"{card.inventory_number} нельзя назначить контрольным переходом: "
                                            + "; ".join(problems))
        if active is not None and active.adapter_id == adapter_id:
            active.stand_use, active.version = stand_use, active.version + 1
            return self._decided(active, reason, actor, now)
        if active is not None:
            self._supersede(active.id, actor, now)
            active.retired_at, active.retired_by, active.retired_by_name = now, actor.id, actor.name
            active.retired_reason, active.in_force, active.vna_app = reason, None, None
            self.session.flush()   # one appointment in force: the old one is closed before the new row goes in
        row = VnaControlStandardRow(id=uuid4(), version=1, vna_id=vna_id, adapter_id=adapter_id, stand_use=stand_use,
                                    appointed_at=now, appointed_by=actor.id, appointed_by_name=actor.name, reason=reason)
        self.session.add(row)
        return self._decided(row, reason, actor, now)

    def _decided(self, standard: VnaControlStandardRow, reason: str, actor: Actor,
                 now: datetime) -> VnaControlStandardRow:
        """The appointment as it is now, with the row of the history that explains it."""
        self.session.flush()
        self.session.add(VnaControlUseRow(standard_id=standard.id, version=standard.version, stand_use=standard.stand_use,
                                          set_at=now, set_by=actor.id, set_by_name=actor.name, reason=reason))
        self.session.flush()
        return standard

    def _supersede(self, standard_id: UUID, actor: Actor, now: datetime) -> None:
        curve = self.reference(standard_id)
        if curve is not None:
            curve.superseded_at, curve.superseded_by, curve.superseded_by_name = now, actor.id, actor.name
            curve.in_force = None
            self.session.flush()

    def take_reference(self, standard_id: UUID, *, file_id: UUID, ports: Sequence[Plane], session_id: UUID,
                       calibration_check_id: UUID, measured_at: datetime, agreement: ControlStandard, reason: str,
                       actor: Actor, now: datetime) -> VnaReferenceCurveRow:
        """The only way a curve comes into force or gives way to another one. `file_id` — the mean of two connections, already on
        the adapter's card; `calibration_check_id` — the calibration they were swept under, `measured_at` — when the first was
        made; `agreement` — connection 2 against connection 1; `ports` — the planes of ports 1 and 2 then. A curve that replaces
        another one needs its reason. Any refusal leaves the old curve in force. The session may be over by now, or calibrated
        again: nothing of that changes what was measured in it."""
        self._lock()
        bench = self.session.get(VnaSessionRow, session_id)
        standard = self._appointment(VnaControlStandardRow.id == standard_id)
        if standard is None:
            raise ProductionValidationError("Контрольный переход заменён, пока снимали кривую, — начните съёмку заново")
        if bench is None or bench.instrument_id != standard.vna_id:
            raise ProductionValidationError("Эталонную кривую снимают в сеансе того же ВАЦ")
        kit, kit_problem = journal.VnaCheckRepository(self.session).reference_basis(standard.vna_id, now, measured_at)
        if problem := self.calibration_problem(session_id, calibration_check_id) or kit_problem:
            raise ProductionValidationError(f"Эталонную кривую утвердить нельзя: {problem}")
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
