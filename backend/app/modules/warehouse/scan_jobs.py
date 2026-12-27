"""The scan queue of «Отсканировать УПД» (owner 23.10.2026): the button drives the shop scanner.

The Pantum BM2300W (Wi-Fi MFP, Mopria Scan = eSCL) is reached from the warehouse Windows PC, the ERP runs in Docker
on Linux. The button queues a job here; the agent of that PC (an API token with the scope `scan:upload`, the same
program that prints the labels) claims the oldest pending job, scans the paper and uploads the file, or reports why
it could not. The file goes into `warehouse_receipt_files` like a hand-uploaded scan.

Status machine, held by CHECK constraints (migration 0145) and by the conditional UPDATEs below:
    pending ──claim──▶ claimed ──file──▶ done
       │                  └──error──▶ failed
       └──────── cancel / no answer ──▶ failed
A pending job older than 120 s or a claimed one older than 180 s is failed «Сканер не ответил…» the first time
anyone looks at the queue (the screen's poll, the agent's claim): nobody waits for a scan the storekeeper gave up on.
done and failed are final. A hand-uploaded or merged scan gets a job that is done from the start (`add_done_job`),
the handle the screen polls while the file is read. `result` keeps the recognition answer of a done job once it is
made in the background (a model takes 8–100 s). `attempts` — how many readings were started for it, written before each
(ATTEMPTS_MAX, then the job is answered «ошибка сервера»); `reread` — a job made to read a stored file once more, one waiting
job per file (0281);
finished jobs older than 30 days are purged on claim (their files stay: the delivery may link them); of an
answer that says a page is no УПД a short marker stays (`scan_foreign.marker`)."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import JSON, Boolean, CheckConstraint, DateTime, ForeignKey, Index, LargeBinary, SmallInteger, String, Text, Uuid, and_, case, delete, false, func, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.shared.advisory_lock import advisory_lock, advisory_lock_held, lock_key
from app.shared.clock import shop_ago
from app.shared.persistence import Base

from .scan_agents import BENCH_OLD_KIND, PC_KIND, ScanAgentInstallRow, ScanAgentRow, bench_pc, install_mark

PENDING_TIMEOUT = timedelta(seconds=120)
CLAIMED_TIMEOUT = timedelta(seconds=180)
KEEP_FINISHED = timedelta(days=30)
ATTEMPTS_MAX = 2  # readings started for one job; frozen in its CHECK (0281)
ERROR_MAX = 2000
SCANNER_MAX = 300
NO_ANSWER = "Сканер не ответил — проверьте агент на ПК склада"
CANCELLED = "Отменено"
NO_REASON = "Агент сканирования не прислал скан и не сказал почему"
VNA_NO_ANSWER = "ВАЦ не ответил — проверьте агент на выбранном ПК"
VNA_FILE_LIMIT = 2 * 1024 * 1024

# What a failed scan says to the person at «Поставка» (26.12.2026). The agent sends the Windows / WIA / eSCL text as it
# is and the column keeps it — that is the journal; `scan_failure_text` turns it into a reason and what to do when the
# job is read. A HRESULT code is matched too: it is the same in any Windows language.
SCAN_FAILURES: tuple[tuple[str, str], ...] = (
    (r"unknown error has occurred with the WIA|неизвестн\w+ ошибк\w+[^.]*WIA|0x80210001",
     "Сканер сообщил о неизвестной ошибке. Выключите и включите сканер, подождите минуту и нажмите «Сканировать» ещё раз"),
    (r"WIA device is busy|device is busy|устройство WIA занято|0x80210006",
     "Сканер занят. Дождитесь окончания печати или копирования и нажмите «Сканировать» ещё раз"),
    (r"warming up|0x80210007",
     "Сканер прогревается. Подождите минуту и нажмите «Сканировать» ещё раз"),
    (r"paper(?: is)? jam|jammed|0x80210002",
     "Замялась бумага. Достаньте лист из сканера и нажмите «Сканировать» ещё раз"),
    (r"no documents|out of paper|paper is empty|feeder is empty|0x80210003",
     "В податчике нет бумаги. Положите документ и нажмите «Сканировать» ещё раз"),
    (r"problem with the (?:scanner's )?paper|paper problem|0x80210004",
     "Сканер не смог взять бумагу. Поправьте лист и нажмите «Сканировать» ещё раз"),
    (r"cover(?:s)?(?: is| are)? open|0x80210016",
     "Открыта крышка сканера. Закройте крышку и нажмите «Сканировать» ещё раз"),
    (r"device is offline|device (?:was |is )?not found|no scanner|cannot communicate|unable to communicate"
     r"|нет связи со сканером|0x8021(?:0005|0009|000A|0015)",
     "Сканер не найден или выключен. Проверьте, что он включён и на связи (USB или сеть), и нажмите «Сканировать» ещё раз"),
    # A bare .NET «timed out» / «Unable to connect» is not here: an older agent reports a failed upload with those words.
    (r"сканер не отдал страницу: .*timed out|0x80070079",
     "Сканер не ответил вовремя. Выключите и включите сканер и нажмите «Сканировать» ещё раз"),
)
# Agent 2.16.2: the paper was scanned and the file did not reach ERP — not the scanner's fault.
NOT_SENT = "Скан сделан, но не отправлен в ERP"
NOT_RECEIVED = "Скан сделан, но ERP его не получила — повторите сканирование"
UNKNOWN_PREFIX = "Сканер не ответил: "
FIRST_ATTEMPT = " (первая попытка:"


def scan_failure_text(raw: str, unknown_prefix: str = UNKNOWN_PREFIX) -> str:
    """The stored reason of a failed scan as a person reads it, judged by the latest attempt only (the agent puts the
    first one after it, in brackets). A known failure — the table's words; ERP's and the agent's own Russian sentences
    stay; any other text is kept whole after `unknown_prefix` (empty where the screen has its own)."""
    last = raw.split(FIRST_ATTEMPT, 1)[0]
    if last.startswith(NOT_SENT):
        return NOT_RECEIVED
    for pattern, words in SCAN_FAILURES:
        if re.search(pattern, last, re.IGNORECASE):
            return words
    if not last or re.search("[а-яё]", last, re.IGNORECASE):
        return last
    return f"{unknown_prefix}{last}"


class AgentTokenRow(Base):
    """One credential per PC. Enrollment binds immediately; tokens issued by hand use first-heartbeat TOFU.

    TOFU trusts the first authenticated heartbeat, so legacy credentials must be kept private.
    A binding is never updated or transferred by heartbeat, claim or result.
    """

    __tablename__ = "warehouse_agent_tokens"
    __table_args__ = (
        CheckConstraint("trim(machine_id) <> ''", name="ck_warehouse_agent_tokens_machine"),
        Index("uq_warehouse_agent_tokens_machine", "machine_id", unique=True,
              sqlite_where=text("retired = 0"), postgresql_where=text("retired = false")),
    )

    token_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("identity_api_tokens.id", ondelete="CASCADE"), primary_key=True)
    machine_id: Mapped[str] = mapped_column(String(80), nullable=False)
    retired: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())


class AgentMachineRefused(Exception):
    """The authenticated token cannot act for the supplied PC (403)."""


# The bench right of an agent's key. Identity owns the list of scopes (`identity.application.API_TOKEN_SCOPES`); a test
# fails if its name for this right ever differs from this one.
VNA_CONTROL_SCOPE = "vna:control"
VNA_CONTROL_CLOSED = ("Ключу агента на этом ПК не открыто управление ВАЦ — переустановите агент командой с отметкой "
                      "«Стенд ВАЦ»")


def vna_control_allowed(uow, token_id: UUID, scopes) -> bool:
    """May this key drive the VNA bench: its own scope, or a key made before the right was separate (no install row of
    its id) — the bench PC works on until it is reinstalled."""
    if VNA_CONTROL_SCOPE in scopes:
        return True
    with uow:
        return _session(uow).get(ScanAgentInstallRow, token_id) is None


def _agent_machine_id(machine_id: str) -> str:
    machine_id = " ".join(machine_id.split())
    if not machine_id or len(machine_id) > 80 or machine_id.startswith("legacy:"):
        raise AgentMachineRefused("Нужен идентификатор ПК, привязанный к токену агента")
    return machine_id


def agent_machine(uow, token_id: UUID, machine_id: str, *, bind: bool = False) -> str:
    machine_id = _agent_machine_id(machine_id)
    with uow:
        session = _session(uow)
        lock = advisory_lock(session.get_bind(), lock_key("warehouse-agent-enroll", machine_id)) if bind else nullcontext()
        with lock:
            row = session.get(AgentTokenRow, token_id)
            if row is None and bind:
                try:
                    # PK/UNIQUE arbitrate simultaneous first heartbeats for either token or PC.
                    with session.begin_nested():
                        session.add(AgentTokenRow(token_id=token_id, machine_id=machine_id))
                        session.flush()
                except IntegrityError:
                    row = session.get(AgentTokenRow, token_id)
                    if row is None:
                        raise AgentMachineRefused("Этот ПК уже привязан к другому токену агента") from None
                else:
                    row = session.get(AgentTokenRow, token_id)
            if row is None:
                raise AgentMachineRefused("Сначала отправьте сведения агента о ПК")
            if row.retired or row.machine_id != machine_id:
                raise AgentMachineRefused("Токен агента отозван или привязан к другому ПК")
            uow.commit()
            return row.machine_id


BENCH_ADMIN_ONLY = "Это ПК стенда ВАЦ — команду выпускает суперадминистратор"


class InstallAlreadySpent(Exception):
    """The command has produced its key already (`key_of_install` names it)."""


def _refuse_enroll(session: Session, machine_id: str, *, may_replace: bool, kind: str) -> None:
    known = (session.get(ScanAgentRow, machine_id) is not None or session.scalar(
        select(AgentTokenRow.token_id).where(AgentTokenRow.machine_id == machine_id).limit(1)) is not None)
    bench = bench_pc(session, machine_id)
    if known and not may_replace:
        raise AgentMachineRefused(BENCH_ADMIN_ONLY if bench else
                                  "Агент на этом ПК уже установлен — переустановку выдаёт администратор")
    if bench and kind == PC_KIND:
        raise AgentMachineRefused("Этот ПК управляет ВАЦ — выпустите команду с отметкой «Стенд ВАЦ». "
                                  "Прежний агент работает")
    if not bench and kind == BENCH_OLD_KIND:
        raise AgentMachineRefused("За этим ПК не закреплён ВАЦ — выпустите обычную команду")


def check_enroll(uow, machine_id: str, *, may_replace: bool, kind: str) -> None:
    """The refusals of `enroll_agent` before a key is made for nothing; the lock there decides."""
    with uow:
        _refuse_enroll(_session(uow), _agent_machine_id(machine_id), may_replace=may_replace, kind=kind)


def bound_key(uow, machine_id: str) -> UUID | None:
    """The key bound to this PC now."""
    with uow:
        return _session(uow).scalar(select(AgentTokenRow.token_id).where(
            AgentTokenRow.machine_id == _agent_machine_id(machine_id), AgentTokenRow.retired.is_(False)))


def key_of_install(uow, install_id: UUID, machine_id: str) -> tuple[UUID, bool] | None:
    """The key this command gave the PC and whether it is still the PC's; None — the command has given none yet."""
    with uow:
        for row in _session(uow).scalars(select(AgentTokenRow).where(
                AgentTokenRow.machine_id == _agent_machine_id(machine_id))):
            if install_id in (install_mark(row.token_id, PC_KIND), install_mark(row.token_id, BENCH_OLD_KIND)):
                return row.token_id, not row.retired
    return None


