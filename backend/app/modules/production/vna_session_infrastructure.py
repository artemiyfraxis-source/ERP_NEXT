"""Durable session/receipt/evidence storage; callers own the transaction."""

from datetime import datetime, timedelta
import hashlib
import json
import math
from uuid import UUID, uuid4

from sqlalchemy import (JSON, CheckConstraint, DateTime, ForeignKey, Index, Integer, LargeBinary,
                        String, Text, UniqueConstraint, Uuid, select, text, update)
from sqlalchemy.orm import Mapped, Session, mapped_column, object_session

from app.shared.clock import elapsed, shop_ago
from app.shared.persistence import Base
from . import vna_bench as bench
from . import vna_failures as failures
from . import vna_sessions as domain
from .vna_bench_protocol import ARINST_WIRE_OPS, OPS_V2, command_args, validate_result_v2, validate_result_v3
from .vna_deembed import DEEMBED_FILE

ACTIVE_SQL = "state NOT IN ('recorded','failed','aborted')"
COMMAND_TIMEOUT = timedelta(seconds=180)
AGENT_LIMIT_S = 120   # the shop agent's own limit of a long op (`Get-VnaWorkerLimitSec`), below COMMAND_TIMEOUT


def timeout_scale(row) -> float:
    """СТО ФРАК-002-2026 ред. 3, прил. А.2 (Р-4): calibration and sweep time grow with the points of the session's
    profile — the base limits hold up to the full grid's 4001 points, a КБ's own band (up to the VNA's maximum, прил. А.2) scales them."""
    profile = (row.snapshot or {}).get("profile")
    points = profile.get("points") if isinstance(profile, dict) else None
    if type(points) is not int or points <= 0:
        return 1.0
    return max(1.0, points / bench.FULL_GRID_MAX_POINTS)


def command_timeout(row) -> timedelta:
    """The lost-answer fence of a claimed command of this session (180 s × points / 4001, never less)."""
    return COMMAND_TIMEOUT * timeout_scale(row)


def agent_limit_s(row) -> int | None:
    """The agent's limit for a long op of this session, sent with each command (`limit_s`); None — the agent's own
    120 s. An agent that does not know the field keeps 120 s (2.14.3 honours it)."""
    scale = timeout_scale(row)
    return math.ceil(AGENT_LIMIT_S * scale) if scale > 1 else None
BENCH_IDLE = timedelta(hours=12)   # a bench session idle in `ready` this long is closed and frees the instrument
# Bench sessions (0205_vna_bench_sessions): purpose, nullable task fields and an all-or-nothing calibration.
SESSION_CHECKS = {
    "ck_vna_sessions_purpose": "purpose IN ('assembly','bench')",
    "ck_vna_sessions_target": "(purpose = 'assembly' AND task_id IS NOT NULL AND operation_id IS NOT NULL AND "
                              "product_position IS NOT NULL) OR (purpose = 'bench' AND task_id IS NULL AND "
                              "operation_id IS NULL AND product_position IS NULL)",
    "ck_vna_sessions_bench_state": "purpose = 'bench' OR state NOT IN ('ready','releasing')",
    "ck_vna_sessions_bench_only": "purpose = 'bench' OR (calibrated_at IS NULL AND calibration_temps IS NULL AND "
                                  "profile_hash IS NULL AND calibration_check_id IS NULL)",
    "ck_vna_sessions_calibrated": "(calibrated_at IS NULL) = (calibration_temps IS NULL) AND "
                                  "(calibrated_at IS NULL) = (profile_hash IS NULL) AND "
                                  "(calibrated_at IS NULL) = (calibration_check_id IS NULL)",
    "ck_vna_sessions_profile_hash": "profile_hash IS NULL OR length(profile_hash) = 64",
}
ITEM_CHECKS = {
    "ck_vna_bench_items_kind": "kind IN (" + ",".join(repr(k) for k in bench.ITEM_KINDS) + ")",
    "ck_vna_bench_items_target": "target IN (" + ",".join(repr(t) for t in bench.TARGETS) + ")",
    "ck_vna_bench_items_kind_target": "(kind IN ('instrument','assembly','control_standard','adhoc') AND target = 'dut') OR "
                                      "(kind = 'load' AND target IN ('port1','port2')) OR "
                                      "(kind = 'flex' AND target IN ('port1','port2','thru','thru_bent')) OR "
                                      "(kind = 'kit_standards' AND target IN ('port1','port2','thru'))",
    "ck_vna_bench_items_standard": "(kind = 'kit_standards' AND standard IN ('OPEN','SHORT','LOAD','THRU') AND "
                                   "(standard = 'THRU') = (target = 'thru')) OR (kind <> 'kit_standards' AND standard IS NULL)",
    "ck_vna_bench_items_connection": "connection_no BETWEEN 1 AND 3",
    "ck_vna_bench_items_verdict": "verdict IS NULL OR verdict IN ('pass','border','fail','not_judged')",
    "ck_vna_bench_items_object": "(kind IN ('instrument','control_standard','kit_standards') AND instrument_id IS NOT NULL) OR "
                                 "(kind NOT IN ('instrument','control_standard','kit_standards') AND instrument_id IS NULL)",
    "ck_vna_bench_items_assembly": "(kind = 'assembly' AND task_id IS NOT NULL AND product_position >= 1) OR "
                                   "(kind <> 'assembly' AND task_id IS NULL AND product_position IS NULL)",
    "ck_vna_bench_items_repeat": "connection_no = 1 OR kind IN ('instrument','assembly','kit_standards','adhoc','control_standard')",
    # Сборка из базы (0223): что мерили — разъёмы, кабель, длина, норма и полоса — есть ровно у этого вида.
    "ck_vna_bench_items_adhoc": "(kind = 'adhoc') = (adhoc IS NOT NULL)",
    # 0274: the control adapter too — its reference curve takes three connections and becomes a file of its card.
    "ck_vna_bench_items_recorded_file": "recorded_file_id IS NULL OR kind IN ('instrument','control_standard')",
    "ck_vna_bench_items_vswr": "vswr_measurement_id IS NULL OR kind = 'assembly'",
    "ck_vna_bench_items_recorded": "(recorded_at IS NULL) = (recorded_file_id IS NULL AND vswr_measurement_id IS NULL)",
}


