"""The exchange between ERP and the agent on a machine PC (`/api/production/machines/agent/…`): two forms.

- `signed` — the agent proves it holds the token without sending it, and ERP signs its answer, so the agent runs only a
  command ERP gave to this very request. Plain HMAC-SHA256: the PC of ОБ.019 (Windows 7, PowerShell 2) has no TLS 1.2.
  Agent side — `tools/machine-agent/erp-channel.ps1`; both sides keep the test vector of tests/workflows/test_machine_channel.py.
- `token` — `Authorization: Bearer <token>`, as before; the answer carries no signature. Accepted until the machine is
  named in `ERP_MACHINE_SIGNED_ONLY` (docs/feature-flags.md), then refused with 403.

The key is the SHA-256 of the token, which ERP already stores (`identity_api_tokens.token_hash`); the secret itself never
travels. Request: `Authorization: ERP-HMAC-SHA256 <key id>.<unix time>.<nonce>.<mac>`, the MAC over
`erp-machine-1 / request / method / path / time / nonce / sha256(body)`. Answer (errors too): `X-ERP-Answer: <unix
time>.<mac>`, the MAC over `erp-machine-1 / answer / path / the request's nonce / status / time / sha256(body)`; lines
joined by LF. The key id is a MAC of a fixed text: it names the token and says nothing about the key.

A request is good for `WINDOW` seconds and once: the nonce is remembered in a folder all API processes of the server
share. A PC whose clock is off gets a signed 401 with ERP's time and asks again by it.

The form an agent used last, refused requests of its own token included, is kept as the journal event
`production.machine_channel`, written only when it changes (an agent that never signed has none); the machine card shows
it. A name in the switch that is no machine with an agent switches nothing: the API warns at start and in the list."""

from __future__ import annotations

import hmac
import logging
import os
import re
import shutil
import tempfile
from collections.abc import Callable
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.modules.identity.application import API_TOKEN_TOUCH, service_principal
from app.modules.production import machines as rules
from app.shared.clock import as_utc, shop_now
from app.shared.events import AuditEvent
from app.shared.http_auth import Principal
from app.shared.persistence import AuditEventRow

log = logging.getLogger(__name__)

SIGNED, TOKEN = "signed", "token"
SCHEME = "ERP-HMAC-SHA256"
ANSWER_HEADER = "X-ERP-Answer"
PROTOCOL = "erp-machine-1"
WINDOW = 30  # seconds between the agent's time (corrected by ERP's) and ERP's
SIGNED_ONLY_ENV = "ERP_MACHINE_SIGNED_ONLY"
INVALID_TOKEN = "Токен API недействителен"

EVENT = "production.machine_channel"
SNAPSHOTS, COMMANDS = "snapshots", "commands"  # the two programs on the PC of ОБ.019 exchange on their own
FORM_TEXTS = {SIGNED: "подписанный", TOKEN: "прежний, по токену"}
NOTE_EVERY = timedelta(seconds=20)  # a form that flips back and forth never floods the journal

AGREED_FOR = timedelta(seconds=60)  # how long a process trusts that the journal holds this form

_CREDENTIAL = re.compile(r"([0-9a-f]{32})\.(\d{1,12})\.([0-9a-f]{32})\.([0-9a-f]{64})")
_NONCES = Path(tempfile.gettempdir()) / "erp-machine-channel"
_BUCKET = 2 * WINDOW
_hashes: dict[str, str] = {}  # key id → token hash; the token itself is read on every request (revoked, expired)
_agreed: dict[tuple[UUID, str], tuple[str, datetime]] = {}  # (machine, part) → the form the journal held, and when


# --- the signature ---

def _mac(key: bytes, *lines: object) -> str:
    return hmac.new(key, "\n".join((PROTOCOL, *map(str, lines))).encode("utf-8"), sha256).hexdigest()


def key_id(token_hash: str) -> str:
    return _mac(bytes.fromhex(token_hash), "key-id")[:32]


def request_mac(key: bytes, method: str, path: str, time: int, nonce: str, body: bytes) -> str:
    return _mac(key, "request", method, path, time, nonce, sha256(body).hexdigest())


def answer_mac(key: bytes, path: str, nonce: str, status: int, time: int, body: bytes) -> str:
    return _mac(key, "answer", path, nonce, status, time, sha256(body).hexdigest())


