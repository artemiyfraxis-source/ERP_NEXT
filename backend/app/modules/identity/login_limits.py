"""Ограничение попыток входа: after how many wrong attempts a sign-in closes, for how long and who opens it earlier
(audit U09, 10.10.2026; rules of 22.12.2026). One row of `identity_login_throttles` per counter.

AN ACCOUNT has a counter for each secret (`Limit`), so wrong PINs never close its sign-in by password. The 5th wrong
attempt in a row closes it for a minute, every next one for longer; from the 10th on it is the lockout:

    wrong in a row     5      6      7      8       9       10 and every next one
    closed for         1 min  2 min  5 min  15 min  30 min  password 1 h, PIN 24 h, confirmation and approval PIN 1 h

A PIN is only 6–8 digits: what protects it is how few of them can be tried in a day. A password is long: it only needs
the pace held back. A series is remembered longer than its lockout lasts (`Limit.memory`), so waiting the lockout out
gives one more attempt and not a new series. The right secret ends the series; so does a new one given by the
administrator, and «Снять блокировку входа».

At the sign-in an account is counted apart for NEW BROWSERS and for KNOWN ones: mistakes made elsewhere do not close the
devices people sign in on. A browser is known while the session it opened last is remembered: up to 30 days from that
sign-in and 7 days after signing out (`KNOWN_AFTER_SIGN_OUT`). It keeps a random value in an HttpOnly cookie; the session row's id is the hash of
that value (`domain.browser_session_id`). A new password or PIN of that employee, switching the employee off —
everything that closes their sessions — ends it at once. A known browser is limited just as well, by the table above, per
browser and account; the browser goes by the employee who signed in there last, so signing in again as oneself does not
start the count anew.
A NEW DEVICE while an account is closed for new ones: the other secret has its own counter; anyone's sign-in on the device
makes it known; an administrator lifts the lock, and the count starts from zero.

AN ADDRESS closes after 30 wrong attempts over any accounts in 10 minutes — if it is one client's address
(`client_key`). The app reads no header itself: it takes the address uvicorn took from Caddy's X-Forwarded-For. An
address of a container network or of the server itself stands for everybody behind the proxy at once: it is not one
client and is not counted.

EVERYBODY TOGETHER closes nothing: at 30 wrong attempts in 10 minutes, and at 40 wrong PINs in a day, the administrators
are told (of the first once in 6 hours, however long it goes on); in the first case the limit of an address drops to 3 for
new browsers until the window ends.

MANY AT ONCE: attempts at one account take turns (`hold`), and an API process works on a few sign-ins at a time, the next
ones wait a moment (`sign_in_place`; known browsers have places of their own). An attempt that finds no room is told to
repeat in a few seconds: nothing was checked or counted."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from ipaddress import ip_address, ip_network
from math import ceil
from threading import BoundedSemaphore
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from app.shared.clock import as_utc
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.shared.notifications import TECHNOLOGIST_AUDIENCE, notification_requested, publish_notification

from .domain import IdentityUser, normalize_login, secret_hash

if TYPE_CHECKING:
    from .application import UnitOfWork


class AuthenticationError(ValueError):
    pass


class AuthenticationRateLimited(AuthenticationError):
    """The sign-in is closed for now; `retry_after` — for how many seconds."""

    def __init__(self, message: str, retry_after: int = 0):
        super().__init__(message)
        self.retry_after = retry_after


class SignInBusy(RuntimeError):
    """Too many attempts at once: this one was not checked and may be repeated (HTTP 503). Not a ValueError on purpose:
    the routes answer those with 401/422, this one must reach the app-wide 503 handler."""

    def __init__(self) -> None:
        super().__init__("Сейчас слишком много попыток входа. Повторите через несколько секунд.")


KNOWN_AFTER_SIGN_OUT = timedelta(days=7)
PLACE_WAIT = 3.0  # seconds; a sign-in takes about a tenth of one


class Places:
    """Sign-ins one API process works on at a time, and how many more may wait for that. One at work takes 19 MB for Argon2,
    a processor for tens of milliseconds and, for a moment, a database connection (a process has 15); one that waits
    holds a thread (of 40). However many are sent together, the rest of the ERP goes on."""

    def __init__(self, at_work: int, waiting: int):
        self._work = BoundedSemaphore(at_work)
        self._room = BoundedSemaphore(at_work + waiting)

    @contextmanager
    def one(self) -> Iterator[None]:
        """A place for the whole sign-in: at once, or within PLACE_WAIT if there is still room to wait."""
        if not self._room.acquire(blocking=False):
            raise SignInBusy
        try:
            if not self._work.acquire(timeout=PLACE_WAIT):
                raise SignInBusy
            try:
                yield
            finally:
                self._work.release()
        finally:
            self._room.release()


# Apart, so that people on their own devices never stand behind strangers. The first has room for a shift that starts at
# fifteen terminals at once.
KNOWN_BROWSERS = Places(at_work=3, waiting=12)
NEW_BROWSERS = Places(at_work=2, waiting=6)


def sign_in_place(known: bool) -> AbstractContextManager[None]:
    return (KNOWN_BROWSERS if known else NEW_BROWSERS).one()


SYSTEM_ACTOR = Actor(id=UUID(int=0), name="Identity", department="Система")

LOGIN_FAIL_LIMIT = 5  # the wrong attempt in a row that closes an account for the first time
_PAUSES = tuple(timedelta(minutes=minutes) for minutes in (1, 2, 5, 15, 30))
LOCKOUT_AT = LOGIN_FAIL_LIMIT + len(_PAUSES)  # 10: the lockout, and the administrators are told

THROTTLE_WINDOW = timedelta(minutes=10)
CLIENT_FAIL_LIMIT = 30
GLOBAL_ALERT_THRESHOLD = 30
GUARDED_CLIENT_FAIL_LIMIT = 3
TELL_AGAIN = timedelta(hours=6)
PIN_DAY = timedelta(days=1)
PIN_DAY_ALERT = 40  # far above a day's typing mistakes of the whole shop

# Whose a counter is, by the beginning of its key; an account's begins with the key of its `Limit`.
ADDRESS = "client:"
EVERYBODY = "global:"
UNKNOWN_LOGIN = "nobody:"
GLOBAL_KEY = EVERYBODY + "login"
GLOBAL_TOLD_KEY = EVERYBODY + "told"
GLOBAL_PIN_DAY_KEY = EVERYBODY + "pin-day"
# Logins nobody has are counted too, or the answers would tell which ones exist — but not without end: only this many
# counters are kept, the oldest give way to new ones, and an attempt that needed room is not journalled.
UNKNOWN_LOGINS_KEPT = 1000


@dataclass(frozen=True)
class Limit:
    """The rule for one secret. `pauses` — for how long the 5th, 6th, … wrong attempt in a row closes it, the last value
    being the lockout for every further one; `memory` — how long a series is remembered after its last attempt."""

    key: str  # the prefix of its counters
    name: str  # what is closed, in the journal and in «Сотрудники»
    pauses: tuple[timedelta, ...]
    memory: timedelta
    refusal: str
    advice: str = ""  # another way in

    def closed_until(self, failures: int, last: datetime) -> datetime | None:
        if failures < LOGIN_FAIL_LIMIT:
            return None
        return last + self.pauses[min(failures - LOGIN_FAIL_LIMIT, len(self.pauses) - 1)]


PASSWORD = Limit(
    "login", "пароль", (*_PAUSES, timedelta(hours=1)), timedelta(days=1), "Слишком много неверных попыток входа.",
)
PIN = Limit(
    "pin", "PIN", (*_PAUSES, timedelta(days=1)), timedelta(days=7), "Слишком много неверных PIN.",
    " или войдите по логину и паролю",
)
# The password or the PIN typed again by someone already signed in: a signature, the own password or approval PIN.
CONFIRMATION = Limit(
    "confirm", "подтверждение паролем или PIN", (*_PAUSES, timedelta(hours=1)), timedelta(days=1),
    "Слишком много неверных попыток.",
)
APPROVAL = Limit(  # approval_pin.py
    "approval", "разрешительный ПИН", (*_PAUSES, timedelta(hours=1)), timedelta(days=1), "Слишком много неверных попыток.",
)
LIMITS = {limit.key: limit for limit in (PASSWORD, PIN, CONFIRMATION, APPROVAL)}
LONGEST_MEMORY = max(limit.memory for limit in LIMITS.values())

EARLIER = "Снять блокировку раньше может администратор."
# Where the administrator lifts a lock (the alerts below and the «Сотрудники» screen say the same).
LOCK_RELEASE_HINT = (
    "Снять блокировку раньше: «Сотрудники» → «⋯» в строке сотрудника → «Снять блокировку входа» "
    "(заблокированные устройства — «Снять все блокировки входа» над списком). Записи — в системном журнале."
)


@dataclass(frozen=True)
class Throttle:
    """A stored counter. `since` — the last wrong attempt of an account, the start of the window of an address and of
    everybody; `reported` — this closure is already in the journal."""

    failures: int
    since: datetime
    reported: bool = False


@dataclass(frozen=True)
class Attempt:
    """One try at a secret. `user` None — nobody has this login. `trusted` — someone already signed in, or a known
    browser: the lowered limit of addresses (`_client_limit`) is not for them."""

    limit: Limit
    key: str
    identifier: str  # journalled as a hash: people type a password into the login field
    user: IdentityUser | None
    client_key: str
    method: str
    trusted: bool
    browser: str = ""  # for the journal


# ── Whose counter ──────────────────────────────────────────────────────────────────────────────────────────────

IN_BROWSER = "#"  # …#<who signed in there last>: the counter of a known browser
UNKNOWN_CLIENT = ADDRESS + "unknown"
# What the server sees instead of a visitor of the public address: the gateway of a container network, one for all.
_SHARED_NETWORKS = (ip_network("172.16.0.0/12"), ip_network("fc00::/7"))


def client_key(host: str | None) -> str:
    """The counter of the address a request came from; UNKNOWN_CLIENT — it is not the address of one client. An IPv6
    visitor counts by the /64 network: that much is one subscriber's."""
    try:
        address = ip_address(str(host or "").strip())
    except ValueError:
        return UNKNOWN_CLIENT
    address = getattr(address, "ipv4_mapped", None) or address
    if address.is_loopback or address.is_unspecified or address.is_link_local \
            or any(address in network for network in _SHARED_NETWORKS if network.version == address.version):
        return UNKNOWN_CLIENT
    client = ip_network((address, 64), strict=False) if address.version == 6 else address
    return ADDRESS + secret_hash(str(client))