def enroll_agent(uow, token_id: UUID, machine_id: str, revoke: Callable[[UUID], None], *, install_id: UUID,
                 may_replace: bool, kind: str = PC_KIND, arm: Callable[[Session], None] = lambda _session: None) -> None:
    """Only the redeemed install workflow may bind a new key; `may_replace` — its issuer is a superadministrator.

    A PC the ERP already knows (any key it ever had, or its report) changes its key only with `may_replace`: a right to
    scan sets up a new PC and never takes the place of an existing one. The bench PC is not silently left without its
    instrument: a command for an ordinary PC is refused there. The checks and the replacement share one lock per PC, and
    one command gives one key (InstallAlreadySpent). `arm` makes the key usable in the same transaction as its binding.
    Revoke before replacement; keep old bindings so even an in-flight old heartbeat cannot use TOFU again.
    If replacement fails, the old token stays revoked and the same command may be repeated until it expires.
    """
    machine_id = _agent_machine_id(machine_id)
    with uow:
        session = _session(uow)
        with advisory_lock(session.get_bind(), lock_key("warehouse-agent-enroll", machine_id)):
            if session.get(ScanAgentInstallRow, install_id) is None:
                raise InstallAlreadySpent
            _refuse_enroll(session, machine_id, may_replace=may_replace, kind=kind)
            old = session.scalar(select(AgentTokenRow).where(
                AgentTokenRow.machine_id == machine_id, AgentTokenRow.retired.is_(False)).with_for_update())
            if old is not None:
                revoke(old.token_id)
                old.retired = True
                session.flush()
            session.add(AgentTokenRow(token_id=token_id, machine_id=machine_id))
            session.flush()
            arm(session)
            # The mark of a current key: the spent install row takes the id of the key it produced.
            session.execute(update(ScanAgentInstallRow).where(ScanAgentInstallRow.id == install_id)
                            .values(id=install_mark(token_id, kind)).execution_options(synchronize_session=False))
            uow.commit()


