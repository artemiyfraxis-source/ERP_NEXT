"""Сканер с любого ПК (owner 28.10.2026: «везде… универсальность, если вдруг ПК сменять»): the registry of scan agents.

Every PC that scans runs the same agent (`tools/print-agent`). It names itself (the Windows MachineGuid + the PC name),
and every ~2 minutes reports its version, the WIA scanners it sees right now (none — an empty list) and its LAN address;
the server adds the address it saw the agent from (`request.client.host`, the real one through Caddy's X-Forwarded-For).
A button press queues only an explicit PC/scanner pair on a live agent running strict selection (2.2.0+). A missing,
offline, outdated or incomplete choice returns «choose» / «no_agent» without a command; browser IP never proves a local
PC. Incomplete legacy jobs expire without being claimed; no new untargeted scan is created here.
`agent_list` and chooser responses carry PC/scanner identities, version and liveness for an honest selection.

Install tokens (`issue_install` / `redeem_install`): a one-time secret for ONE named PC, valid INSTALL_TTL. The stored
SHA-256 covers the secret, the PC name and whether the key may drive the VNA bench, so another PC name finds no row and
the bench right cannot be added later. The install script redeems it once — the conditional UPDATE lets exactly one
caller win — and gets the agent's API token from the caller (workflows/scan_agent_install.py).

The two forms of an agent's key: enrollment gives the spent install row the id of the key it produced
(`scan_jobs.enroll_agent`), so a key with an install row of its own id is a current one; any other bound key was made
before that (or by hand) — it keeps working and is shown as «старый ключ — переустановите» (`agent_list`). Install rows
of live keys must therefore never be purged."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import Boolean, CheckConstraint, DateTime, String, Text, Uuid, literal, select, update
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.shared.clock import as_utc
from app.shared.persistence import Base

LIVE_FOR = timedelta(minutes=3)
TOUCH_EVERY = timedelta(seconds=30)  # a claim (every 3 s) rewrites last_seen at most this often
INSTALL_TTL = timedelta(minutes=15)
INSTALL_PREFIX = "frxi_"
LEGACY_PREFIX = "legacy:"
MACHINE_ID_MAX = 80
PC_NAME_SHAPE = re.compile(r"[\w-]{1,63}")  # goes into a PowerShell line: no quotes, spaces or signs
PC_NAME_KEPT = 15  # %COMPUTERNAME% is the NetBIOS name: the first 15 characters, upper case
STRICT_SCANNER_VERSION = (2, 2, 0)

AGENT, LEGACY, CHOOSE, NO_AGENT = "agent", "legacy", "choose", "no_agent"


class ScanAgentRow(Base):
    """One PC with the scan agent (migration 0157)."""

    __tablename__ = "warehouse_scan_agents"
    __table_args__ = (CheckConstraint("machine_id <> ''", name="ck_warehouse_scan_agents_machine_id"),)

    machine_id: Mapped[str] = mapped_column(String(MACHINE_ID_MAX), primary_key=True)
    pc_name: Mapped[str] = mapped_column(String(128), nullable=False, default="", server_default="")
    version: Mapped[str] = mapped_column(String(32), nullable=False, default="", server_default="")
    ip_seen: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    ip_lan: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    scanners: Mapped[str] = mapped_column(Text, nullable=False, default="[]", server_default="[]")
    legacy: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ScanAgentInstallRow(Base):
    """A one-time install token (migration 0157): the hash only; used once, then dead. After the enrollment its id is the
    id of the API token it produced (the mark of a current key)."""

    __tablename__ = "warehouse_scan_agent_installs"
    __table_args__ = (
        CheckConstraint(
            "(used_at IS NULL AND used_by_machine IS NULL) OR (used_at IS NOT NULL AND used_by_machine IS NOT NULL)",
            name="ck_warehouse_scan_agent_installs_used_pair",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_by: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    created_by_name: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    used_by_machine: Mapped[str | None] = mapped_column(String(MACHINE_ID_MAX), nullable=True)


@dataclass(frozen=True)
class AgentInfo:
    id: str
    pc: str
    scanners: list[dict[str, str]]
    version: str
    ip: str
    live: bool
    last_seen: str

    def view(self) -> dict:
        return {"id": self.id, "pc": self.pc, "scanners": self.scanners, "version": self.version,
                "live": self.live, "last_seen": self.last_seen}


@dataclass(frozen=True)
class Routing:
    kind: str  # agent / legacy / choose / no_agent
    agent_id: str | None = None
    agents: list[AgentInfo] = field(default_factory=list)  # choose: who to pick from
    idle: list[str] = field(default_factory=list)  # no_agent: PCs with a live agent but no scanner
    scanner: str | None = None  # agent: the exact scanner selected by the person


class InstallRefused(Exception):
    """The install token is unknown, used, expired or made for another PC (403)."""


@dataclass(frozen=True)
class Install:
    """A redeemed install token: who issued it and whether the key may drive the VNA bench."""

    id: UUID
    created_by: UUID
    created_by_name: str
    vna_control: bool


def pc_key(name: str) -> str:
    """The PC name as Windows itself reports it (%COMPUTERNAME%); '' — not a PC name."""
    name = str(name or "").strip()
    return name.upper()[:PC_NAME_KEPT] if PC_NAME_SHAPE.fullmatch(name) else ""


def _session(uow) -> Session:
    session = getattr(uow, "session", None)
    if session is None:
        raise RuntimeError("Unit of Work has not been entered")
    return session


def _clean(text: object, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


def scanner_list(raw: str) -> list[dict[str, str]]:
    """The scanners an agent reported, as `[{id, name}]` (an id may be '' — an agent that sent names only)."""
    try:
        data = json.loads(raw or "[]")
    except ValueError:
        return []
    found = []
    for item in data if isinstance(data, list) else []:
        name = str((item.get("name") if isinstance(item, dict) else item) or "").strip()
        if name:
            found.append({"id": str(item.get("id") or "").strip() if isinstance(item, dict) else "", "name": name})
    return found


def matching_scanner(raw: str, wanted: str) -> str | None:
    """The agent's scanner the person chose (`wanted` = its id or name) as the agent will look it up — its WIA DeviceID,
    or its name when it reported none; None means no unambiguous match and prevents creating a job."""
    wanted = _clean(wanted, 300)
    if not wanted:
        return None
    scanners = scanner_list(raw)
    by_id = [scanner for scanner in scanners if scanner["id"] == wanted]
    matches = by_id or [scanner for scanner in scanners if scanner["name"] == wanted]
    if len(matches) == 1:
        return matches[0]["id"] or matches[0]["name"]
    return None


def scanner_names(raw: str) -> list[str]:
    return [scanner["name"] for scanner in scanner_list(raw)]


def _info(row: ScanAgentRow, *, live: bool) -> AgentInfo:
    return AgentInfo(id=row.machine_id, pc=row.pc_name or row.machine_id, scanners=scanner_list(row.scanners),
                     version=row.version, ip=row.ip_seen, live=live, last_seen=row.last_seen.isoformat())


def strict_scanner_version(version: str) -> bool:
    return bool(re.fullmatch(r"\d+\.\d+\.\d+", version)) and tuple(map(int, version.split("."))) >= STRICT_SCANNER_VERSION


def heartbeat(uow, *, machine_id: str, pc_name: str, version: str, ip_seen: str, ip_lan: str, scanners: list,
              now: datetime, vna: dict | None = None, vna_sources: list[str] | None = None) -> None:
    """Record the PC and its complete device report (start, then every ~2 min)."""
    # These registries refer to ScanAgentRow; load them after this module's models are defined.
    from . import devices, vna_jobs

    machine_id = _clean(machine_id, MACHINE_ID_MAX)
    if not machine_id or machine_id.startswith(LEGACY_PREFIX):
        raise ValueError("Нужен machine_id агента")
    cleaned = []
    for item in scanners[:20]:
        name = _clean(item.get("name") if isinstance(item, dict) else item, 200)
        if name:
            cleaned.append({"id": _clean(item.get("id", "") if isinstance(item, dict) else "", 300), "name": name})
    values = dict(pc_name=_clean(pc_name, 128), version=_clean(version, 32), ip_seen=_clean(ip_seen, 64),
                  ip_lan=_clean(ip_lan, 64), scanners=json.dumps(cleaned, ensure_ascii=False), legacy=False,
                  last_seen=now)
    with uow:
        session = _session(uow)
        row = session.get(ScanAgentRow, machine_id)
        if row is None:
            session.add(ScanAgentRow(machine_id=machine_id, first_seen=now, **values))
        else:
            for key, value in values.items():
                setattr(row, key, value)
        uow.commit()
    vna_jobs.heartbeat(uow, machine_id, vna, now, vna_sources)
    devices.heartbeat(uow, machine_id, cleaned, vna, vna_sources, now)


def touch(uow, *, machine_id: str | None, host: str, ip_seen: str, now: datetime) -> str | None:
    """A claim: the agent is alive. An agent with an id keeps its row fresh (at most every TOUCH_EVERY; an unknown id —
    a minimal row, its heartbeat follows); one without an id (the old version) keeps its `legacy:<host>` row. Returns
    the id the claim is made under (None — a legacy claim: untargeted jobs only)."""
    machine_id = _clean(machine_id, MACHINE_ID_MAX)
    if machine_id.startswith(LEGACY_PREFIX):
        machine_id = ""
    legacy = not machine_id
    key = LEGACY_PREFIX + (_clean(host, 100) or "?") if legacy else machine_id
    with uow:
        session = _session(uow)
        row = session.get(ScanAgentRow, key, populate_existing=True)
        if row is None:
            session.add(ScanAgentRow(machine_id=key, pc_name=_clean(host, 128), ip_seen=_clean(ip_seen, 64),
                                     legacy=legacy, first_seen=now, last_seen=now))
        else:
            fresh = session.execute(select(ScanAgentRow.machine_id).where(
                ScanAgentRow.machine_id == key, ScanAgentRow.last_seen >= now - TOUCH_EVERY)).first()
            if fresh is None:
                row.last_seen = now
                row.ip_seen = _clean(ip_seen, 64)
        uow.commit()
    return None if legacy else key


def _live(session: Session, now: datetime, *, legacy: bool) -> list[ScanAgentRow]:
    return list(session.scalars(
        select(ScanAgentRow).where(ScanAgentRow.legacy.is_(legacy), ScanAgentRow.last_seen >= now - LIVE_FOR)
        .order_by(ScanAgentRow.pc_name, ScanAgentRow.machine_id)))


def route(uow, *, browser_ip: str, remembered: str, now: datetime, scanner: str = "") -> Routing:
    """Queue only an explicit PC/scanner pair on a live agent with strict selection support.

    Browser addresses (including a shared external IP) do not prove which PC the person uses. A stale, incomplete
    or invalid choice returns the chooser; legacy agents cannot safely accept new untargeted scan commands.
    """
    with uow:
        session = _session(uow)
        live = _live(session, now, legacy=False)
        rows = list(session.scalars(select(ScanAgentRow).where(ScanAgentRow.legacy.is_(False))
                                    .order_by(ScanAgentRow.pc_name, ScanAgentRow.machine_id)))
        live_ids = {row.machine_id for row in live}
        choices = [_info(row, live=row.machine_id in live_ids) for row in rows if scanner_names(row.scanners)]
        idle = [row.pc_name or row.machine_id for row in live if not scanner_names(row.scanners)]
        selected = next((row for row in live if row.machine_id == remembered), None)
        if selected is not None and strict_scanner_version(selected.version):
            target = matching_scanner(selected.scanners, scanner)
            if target:
                return Routing(AGENT, selected.machine_id, scanner=target)
    if choices:
        return Routing(CHOOSE, agents=sorted(choices, key=lambda agent: not agent.live))
    return Routing(NO_AGENT, idle=idle)


@dataclass(frozen=True)
class AgentPc:
    """One PC with the agent for the administrator's list; the key's term and state are identity's (workflows)."""

    pc: str
    version: str
    live: bool
    last_seen: datetime
    token_id: UUID | None  # the key bound to the PC; None — it has none
    old_key: bool  # bound before the install tokens named the PC: works until the PC is reinstalled
    bench: bool  # the VNA bench (`bench_pc`)