def account_key(limit: Limit, user: IdentityUser, last_in_browser: UUID | None = None) -> str:
    key = f"{limit.key}:{normalize_login(user.login or str(user.id))}"
    return key if last_in_browser is None else f"{key}{IN_BROWSER}{last_in_browser}"


def account_keys(user: IdentityUser, *limits: Limit) -> tuple[str, ...]:
    """The counters of this employee — all, or of the given secrets. `release_throttles` takes the counters of known
    browsers with them."""
    return tuple(account_key(limit, user) for limit in limits or LIMITS.values())


def sign_in_attempt(
    limit: Limit, typed: str, user: IdentityUser | None, last_in_browser: UUID | None, *, client_key: str,
) -> Attempt:
    """`typed` — the login as typed (or whom the PIN screen named), normalised; `last_in_browser` — who signed in on this
    browser last, None — an unknown browser."""
    known = last_in_browser is not None
    if user is None:
        key, identifier = f"{UNKNOWN_LOGIN}{limit.key}:{secret_hash(typed)}", typed
    else:
        key, identifier = account_key(limit, user, last_in_browser), normalize_login(user.login)
    return Attempt(
        limit=limit, key=key, identifier=identifier, user=user, client_key=client_key,
        method="pin" if limit is PIN else "password", trusted=known,
        browser="устройство, где уже входили" if known else "новое устройство",
    )