def _first_use(time: int, nonce: str, now: int) -> bool:
    """Remember the nonce; False — it was used. The folder is shared by the API processes (ERP_API_WORKERS)."""
    folder = _NONCES / str(time // _BUCKET)
    try:
        try:
            folder.mkdir(parents=True)
        except FileExistsError:
            pass
        else:
            for old in _NONCES.iterdir():
                if old.name.isdigit() and int(old.name) < now // _BUCKET - 1:
                    shutil.rmtree(old, ignore_errors=True)
        os.close(os.open(folder / nonce, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError:
        return False
    except OSError:
        log.exception("machine channel: the nonce folder is not writable")  # the machine goes on, the MAC is checked
    return True


# --- the request ---

def _token(uow, wanted: str, now: datetime):
    """The `machine:report` token with this key id and whether it works now (not revoked, not expired, its creator is
    active); None — unknown."""
    found = _hashes.get(wanted)
    if found is None:
        found = next((token.token_hash for token in uow.identity.api_tokens()
                      if rules.SCOPE in token.scopes and hmac.compare_digest(key_id(token.token_hash), wanted)), None)
        if found is None:
            return None
        _hashes[wanted] = found
    record = uow.identity.api_token_by_hash(found)
    if record is None:
        return None
    return record[0], record[1] and record[0].status(now) == "active"


def _verify(request: Request, credential: str, body: bytes, now: datetime) -> Principal:
    match = _CREDENTIAL.fullmatch(credential)
    factory: Callable | None = getattr(request.app.state, "identity_uow_factory", None)
    refused = HTTPException(401, "Подпись агента станка не подходит")
    if match is None or factory is None:
        raise refused
    wanted, sent, nonce, mac = match.groups()
    time, clock = int(sent), int(now.timestamp())
    with factory() as uow:
        known = _token(uow, wanted, now)
        if known is None:
            raise refused
        token, live = known
        key = bytes.fromhex(token.token_hash)
        if not hmac.compare_digest(request_mac(key, request.method, request.scope["path"], time, nonce, body), mac):
            raise refused
        # From here the agent is known: every answer, a refusal too, is signed for this nonce.
        request.state.machine_channel = (key, nonce, clock)
        if not live:
            raise HTTPException(401, INVALID_TOKEN)
        if abs(time - clock) > WINDOW:
            raise HTTPException(401, "Часы ПК станка расходятся с сервером — запрос повторяется по времени сервера")
        if not _first_use(time, nonce, clock):
            raise HTTPException(401, "Этот запрос агента станка уже был")
        if token.last_used_at is None or token.last_used_at <= as_utc(now) - API_TOKEN_TOUCH:
            uow.identity.touch_api_token(token.id, as_utc(now))
            uow.commit()
        return service_principal(token)


async def channel_form(request: Request, now: Annotated[datetime, Depends(shop_now)]) -> str:
    """Resolved before the token gate: a signed request gets its token's service principal here (the session middleware
    knows only `Bearer`), any other goes on as it came."""
    scheme, _, credential = request.headers.get("authorization", "").partition(" ")
    if scheme.casefold() != SCHEME.casefold():
        return TOKEN
    body = await request.body()
    request.state.principal = await run_in_threadpool(_verify, request, credential.strip(), body, now)
    return SIGNED


Form = Annotated[str, Depends(channel_form)]


class AgentRoute(APIRoute):
    """Signs the answer to a signed request, refusals included; an answer to the token form leaves as it was."""

    def get_route_handler(self) -> Callable:
        handler = super().get_route_handler()

        async def signed(request: Request) -> Response:
            try:
                response = await handler(request)
            except (StarletteHTTPException, RequestValidationError) as error:
                if getattr(request.state, "machine_channel", None) is None:
                    raise
                kind = StarletteHTTPException if isinstance(error, StarletteHTTPException) else RequestValidationError
                response = await request.app.exception_handlers[kind](request, error)
            channel = getattr(request.state, "machine_channel", None)
            if channel is not None:
                key, nonce, clock = channel
                mac = answer_mac(key, request.scope["path"], nonce, response.status_code, clock, response.body)
                response.headers[ANSWER_HEADER] = f"{clock}.{mac}"
            return response

        return signed


def agent_post(router: APIRouter, path: str) -> Callable:
    """`@router.post(path)` for a route of the agent."""

    def register(endpoint: Callable) -> Callable:
        router.add_api_route(path, endpoint, methods=["POST"], route_class_override=AgentRoute)
        return endpoint

    return register


# --- which form a machine uses, and which it may ---

def _key(inventory: str) -> str:
    return "".join(inventory.split()).upper()


def _named() -> list[str]:
    """The machines of the switch, in its order."""
    return [name for item in os.getenv(SIGNED_ONLY_ENV, "").split(",") if (name := _key(item))]


def signed_only(inventory: str) -> bool:
    return _key(inventory) in _named()


def switch_notice() -> str:
    """'' — every name of the switch is a machine with an agent; else what is wrong (a Latin letter, a «;»)."""
    unknown = [name for name in _named() if name not in rules.SUPPORTED]
    if not unknown:
        return ""
    return f"В выключателе подписанного обмена названо неизвестное: {', '.join(unknown)} — проверьте номер станка"


def warn_unknown_names() -> None:
    if notice := switch_notice():
        log.warning("%s: %s", SIGNED_ONLY_ENV, notice)


warn_unknown_names()  # once per API process, at import


def replaced_token() -> HTTPException:
    """A token `rebind` replaced is answered word for word like a revoked one (identity/middleware.py)."""
    return HTTPException(401, INVALID_TOKEN, headers={"WWW-Authenticate": "Bearer"})


def refuse_token_form(uow, inventory: str, part: str, form: str, actor, now: datetime) -> None:
    """403 for the token form of a machine named in the switch. The machine's own token is noted first, so its card says
    what its agent does now; another token leaves no trace."""
    if form == SIGNED or not signed_only(inventory):
        return
    link = uow.session.scalar(select(rules.MachineLinkRow).where(
        rules.MachineLinkRow.inventory_number == _key(inventory)))
    if link is not None and link.token_id == actor.id:
        note_form(uow, link, part, form, actor, now)
        uow.commit()
    elif rules.token_replaced(uow.session, actor.id):
        raise replaced_token()
    raise HTTPException(403, f"{inventory}: принимается только подписанный обмен — обновите агент на ПК станка")


def _last(session, equipment_id: UUID) -> AuditEventRow | None:
    return session.scalar(select(AuditEventRow).where(
        AuditEventRow.aggregate_id == equipment_id, AuditEventRow.event_type == EVENT)
        .order_by(AuditEventRow.occurred_at.desc()).limit(1))


def _forms(event: AuditEventRow | None) -> dict[str, str]:
    details = (event.details or {}) if event is not None else {}
    return {part: SIGNED if details.get(part) == SIGNED else TOKEN for part in (SNAPSHOTS, COMMANDS)}


def _text(kind: str, forms: dict[str, str]) -> str:
    if kind != rules.KIND_OB019 or forms[SNAPSHOTS] == forms[COMMANDS]:
        return FORM_TEXTS[forms[SNAPSHOTS]]
    return f"снимки — {FORM_TEXTS[forms[SNAPSHOTS]]}; команды — {FORM_TEXTS[forms[COMMANDS]]}"


def note_form(uow, link: rules.MachineLinkRow, part: str, form: str, actor, now: datetime) -> None:
    """Journal the form of a request when it is another one than before. An agent polls all day in one form: the journal
    is read once in `AGREED_FOR` per process and part, and at once when the form is another one. The journal decides,
    the memory only saves reads: a line another process wrote meanwhile is seen within that time. No lock: the worst of a
    race is one line more, and a later request puts a part the other one overwrote right."""
    known, read_at = _agreed.get((link.equipment_id, part), ("", now))
    if known == form and timedelta(0) <= rules.since(read_at, now) < AGREED_FOR:
        return
    last = _last(uow.session, link.equipment_id)
    forms = _forms(last)
    if forms[part] == form:
        _agreed[link.equipment_id, part] = (form, now)
        return
    for item in (SNAPSHOTS, COMMANDS):
        _agreed.pop((link.equipment_id, item), None)
    if last is not None and rules.since(last.occurred_at, now) < NOTE_EVERY:
        return  # it changed a moment ago: a later request looks again
    forms[part] = form
    uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=link.equipment_id, event_type=EVENT, actor=actor, occurred_at=now,
                             details={"text": f"Обмен агента станка с сервером: {_text(link.kind, forms)}", **forms}))


def channel_view(session, link: rules.MachineLinkRow) -> dict:
    """The line «Обмен с сервером» of the machine card."""
    forms = _forms(_last(session, link.equipment_id))
    only = signed_only(link.inventory_number)
    parts = (SNAPSHOTS, COMMANDS) if link.kind == rules.KIND_OB019 else (SNAPSHOTS,)
    signed = all(forms[part] == SIGNED for part in parts)
    if signed:
        text = "только подписанный" if only else "подписанный, прежний тоже принимается"
    else:
        tail = "не принимается, обновите агент на ПК" if only else "обновите агент на ПК"
        text = f"{_text(link.kind, forms)} — {tail}"
    return {"signed": signed, "signed_only": only, "text": text}