def bench_pc(session: Session, machine_id: str) -> bool:
    """Is a VNA assigned to this PC. The assignment stays while S2VNA is closed and the instrument is off (the last
    report's capabilities do not), moves only by the administrator's transfer, and bench commands go by it alone."""
    from .devices import VnaBindingRow  # that module refers to this one's tables

    return session.scalar(select(VnaBindingRow.serial).where(VnaBindingRow.machine_id == machine_id).limit(1)) is not None


def bench_pc_named(uow, pc_name: str) -> bool:
    """Is this the name of a VNA bench PC (as Windows reports it)."""
    from .devices import VnaBindingRow

    with uow:
        names = _session(uow).scalars(select(ScanAgentRow.pc_name).join(
            VnaBindingRow, VnaBindingRow.machine_id == ScanAgentRow.machine_id))
        return pc_key(pc_name) in {pc_key(name) for name in names}


def agent_list(uow, *, now: datetime) -> list[AgentPc]:
    """Every PC with the agent — live first, then by name."""
    from .devices import VnaBindingRow
    from .scan_jobs import AgentTokenRow

    with uow:
        session = _session(uow)
        live = {row.machine_id for row in _live(session, now, legacy=False)}
        benches = set(session.scalars(select(VnaBindingRow.machine_id)))
        rows = session.execute(
            select(ScanAgentRow, AgentTokenRow.token_id, ScanAgentInstallRow.id)
            .outerjoin(AgentTokenRow, (AgentTokenRow.machine_id == ScanAgentRow.machine_id)
                       & AgentTokenRow.retired.is_(False))
            .outerjoin(ScanAgentInstallRow, ScanAgentInstallRow.id == AgentTokenRow.token_id)
            .where(ScanAgentRow.legacy.is_(False))
            .order_by(ScanAgentRow.pc_name, ScanAgentRow.machine_id))
        found = [AgentPc(pc=row.pc_name or row.machine_id, version=row.version, live=row.machine_id in live,
                         last_seen=row.last_seen, token_id=token_id, bench=row.machine_id in benches,
                         old_key=token_id is not None and install_id is None)
                 for row, token_id, install_id in rows]
    return sorted(found, key=lambda agent: not agent.live)