def signed_in_attempt(limit: Limit, user: IdentityUser, *, client_key: str, method: str) -> Attempt:
    return Attempt(
        limit=limit, key=account_key(limit, user), identifier=normalize_login(user.login or str(user.id)), user=user,
        client_key=client_key, method=method, trusted=True,
    )


# ── The attempt ────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _Closure:
    key: str
    until: datetime
    by: str
    refusal: str
    advice: str


def span(left: timedelta) -> str:
    minutes = max(1, ceil(left.total_seconds() / 60))
    return f"{minutes} мин" if minutes < 60 else f"{ceil(minutes / 60)} ч"


def _closure(attempt: Attempt, counters: dict[str, Throttle], now: datetime) -> _Closure | None:
    account = counters.get(attempt.key)
    until = attempt.limit.closed_until(account.failures, account.since) if account is not None else None
    if until is not None and until > now:
        return _Closure(attempt.key, until, "login", attempt.limit.refusal, attempt.limit.advice)
    client = counters.get(attempt.client_key) if attempt.client_key != UNKNOWN_CLIENT else None
    if client is None or client.since + THROTTLE_WINDOW <= now:
        return None
    limit = CLIENT_FAIL_LIMIT if attempt.trusted else _client_limit(counters, now)
    if client.failures < limit:
        return None
    return _Closure(
        attempt.client_key, client.since + THROTTLE_WINDOW,
        "guarded" if client.failures < CLIENT_FAIL_LIMIT else "client",
        "С этого адреса слишком много неверных попыток входа.", " или войдите с другого устройства",
    )