PENDING, CLAIMED, DONE, FAILED = "pending", "claimed", "done", "failed"
OPEN_STATUSES = (PENDING, CLAIMED)
FINISHED_STATUSES = (DONE, FAILED)


def _default_purpose(context) -> str:
    """A row made without a purpose: a VNA capture is 'vna', anything else a УПД scan (as every row before 0214)."""
    return "vna" if context.get_current_parameters().get("kind") == "vna" else "upd"


class ScanJobRow(Base):
    """One press of «Отсканировать УПД» and where it is in the queue (migration 0145)."""

    __tablename__ = "warehouse_scan_jobs"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'claimed', 'done', 'failed')", name="ck_warehouse_scan_jobs_status"),
        CheckConstraint("file_id IS NULL OR status = 'done'", name="ck_warehouse_scan_jobs_file_only_done"),
        CheckConstraint("status <> 'done' OR (kind = 'scan' AND file_id IS NOT NULL) OR "
                        "(kind = 'vna' AND capture_content IS NOT NULL)", name="ck_warehouse_scan_jobs_done_file"),
        CheckConstraint("kind IN ('scan', 'vna')", name="ck_warehouse_scan_jobs_kind"),
        CheckConstraint("source IN ('s2vna', 'arinst')", name="ck_warehouse_scan_jobs_source"),
        # 0214: a plain scan (`purpose` 'plain', the МФУ card) carries its options and is never read (result stays '').
        CheckConstraint("(kind = 'scan' AND capture_content IS NULL AND instrument_id IS NULL AND vna_name = '' "
                        "AND capture_file_name = '' AND source = 's2vna' AND ((purpose = 'upd' AND capture_settings IS NULL) "
                        "OR (purpose = 'plain' AND capture_settings IS NOT NULL AND result = '' AND target_machine_id IS NOT NULL "
                        "AND target_scanner IS NOT NULL))) OR (kind = 'vna' AND file_id IS NULL AND result = '' "
                        "AND target_machine_id IS NOT NULL AND target_machine_id <> '' AND target_scanner IS NULL)",
                        name="ck_warehouse_scan_jobs_kind_payload"),
        CheckConstraint("purpose IN ('upd', 'plain', 'vna')", name="ck_warehouse_scan_jobs_purpose"),
        CheckConstraint("(purpose = 'vna' AND kind = 'vna') OR (purpose <> 'vna' AND kind = 'scan')",
                        name="ck_warehouse_scan_jobs_purpose_kind"),
        CheckConstraint("capture_content IS NULL OR (status = 'done' AND length(capture_content) BETWEEN 1 AND 2097152)",
                        name="ck_warehouse_scan_jobs_capture_size"),
        CheckConstraint("claimed_at IS NULL OR status <> 'pending'", name="ck_warehouse_scan_jobs_pending_unclaimed"),
        CheckConstraint(
            "(status <> 'claimed' AND status <> 'done') OR claimed_at IS NOT NULL",
            name="ck_warehouse_scan_jobs_claimed_at",
        ),
        CheckConstraint(
            "finished_at IS NULL OR status IN ('done', 'failed')", name="ck_warehouse_scan_jobs_finished_only_final",
        ),
        CheckConstraint(
            "(status <> 'done' AND status <> 'failed') OR finished_at IS NOT NULL",
            name="ck_warehouse_scan_jobs_final_finished",
        ),
        CheckConstraint("status <> 'failed' OR error <> ''", name="ck_warehouse_scan_jobs_failed_error"),
        CheckConstraint("result = '' OR status = 'done'", name="ck_warehouse_scan_jobs_result_only_done"),
        CheckConstraint(
            "target_scanner IS NULL OR (target_scanner <> '' AND target_machine_id IS NOT NULL)",
            name="ck_warehouse_scan_jobs_target_scanner",
        ),
        CheckConstraint("NOT reread OR (status = 'done' AND purpose = 'upd')", name="ck_warehouse_scan_jobs_reread"),
        CheckConstraint("attempts BETWEEN 0 AND 2 AND (attempts = 0 OR (status = 'done' AND purpose = 'upd'))",
                        name="ck_warehouse_scan_jobs_attempts"),
        CheckConstraint("picked_up_at IS NULL OR attempts > 0", name="ck_warehouse_scan_jobs_picked_up"),
        Index("ix_warehouse_scan_jobs_status_created", "status", "created_at"),
        # Two presses of «Прочитать заново», two people: one paid reading.
        Index("uq_warehouse_scan_jobs_reread_waiting", "file_id", unique=True,
              sqlite_where=text("reread AND result = ''"), postgresql_where=text("reread AND result = ''")),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    requested_by: Mapped[str] = mapped_column(String(255), nullable=False)
    # Identity belongs to another module; authorization compares this stable ID after loading the job by PK.
    requester_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    file_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("warehouse_receipt_files.id", ondelete="RESTRICT"), nullable=True,
    )
    # The selected PC (migration 0157); NULL belongs to pre-strict jobs, which now expire without being claimed.
    target_machine_id: Mapped[str | None] = mapped_column(
        String(80), ForeignKey("warehouse_scan_agents.machine_id", ondelete="RESTRICT"), nullable=True,
    )
    # «Своё устройство» (migration 0159): the scanner the person chose (WIA DeviceID or name, as the agent reported
    # it); NULL belongs to pre-strict jobs and no longer permits a first-scanner claim.
    target_scanner: Mapped[str | None] = mapped_column(String(SCANNER_MAX), nullable=True)
    error: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    result: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    kind: Mapped[str] = mapped_column(String(8), nullable=False, default="scan", server_default="scan")
    capture_content: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True, deferred=True)
    vna_name: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    source: Mapped[str] = mapped_column(String(8), nullable=False, default="s2vna", server_default="s2vna")
    capture_file_name: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    # Production owns instrument identity; the capture workflow validates it before enqueueing.
    instrument_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    capture_settings: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    # 0214: 'upd' — «Отсканировать УПД» (read by the model), 'plain' — a plain scan of the МФУ card, 'vna' — kind 'vna'.
    purpose: Mapped[str] = mapped_column(String(8), nullable=False, default=_default_purpose, server_default="upd")
    # 0281: made to read a stored file once more; and the readings started for the job, written before each.
    reread: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    attempts: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0, server_default="0")
    # 0281: the pickup of lost jobs started a paid reading then — its ceiling for a day is counted from here.
    picked_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


