"""Установка агента ПК (owner 28.10.2026: «везде… универсальность, если вдруг ПК сменять»).

Whoever may scan («Сканирование документов» on edit) issues a one-time command for ONE named PC in the screen
(`POST /api/stock/scan/agent/install-token` `{pc_name, vna_control}` → the one-line PowerShell command, 15 minutes); on
that PC the command downloads `install.ps1` from this server, which

- makes the agent's key itself and stores it DPAPI-protected, then `POST /api/stock/scan/agent/enroll` `{install_token,
  machine_id, pc_name, key_hash}` (no login: the secret IS the credential, for one machine of that name) binds an API
  token in the name of the issuer to that key — the key itself never travels, and a lost answer is simply asked again;
- `GET /api/stock/scan/agent/pcs` (a superadministrator) — every PC with the agent, its key's form, term and state;
- `GET /api/stock/scan/agent/install.ps1`, `GET /api/stock/scan/agent/files/agent.ps1`, `GET /api/stock/scan/agent/manifest`
  (no login: the same files lie in the public repository) — the installer, the agent and its `{version, sha256}`.

Who may do what, checked at the redemption against the issuer as he is then:
- a PC the ERP has never seen — whoever may scan (the command itself is his);
- a PC it knows (`scan_jobs.enroll_agent`) and any key with the bench right `vna:control` — a superadministrator only;
- the bench PC while identity does not list that right — nobody, except when its key is dead, dying or never arrived: a
  superadministrator then gives it a key of the previous form (90 days, not renewed), or the bench could not come back.

The key lives AGENT_TOKEN_DAYS and every heartbeat moves that forward (`renew_agent_key`): a working PC never runs out,
one switched off for longer is reinstalled. A command is made only for an https address (or this very computer), and
`/enroll` answers only there.

It lives in workflows because it joins two modules: the warehouse owns the registry and the install tokens, identity
issues the API token. Keys issued before the install tokens named a PC keep their term and rights until the PC is
reinstalled (scan_agents, «two forms»). API tokens issued by hand are bound by their first heartbeat (TOFU)."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import exists, select, update
from sqlalchemy.exc import IntegrityError

from app.modules.identity.api import identity_uow_factory
from app.modules.identity.application import (
    API_TOKEN_SCOPES,
    IdentityValidationError,
    issue_api_token,
    revoke_api_token,
)
from app.modules.identity.domain import FULL_ACCESS_LEVELS
from app.modules.identity.infrastructure import IdentityApiTokenRow, IdentityUserRow
from app.modules.warehouse import agent_release, scan_agents
from app.modules.warehouse.api import warehouse_uow_factory
from app.modules.warehouse.scan_jobs import (
    BENCH_ADMIN_ONLY,
    VNA_CONTROL_SCOPE,
    AgentMachineRefused,
    InstallAlreadySpent,
    bound_key,
    check_enroll,
    enroll_agent,
    key_of_install,
)
from app.shared.clock import as_utc, shop_ahead, shop_moment, shop_now
from app.modules.warehouse.scan_jobs_api import scan_edit_principal
from app.shared.events import AuditEvent
from app.shared.http_auth import Principal
from app.shared.identity import Actor

router = APIRouter(prefix="/api/stock/scan/agent", tags=["warehouse"])
AGENT_SCOPES = ("labels:print", "scan:upload")
AGENT_TOKEN_DAYS = 90
BENCH_KEY_DAYS = 14  # before the bench right exists: how soon a dying key of the bench PC may be replaced
TOKEN_NAME = "Агент ПК "
RENEW_EVERY = timedelta(days=1)  # the heartbeat (every ~2 minutes) writes the new term at most once a day
NO_FILES = "Файлы агента не лежат на этом сервере"
NO_PC_NAME = ("Укажите имя ПК, на который ставится агент: буквы, цифры и дефис, без пробелов. Если поля для имени нет — "
              "обновите страницу")
HTTPS_ONLY = "Агент устанавливается только по https — откройте ERP по адресу https://… и выпустите команду там"
BENCH_NOT_READY = ("ПК стенда ВАЦ: переустановка — после включения права. Прежний агент на нём работает; если его ключ истечёт, "
                   "будет отозван или до конца срока останется меньше 15 суток, команда на этот ПК выпустится здесь же")
BENCH_RIGHT_HERE = "Право стенда ВАЦ уже включено — выпустите в ERP новую команду на этот ПК"
OLD_INSTALLER = "Установщик устарел — выпустите команду установки в ERP и выполните её целиком"
REPEAT = "Эта команда уже выполняется — повторите её через несколько секунд"
PCS_ADMIN_ONLY = "Список ПК с агентом открыт администратору"
NO_STORE = {"Cache-Control": "no-store"}
Now = Annotated[datetime, Depends(shop_now)]
WarehouseFactory = Annotated[Callable, Depends(warehouse_uow_factory)]
IdentityFactory = Annotated[Callable, Depends(identity_uow_factory)]
# Owner 28.10.2026 («каждый, кому доступна эта функция, может воспользоваться своим устройством»): whoever may scan
# («Сканирование документов» on edit) sets up the agent on a new PC; a token never passes (no scope named).
Installer = Annotated[Principal, Depends(scan_edit_principal)]


def _base(request: Request) -> str:
    """The server address for the new PC. TLS ends at Tailscale Funnel before Caddy, so the request reads «http»: a
    named host is always served over https (28.10.2026 — the first command said http://… and could not reach the
    server); a bare IP or localhost (the LAN, the preview) keeps what it came with."""
    url = request.base_url
    host = url.hostname or ""
    local = host == "localhost" or host.replace(".", "").isdigit() or ":" in host
    return str(url if local else url.replace(scheme="https")).rstrip("/")


def _safe_base(request: Request) -> str:
    """`_base` when nobody on the way can read what goes there: https, or this very computer (the demo stand).

    A named host reads «http» here even when it was opened over https (`_base`), so for a browser its own `Origin` says
    how the page was opened: `http://<name>/…` is refused. The installer sends no Origin and accepts https alone itself."""
    base = _base(request)
    if _this_computer(request.base_url.hostname or ""):
        return base
    origin = request.headers.get("origin", "").strip().lower()
    if base.startswith("https://") and not origin.startswith("http://"):
        return base
    raise HTTPException(status_code=409, detail=HTTPS_ONLY)


def _this_computer(host: str) -> bool:
    return host in ("localhost", "::1") or re.fullmatch(r"127(\.\d{1,3}){3}", host) is not None


def _superadministrator(identity_factory: Callable, user_id: UUID) -> bool:
    """By the stored level: «Режим админа» of a session does not count, a closed account has no rights."""
    with identity_factory() as uow:
        user = uow.identity.user_by_id(user_id)
        return user is not None and user.active and user.access_level in FULL_ACCESS_LEVELS


def bench_right_enabled() -> bool:
    """Identity lists the bench right: until then no key can carry it and the bench PC stays on its previous key."""
    return VNA_CONTROL_SCOPE in API_TOKEN_SCOPES


def install_command(base: str, secret: str, pc: str) -> str:
    """One line for a PowerShell window on the PC `pc`: TLS 1.2, the installer from this server, run with the secret."""
    return (
        'powershell -NoProfile -ExecutionPolicy Bypass -Command "'
        "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; "
        f"& ([scriptblock]::Create((Invoke-RestMethod '{base}/api/stock/scan/agent/install.ps1'))) "
        f"-Server '{base}' -Pc '{pc}' -InstallToken '{secret}'"
        '"'
    )


class InstallTokenInput(BaseModel):
    pc_name: str = Field(default="", max_length=128)
    vna_control: bool = False


@router.post("/install-token")
def new_install_token(request: Request, response: Response, person: Installer, now: Now, uow_factory: WarehouseFactory,
                      identity_factory: IdentityFactory, payload: InstallTokenInput | None = None) -> dict:
    wish = payload or InstallTokenInput()  # a page loaded before the update sends no body: it is told what to do
    pc = scan_agents.pc_key(wish.pc_name)
    if not pc:
        raise HTTPException(status_code=422, detail=NO_PC_NAME)
    base = _safe_base(request)
    benches = [row for row in _pcs(uow_factory, identity_factory, now)
               if row["bench"] and scan_agents.pc_key(row["pc"]) == pc]
    kind = scan_agents.PC_KIND
    if benches or wish.vna_control:
        if not _superadministrator(identity_factory, person.actor.id):
            raise HTTPException(status_code=403, detail=BENCH_ADMIN_ONLY)
        # The typed name of the bench PC leads where its row in the list does: the ERP knows it is the bench, mark or no mark.
        if bench_right_enabled():
            kind = scan_agents.BENCH_KIND
        elif any(row["reinstall"] for row in benches):
            kind = scan_agents.BENCH_OLD_KIND
        else:
            raise HTTPException(status_code=409, detail=BENCH_NOT_READY)
    secret, expires = scan_agents.issue_install(
        uow_factory(), created_by=person.actor.id, created_by_name=person.actor.name, pc_name=pc, kind=kind, now=now)
    response.headers.update(NO_STORE)
    return {"command": install_command(base, secret, pc), "expires_at": expires.isoformat(), "pc_name": pc, "key_kind": kind,
            "valid_minutes": int(scan_agents.INSTALL_TTL.total_seconds() // 60)}


class EnrollInput(BaseModel):
    install_token: str = Field(min_length=1, max_length=200)
    machine_id: str = Field(min_length=1, max_length=scan_agents.MACHINE_ID_MAX)
    pc_name: str = Field(default="", max_length=128)
    # The key is made on the PC and never leaves it: the server gets its SHA-256 — what it stores of any key.
    key_hash: str = Field(default="", max_length=64)


@router.post("/enroll")
def enroll(payload: EnrollInput, request: Request, response: Response, now: Now, warehouse_factory: WarehouseFactory,
           identity_factory: IdentityFactory) -> dict:
    """Binds the key the installer has made. A lost answer loses nothing: the same command with the same key from the same
    PC answers the same until the command expires or the key is used."""
    answer = {"ok": True, "server": _safe_base(request)}
    response.headers.update(NO_STORE)
    if re.fullmatch(r"[0-9a-f]{64}", payload.key_hash) is None:
        raise HTTPException(status_code=422, detail=OLD_INSTALLER)

    def redeemed() -> tuple[scan_agents.Install, bool]:
        install = scan_agents.redeem_install(
            warehouse_factory(), payload.install_token, payload.machine_id, payload.pc_name, now)
        return install, _given_already(install, payload, warehouse_factory, identity_factory, now)

    try:
        install, given = redeemed()
        if not given:
            try:
                _exchange(install, payload, warehouse_factory, identity_factory, now)
            except (AgentMachineRefused, InstallAlreadySpent, IntegrityError):
                # Two of the same command at once: the other one may have bound this very key meanwhile (the PC is then
                # «known» to this one) — the repeat gets the same answer, not a refusal.
                if not redeemed()[1]:
                    raise
    except (scan_agents.InstallRefused, AgentMachineRefused) as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except IdentityValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except (InstallAlreadySpent, IntegrityError) as error:
        raise HTTPException(status_code=503, detail=REPEAT) from error
    return answer


def _exchange(install: scan_agents.Install, payload: EnrollInput, warehouse_factory: Callable, identity_factory: Callable,
              now: datetime) -> None:
    superadministrator = _superadministrator(identity_factory, install.created_by)
    if install.kind != scan_agents.PC_KIND and not superadministrator:
        raise AgentMachineRefused(BENCH_ADMIN_ONLY)
    check_enroll(warehouse_factory(), payload.machine_id, may_replace=superadministrator, kind=install.kind)
    recovery: dict = {}
    if install.kind == scan_agents.BENCH_OLD_KIND:
        if bench_right_enabled():
            raise AgentMachineRefused(BENCH_RIGHT_HERE)
        recovery = _bench_recovery(warehouse_factory, identity_factory, payload.machine_id, now)
        if not recovery:
            raise AgentMachineRefused(BENCH_NOT_READY)
    _give_key(install, payload, superadministrator, recovery, warehouse_factory, identity_factory, now)


def _bench_recovery(warehouse_factory: Callable, identity_factory: Callable, machine_id: str, now: datetime) -> dict:
    """Why the bench PC may get a key of the previous form (`_key_trouble`), for the journal; {} — it may not."""
    token_id = bound_key(warehouse_factory(), machine_id)
    with identity_factory() as uow:
        token, issuer_active = _keys(uow.session, [token_id] if token_id else []).get(token_id, (None, None))
        trouble = _key_trouble(token, issuer_active, now)
        if trouble == "ending":
            return {"key_state": trouble, "days_left": _days_left(token, now)}
        return {"key_state": trouble} if trouble else {}


def _given_already(install: scan_agents.Install, payload: EnrollInput, warehouse_factory: Callable,
                   identity_factory: Callable, now: datetime) -> bool:
    """Has this command given exactly this key to this PC, and the key waits for its first use."""
    given = key_of_install(warehouse_factory(), install.id, payload.machine_id)
    if given is None:
        return False
    token_id, current = given
    with identity_factory() as uow:
        token = uow.session.get(IdentityApiTokenRow, token_id)
        waiting = (token is not None and current and token.token_hash == payload.key_hash and token.last_used_at is None
                   and token.revoked_at is None and as_utc(token.expires_at) > as_utc(now))
    if not waiting:
        raise scan_agents.InstallRefused("Команда установки уже использована — выпустите новую в ERP")
    return True


def _give_key(install: scan_agents.Install, payload: EnrollInput, superadministrator: bool, recovery: dict,
              warehouse_factory: Callable, identity_factory: Callable, now: datetime) -> None:
    actor = Actor(id=install.created_by, name=install.created_by_name, department="")
    scopes = (*AGENT_SCOPES, VNA_CONTROL_SCOPE) if install.kind == scan_agents.BENCH_KIND else AGENT_SCOPES
    issued = issue_api_token(TOKEN_NAME + scan_agents.pc_key(payload.pc_name), scopes, AGENT_TOKEN_DAYS,
                             actor, now, identity_factory())

    def revoke(token_id: UUID) -> None:
        revoke_api_token(token_id, actor, now, identity_factory())

    warehouse_uow = warehouse_factory()

    def arm(session) -> None:
        # The secret identity made is dropped unseen: the row answers to the PC's own key from the moment it is bound.
        session.execute(update(IdentityApiTokenRow).where(IdentityApiTokenRow.id == issued.token.id)
                        .values(token_hash=payload.key_hash).execution_options(synchronize_session=False))
        if recovery:
            warehouse_uow.audit.add(AuditEvent(
                id=uuid4(), aggregate_id=issued.token.id, event_type="warehouse.agent_bench_key_recovered", actor=actor,
                occurred_at=now, details={"pc": scan_agents.pc_key(payload.pc_name), "key_kind": "old_form", **recovery}))

    try:
        enroll_agent(warehouse_uow, issued.token.id, payload.machine_id, revoke, install_id=install.id,
                     may_replace=superadministrator, kind=install.kind, arm=arm)
    except (AgentMachineRefused, InstallAlreadySpent, IntegrityError):
        revoke(issued.token.id)
        raise


def _key_state(token: IdentityApiTokenRow | None, issuer_active: bool | None, now: datetime) -> str:
    """Why the server would refuse the key, in the order `resolve_api_token` checks it; «active» — it would not."""
    if token is None:
        return "none"
    if token.revoked_at is not None:
        return "revoked"
    if as_utc(token.expires_at) <= as_utc(now):
        return "expired"
    return "active" if issuer_active else "issuer_closed"


def _days_left(token: IdentityApiTokenRow, now: datetime) -> int:
    return (as_utc(token.expires_at) - as_utc(now)).days


def _key_trouble(token: IdentityApiTokenRow | None, issuer_active: bool | None, now: datetime) -> str:
    """What lets the bench PC be given a key of the previous form before the bench right exists: its key is dead
    (`_key_state`), «not_arrived» — given out and never used, «ending» — BENCH_KEY_DAYS whole days or less; '' — nothing."""
    state = _key_state(token, issuer_active, now)
    if state != "active":
        return state
    if token.last_used_at is None:
        return "not_arrived"
    return "ending" if _days_left(token, now) <= BENCH_KEY_DAYS else ""


def _keys(session, token_ids) -> dict:
    return {token.id: (token, active) for token, active in session.execute(
        select(IdentityApiTokenRow, IdentityUserRow.active)
        .outerjoin(IdentityUserRow, IdentityUserRow.id == IdentityApiTokenRow.created_by)
        .where(IdentityApiTokenRow.id.in_(token_ids)))}


def _pcs(warehouse_factory: Callable, identity_factory: Callable, now: datetime) -> list[dict]:
    pcs = scan_agents.agent_list(warehouse_factory(), now=now)
    listed = []
    with identity_factory() as uow:
        keys = _keys(uow.session, [pc.token_id for pc in pcs if pc.token_id])
        for pc in pcs:
            token, issuer_active = keys.get(pc.token_id, (None, None))
            state = _key_state(token, issuer_active, now)
            if not pc.pc and state != "active":
                continue  # a key that was given out, never reached its PC and is dead: nothing to do about it
            # The bench PC waits for the right — unless its key fails: then the previous form again, or the bench would stand.
            reinstall = not pc.bench or bench_right_enabled() or bool(_key_trouble(token, issuer_active, now))
            listed.append({
                "pc": pc.pc or token.name.removeprefix(TOKEN_NAME), "version": pc.version, "live": pc.live,
                "last_seen": shop_moment(pc.last_seen).isoformat() if pc.last_seen else None,
                "bench": pc.bench, "old_key": pc.old_key, "key_state": state, "reinstall": reinstall,
                "unused": state == "active" and token.last_used_at is None, "repeatable": pc.repeatable,
                "expires_at": as_utc(token.expires_at).isoformat() if token else None,
                "days_left": _days_left(token, now) if state == "active" else None})
    return listed


@router.get("/pcs")
def agent_pcs(person: Installer, now: Now, warehouse_factory: WarehouseFactory, identity_factory: IdentityFactory) -> dict:
    """The PCs with the agent and their keys — for the one who may reinstall them. `days_left` — whole days of an active
    key; `unused` — given out, the PC has not come with it yet (`repeatable` — its command still works); `reinstall` — may a command be issued for the PC now;
    `bench_ready` — does the bench right exist."""
    if not _superadministrator(identity_factory, person.actor.id):
        raise HTTPException(status_code=403, detail=PCS_ADMIN_ONLY)
    return {"pcs": _pcs(warehouse_factory, identity_factory, now), "bench_ready": bench_right_enabled()}


def pc_key_problem(uow_factory: Callable, pc_name: str, now: datetime) -> str:
    """Why the key of the PC `pc_name` is refused — «expired» / «revoked» / «issuer_closed»; '' — it is not, or unknown."""
    token_id = scan_agents.named_pc_key(uow_factory(), pc_name) if pc_name else None
    if token_id is None:
        return ""
    with uow_factory() as uow:
        state = _key_state(*_keys(uow.session, [token_id]).get(token_id, (None, None)), now)
    return state if state in ("expired", "revoked", "issuer_closed") else ""


def renew_agent_key(uow, token_id: UUID, now: datetime) -> None:
    """A heartbeat of an enrolled key: its term runs AGENT_TOKEN_DAYS from now (one conditional UPDATE, once a day).
    Keys without an install row of their id (`scan_agents`, the old form) and revoked ones are left as they are."""
    until = shop_ahead(as_utc(now), timedelta(days=AGENT_TOKEN_DAYS))
    with uow:
        renewed = uow.session.execute(update(IdentityApiTokenRow).where(
            IdentityApiTokenRow.id == token_id, IdentityApiTokenRow.revoked_at.is_(None),
            IdentityApiTokenRow.expires_at < until - RENEW_EVERY,
            exists().where(scan_agents.ScanAgentInstallRow.id == token_id))
            .values(expires_at=until).execution_options(synchronize_session=False))
        if renewed.rowcount:
            uow.commit()


def _file(name: str, *, media: str, strip_bom: bool = False) -> Response:
    content = agent_release.read_file(name)
    if content is None:
        raise HTTPException(status_code=404, detail=NO_FILES)
    if strip_bom and content.startswith(b"\xef\xbb\xbf"):
        content = content[3:]
    return Response(content, media_type=media, headers={"Cache-Control": "no-store"})


@router.get("/install.ps1")
def installer() -> Response:
    # Without the BOM: the text is run from memory (`[scriptblock]::Create`), where a BOM would stand before `param`.
    return _file("install.ps1", media="text/plain; charset=utf-8", strip_bom=True)


@router.get("/files/agent.ps1")
def agent_file() -> Response:
    return _file("agent.ps1", media="application/octet-stream")


@router.get("/manifest")
def manifest() -> dict:
    current = agent_release.release()
    if current is None:
        raise HTTPException(status_code=404, detail=NO_FILES)
    return {"version": current.version, "sha256": current.sha256, "size": current.size,
            "path": "/api/stock/scan/agent/files/agent.ps1"}