class VnaSessionRow(Base):
    __tablename__ = "production_vna_sessions"
    __table_args__ = (
        CheckConstraint("state IN (" + ",".join(repr(s) for s in domain.STATES) + ")", name="ck_vna_sessions_state"),
        CheckConstraint("version >= 1 AND step >= 0 AND product_position >= 1", name="ck_vna_sessions_counters"),
        CheckConstraint("trim(instrument_serial) <> ''", name="ck_vna_sessions_serial"),
        CheckConstraint("trim(machine_id) <> ''", name="ck_vna_sessions_machine"),
        *(CheckConstraint(sql, name=name) for name, sql in SESSION_CHECKS.items()),
        # The target of a reference curve's key (0274): the session is of the curve's own VNA.
        UniqueConstraint("id", "instrument_id", name="uq_vna_sessions_owner"),
        Index("uq_vna_sessions_instrument_active", "instrument_id", unique=True,
              sqlite_where=text(ACTIVE_SQL), postgresql_where=text(ACTIVE_SQL)),
        Index("uq_vna_sessions_serial_active", "instrument_serial", unique=True,
              sqlite_where=text(ACTIVE_SQL), postgresql_where=text(ACTIVE_SQL)),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    step: Mapped[int] = mapped_column(Integer, nullable=False)
    operator_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("identity_users.id", ondelete="RESTRICT"), nullable=False)
    # Warehouse owns PC identity; the workflow validates it without coupling module-subset schemas.
    machine_id: Mapped[str] = mapped_column(String(80), nullable=False)
    instrument_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("production_instruments.id", ondelete="RESTRICT"), nullable=False)
    instrument_serial: Mapped[str] = mapped_column(String(300), nullable=False)
    purpose: Mapped[str] = mapped_column(String(16), nullable=False, default="assembly", server_default="assembly")
    task_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("production_tasks.id", ondelete="RESTRICT"))
    operation_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("production_operations.id", ondelete="RESTRICT"))
    product_position: Mapped[int | None] = mapped_column(Integer)
    snapshot: Mapped[dict] = mapped_column(JSON, nullable=False)
    steps: Mapped[list] = mapped_column(JSON, nullable=False)
    error: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    recorded_reference: Mapped[str] = mapped_column(String(128), nullable=False, default="", server_default="")
    # Bench only: the valid calibration (СТО ФРАК-002-2026 п. 11.5) — all set together with its passed journal row.
    calibrated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    calibration_temps: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))   # None is SQL NULL for the CHECK
    profile_hash: Mapped[str | None] = mapped_column(String(64))
    calibration_check_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("production_vna_checks.id", ondelete="RESTRICT", name="fk_vna_sessions_calibration_check"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    @property
    def last_command(self) -> "VnaCommandRow | None":
        """The newest command of the session (its version grows with every change); read only where a failure is judged."""
        return object_session(self).scalar(select(VnaCommandRow).where(VnaCommandRow.session_id == self.id)
                                           .order_by(VnaCommandRow.expected_version.desc()).limit(1))


class VnaCommandRow(Base):
    __tablename__ = "production_vna_commands"
    __table_args__ = (
        CheckConstraint("op IN (" + ",".join(repr(s) for s in OPS_V2) + ")", name="ck_vna_commands_op"),
        CheckConstraint("status IN ('pending','claimed','done','failed','cancelled','uncertain')", name="ck_vna_commands_status"),
        CheckConstraint("expected_version >= 1 AND expected_step >= 0", name="ck_vna_commands_counters"),
        CheckConstraint("status <> 'claimed' OR claimed_at IS NOT NULL", name="ck_vna_commands_claimed"),
        UniqueConstraint("session_id", "expected_version", name="uq_vna_commands_version"),
        Index("uq_vna_commands_active", "session_id", unique=True,
              sqlite_where=text("status IN ('pending','claimed')"), postgresql_where=text("status IN ('pending','claimed')")),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    session_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("production_vna_sessions.id", ondelete="RESTRICT"), nullable=False)
    expected_version: Mapped[int] = mapped_column(Integer, nullable=False)
    expected_step: Mapped[int] = mapped_column(Integer, nullable=False)
    op: Mapped[str] = mapped_column(String(32), nullable=False)
    args: Mapped[dict] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    result: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    result_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class VnaArtifactRow(Base):
    __tablename__ = "production_vna_artifacts"
    __table_args__ = (
        CheckConstraint("length(content) BETWEEN 1 AND 6291456", name="ck_vna_artifacts_size"),
        UniqueConstraint("command_id", "file_name", name="uq_vna_artifacts_command_file"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    session_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("production_vna_sessions.id", ondelete="RESTRICT"), nullable=False)
    command_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("production_vna_commands.id", ondelete="RESTRICT"), nullable=False)
    file_name: Mapped[str] = mapped_column(String(110), nullable=False)
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, deferred=True)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class VnaBenchItemRow(Base):
    """One accepted bench measurement: what was connected, its connection 1..3 in a judged series, its verdict."""

    __tablename__ = "production_vna_bench_items"
    __table_args__ = (
        *(CheckConstraint(sql, name=name) for name, sql in ITEM_CHECKS.items()),
        UniqueConstraint("command_id", name="uq_vna_bench_items_command"),
        UniqueConstraint("artifact_id", name="uq_vna_bench_items_artifact"),
        UniqueConstraint("group_id", "connection_no", name="uq_vna_bench_items_connection"),
        UniqueConstraint("recorded_file_id", name="uq_vna_bench_items_recorded_file"),
        UniqueConstraint("vswr_measurement_id", name="uq_vna_bench_items_vswr"),
        Index("ix_vna_bench_items_session", "session_id", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    session_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("production_vna_sessions.id", ondelete="RESTRICT"), nullable=False)
    command_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("production_vna_commands.id", ondelete="RESTRICT"), nullable=False)
    artifact_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("production_vna_artifacts.id", ondelete="RESTRICT"), nullable=False)
    run_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    group_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    connection_no: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    target: Mapped[str] = mapped_column(String(12), nullable=False)
    standard: Mapped[str | None] = mapped_column(String(8))
    instrument_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("production_instruments.id", ondelete="RESTRICT"))
    task_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("production_tasks.id", ondelete="RESTRICT"))
    product_position: Mapped[int | None] = mapped_column(Integer)
    verdict: Mapped[str | None] = mapped_column(String(12))
    result: Mapped[dict] = mapped_column(JSON, nullable=False)
    recorded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    recorded_file_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("production_instrument_files.id", ondelete="RESTRICT"))
    vswr_measurement_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("production_vswr_measurements.id", ondelete="RESTRICT"))
    adhoc: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