@dataclass(frozen=True)
class ScanJob:
    id: UUID
    status: str
    error: str
    file_id: UUID | None
    result: str  # the recognition answer as JSON text, '' — not made yet (or the job is not done)
    requested_by: str
    requester_id: UUID | None = None
    kind: str = "scan"
    vna_name: str = ""
    target_machine_id: str | None = None
    source: str = "s2vna"
    capture_file_name: str = ""
    instrument_id: UUID | None = None
    capture_settings: dict | None = None
    purpose: str = "upd"
    reread: bool = False
    finished_at: datetime | None = None


class ScanJobClosed(Exception):
    """The job is not waiting for this agent's answer: already done / failed (a retry, a timeout, a cancel), or never
    handed out (409)."""


def _session(uow) -> Session:
    session = getattr(uow, "session", None)
    if session is None:
        raise RuntimeError("Unit of Work has not been entered")
    return session


def _job(row: ScanJobRow) -> ScanJob:
    error = row.error or ""
    if row.kind == "scan":  # a VNA capture has its own reasons
        error = scan_failure_text(error)
    return ScanJob(id=row.id, status=row.status, error=error, file_id=row.file_id, result=row.result or "",
                   requested_by=row.requested_by, requester_id=row.requester_id, kind=row.kind, vna_name=row.vna_name,
                   target_machine_id=row.target_machine_id, source=row.source, capture_file_name=row.capture_file_name,
                   instrument_id=row.instrument_id, capture_settings=row.capture_settings, purpose=row.purpose,
                   reread=row.reread, finished_at=row.finished_at)