def _client_limit(counters: dict[str, Throttle], now: datetime) -> int:
    everybody = counters.get(GLOBAL_KEY)
    guarded = (
        everybody is not None
        and everybody.since + THROTTLE_WINDOW > now
        and everybody.failures >= GLOBAL_ALERT_THRESHOLD
    )
    return GUARDED_CLIENT_FAIL_LIMIT if guarded else CLIENT_FAIL_LIMIT


def refuse_closed(uow: UnitOfWork, attempt: Attempt, now: datetime) -> None:
    """Raises while this account or this address is closed. The refusal of a closure the journal does not have yet writes
    it (and commits)."""
    now = as_utc(now)  # a pause is time that passes: the shop's wall clock is moved twice a year
    counters = uow.identity.throttles((attempt.key, attempt.client_key, GLOBAL_KEY))
    closure = _closure(attempt, counters, now)
    if closure is None:
        return
    left = closure.until - now
    known = attempt.user is not None or closure.key != attempt.key
    if known and not counters[closure.key].reported and uow.identity.mark_rate_limit_audited(closure.key, now):
        _journal_closure(uow, attempt, closure.by, f"закрыто на {span(left)}", now)
        uow.commit()
    raise AuthenticationRateLimited(
        f"{closure.refusal} Попробуйте через {span(left)}{closure.advice}. {EARLIER}", ceil(left.total_seconds()),
    )


def hold(uow: UnitOfWork, attempt: Attempt) -> None:
    """Attempts at this account (and from this address) take turns from here to the end of the transaction: what
    `refuse_closed` saw still holds when the attempt is settled. SignInBusy — the turn did not come."""
    uow.identity.lock_throttle_keys(tuple(key for key in (attempt.key, attempt.client_key) if key != UNKNOWN_CLIENT))