def _install_hash(secret: str, pc: str, vna_control: bool) -> str:
    text = "\n".join((secret, pc, "vna" if vna_control else "pc"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def issue_install(uow, *, created_by: UUID, created_by_name: str, pc_name: str, vna_control: bool = False,
                  now: datetime) -> tuple[str, datetime]:
    """A fresh one-time install secret for the PC `pc_name` and when it dies."""
    pc = pc_key(pc_name)
    if not pc:
        raise ValueError("Нужно имя ПК")
    secret = INSTALL_PREFIX + secrets.token_urlsafe(24)
    now = as_utc(now)  # a term is an instant: the shop's wall clock jumps twice a year
    expires = now + INSTALL_TTL
    with uow:
        _session(uow).add(ScanAgentInstallRow(
            id=uuid4(), token_hash=_install_hash(secret, pc, vna_control), created_by=created_by,
            created_by_name=created_by_name[:255] or "—", created_at=now, expires_at=expires))
        uow.commit()
    return secret, expires


def redeem_install(uow, secret: str, machine_id: str, pc_name: str, now: datetime) -> Install:
    """Spends the secret once (the conditional UPDATE: a second caller finds it used). InstallRefused — unknown, used,
    expired or issued for another PC name."""
    machine_id = _clean(machine_id, MACHINE_ID_MAX)
    if not machine_id or not secret.startswith(INSTALL_PREFIX) or len(secret) > 200:
        raise InstallRefused("Токен установки недействителен")
    now = as_utc(now)
    bench, plain = (_install_hash(secret, pc_key(pc_name), kind) for kind in (True, False))
    with uow:
        session = _session(uow)
        taken = session.execute(
            update(ScanAgentInstallRow).where(
                ScanAgentInstallRow.token_hash.in_((bench, plain)), ScanAgentInstallRow.used_at.is_(None),
                ScanAgentInstallRow.expires_at > now)
            .values(used_at=now, used_by_machine=machine_id).execution_options(synchronize_session=False))
        if taken.rowcount != 1:
            raise InstallRefused("Команда установки выпущена для другого ПК, уже использована или истекла — "
                                 "выпустите новую в ERP")
        row = session.execute(select(
            ScanAgentInstallRow.id, ScanAgentInstallRow.created_by, ScanAgentInstallRow.created_by_name,
            (ScanAgentInstallRow.token_hash == literal(bench)).label("vna_control")).where(
            ScanAgentInstallRow.token_hash.in_((bench, plain)))).one()
        uow.commit()
    return Install(row.id, row.created_by, row.created_by_name, bool(row.vna_control))