def _expire(session: Session, now: datetime) -> None:
    """Jobs nobody answered in time become failed «Сканер не ответил…» (persisted, so every reader sees the same)."""
    session.execute(
        update(ScanJobRow).where(or_(
            and_(ScanJobRow.status == PENDING, ScanJobRow.created_at < shop_ago(now, PENDING_TIMEOUT)),
            and_(ScanJobRow.status == CLAIMED, ScanJobRow.claimed_at < shop_ago(now, CLAIMED_TIMEOUT)),
        ))
        .values(status=FAILED, finished_at=now, error=case((ScanJobRow.kind == "vna", VNA_NO_ANSWER), else_=NO_ANSWER))
        .execution_options(synchronize_session=False)
    )


def _read(session: Session, job_id: UUID) -> ScanJob:
    row = session.get(ScanJobRow, job_id, populate_existing=True)
    if row is None:
        raise KeyError("Задание сканирования не найдено")
    return _job(row)


def create_job(uow, *, requested_by: str, now: datetime, target: str | None = None,
               scanner: str | None = None, kind: str = "scan", vna_name: str = "", source: str = "s2vna",
               instrument_id: UUID | None = None, requester_id: UUID | None = None,
               expected_vna_serial: str | None = None, settings: dict | None = None) -> ScanJob:
    """Create a pending job. Only a full `target` / `scanner` pair can be claimed; incomplete legacy rows expire.
    `settings` — a plain scan of the МФУ card (purpose 'plain', never read): its colour, dpi and the scan it continues."""
    if source not in ("s2vna", "arinst"):
        raise ValueError("Неизвестный источник ВАЦ")
    purpose = "vna" if kind == "vna" else "plain" if settings is not None else "upd"
    scanner = (scanner or "").strip()[:SCANNER_MAX] or None
    with uow:
        session = _session(uow)
        if expected_vna_serial is not None:
            from .devices import VnaBindingRow

            # Serialize enqueue with transfer and recheck the owner after routing's earlier read.
            owned = session.execute(update(VnaBindingRow).where(
                VnaBindingRow.serial == expected_vna_serial, VnaBindingRow.machine_id == target)
                .values(machine_id=target))
            if owned.rowcount != 1:
                raise ScanJobClosed("Привязка ВАЦ изменилась — проверьте прибор ещё раз")
        if kind == "vna":
            from app.workflows.vna_measurement_api import refuse_session_capture

            refuse_session_capture(session, instrument_id, expected_vna_serial or "", vna_name)
        row = ScanJobRow(id=uuid4(), status=PENDING, requested_by=requested_by[:255] or "—", created_at=now,
                         target_machine_id=target, target_scanner=scanner if target else None, error="", result="",
                         kind=kind, vna_name=vna_name, source=source, instrument_id=instrument_id, requester_id=requester_id,
                         purpose=purpose, capture_settings=settings)
        session.add(row)
        uow.commit()
    return _job(row)