def record_miss(uow: UnitOfWork, attempt: Attempt, now: datetime, *, reason: str = "") -> None:
    """A wrong attempt: counted, journalled, closes what it has to close; at a threshold the administrators are told.
    Commits. The order keeps attempts from waiting for each other in a circle: the counters of this one (account,
    address), then those of others that are due to go — without waiting for any — and the overall ones last."""
    now = as_utc(now)
    counters = uow.identity
    series = counters.add_failure(attempt.key, now, attempt.limit.memory, from_last=True)
    if attempt.client_key != UNKNOWN_CLIENT:
        counters.add_failure(attempt.client_key, now, THROTTLE_WINDOW)
    counters.drop_forgotten_throttles(now - THROTTLE_WINDOW, now - LONGEST_MEMORY)
    crowded = attempt.user is None and counters.drop_unknown_logins(UNKNOWN_LOGINS_KEPT, but=attempt.key)
    total = counters.add_failure(GLOBAL_KEY, now, THROTTLE_WINDOW)
    pins = counters.add_failure(GLOBAL_PIN_DAY_KEY, now, PIN_DAY) if attempt.limit is PIN else 0
    if not crowded:
        _journal(uow, "identity.login_failed", attempt, now, {
            "attempt": str(series), "total": str(total),
            **({"method": attempt.method} if attempt.method != "password" else {}),
            **({"source": attempt.browser} if attempt.browser else {}),
            **({"reason": reason} if reason else {}),
        })
    until = attempt.limit.closed_until(series, now)
    if until is not None and attempt.user is not None:
        _journal_closure(uow, attempt, "login", f"{series} неверных подряд, закрыто на {span(until - now)}", now)
        counters.mark_rate_limit_audited(attempt.key, now)
        if series == LOCKOUT_AT:
            _tell_account_closed(uow, attempt, series, span(until - now), now)
    if total == GLOBAL_ALERT_THRESHOLD and counters.add_failure(GLOBAL_TOLD_KEY, now, TELL_AGAIN) == 1:
        _tell(uow, "Подбор пароля при входе", (
            f"Неверных попыток входа за 10 мин: всего — {total}. Включён усиленный режим: адреса с ошибками входа "
            f"закрываются раньше, остальные входят как обычно. {LOCK_RELEASE_HINT}"
        ), now)
    if pins == PIN_DAY_ALERT:
        _tell(uow, "Много неверных PIN за сутки", (
            f"Неверных PIN за сутки по всем сотрудникам: {pins} — больше обычных опечаток. По кому — в системном журнале: "
            f"«Неудачный вход», способ «PIN». {LOCK_RELEASE_HINT}"
        ), now)
    uow.commit()


def series_over(uow: UnitOfWork, attempt: Attempt) -> None:
    """The right secret: the count of this account starts from zero (in this browser, or for new ones)."""
    uow.identity.reset_failures(attempt.key)


def _journal(uow: UnitOfWork, event_type: str, attempt: Attempt, now: datetime, details: dict[str, str]) -> None:
    """Names the account if there is one; what was typed for a login nobody has is only a hash."""
    user = attempt.user
    uow.audit.add(AuditEvent(
        id=uuid4(), aggregate_id=user.id if user is not None else UUID(int=0), event_type=event_type,
        actor=SYSTEM_ACTOR, occurred_at=now,
        details={
            "identifier_hash": secret_hash(attempt.identifier), "client_key": attempt.client_key,
            **({"login": user.login} if user is not None else {}), **details,
        },
    ))


def _journal_closure(uow: UnitOfWork, attempt: Attempt, by: str, what: str, now: datetime) -> None:
    _journal(uow, "identity.login_rate_limited", attempt, now, {
        "limited_by": by, "method": attempt.method,
        **({"source": attempt.browser} if attempt.browser else {}),
        "reason": what,
    })


def _tell(uow: UnitOfWork, title: str, body: str, now: datetime) -> None:
    publish_notification(uow.outbox, notification_requested(
        key=f"login-bruteforce:{uuid4()}", now=now, title=title, body=body, kind="security",
        audiences=(TECHNOLOGIST_AUDIENCE,),
    ))


def _tell_account_closed(uow: UnitOfWork, attempt: Attempt, series: int, closed_for: str, now: datetime) -> None:
    user = attempt.user
    where = f", {attempt.browser}" if attempt.browser else ""
    not_theirs = (
        "" if attempt.trusted else
        "Если это не сам сотрудник, снимать не нужно: на устройстве, где он уже входил, он войдёт как обычно. "
    )
    _tell(uow, "Подбор пароля при входе", (
        f"{user.name or user.login} («{user.login}»): неверных попыток подряд — {series} ({attempt.limit.name}{where}). "
        f"Закрыто на {closed_for}. {not_theirs}{LOCK_RELEASE_HINT}"
    ), now)


# ── What is closed now, and lifting it («Сотрудники») ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class AccountLock:
    what: str  # Limit.name
    until: datetime
    sign_in: bool  # the sign-in; False — only a secret asked again of someone signed in: a signature, an approval
    new_devices: bool = False  # closed where nobody has signed in yet
    devices: int = 0  # … on this many known ones
    everywhere: bool = False  # … on every one there is: until then there is no device to sign in on with this secret