def protocol(row) -> int:
    """Bench sessions speak protocol v2; the one-position ОТК session stays on v1."""
    return 3 if row.snapshot.get("source") == "arinst" else 2 if row.purpose == "bench" else 1


class VnaSessionRepository:
    def __init__(self, session: Session):
        self.session = session

    def get(self, session_id: UUID) -> VnaSessionRow:
        row = self.session.get(VnaSessionRow, session_id, populate_existing=True)
        if row is None:
            raise KeyError("Сессия ВАЦ не найдена")
        return row

    def active(self, instrument_id: UUID | None, serial: str = "") -> bool:
        match = VnaSessionRow.instrument_id == instrument_id
        if serial:
            match = match | (VnaSessionRow.instrument_serial == serial)
        return self.session.scalar(select(VnaSessionRow.id).where(
            match, VnaSessionRow.state.not_in(domain.TERMINAL)).limit(1)) is not None

    def unrestored(self, instrument_id: UUID | None, serial: str = "") -> VnaSessionRow | None:
        """The instrument's latest aborted session that was closed without its VNA and is still not restored or
        waived (`domain.closed_unrestored`); otherwise None. Any such session counts, not only the newest aborted
        one: a later abort on the same VNA must not hide an earlier unrestored backup."""
        match = VnaSessionRow.instrument_id == instrument_id
        if serial:
            match = match | (VnaSessionRow.instrument_serial == serial)
        # Only the aborted rows that carry `unrestored` (rare: each one was a close without the VNA) leave the DB.
        rows = self.session.scalars(select(VnaSessionRow).where(
            match, VnaSessionRow.state == "aborted", VnaSessionRow.snapshot["unrestored"].as_string().is_not(None))
            .order_by(VnaSessionRow.updated_at.desc(), VnaSessionRow.created_at.desc()))
        return next((row for row in rows if domain.closed_unrestored(row.state, row.snapshot)), None)

    def refuse_unrestored(self, instrument_id: UUID | None, serial: str = "") -> None:
        """The one fence of every new session (bench, Arinst, ОТК measurement — all go through `create`)."""
        if self.unrestored(instrument_id, serial) is not None:
            raise domain.SessionConflict(domain.UNRESTORED_FENCE)

    def create(self, *, now: datetime, **values) -> VnaSessionRow:
        self.refuse_unrestored(values.get("instrument_id"), values.get("instrument_serial") or "")
        row = VnaSessionRow(id=uuid4(), state="draft", version=1, step=0,
                            created_at=now, updated_at=now, **values)
        self.session.add(row)
        self.session.flush()  # DB unique indexes arbitrate simultaneous sessions, including duplicate serials.
        return row

    @staticmethod
    def expect(row, version, step):
        if (row.version, row.step) != (version, step):
            raise domain.SessionConflict("Сессия изменилась — обновите шаг")

    def lock(self, row):
        """Serialize claim, operator actions and recording before reading command state."""
        locked = self.session.execute(update(VnaSessionRow).where(
            VnaSessionRow.id == row.id, VnaSessionRow.version == row.version,
            VnaSessionRow.step == row.step, VnaSessionRow.state == row.state,
        ).values(updated_at=VnaSessionRow.updated_at).execution_options(synchronize_session=False))
        if locked.rowcount != 1:
            raise domain.SessionConflict("Сессия изменилась — обновите шаг")
        self.session.refresh(row)

    def hold(self, session_id: UUID) -> VnaSessionRow:
        """The session as it is now, under its lock, also when it has changed since the caller read it (`lock` refuses then)."""
        self.session.execute(update(VnaSessionRow).where(VnaSessionRow.id == session_id).values(
            updated_at=VnaSessionRow.updated_at).execution_options(synchronize_session=False))
        return self.get(session_id)

    def _change(self, row, now, **values):
        changed = self.session.execute(update(VnaSessionRow).where(
            VnaSessionRow.id == row.id, VnaSessionRow.version == row.version,
            VnaSessionRow.step == row.step, VnaSessionRow.state == row.state,
        ).values(version=row.version + 1, updated_at=now, **values).execution_options(synchronize_session=False))
        if changed.rowcount != 1:
            raise domain.SessionConflict("Сессия изменилась — обновите шаг")
        self.session.refresh(row)

    def touch(self, row, now):
        """Bench: something was put on record that is no step of the session. Only its version grows, so that a window that has not
        seen it is told so; the state stays as it is, a failed step where it stands."""
        self._change(row, now)

    def set_ports(self, row, ports: dict, now):
        """Bench: the stand adapters mounted on the cables of port 1 / 2 (owner 02.12.2026) — kept for the whole session."""
        self._change(row, now, snapshot={**row.snapshot, "ports": ports})

    def set_stand(self, row, stand: dict, now):
        """Bench (T4b, 21.12.2026): what is mounted on the ports (`vna_stand_api`) — version-checked like every change;
        carried over to the next session of the same VNA. One source of truth (review #1548 r5): the old `ports` (taken
        over into the stand by `vna_stand_api.declare`) is cleared in the same write."""
        snapshot = {key: value for key, value in row.snapshot.items() if key != "ports"}
        self._change(row, now, snapshot={**snapshot, "stand": stand})

    def _enqueue(self, row, op, args, now):
        args = command_args(protocol(row), op, args)
        command = VnaCommandRow(id=uuid4(), session_id=row.id, expected_version=row.version,
                                expected_step=row.step, op=op, args=args, status="pending", created_at=now)
        self.session.add(command)
        self.session.flush()
        return command

    def _next(self, row, step, now):
        if step == len(row.steps):
            # A bench session waits for the operator's next item; the ОТК session goes to review.
            self._change(row, now, step=step, state="ready" if row.purpose == "bench" else "review", error="")
            return
        next_step = row.steps[step]
        state = domain.waiting_state(next_step) if next_step["human"] else self._executing(row, next_step["op"])
        self._change(row, now, step=step, state=state, error="")
        if not next_step["human"]:
            self._enqueue(row, next_step["op"], next_step["args"], now)

    @staticmethod
    def _executing(row, op):
        return bench.executing_state(op) if row.purpose == "bench" else domain.executing_state(op)

    def act(self, row, action, version, step, now, *, by: str = ""):
        self.lock(row)
        self.expect(row, version, step)
        is_bench = row.purpose == "bench"
        if action == "plan" and row.state == "draft":
            self._change(row, now, state="planned")
        elif action == "start" and row.state == "planned":
            self._next(row, 0, now)
        elif action == "confirm" and row.state in ("awaiting_standard", "awaiting_dut"):
            current = row.steps[row.step]
            self._change(row, now, state=self._executing(row, current["op"]))
            self._enqueue(row, current["op"], current["args"], now)
        elif is_bench and action == "recalibrate" and row.state == "ready":
            if protocol(row) == 3:
                raise domain.SessionConflict("Для Arinst используйте шаги SOL/THRU")
            # СТО ФРАК-002-2026 п. 11.5: a lost calibration is redone in the same session; nothing of the old one stays.
            self.append(row, bench.calibration_steps(row.snapshot, done=row.steps), now, **bench.UNCALIBRATED)
        elif is_bench and action == "close" and row.state == "ready":
            closing = bench.arinst_step("release") if protocol(row) == 3 else bench.release_step(bench.released_screen_hash(row.steps))
            self.append(row, [closing], now)
        elif is_bench and action == "cancel_item" and row.state in ("awaiting_standard", "awaiting_dut"):
            # The human step was never sent to the agent: drop it and the rest of its item.
            self._change(row, now, steps=row.steps[:row.step])
            self._next(row, row.step, now)
        elif action == "abort" and row.state not in (*domain.TERMINAL, "aborting"):
            self._abort(row, now)
        elif action == "recover" and row.state == "recovery_required":
            self._abort(row, now)
        elif is_bench and action == "retry" and bench.retryable(row):
            # «Повторить»: the device is read again, then the lost step re-issued in the same session (owner 01.12.2026).
            # Nothing happened on the instrument (a command that never left ERP's PC): the same step, without a reading.
            steps = row.steps[:row.step] + bench.retry_steps(row) + row.steps[row.step + 1:]
            check = steps[row.step]
            self._change(row, now, steps=steps, state=self._executing(row, check["op"]), error="")
            self._enqueue(row, check["op"], check["args"], now)
        elif (action == "release_unrestored" and row.state == "recovery_required" and row.purpose == "bench"
              and protocol(row) == 2):
            # Admin escape when restoring keeps failing: the agent stops controlling the VNA without loading the
            # operator's backup (its settings are checked by hand); the session ends `aborted` on the receipt.
            # It runs as the bench's own closing step (`releasing`): every agent refuses `release` while `aborting`
            # (Assert-VnaLease accepts only abort/restore there), 2.12.0 included.
            self.session.execute(update(VnaCommandRow).where(
                VnaCommandRow.session_id == row.id, VnaCommandRow.status.in_(("pending", "claimed")),
            ).values(status="cancelled", finished_at=now))
            closing = bench.release_step(None)
            closing["item"] = {**closing["item"], "unrestored": True}
            self._change(row, now, steps=row.steps[:row.step] + [closing], state=bench.executing_state("release"),
                         error="")
            self._enqueue(row, "release", closing["args"], now)
        elif action == "close_without_vna" and row.state == "aborting" and protocol(row) != 3:
            # «Закрыть без ВАЦ»: the abort never reached the agent (the VNA is gone). The caller has checked the admin,
            # the VNA's absence and the agent version; here — only nothing may be in the agent's hands.
            open_commands = list(self.session.scalars(select(VnaCommandRow.status).where(
                VnaCommandRow.session_id == row.id, VnaCommandRow.status.in_(("pending", "claimed")))))
            if "claimed" in open_commands:
                raise domain.SessionConflict("Агент уже взял команду остановки — дождитесь её завершения")
            self.session.execute(update(VnaCommandRow).where(
                VnaCommandRow.session_id == row.id, VnaCommandRow.status == "pending",
            ).values(status="cancelled", finished_at=now))
            snapshot = {**row.snapshot, "unrestored": dict(at=now.isoformat(), by=by, reason=domain.UNRESTORED_REASON)}
            self._change(row, now, state="aborted", snapshot=snapshot, error=domain.UNRESTORED_ERROR)
        else:
            raise domain.SessionConflict("Действие недоступно на текущем шаге")

    def restored_locally(self, row, now, *, serial: str, sta_sha256: str, ckit_sha256: str) -> bool:
        """The agent restored the operator's backup of a session closed without its VNA. True — recorded now; False —
        the same report again (idempotent). The server never had the backup hashes: the first report keeps them."""
        unrestored = row.snapshot.get("unrestored")
        if row.state != "aborted" or not unrestored:
            raise domain.SessionConflict("Сеанс не закрывался без ВАЦ — восстанавливать нечего")
        if serial != row.instrument_serial:
            raise domain.SessionConflict("Серийный номер ВАЦ не совпадает с сеансом")
        reported = dict(serial=serial, sta_sha256=sta_sha256, ckit_sha256=ckit_sha256)
        if row.snapshot.get("restored_at"):
            if row.snapshot.get("restored") != reported:
                raise domain.SessionConflict("Сеанс уже восстановлен с другой резервной копией")
            return False
        self._change(row, now, snapshot={**row.snapshot, "restored_at": now.isoformat(), "restored": reported})
        return True

    def waive_restore(self, row, now, *, by: str) -> None:
        """Admin: the backup of a session closed without its VNA is lost — the fence is lifted, settings checked by hand."""
        if not domain.closed_unrestored(row.state, row.snapshot):
            raise domain.SessionConflict("Сеанс не ждёт восстановления настроек — экран обновлён")
        self._change(row, now, snapshot={**row.snapshot, "waived": dict(at=now.isoformat(), by=by)})

    def _abort(self, row, now):
        # act() holds the same row lock as claim(): pending cannot turn into claimed here.
        prepare_unclaimed = row.step == 0 and row.state == "preparing" and self.session.scalar(
            select(VnaCommandRow.id).where(
                VnaCommandRow.session_id == row.id, VnaCommandRow.expected_version == row.version,
                VnaCommandRow.op == "prepare", VnaCommandRow.status == "pending",
                VnaCommandRow.claimed_at.is_(None),
            )) is not None
        # Review is reached only after the final restore receipt has been accepted.
        local_abort = row.state in ("draft", "planned", "review") or prepare_unclaimed
        if protocol(row) == 3:
            self._change(row, now, snapshot=bench.arinst_invalidated(row.snapshot, "Сеанс остановлен оператором"))
        # Protocol 3 has only close: the existing agent fences Planar's `aborting`
        # state to abort/restore wire ops. Use the honest releasing state for Arinst.
        closing_state = "releasing" if protocol(row) == 3 else "aborting"
        self._change(row, now, state="aborted" if local_abort else closing_state, error="")
        self.session.execute(update(VnaCommandRow).where(
            VnaCommandRow.session_id == row.id, VnaCommandRow.status.in_(("pending", "claimed")),
        ).values(status="cancelled", finished_at=now))
        if not local_abort:
            self._enqueue(row, "abort", {}, now)

    def expire(self, now, *, machine_id=None, session_id=None):
        self._expire_idle_bench(now, machine_id=machine_id, session_id=session_id)
        for command in list(self.session.scalars(self._claimed_past_timeout(now, machine_id, session_id))):
            row = self.get(command.session_id)
            if elapsed(command.claimed_at, now) <= command_timeout(row):
                continue   # a long profile (А.2, up to the VNA's maximum) has more time
            # No `expect` here: a session that moved on since the claim (version or step) would refuse it for good — the
            # session never reached recovery and every abort/close answered 409. The answer is lost either way, so the
            # command becomes uncertain and the session goes to recovery from its current version.
            changes = dict(snapshot=bench.arinst_invalidated(row.snapshot, "Исход команды неизвестен")) if protocol(row) == 3 else {}
            self._change(row, now, state="recovery_required", error="Ответ ВАЦ потерян; требуется остановка и восстановление", **changes)
            command.status, command.finished_at = "uncertain", now
        self.session.flush()

    def expiry_due(self, now, *, machine_id=None, session_id=None) -> bool:
        """Read-only twin of `expire`: would it change anything now? The 2 s bench poll asks this on the read unit of
        work and takes the writer only when a recovery is really due."""
        if self.session.scalar(self._idle_bench(now, machine_id, session_id).limit(1)) is not None:
            return True
        return any(elapsed(command.claimed_at, now) > command_timeout(self.get(command.session_id))
                   for command in self.session.scalars(self._claimed_past_timeout(now, machine_id, session_id)))

    @staticmethod
    def _claimed_past_timeout(now, machine_id, session_id):
        query = select(VnaCommandRow).join(VnaSessionRow).where(
            VnaCommandRow.status == "claimed", VnaCommandRow.claimed_at < shop_ago(now, COMMAND_TIMEOUT),
            VnaSessionRow.state.not_in(domain.TERMINAL))
        if machine_id is not None:
            query = query.where(VnaSessionRow.machine_id == machine_id)
        if session_id is not None:
            query = query.where(VnaSessionRow.id == session_id)
        return query

    @staticmethod
    def _idle_bench(now, machine_id, session_id):
        query = select(VnaSessionRow).where(VnaSessionRow.purpose == "bench", VnaSessionRow.state == "ready",
                                            VnaSessionRow.updated_at < shop_ago(now, BENCH_IDLE))
        if machine_id is not None:
            query = query.where(VnaSessionRow.machine_id == machine_id)
        if session_id is not None:
            query = query.where(VnaSessionRow.id == session_id)
        return query

    def _expire_idle_bench(self, now, *, machine_id=None, session_id=None):
        """A forgotten workplace session must not hold the instrument for ever: idle in `ready` for 12 h → aborted.
        Nothing is queued in `ready`, so no device work is left; the operator's S2VNA state is not restored."""
        for row in list(self.session.scalars(self._idle_bench(now, machine_id, session_id))):
            self._change(row, now, state="aborted", error="Сеанс рабочего места простоял больше 12 ч и закрыт; "
                                                          "настройки оператора на ВАЦ не восстанавливались")
        self.session.flush()

    def pending(self, machine_id, serial=None):
        query = select(VnaCommandRow).join(VnaSessionRow).where(
            VnaSessionRow.machine_id == machine_id, VnaCommandRow.status.in_(("pending", "claimed")),
            VnaSessionRow.state.not_in((*domain.TERMINAL, "recovery_required")),
        )
        if serial is not None:
            query = query.where(VnaSessionRow.instrument_serial == serial)
        return self.session.scalar(query.order_by(VnaCommandRow.created_at, VnaCommandRow.id).limit(1))

    def claim(self, command, now):
        row = self.get(command.session_id)
        self.expect(row, command.expected_version, command.expected_step)
        # Serialize claim with abort/result using the same session row. Claim is not a new logical step.
        self.lock(row)
        self.session.execute(update(VnaCommandRow).where(
            VnaCommandRow.id == command.id, VnaCommandRow.status == "pending",
        ).values(status="claimed", claimed_at=now))
        self.session.refresh(command)
        if command.status != "claimed":
            raise domain.SessionConflict("Команда уже закрыта")
        return self.command_view(command, row)

    def complete(self, row, command_id, version, step, result, error, now, *, backup_saved: bool | None = None,
                 advance: bool = True):
        """Store one receipt. With `advance=False` (bench) an accepted success is returned for the workflow to judge
        and continue (`proceed`); a replay, an error or an abort path returns None."""
        command = self.session.get(VnaCommandRow, command_id, populate_existing=True)
        if command is None or command.session_id != row.id:
            raise KeyError("Команда ВАЦ не найдена")
        if (command.expected_version, command.expected_step) != (version, step):
            raise domain.SessionConflict("Ответ относится к другой версии или шагу")
        if backup_saved is not None and (type(backup_saved) is not bool or command.op != "prepare" or not error):
            raise ValueError("Признак резервной копии допустим только для ошибки подготовки")
        receipt = dict(result=result, error=error)
        if backup_saved is not None:
            receipt["backup_saved"] = backup_saved
        digest = domain.fingerprint(receipt)  # Preserve the original digest for receipts without the new field.
        if command.status in ("done", "failed"):
            if command.result_hash != digest:
                raise domain.SessionConflict("Повторный ответ отличается от сохранённого")
            return None  # Lost HTTP acknowledgement: no state mutation, no second artifact or execution.
        if command.status != "claimed" or (row.state == "aborting" and command.op not in ("abort", "restore")):
            raise domain.SessionConflict("Команда не ожидает результат")
        self.expect(row, version, step)
        state, reissue = row.state, False
        if error:
            saved, artifacts = {"error": error}, []
            if backup_saved is not None:
                saved["backup_saved"] = backup_saved
            # Only a completed prepare failure explicitly preceding backup can release the physical lease.
            # Missing information, timeouts, cancelled commands and later operations remain conservative.
            state = "failed" if command.op == "prepare" and backup_saved is False else "recovery_required"
            # 22.12.2026: an old agent's command that never reached the instrument goes out again at once, unseen by the
            # operator — the session stays where it is (bench only: `advance=False`).
            reissue = not advance and protocol(row) == 2 and failures.follow_up(
                command.op, error, reissued=self._reissued(command)) == failures.REISSUE
            if reissue:
                state, saved["reissued"] = row.state, True
        elif protocol(row) == 3:
            saved, artifacts = validate_result_v3(command.op, command.args, row.instrument_serial, result), []
        elif protocol(row) == 2:
            saved, artifacts = validate_result_v2(command.op, command.args, row.instrument_serial, result)
        else:
            saved, artifacts = domain.validate_result(command.op, command.args, row.instrument_serial, result)
        # CAS the session before writing a receipt/evidence. A competing abort rolls everything back.
        changes = {}
        if protocol(row) == 3 and error:
            changes["snapshot"] = bench.arinst_invalidated(row.snapshot, error)
        self._change(row, now, state=state, error="" if reissue else error or "", **changes)
        command.status, command.finished_at = ("failed" if error else "done"), now
        command.result, command.result_hash = saved, digest
        self.session.flush()
        if protocol(row) == 3 and not error:
            self.store_artifact(row, command, "arinst-receipt.json", saved,
                dict(source="arinst", serial=row.instrument_serial, hardware_uid=saved["hardware_uid"],
                     firmware=saved["firmware"], profile=saved["profile"],
                     orientation=command.args.get("orientation"), raw_sha256=saved["raw_sha256"],
                     correction_origin="unknown", acceptance_eligible=False), now)
        for artifact, content in artifacts:
            self.session.add(VnaArtifactRow(id=uuid4(), session_id=row.id, command_id=command.id,
                file_name=artifact.file_name, content=content, sha256=hashlib.sha256(content).hexdigest(),
                evidence=dict(serial=row.instrument_serial, traces=artifact.traces,
                              orientation=command.args["orientation"], profile=command.args["profile"],
                              port_to_end=command.args["port_to_end"],
                              correction=saved["correction"],
                              # S2VNA's de-embedded copy beside the raw sweep (agent ≥ 2.14.0): never judged.
                              **({"deembedded": True} if artifact.file_name == DEEMBED_FILE else {})), created_at=now))
        self.session.flush()
        if error:
            if reissue:
                self._enqueue(row, command.op, command.args, now)
            return None
        if protocol(row) == 3 and command.op == "abort":
            self._change(row, now, state="aborted", error="")
        elif row.state == "aborting":
            if command.op == "abort":
                self._enqueue(row, "restore", {}, now)
            else:
                self._change(row, now, state="aborted", error="")
        elif advance:
            self._next(row, row.step + 1, now)
        else:
            return command
        return None

    def _reissued(self, command) -> int:
        """How often this very step already went out again in a row (a manual «Повторить» starts a new row)."""
        before = self.session.scalars(select(VnaCommandRow).where(
            VnaCommandRow.session_id == command.session_id, VnaCommandRow.expected_step == command.expected_step,
            VnaCommandRow.op == command.op, VnaCommandRow.expected_version < command.expected_version)
            .order_by(VnaCommandRow.expected_version.desc()).limit(failures.REISSUES))
        count = 0
        for found in before:
            if not (found.result or {}).get("reissued"):
                break
            count += 1
        return count

    def leave(self, row, now, *, error: str = "", instead: list | None = None, own_version: bool = True):
        """Bench: the failed step is over and stays in the history with its mark (`bench.last_screen_hash`); its unsent rest
        is dropped. The session is ready again — the calibration as it was — or goes on with `instead`.
        `own_version=False` — part of the operator's next action, in one transaction and under the version he saw."""
        last = bench.failed_command(row)
        if last is None:
            raise domain.SessionConflict("Сеанс изменился — обновите шаг")
        became = failures.outcome((last.result or {}).get("error"))
        steps = [*row.steps[:row.step], {**row.steps[row.step], "left": became}, *(instead or [])]
        values = dict(steps=steps, step=row.step + 1, error=error[:2000],
                      state=self._executing(row, instead[0]["op"]) if instead else "ready")
        if own_version:
            self._change(row, now, **values)
        else:
            for name, value in values.items():
                setattr(row, name, value)
            self.session.flush()
        if instead:
            self._enqueue(row, instead[0]["op"], instead[0]["args"], now)

    def store_artifact(self, row, command, name, payload, evidence, now):
        """Immutable bounded JSON beside the ordinary Planar trace artifacts."""
        content = json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False,
                             separators=(",", ":")).encode()
        if not 0 < len(content) <= domain.ARTIFACT_LIMIT:
            raise ValueError("Артефакт Arinst превышает 6 МиБ")
        artifact = VnaArtifactRow(id=uuid4(), session_id=row.id, command_id=command.id,
            file_name=name, content=content, sha256=hashlib.sha256(content).hexdigest(),
            evidence=evidence, created_at=now)
        self.session.add(artifact)
        self.session.flush()
        return artifact

    # ---- bench sessions: the workflow judges each receipt, then continues ----------------------------------------

    def append(self, row, steps, now, **values):
        """Bench, from `ready`: add an item's (or the calibration's / closing) steps and start the first one."""
        if row.purpose != "bench" or row.state != "ready":
            raise domain.SessionConflict("Сессия рабочего места не ожидает новый шаг")
        start = len(row.steps)
        self._change(row, now, steps=row.steps + steps, **values)
        self._next(row, start, now)

    def proceed(self, row, now, *, tail: list | None = None, error: str = "", **values):
        """Bench, after a judged receipt: optionally replace every step after the current one, then run the next.
        `error` is the operator-facing reason when an item stopped (kept until the next action)."""
        if tail is not None or values:
            steps = row.steps if tail is None else row.steps[:row.step + 1] + tail
            self._change(row, now, steps=steps, **values)
        self._next(row, row.step + 1, now)
        if error:
            self._change(row, now, error=error[:2000])

    def abandon(self, row, now):
        """Bench: the admin's release without restoring was accepted — control ended, nothing is recorded."""
        self._change(row, now, state="aborted", step=len(row.steps))

    def finish(self, row, now):
        """Bench: `release` was accepted — the agent keeps the ERP screen and calibration for viewing only."""
        self._change(row, now, state="recorded", step=len(row.steps))

    def add_item(self, row, command, artifact_id, item: dict, verdict, result, now, *,
                 vswr_measurement_id=None) -> VnaBenchItemRow:
        record = VnaBenchItemRow(
            id=uuid4(), session_id=row.id, command_id=command.id, artifact_id=artifact_id, run_id=UUID(item["run_id"]),
            group_id=UUID(item["group_id"]), connection_no=item["connection_no"], kind=item["kind"], target=item["target"],
            standard=item.get("standard"), instrument_id=UUID(item["instrument_id"]) if item.get("instrument_id") else None,
            task_id=UUID(item["task_id"]) if item.get("task_id") else None, product_position=item.get("product_position"),
            verdict=verdict, result=result, created_at=now, vswr_measurement_id=vswr_measurement_id,
            adhoc=item.get("adhoc") if item["kind"] == "adhoc" else None,
            recorded_at=now if vswr_measurement_id is not None else None)
        self.session.add(record)
        self.session.flush()
        return record

    def record_file(self, item: VnaBenchItemRow, file_id, now):
        """«Записать в карточку»: the connection's file is on the card — once (UNIQUE file, CHECK on kind)."""
        if item.recorded_file_id is None:
            item.recorded_file_id, item.recorded_at = file_id, now
            self.session.flush()

    def record_pair_file(self, item: VnaBenchItemRow, file_id, now):
        """T6: the partner half of a split pair is on its own card — once, kept in the row's result (`pair_file_id`):
        `recorded_file_id` holds the item A's half (the CHECK keeps it to kind instrument)."""
        if item.recorded_file_id is None:   # A's half goes first (`record_file`); recorded_at belongs to it (CHECK)
            raise ValueError("Сначала записывается половина изделия, затем его пары")
        if not (item.result or {}).get("pair_file_id"):
            item.result = {**(item.result or {}), "pair_file_id": str(file_id)}
            self.session.flush()

    def items(self, session_id, run_id=None) -> list[VnaBenchItemRow]:
        query = select(VnaBenchItemRow).where(VnaBenchItemRow.session_id == session_id)
        if run_id is not None:
            query = query.where(VnaBenchItemRow.run_id == UUID(str(run_id)))
        # In the order the sweeps were commanded: the command version grows with every session change.
        query = query.join(VnaCommandRow, VnaCommandRow.id == VnaBenchItemRow.command_id)
        return list(self.session.scalars(query.order_by(VnaCommandRow.expected_version)))

    def artifact(self, command_id, file_name=None) -> VnaArtifactRow:
        query = select(VnaArtifactRow).where(VnaArtifactRow.command_id == command_id)
        # Without a name: the sweep itself, never the instrument's de-embedded copy beside it (agent ≥ 2.14.0).
        query = query.where(VnaArtifactRow.file_name == file_name if file_name is not None
                            else VnaArtifactRow.file_name != DEEMBED_FILE)
        artifact = self.session.scalar(query)
        if artifact is None:
            raise ValueError("Замер не сохранён")
        if hashlib.sha256(bytes(artifact.content)).hexdigest() != artifact.sha256:
            raise ValueError("Контрольная сумма замера не совпадает")
        return artifact

    def receipts(self, row, op: str) -> list[VnaCommandRow]:
        return list(self.session.scalars(select(VnaCommandRow).where(
            VnaCommandRow.session_id == row.id, VnaCommandRow.op == op, VnaCommandRow.status == "done",
        ).order_by(VnaCommandRow.created_at, VnaCommandRow.expected_version)))

    def completed(self, session_id: UUID) -> dict:
        """P4 integration port: immutable server evidence; no browser calibration claims."""
        row = self.get(session_id)
        if row.state not in ("review", "recorded"):
            raise domain.SessionConflict("Сессия ещё не готова к записи замера")
        return self.view(row)

    def mark_recorded(self, session_id, *, expected_version, reference: str, now):
        """Call inside P4's attempt transaction, after norm/band validation and attempt persistence."""
        row = self.get(session_id)
        if not reference or len(reference) > 128:
            raise ValueError("Нужен идентификатор записанной попытки")
        if row.state == "recorded" and row.recorded_reference == reference:
            return
        if row.state != "review" or row.version != expected_version:
            raise domain.SessionConflict("Сессия изменилась или уже записана")
        self._change(row, now, state="recorded", recorded_reference=reference)

    @staticmethod
    def command_view(command, row):
        return dict(id=str(command.id), command_id=str(command.id), kind="vna_control", protocol_version=protocol(row),
                    session_id=str(row.id), expected_version=command.expected_version,
                    expected_step=command.expected_step, instrument_id=str(row.instrument_id),
                    instrument_serial=row.instrument_serial,
                    op=ARINST_WIRE_OPS.get(command.op, command.op) if protocol(row) == 3 else command.op,
                    args=command.args, **({"source": "arinst"} if protocol(row) == 3 else {}),
                    **({"limit_s": limit} if (limit := agent_limit_s(row)) else {}),
                    # Agent ≥ 2.16.0: say what the instrument holds after a stop. Asked for, because the updater never
                    # downgrades an agent: a server rolled back to before accepts nothing but the old constant.
                    **({"read_back": True} if command.op in failures.STOPPING and protocol(row) != 3 else {}))

    def view(self, row):
        commands = list(self.session.scalars(select(VnaCommandRow).where(
            VnaCommandRow.session_id == row.id).order_by(VnaCommandRow.created_at, VnaCommandRow.expected_version)))
        artifacts = list(self.session.scalars(select(VnaArtifactRow).where(VnaArtifactRow.session_id == row.id)))
        bench_view = {}
        if row.purpose == "bench":
            bench_view = dict(calibrated_at=row.calibrated_at, calibration_temps=row.calibration_temps,
                              profile_hash=row.profile_hash,
                              calibration_check_id=str(row.calibration_check_id) if row.calibration_check_id else None,
                              items=[self.item_view(item) for item in self.items(row.id)])
        return dict(id=str(row.id), purpose=row.purpose, state=row.state, version=row.version, step=row.step,
                    operator_id=str(row.operator_id), machine_id=row.machine_id, instrument_id=str(row.instrument_id),
                    instrument_serial=row.instrument_serial, task_id=str(row.task_id) if row.task_id else None,
                    operation_id=str(row.operation_id) if row.operation_id else None,
                    product_position=row.product_position, snapshot=row.snapshot, steps=row.steps, error=row.error,
                    recorded_reference=row.recorded_reference, **bench_view,
                    commands=[dict(**self.command_view(c, row), status=c.status,
                                   result=self.result_view(c, row)) for c in commands],
                    artifacts=[dict(id=str(a.id), command_id=str(a.command_id), file_name=a.file_name,
                                    sha256=a.sha256, metadata=a.evidence) for a in artifacts])

    @staticmethod
    def result_view(command, row):
        if protocol(row) != 3:
            return command.result
        # Full wire bytes/samples are downloadable immutable artifacts. Polling
        # the session must not retransmit every historical sweep's byte stream.
        result = {k: v for k, v in command.result.items() if k not in ("raw_evidence", "acquisition")}
        acquisition = command.result.get("acquisition")
        if acquisition:
            result["acquisition"] = {k: v for k, v in acquisition.items() if k != "data"}
        return result

    @staticmethod
    def item_view(item: VnaBenchItemRow) -> dict:
        return dict(id=str(item.id), command_id=str(item.command_id), artifact_id=str(item.artifact_id),
                    run_id=str(item.run_id), group_id=str(item.group_id), connection_no=item.connection_no, kind=item.kind,
                    target=item.target, standard=item.standard,
                    instrument_id=str(item.instrument_id) if item.instrument_id else None,
                    task_id=str(item.task_id) if item.task_id else None, product_position=item.product_position,
                    verdict=item.verdict, result=item.result, created_at=item.created_at, recorded_at=item.recorded_at,
                    recorded_file_id=str(item.recorded_file_id) if item.recorded_file_id else None,
                    vswr_measurement_id=str(item.vswr_measurement_id) if item.vswr_measurement_id else None)