def add_done_job(session: Session, *, file_id: UUID, requested_by: str, now: datetime, reread: bool = False) -> ScanJob:
    """Inside the transaction that stored a hand-uploaded (or merged) scan: a job that is done from the start — no
    agent takes it; the screen polls it for the reading like a scanner job (26.10: a model reads for 8–100 s). `reread` —
    the file is an old one, to be read once more."""
    row = ScanJobRow(id=uuid4(), status=DONE, requested_by=requested_by[:255] or "—", created_at=now, claimed_at=now,
                     finished_at=now, file_id=file_id, error="", result="", reread=reread)
    session.add(row)
    session.flush()
    return _job(row)


def get_job(uow, job_id: UUID, *, now: datetime) -> ScanJob:
    """The job as the screen polls it; an overdue one is failed on the way. KeyError — no such job."""
    with uow:
        session = _session(uow)
        _expire(session, now)
        job = _read(session, job_id)
        uow.commit()
    return job


def cancel_job(uow, job_id: UUID, *, now: datetime) -> ScanJob:
    """The storekeeper closed the window or pressed «Отмена»: an open job is failed «Отменено»; a finished one is
    returned as it is. KeyError — no such job."""
    with uow:
        session = _session(uow)
        _expire(session, now)
        session.execute(
            update(ScanJobRow).where(ScanJobRow.id == job_id, ScanJobRow.status.in_(OPEN_STATUSES))
            .values(status=FAILED, finished_at=now, error=CANCELLED)
            .execution_options(synchronize_session=False)
        )
        job = _read(session, job_id)
        uow.commit()
    return job