@dataclass(frozen=True)
class LoginLocks:
    """`accounts` — login → what of it is closed; `devices` — how many addresses are."""

    accounts: dict[str, list[AccountLock]] = field(default_factory=dict)
    devices: int = 0

    def of(self, user: IdentityUser) -> list[AccountLock]:
        return self.accounts.get(normalize_login(user.login), [])


def login_locks(now: datetime, uow: UnitOfWork) -> LoginLocks:
    """The «Сотрудники» view of the limits: the same rules `refuse_closed` refuses by."""
    now = as_utc(now)
    with uow:
        counters = uow.identity.staff_throttles()
        browsers = uow.identity.known_browsers(now, now - KNOWN_AFTER_SIGN_OUT)
    # login → the secret → where it is closed: who signed in there last, "" — new browsers.
    accounts: dict[str, dict[Limit, dict[str, datetime]]] = {}
    for key, counter in counters.items():
        prefix, _, account = key.partition(":")
        limit = LIMITS.get(prefix)
        until = limit.closed_until(counter.failures, counter.since) if limit is not None else None
        login, _, last_there = account.partition(IN_BROWSER)
        if until is None or until <= now or (last_there and last_there not in browsers):
            continue
        accounts.setdefault(login, {}).setdefault(limit, {})[last_there] = until
    client_limit = _client_limit(counters, now)
    return LoginLocks(
        accounts={
            login: [lock for limit, places in secrets.items() for lock in _account_locks(limit, places, browsers)]
            for login, secrets in accounts.items()
        },
        devices=sum(
            1 for key, counter in counters.items()
            if key.startswith(ADDRESS) and counter.since + THROTTLE_WINDOW > now and counter.failures >= client_limit
        ),
    )


def _account_locks(limit: Limit, places: dict[str, datetime], browsers: dict[str, int]) -> list[AccountLock]:
    if limit not in (PASSWORD, PIN):
        return [AccountLock(limit.name, places[""], sign_in=False)]
    known = {last: until for last, until in places.items() if last}
    if "" in places and known.keys() == browsers.keys():
        return [AccountLock(limit.name, min(places.values()), sign_in=True, everywhere=True)]
    return [
        *([AccountLock(limit.name, places[""], sign_in=True, new_devices=True)] if "" in places else []),
        *([AccountLock(limit.name, max(known.values()), sign_in=True, devices=sum(browsers[last] for last in known))]
          if known else []),
    ]


def _journal_release(uow: UnitOfWork, aggregate_id: UUID, actor: Actor, now: datetime, details: dict[str, str]) -> None:
    uow.audit.add(AuditEvent(
        id=uuid4(), aggregate_id=aggregate_id, event_type="identity.login_lock_released", actor=actor, occurred_at=now,
        details=details,
    ))


def release_login_locks(actor: Actor, now: datetime, uow: UnitOfWork, *, login: str | None = None) -> int:
    """The administrator lifts the lock of one account (`login`, or its e-mail) or of everything (None — accounts,
    addresses and the overall counts). Journalled; returns how many counters were dropped (0 — nothing was closed)."""
    now = as_utc(now)
    with uow:
        keys = None
        if login is not None:
            typed = normalize_login(login)
            record = uow.identity.credentials_for_login(typed)
            keys = account_keys(record[0]) if record is not None else tuple(
                f"{UNKNOWN_LOGIN}{limit.key}:{secret_hash(typed)}" for limit in (PASSWORD, PIN)
            )
        released = uow.identity.release_throttles(keys)
        _journal_release(uow, UUID(int=0), actor, now, {
            "login": normalize_login(login) if login is not None else "все", "released": str(released),
        })
        uow.commit()
    return released


def release_user_login_lock(user_id: UUID, actor: Actor, now: datetime, uow: UnitOfWork) -> int:
    """«Снять блокировку входа» in «Сотрудники»: every counter of this employee, whatever it closed. Journalled on the
    employee; returns how many were dropped."""
    now = as_utc(now)
    with uow:
        user = uow.identity.user_by_id(user_id)
        if user is None:
            raise KeyError("Сотрудник не найден.")
        released = uow.identity.release_throttles(account_keys(user))
        _journal_release(uow, user.id, actor, now, {
            "login": user.login, "name": user.name or user.email, "released": str(released),
        })
        uow.commit()
    return released