@dataclass(frozen=True)
class Claimed:
    id: UUID
    target_scanner: str | None  # the scanner the person chose; claims now require a nonempty scanner
    kind: str = "scan"
    source: str = "s2vna"
    settings: dict | None = None  # a plain scan's colour and dpi for the agent (0214); None — a УПД scan, as before


def _purge(session: Session, now: datetime) -> None:
    """Finished jobs past KEEP_FINISHED go. The question about a sheet that is no УПД stays with its document: of such an
    answer only the marker is left, once (it starts with its record, a whole answer does not)."""
    from .scan_foreign import marker  # it reads the jobs of this module

    old = and_(ScanJobRow.status.in_(FINISHED_STATUSES), ScanJobRow.finished_at < shop_ago(now, KEEP_FINISHED))
    asked = ScanJobRow.result.contains('"strange": [')  # the key: a value that reads «strange» is followed by no colon
    session.execute(delete(ScanJobRow).where(old, ~asked))
    whole = session.execute(select(ScanJobRow.id, ScanJobRow.result).where(old, asked, ~ScanJobRow.result.startswith('{"document"'))
                            .order_by(ScanJobRow.id).with_for_update(skip_locked=True)).all()
    for job_id, result in whole:
        session.execute(update(ScanJobRow).where(ScanJobRow.id == job_id).values(result=marker(result))
                        .execution_options(synchronize_session=False))


def claim(uow, *, now: datetime, machine_id: str | None = None, vna: bool = False, scan: bool = True) -> Claimed | None:
    """Claim the oldest complete PC/scanner pair targeted to this agent. Incomplete pre-strict jobs expire normally;
    no agent, including an old one without an id, may scan them. Only requested kinds are eligible.
    Finished jobs past KEEP_FINISHED go."""
    if not scan and not vna:
        return None
    with uow:
        session = _session(uow)
        _expire(session, now)
        _purge(session, now)
        claimed = None
        supported = (and_(ScanJobRow.kind == "scan", ScanJobRow.target_scanner.is_not(None), ScanJobRow.target_scanner != "")
                     if scan else false())
        if vna:
            supported = or_(supported, ScanJobRow.kind == "vna")
        mine = and_(ScanJobRow.target_machine_id.is_not(None), ScanJobRow.target_machine_id != "", supported,
                    ScanJobRow.target_machine_id == machine_id)
        for _attempt in range(5):  # another agent may take the same row between the read and the write
            candidate = session.execute(
                select(ScanJobRow.id, ScanJobRow.target_scanner, ScanJobRow.kind, ScanJobRow.source, ScanJobRow.purpose,
                       ScanJobRow.capture_settings).where(ScanJobRow.status == PENDING, mine)
                .order_by(ScanJobRow.created_at, ScanJobRow.id).limit(1)
                .with_for_update(skip_locked=True)
            ).first()
            if candidate is None:
                break
            taken = session.execute(
                update(ScanJobRow).where(ScanJobRow.id == candidate.id, ScanJobRow.status == PENDING)
                .values(status=CLAIMED, claimed_at=now)
                .execution_options(synchronize_session=False)
            )
            if taken.rowcount == 1:
                settings = candidate.capture_settings if candidate.purpose == "plain" else None
                claimed = Claimed(candidate.id, candidate.target_scanner, candidate.kind, candidate.source,
                                  {key: settings[key] for key in ("color", "dpi") if key in settings} if settings else None)
                break
        uow.commit()
    return claimed


def _closed(session: Session, job_id: UUID) -> ScanJobClosed:
    status = session.scalar(select(ScanJobRow.status).where(ScanJobRow.id == job_id))
    if status is None:
        raise KeyError("Задание сканирования не найдено")
    if status == PENDING:
        return ScanJobClosed("Задание сканирования не выдано агенту")
    return ScanJobClosed("Задание сканирования уже закрыто")


def open_for_result(session: Session, job_id: UUID, now: datetime) -> ScanJob:
    """Inside the caller's transaction: the claimed job the agent answers for. KeyError / ScanJobClosed otherwise."""
    _expire(session, now)
    job = _read(session, job_id)
    if job.status != CLAIMED:
        raise _closed(session, job_id)
    return job


def finish_with_file(session: Session, job_id: UUID, file_id: UUID, now: datetime) -> None:
    """Inside the transaction that stored the file: the claimed job becomes done. ScanJobClosed — it is not claimed
    any more (the caller's transaction is rolled back with the file)."""
    done = session.execute(
        update(ScanJobRow).where(ScanJobRow.id == job_id, ScanJobRow.status == CLAIMED)
        .values(status=DONE, finished_at=now, file_id=file_id, error="")
        .execution_options(synchronize_session=False)
    )
    if done.rowcount != 1:
        raise _closed(session, job_id)


def fail_job(uow, job_id: UUID, *, error: str, now: datetime) -> None:
    """The agent could not scan (no paper, scanner off, eSCL error) or sent a file ERP does not keep: failed with the
    reason. KeyError — no such job; ScanJobClosed — not claimed."""
    reason = " ".join(str(error or "").split())[:ERROR_MAX] or NO_REASON
    with uow:
        session = _session(uow)
        open_for_result(session, job_id, now)
        session.execute(
            update(ScanJobRow).where(ScanJobRow.id == job_id, ScanJobRow.status == CLAIMED)
            .values(status=FAILED, finished_at=now, error=reason)
            .execution_options(synchronize_session=False)
        )
        uow.commit()


@contextmanager
def recognition_lock(uow, file_id: UUID) -> Iterator[None]:
    """One reading of the FILE at a time across every API process (ERP_API_WORKERS > 1), whichever of its jobs asked: the
    upload's background task, the screen's poll, «Прочитать заново», the pickup and a merge that needs this sheet may land
    in different processes, and a model call is paid. This one waits — the merge, for its sheet."""
    with uow:
        bind = _session(uow).get_bind()
    with advisory_lock(bind, lock_key("warehouse-scan-recognition", file_id)):
        yield


@contextmanager
def recognition_try_lock(uow, file_id: UUID) -> Iterator[bool]:
    """The same lock as `recognition_lock` without waiting: False — somebody is reading this file now."""
    with uow:
        bind = _session(uow).get_bind()
    with advisory_lock(bind, lock_key("warehouse-scan-recognition", file_id), wait=False) as got:
        yield got


def being_read(session: Session, file_id: UUID) -> bool:
    """Is one of the file's jobs at it now — asked inside the caller's transaction."""
    return advisory_lock_held(session, lock_key("warehouse-scan-recognition", file_id))


@contextmanager
def pickup_try_lock(uow) -> Iterator[bool]:
    """One pickup of lost jobs at a time in the whole ERP: False — another process is at it."""
    with uow:
        bind = _session(uow).get_bind()
    with advisory_lock(bind, lock_key("warehouse-scan-pickup", "one"), wait=False) as got:
        yield got


def pickups_since(uow, moment: datetime) -> int:
    """How many readings the pickup may have started since `moment`: every start of the jobs it took counts, an earlier
    one of the same job too — the ceiling is never exceeded."""
    with uow:
        return _session(uow).scalar(select(func.coalesce(func.sum(ScanJobRow.attempts), 0)).where(
            ScanJobRow.picked_up_at >= moment))


def stored_result(uow, job_id: UUID) -> str:
    """The recognition answer stored for the job ('' — none yet)."""
    with uow:
        return _session(uow).scalar(select(ScanJobRow.result).where(ScanJobRow.id == job_id)) or ""


def start_attempt(uow, job_id: UUID, picked_up: datetime | None = None) -> bool:
    """Written before a reading starts: a file the process dies on is not read for ever. False — it was started
    ATTEMPTS_MAX times and none of them came to an answer. `picked_up` — the pickup starts a paid one."""
    with uow:
        started = _session(uow).execute(
            update(ScanJobRow).where(ScanJobRow.id == job_id, ScanJobRow.result == "", ScanJobRow.attempts < ATTEMPTS_MAX)
            .values(attempts=ScanJobRow.attempts + 1, **({"picked_up_at": picked_up} if picked_up else {}))
            .execution_options(synchronize_session=False)
        )
        uow.commit()
    return started.rowcount == 1


def save_result(uow, job_id: UUID, result: str) -> None:
    """The recognition answer of a done job, stored once (a second writer changes nothing)."""
    with uow:
        session = _session(uow)
        session.execute(
            update(ScanJobRow).where(ScanJobRow.id == job_id, ScanJobRow.status == DONE, ScanJobRow.result == "",
                                     ScanJobRow.purpose == "upd")
            .values(result=result)
            .execution_options(synchronize_session=False)
        )
        uow.commit()
