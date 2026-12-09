"""Identity use cases for login, session resolution, and revocation; API tokens (service principals).

Токены API: a token acts as its own service principal with its scopes only — it never inherits the rights of the
administrator who issued it. So it stops when the issuer is deactivated or deleted (the person is gone, the
credential they handed out goes with them), but it stays valid when the issuer is merely moved to a lower level:
a demotion takes away the person's own rights, and the token never had them. An administrator revokes a token
explicitly when it should stop."""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Protocol
from uuid import UUID, uuid4

from app.shared.http_auth import Principal
from app.shared.identity import Actor
from app.shared.events import AuditEvent
from app.shared.clock import as_utc
from app.shared.notifications import TECHNOLOGIST_AUDIENCE, notification_requested, publish_notification

from .domain import (
    ADMIN_MODE_LEVEL,
    FULL_ACCESS_LEVELS,
    AccessMode,
    can_admin_mode,
    hash_pin,
    new_pin,
    IdentityUser,
    IdentityValidationError,
    validate_password,
    hash_password,
    level_label,
    level_permissions,
    normalize_login,
    secret_hash,
    verify_password,
)
from .level_migration import level_for_role


class AuthenticationError(ValueError):
    pass


class AuthenticationRateLimited(AuthenticationError):
    pass


@dataclass(frozen=True)
class IdentitySession:
    id: UUID
    user_id: UUID
    token_hash: str
    csrf_hash: str
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    absolute_expires_at: datetime
    revoked_at: datetime | None = None
    # «Режим админа» (Portal.gs portalToggleAdmin): the level is admin until this moment (CacheService TTL, 6 h).
    admin_mode_until: datetime | None = None
    # «Смотреть как сотрудник»: the session reads as this employee until `view_as_until` (writes are refused).
    view_as_user_id: UUID | None = None
    view_as_until: datetime | None = None


@dataclass(frozen=True)
class LoginResult:
    session_token: str
    csrf_token: str
    principal: Principal


@dataclass(frozen=True)
class PinReveal:
    """portalRevealPin_: the new PIN of an employee who has never signed in, shown once."""
    name: str
    pin: str


@dataclass(frozen=True)
class PinRecord:
    user: IdentityUser
    pin_hash: str | None
    seen: bool  # portal_seen_<email>: signed in at least once


@dataclass(frozen=True)
class ApprovalCredentials:
    """A person's secrets for the «разрешительный ПИН» (approval_pin.py): the hashes only, never the values."""
    password_hash: str
    pin_hash: str | None
    approval_pin_hash: str | None
    approval_pin_set_at: datetime | None


class PinRefused(AuthenticationError):
    """Not a failed attempt (no counter moves): the PIN is not assigned, or the reveal door is closed."""


@dataclass(frozen=True)
class ResolvedSession:
    session: IdentitySession
    principal: Principal


class IdentityRepository(Protocol):
    def credentials_for_login(self, login: str) -> tuple[IdentityUser, str] | None: ...
    def level_access(self, level: str) -> dict[str, AccessMode]: ...
    def user_level_access(self, user_id: UUID) -> dict[str, AccessMode]: ...
    def add_session(self, session: IdentitySession) -> None: ...
    def session_with_user(self, token_hash: str) -> tuple[IdentitySession, IdentityUser] | None: ...
    def update_session(self, session: IdentitySession) -> bool: ...
    def revoke_session(self, token_hash: str, revoked_at: datetime) -> bool: ...
    def lock_throttle_keys(self, keys: tuple[str, ...]) -> None: ...
    def cleanup_security_state(
        self,
        now: datetime,
        throttle_window: timedelta,
        session_retention: timedelta,
    ) -> None: ...
    def failure_count(self, key: str, now: datetime, window: timedelta) -> int: ...
    def increment_failure(self, key: str, now: datetime, window: timedelta) -> None: ...
    def mark_rate_limit_audited(self, key: str, now: datetime) -> bool: ...
    def reset_failures(self, key: str) -> None: ...
    def release_throttles(self, keys: tuple[str, ...] | None) -> int:
        """Delete the counters of `keys` (None — every counter); returns how many there were."""
        ...
    def live_throttles(self, now: datetime, window: timedelta) -> dict[str, tuple[int, datetime]]:
        """Every counter whose window is still open: key → (failures, window start)."""
        ...
    def deactivate_user(self, user_id: UUID) -> IdentityUser | None: ...
    def revoke_user_sessions(self, user_id: UUID, revoked_at: datetime, *, keep: UUID | None = None) -> int:
        """Revoke the user's open sessions except `keep` (the session making the change); returns how many."""
        ...
    # «Сотрудники» (ID-8, staff.py)
    def all_users(self) -> list[IdentityUser]: ...
    def user_for_update(self, user_id: UUID) -> IdentityUser | None: ...
    def identifiers_taken(self, identifiers: set[str]) -> bool: ...
    def add_user(
        self, user: IdentityUser, password_hash: str, role_access: dict[str, AccessMode], pin_hash: str | None = None,
    ) -> None: ...
    def update_user(self, user: IdentityUser, *, flags_as_given: bool = False) -> None: ...
    def personnel_number_owner(self, number: str) -> UUID | None: ...
    def user_history(self, user_id: UUID) -> int: ...
    def delete_user(self, user_id: UUID) -> None: ...
    def password_hash(self, user_id: UUID) -> str | None: ...
    def set_password(self, user_id: UUID, password_hash: str) -> None: ...
    def active_admin_ids(self) -> list[UUID]: ...
    def saved_departments(self) -> list[str]: ...
    def department_heads(self) -> dict[str, UUID]: ...
    def replace_departments(self, departments: list[str], heads: dict[str, UUID] | None = None) -> None: ...
    # «Доступы» (NAV-ACCESS, access.py): the level matrix (an empty cell is closed) and the personal level exceptions
    def all_level_access(self) -> dict[str, dict[str, AccessMode]]: ...
    def all_user_level_access(self) -> dict[UUID, dict[str, AccessMode]]: ...
    def replace_level_access(self, level: str, cells: dict[str, AccessMode]) -> None: ...
    def replace_user_level_access(self, user_id: UUID, overrides: dict[str, AccessMode]) -> None: ...
    # PIN login (Portal.gs portalLogin / portalRevealPin_) and «Режим админа» (portalToggleAdmin)
    def pin_record(self, who: str) -> PinRecord | None: ...
    def set_pin(self, user_id: UUID, pin_hash: str) -> None: ...
    def pin_set_ids(self) -> set[UUID]: ...
    # Разрешительный ПИН (approval_pin.py)
    def approval_credentials(self, user_id: UUID) -> ApprovalCredentials | None: ...
    def set_approval_pin(self, user_id: UUID, pin_hash: str | None, set_at: datetime | None) -> None: ...
    def approval_pin_dates(self) -> dict[UUID, datetime]: ...
    def mark_seen(self, user_id: UUID, now: datetime) -> None: ...
    def setting(self, key: str) -> str | None: ...
    def set_setting(self, key: str, value: str | None) -> None: ...
    def set_admin_mode(self, session_id: UUID, until: datetime | None) -> bool: ...
    # «Смотреть как сотрудник»
    def set_view_as(self, session_id: UUID, target_id: UUID | None, until: datetime | None) -> bool: ...
    def user_by_id(self, user_id: UUID) -> IdentityUser | None: ...
    # Токены API (service principals)
    def add_api_token(self, token: ApiToken) -> None: ...
    def api_tokens(self) -> list[ApiToken]: ...
    def api_token_for_update(self, token_id: UUID) -> ApiToken | None: ...
    def revoke_api_token(self, token_id: UUID, revoked_by: UUID, revoked_at: datetime) -> bool: ...
    def api_token_by_hash(self, token_hash: str) -> tuple[ApiToken, bool] | None: ...
    def touch_api_token(self, token_id: UUID, now: datetime) -> None: ...


class UnitOfWork(Protocol):
    identity: IdentityRepository
    audit: object
    outbox: object  # notification.requested (ID-4: the brute-force alert)

    def __enter__(self) -> UnitOfWork: ...
    def __exit__(self, exc_type, exc, traceback) -> bool | None: ...
    def commit(self) -> None: ...


SESSION_TTL = timedelta(days=14)
SESSION_ABSOLUTE_TTL = timedelta(days=30)
THROTTLE_WINDOW = timedelta(minutes=10)
# Login throttling (audit U09, 10.10.2026; was SUPPLYMAP Portal.gs:252-306 ID-4, where 30 failures over all accounts
# closed the login for everyone — the right password included). In a 10-minute window:
# - an ACCOUNT closes after 10 failures from any number of addresses (many addresses guessing one account);
# - a CLIENT ADDRESS closes after 30 failures over any accounts (one address fanning out over many accounts);
# - 30 failures over all accounts no longer lock anyone out: the administrators are alerted and the login turns
#   GUARDED — an address with 3 failures of its own is refused, while one that has not failed (the employee typing
#   the right PIN) still signs in. That keeps a distributed guess slow without a hard lock of the whole shop.
# An administrator lifts a lock early (journal «Блокировка входа снята») on the «Сотрудники» screen — one employee
# (`release_user_login_lock`) or every lock (`release_login_locks`) — or, when no administrator can sign in, from the
# server console (`python -m app.identity_admin release-login`).
LOGIN_FAIL_LIMIT = 10
CLIENT_FAIL_LIMIT = 30
GLOBAL_ALERT_THRESHOLD = 30
GUARDED_CLIENT_FAIL_LIMIT = 3
GLOBAL_KEY = "global:login"
# Where the administrator lifts a lock (the alert below and the «Сотрудники» screen say the same).
LOCK_RELEASE_HINT = (
    "Снять блокировку раньше: «Сотрудники» → «⋯» в строке сотрудника → «Снять блокировку входа» "
    "(заблокированные устройства — «Снять все блокировки входа» над списком). Записи — в системном журнале."
)
SECURITY_STATE_RETENTION = timedelta(days=7)
DUMMY_PASSWORD_HASH = hash_password("not-a-real-user-password", salt=b"\0" * 16)
SYSTEM_ACTOR = Actor(id=UUID(int=0), name="Identity", department="Система")


def _audit(
    uow: UnitOfWork,
    *,
    aggregate_id: UUID,
    event_type: str,
    actor: Actor,
    now: datetime,
    details: dict[str, str],
) -> None:
    uow.audit.add(
        AuditEvent(
            id=uuid4(),
            aggregate_id=aggregate_id,
            event_type=event_type,
            actor=actor,
            occurred_at=now,
            details=details,
        )
    )


def user_level(user: IdentityUser) -> str:
    """The stored level; a user built in memory without one follows the legacy role."""
    return user.access_level or level_for_role(user.role)


def session_level(user: IdentityUser, *, admin_mode: bool = False) -> str:
    """portalSession_: «Режим админа» raises the session to the session-only level ADMIN_MODE_LEVEL — full access,
    but not a superadministrator's (a superadmin stays superadmin). Since 14.10.2026 nobody can hold that level."""
    level = user_level(user)
    return ADMIN_MODE_LEVEL if admin_mode and level not in FULL_ACCESS_LEVELS else level


def _principal(
    user: IdentityUser,
    level_access: dict[str, AccessMode],  # the stored matrix row of the session's level
    user_access: dict[str, AccessMode],  # the person's level exceptions
    *,
    admin_mode: bool = False,
) -> Principal:
    level = session_level(user, admin_mode=admin_mode)
    # superadmin/admin are full whatever is stored: level_permissions ignores their row and exceptions.
    effective = level_permissions(level, level_access, user_access)
    return Principal(
        actor=Actor(id=user.id, name=user.name or user.email, department=user.department),
        email=user.email,
        roles=frozenset({level}),
        permissions={section: mode.value for section, mode in effective.items()},
        admin_mode=admin_mode,
        can_admin_mode=can_admin_mode(user.email),
    )


def _principal_for(uow: UnitOfWork, user: IdentityUser, *, admin_mode: bool = False) -> Principal:
    level = session_level(user, admin_mode=admin_mode)
    return _principal(
        user, uow.identity.level_access(level), uow.identity.user_level_access(user.id), admin_mode=admin_mode,
    )


def role_label(principal: Principal) -> str:
    """portalState_ roleLabel: the effective level's name, «· режим» while the admin mode is on."""
    level = next(iter(principal.roles), "operator")
    return level_label(level) + (" · режим" if principal.admin_mode else "")


def _session_admin_mode(session: IdentitySession, user: IdentityUser, now: datetime) -> bool:
    """portalAdminMode_: the flag of this session and the right to it."""
    return (
        can_admin_mode(user.email)
        and session.admin_mode_until is not None
        and session.admin_mode_until > now
    )


def _rate_limited(
    uow: UnitOfWork, account_key: str, client_key: str, identifier: str, now: datetime, *, method: str | None = None,
) -> tuple[int, int]:
    """Raises when this account or this client address is closed (see LOGIN_FAIL_LIMIT above); otherwise returns
    (failures of the account, failures overall) for the next attempt. The overall count never closes the login by
    itself — it only tightens the per-address limit. `method` names a check that is not a sign-in (an approval PIN)
    in the lock's journal entry."""
    uow.identity.cleanup_security_state(now, THROTTLE_WINDOW, SECURITY_STATE_RETENTION)
    uow.identity.lock_throttle_keys((account_key, client_key, GLOBAL_KEY))
    login_failures = uow.identity.failure_count(account_key, now, THROTTLE_WINDOW)
    client_failures = uow.identity.failure_count(client_key, now, THROTTLE_WINDOW)
    global_failures = uow.identity.failure_count(GLOBAL_KEY, now, THROTTLE_WINDOW)
    guarded = global_failures >= GLOBAL_ALERT_THRESHOLD
    client_limit = GUARDED_CLIENT_FAIL_LIMIT if guarded else CLIENT_FAIL_LIMIT
    if login_failures >= LOGIN_FAIL_LIMIT:
        limited_key, limited_by = account_key, "login"
        message = "Слишком много попыток. Подождите 10 минут."
    elif client_failures >= client_limit:
        limited_key, limited_by = client_key, "guarded" if guarded and client_failures < CLIENT_FAIL_LIMIT else "client"
        message = "Слишком много неудачных попыток с этого устройства. Подождите 10 минут."
    else:
        return login_failures, global_failures
    if uow.identity.mark_rate_limit_audited(limited_key, now):
        _audit(
            uow,
            aggregate_id=UUID(int=0),
            event_type="identity.login_rate_limited",
            actor=SYSTEM_ACTOR,
            now=now,
            details={
                "identifier_hash": secret_hash(identifier),
                "client_key": client_key,
                "limited_by": limited_by,
                **({"method": method} if method else {}),
            },
        )
        uow.commit()
    raise AuthenticationRateLimited(message)


def _record_failure(
    uow: UnitOfWork,
    *,
    account_key: str,
    client_key: str,
    identifier: str,
    user_id: UUID | None,
    failures: tuple[int, int],
    now: datetime,
    method: str,
) -> None:
    """portalLoginFail_: both counters, the journal with the attempt number, the owner at a threshold."""
    uow.identity.increment_failure(account_key, now, THROTTLE_WINDOW)
    uow.identity.increment_failure(client_key, now, THROTTLE_WINDOW)
    uow.identity.increment_failure(GLOBAL_KEY, now, THROTTLE_WINDOW)
    attempt = failures[0] + 1
    total = failures[1] + 1
    details = {
        "identifier_hash": secret_hash(identifier),
        "client_key": client_key,
        "attempt": str(attempt),
        "total": str(total),
    }
    if method != "password":
        details["method"] = method
    _audit(
        uow,
        aggregate_id=user_id or UUID(int=0),
        event_type="identity.login_failed",
        actor=SYSTEM_ACTOR,
        now=now,
        details=details,
    )
    # …and exactly at a threshold the owner is told (SUPPLYMAP e-mailed CONFIG.ERROR_ALERT_EMAIL; ERP puts it
    # into the administrators' notification feed).
    if attempt == LOGIN_FAIL_LIMIT or total == GLOBAL_ALERT_THRESHOLD:
        publish_notification(uow.outbox, notification_requested(
            key=f"login-bruteforce:{secret_hash(identifier)}:{now.isoformat()}",
            now=now,
            title="Подбор пароля при входе",
            body=(
                f"Неудачных входов за 10 мин: по учётной записи «{identifier}» — {attempt}, всего — {total}. "
                + (
                    "Эта учётная запись заблокирована до конца окна. "
                    if attempt >= LOGIN_FAIL_LIMIT else
                    "Включён усиленный режим: устройства с ошибками входа блокируются, остальные входят как обычно. "
                )
                + LOCK_RELEASE_HINT
            ),
            kind="security",
            audiences=(TECHNOLOGIST_AUDIENCE,),
        ))
    uow.commit()


def _open_session(
    uow: UnitOfWork, user: IdentityUser, account_key: str, client_key: str, now: datetime, method: str,
) -> LoginResult:
    session_token = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(32)
    session = IdentitySession(
        id=uuid4(),
        user_id=user.id,
        token_hash=secret_hash(session_token),
        csrf_hash=secret_hash(csrf_token),
        created_at=now,
        last_seen_at=now,
        expires_at=now + SESSION_TTL,
        absolute_expires_at=now + SESSION_ABSOLUTE_TTL,
    )
    uow.identity.reset_failures(account_key)
    uow.identity.add_session(session)
    # portalMarkSeen_: the first successful sign-in closes the «узнать PIN» door for this employee.
    uow.identity.mark_seen(user.id, now)
    principal = _principal_for(uow, user)
    details = {"client_key": client_key}
    if method != "password":
        details["method"] = method
    _audit(
        uow,
        aggregate_id=user.id,
        event_type="identity.login_succeeded",
        actor=principal.actor,
        now=now,
        details=details,
    )
    uow.commit()
    return LoginResult(session_token=session_token, csrf_token=csrf_token, principal=principal)


def login(
    login: str,
    password: str,
    now: datetime,
    uow: UnitOfWork,
    *,
    client_key: str,
) -> LoginResult:
    now = as_utc(now)
    normalized = normalize_login(login)
    login_key = f"login:{normalized}"
    with uow:
        failures = _rate_limited(uow, login_key, client_key, normalized, now)
        record = uow.identity.credentials_for_login(normalized)
        encoded = record[1] if record is not None and record[0].active else DUMMY_PASSWORD_HASH
        if not verify_password(password, encoded) or record is None or not record[0].active:
            _record_failure(
                uow, account_key=login_key, client_key=client_key, identifier=normalized,
                user_id=record[0].id if record is not None else None, failures=failures, now=now, method="password",
            )
            raise AuthenticationError("Неверный логин или пароль")
        return _open_session(uow, record[0], login_key, client_key, now, "password")


def release_login_locks(actor: Actor, now: datetime, uow: UnitOfWork, *, login: str | None = None) -> int:
    """The administrator's emergency path: lift the lock of one account (`login`) or every login counter (None —
    accounts, addresses and the overall count) before the 10-minute window ends. Journalled; returns how many counters
    were dropped (0 — there was no lock, nothing changes but the journal)."""
    now = as_utc(now)
    keys = None if login is None else (f"login:{normalize_login(login)}",)
    with uow:
        released = uow.identity.release_throttles(keys)
        _audit(
            uow,
            aggregate_id=UUID(int=0),
            event_type="identity.login_lock_released",
            actor=actor,
            now=now,
            details={"login": normalize_login(login) if login is not None else "все", "released": str(released)},
        )
        uow.commit()
    return released


def account_keys(user: IdentityUser) -> tuple[str, ...]:
    """The counters that close this employee's sign-in: the login and the e-mail (both sign in), as `login()` and
    `login_with_pin()` key them."""
    names = {normalize_login(value) for value in (user.login, user.email) if str(value or "").strip()}
    return tuple(sorted(f"login:{name}" for name in names))


@dataclass(frozen=True)
class LoginLocks:
    """What is closed right now: account counter key → locked until (UTC), and how many client addresses are closed."""

    accounts: dict[str, datetime]
    devices: int

    def until(self, user: IdentityUser) -> datetime | None:
        times = [self.accounts[key] for key in account_keys(user) if key in self.accounts]
        return max(times) if times else None


def login_locks(now: datetime, uow: UnitOfWork) -> LoginLocks:
    """The «Сотрудники» view of the ID-4 limits: the same thresholds `_rate_limited` refuses at."""
    now = as_utc(now)
    with uow:
        live = uow.identity.live_throttles(now, THROTTLE_WINDOW)
    guarded = live.get(GLOBAL_KEY, (0, now))[0] >= GLOBAL_ALERT_THRESHOLD
    client_limit = GUARDED_CLIENT_FAIL_LIMIT if guarded else CLIENT_FAIL_LIMIT
    return LoginLocks(
        accounts={
            key: as_utc(started) + THROTTLE_WINDOW
            for key, (failures, started) in live.items()
            if key.startswith("login:") and failures >= LOGIN_FAIL_LIMIT
        },
        devices=sum(1 for key, (failures, _) in live.items() if key.startswith("client:") and failures >= client_limit),
    )


def release_user_login_lock(user_id: UUID, actor: Actor, now: datetime, uow: UnitOfWork) -> int:
    """«Снять блокировку входа» in «Сотрудники»: drops this employee's account counters (login and e-mail) before the
    window ends. Journalled on the employee; returns how many counters were dropped (0 — nothing was closed)."""
    now = as_utc(now)
    with uow:
        user = uow.identity.user_by_id(user_id)
        if user is None:
            raise KeyError("Сотрудник не найден.")
        released = uow.identity.release_throttles(account_keys(user))
        _audit(
            uow,
            aggregate_id=user.id,
            event_type="identity.login_lock_released",
            actor=actor,
            now=now,
            details={"login": user.login, "name": user.name or user.email, "released": str(released)},
        )
        uow.commit()
    return released


# ── Вход по PIN (Portal.gs portalLogin / portalRevealPin_) ─────────────────────────────────────────────

PIN_BAD = "Неверный сотрудник или PIN."
PIN_NOT_ASSIGNED = "PIN ещё не назначен — обратись к администратору."
PIN_REVEAL_SETTING = "pin_reveal"  # PORTAL_REVEAL_PROP_: '1' — «узнать PIN при первом входе» is on


def login_with_pin(
    who: str,
    pin: str,
    now: datetime,
    uow: UnitOfWork,
    *,
    client_key: str,
) -> LoginResult | PinReveal:
    """portalLogin(who, pin): `who` is the employee picked from the list (their id) or an e-mail / login (the
    fallback path). An empty PIN is not a mistake but «я не знаю свой PIN» — portalRevealPin_. The same answer for an
    unknown employee and a wrong PIN, so the form is not an oracle; both count against the ID-4 limits."""
    now = as_utc(now)
    who = str(who or "").strip()
    pin = str(pin if pin is not None else "")
    with uow:
        record = uow.identity.pin_record(who)
        if record is not None and not record.user.active:
            record = None  # an employee without login rights is not in the directory
        # The same key as the password sign-in and the administrator's release (`account_keys`): normalised.
        identifier = normalize_login(record.user.login) if record is not None else who.casefold()
        account_key = f"login:{identifier}"
        failures = _rate_limited(uow, account_key, client_key, identifier, now)
        if record is None:
            verify_password(pin, DUMMY_PASSWORD_HASH)  # the same time as a real check
            _record_failure(
                uow, account_key=account_key, client_key=client_key, identifier=identifier, user_id=None,
                failures=failures, now=now, method="pin",
            )
            raise AuthenticationError(PIN_BAD)
        if not pin:
            return _reveal_pin(uow, record, now)
        if not record.pin_hash:
            raise PinRefused(PIN_NOT_ASSIGNED)
        if not verify_password(pin, record.pin_hash):
            _record_failure(
                uow, account_key=account_key, client_key=client_key, identifier=identifier,
                user_id=record.user.id, failures=failures, now=now, method="pin",
            )
            raise AuthenticationError(PIN_BAD)
        return _open_session(uow, record.user, account_key, client_key, now, "pin")


def _reveal_pin(uow: UnitOfWork, record: PinRecord, now: datetime) -> PinReveal:
    """portalRevealPin_: the stored PIN is a hash, so «show» means issue a new one, store its hash, show it once.
    Only while the mode is on, never to an administrator, and only until the employee's first sign-in."""
    if uow.identity.setting(PIN_REVEAL_SETTING) != "1":
        raise PinRefused("Введи PIN.")
    # «уже входил» is worded apart, as in SUPPLYMAP; the mode being off and an administrator answer alike.
    if record.seen:
        raise PinRefused("Введи PIN. Пароль ты уже получал — если забыл, обратись к администратору.")
    if user_level(record.user) in FULL_ACCESS_LEVELS:
        raise PinRefused("Введи PIN.")
    pin = new_pin()
    uow.identity.set_pin(record.user.id, hash_pin(pin))
    _audit(
        uow,
        aggregate_id=record.user.id,
        event_type="identity.pin_revealed",  # «Выдан пароль для первого входа»
        actor=SYSTEM_ACTOR,
        now=now,
        details={"name": record.user.name or record.user.email},
    )
    uow.commit()
    return PinReveal(name=record.user.name or record.user.email, pin=pin)


def pin_reveal_enabled(uow: UnitOfWork) -> bool:
    with uow:
        return uow.identity.setting(PIN_REVEAL_SETTING) == "1"


# ── Кто может разрешить (workflows/ship_no_upd.py; the PIN itself — approval_pin.py) ───────────────────────────────


class ApproverRefused(AuthenticationError):
    """The chosen person may not give this permission (unknown, inactive or without the section on edit). Refused
    before any PIN is checked: no counter moves."""


APPROVER_REFUSED = "Этот сотрудник не может дать такое разрешение."


def _section_edit(user: IdentityUser, section: str, level_row: dict[str, AccessMode], exceptions: dict[str, AccessMode]) -> bool:
    return level_permissions(user_level(user), level_row, exceptions).get(section) is AccessMode.EDIT


def section_editors(section: str, uow: UnitOfWork) -> list[IdentityUser]:
    """Active people who hold `section` on edit (the level matrix + the personal exceptions; full levels — always),
    by name."""
    with uow:
        matrix = uow.identity.all_level_access()
        exceptions = uow.identity.all_user_level_access()
        people = [
            user for user in uow.identity.all_users()
            if user.active and _section_edit(user, section, matrix.get(user_level(user), {}), exceptions.get(user.id, {}))
        ]
    return sorted(people, key=lambda user: ((user.name or user.email).casefold(), str(user.id)))


def set_pin_reveal(enabled: bool, uow: UnitOfWork) -> None:
    """pinRevealOn / pinRevealOff (the owner, from the CLI)."""
    with uow:
        uow.identity.set_setting(PIN_REVEAL_SETTING, "1" if enabled else None)
        uow.commit()


def login_staff(uow: UnitOfWork) -> list[IdentityUser]:
    """portalStaffLite_: the login list — active employees by name, no e-mails."""
    with uow:
        users = [user for user in uow.identity.all_users() if user.active]
    return sorted(users, key=lambda user: (user.name.casefold().replace("ё", "е"), user.login))


# ── «Режим админа» (Portal.gs portalToggleAdmin) ──────────────────────────────────────────────────────

ADMIN_MODE_TTL = timedelta(hours=6)  # PORTAL_SESSION_TTL_SEC_: the cache flag lives 6 hours


def toggle_admin_mode(
    session: IdentitySession, principal: Principal, on: bool, now: datetime, uow: UnitOfWork,
) -> Principal:
    """on=True lifts this session to the level admin, False returns the own one. Only the account
    portalCanAdminMode_ allows; every switch goes to the journal."""
    if not principal.can_admin_mode:
        raise PermissionError("Режим админа недоступен для этого аккаунта.")
    now = as_utc(now)
    with uow:
        user = uow.identity.user_for_update(session.user_id)
        if user is None or not user.active or not can_admin_mode(user.email):
            raise PermissionError("Режим админа недоступен для этого аккаунта.")
        until = now + ADMIN_MODE_TTL if on else None
        if not uow.identity.set_admin_mode(session.id, until):
            raise AuthenticationError("Сессия истекла — войди заново.")
        _audit(
            uow,
            aggregate_id=user.id,
            event_type="identity.admin_mode_on" if on else "identity.admin_mode_off",
            actor=principal.actor,
            now=now,
            details={"event": "Вход в режим админа" if on else "Выход из режима админа"},
        )
        result = _principal_for(uow, user, admin_mode=on)
        uow.commit()
        return result


# ── «Смотреть как сотрудник» (owner 12.10.2026) ─────────────────────────────────────────────────────────────
# An administrator starts it from their own card: the session then reads as the chosen employee — their level, their
# personal exceptions, their identity (own tasks, own card, own requests) — and the session middleware refuses every
# write until «Вернуться к себе». Only a cookie session of a superadmin/admin starts it (never an API token); anyone but
# oneself may be viewed. It ends by itself after VIEW_AS_TTL, on logout, with the session, when the administrator
# loses the full access or the viewed employee stops working. The start and every end go to the journal.

VIEW_AS_TTL = timedelta(hours=2)
VIEW_AS_DENIED = "Смотреть как сотрудник может только администратор."


class ViewAsRefused(ValueError):
    pass


def _view_principal(uow: UnitOfWork, target: IdentityUser, viewer: Actor, until: datetime) -> Principal:
    """The viewed employee's own principal (no admin mode: it belongs to a session, not to a person), marked with the
    real viewer. «Режим админа» is never switched from someone else's eyes."""
    return replace(_principal_for(uow, target), can_admin_mode=False, viewer=viewer, view_as_until=until)


def _view_as_audit(
    uow: UnitOfWork,
    *,
    on: bool,
    target_id: UUID,
    target_name: str,
    viewer: Actor,
    now: datetime,
    reason: str = "",
) -> None:
    """Who (the actor — always the real administrator), whom (`viewed`), when (the event's time); an end says why."""
    details = {"viewed_id": str(target_id), "viewed": target_name}
    if reason:
        details["reason"] = reason
    _audit(
        uow, aggregate_id=target_id, event_type="identity.view_as_on" if on else "identity.view_as_off",
        actor=viewer, now=now, details=details,
    )


def _view_as_end_reason(own: Principal, target: IdentityUser | None, until: datetime | None, now: datetime) -> str:
    if target is None:
        return "сотрудник удалён"
    if until is None or until <= now:
        return "время просмотра истекло"
    if own.service or not own.full_access:
        return "нет прав администратора"
    if not target.active:
        return "сотрудник не работает"
    if target.id == own.actor.id:
        return "свой профиль"
    return ""


def start_view_as(
    session: IdentitySession, principal: Principal, target_id: UUID, now: datetime, uow: UnitOfWork,
) -> Principal:
    """Raises PermissionError (not an administrator, already viewing), KeyError (no such employee), ViewAsRefused
    (oneself, a former employee)."""
    if principal.service or principal.viewer is not None or not principal.full_access:
        raise PermissionError(VIEW_AS_DENIED)
    now = as_utc(now)
    with uow:
        user = uow.identity.user_for_update(session.user_id)
        if user is None or not user.active:
            raise PermissionError(VIEW_AS_DENIED)
        own = _principal_for(uow, user, admin_mode=_session_admin_mode(session, user, now))
        if not own.full_access:
            raise PermissionError(VIEW_AS_DENIED)
        if target_id == user.id:
            raise ViewAsRefused("Это вы сами — выберите другого сотрудника.")
        target = uow.identity.user_by_id(target_id)
        if target is None:
            raise KeyError(f"Identity user not found: {target_id}")
        if not target.active:
            raise ViewAsRefused(f"{target.name or target.login} не работает — смотреть от его лица нельзя.")
        until = now + VIEW_AS_TTL
        if not uow.identity.set_view_as(session.id, target.id, until):
            raise AuthenticationError("Сессия истекла — войди заново.")
        _view_as_audit(
            uow, on=True, target_id=target.id, target_name=target.name or target.login, viewer=own.actor, now=now,
        )
        result = _view_principal(uow, target, own.actor, until)
        uow.commit()
        return result


def stop_view_as(session: IdentitySession, principal: Principal, now: datetime, uow: UnitOfWork) -> Principal:
    """«Вернуться к себе»: the session's own principal again. Harmless when the session is not viewing."""
    now = as_utc(now)
    with uow:
        user = uow.identity.user_for_update(session.user_id)
        if user is None or not user.active:
            raise AuthenticationError("Сессия истекла — войди заново.")
        own = _principal_for(uow, user, admin_mode=_session_admin_mode(session, user, now))
        if session.view_as_user_id is not None or session.view_as_until is not None:
            if not uow.identity.set_view_as(session.id, None, None):
                raise AuthenticationError("Сессия истекла — войди заново.")
            if principal.viewer is not None:
                _view_as_audit(
                    uow, on=False, target_id=principal.actor.id, target_name=principal.actor.name, viewer=own.actor,
                    now=now, reason="вернулся к себе",
                )
        uow.commit()
        return own


def _resolve_view_as(
    uow: UnitOfWork, session: IdentitySession, own: Principal, now: datetime,
) -> tuple[IdentitySession, Principal]:
    """The principal this session reads as. A view that may no longer go on ends here, with its journal row."""
    if session.view_as_user_id is None and session.view_as_until is None:
        return session, own
    target = uow.identity.user_by_id(session.view_as_user_id) if session.view_as_user_id is not None else None
    reason = _view_as_end_reason(own, target, session.view_as_until, now)
    if not reason:
        return session, _view_principal(uow, target, own.actor, session.view_as_until)
    if uow.identity.set_view_as(session.id, None, None):
        _view_as_audit(
            uow,
            on=False,
            target_id=target.id if target else (session.view_as_user_id or UUID(int=0)),
            target_name=(target.name or target.login) if target else "",
            viewer=own.actor,
            now=now,
            reason=reason,
        )
        uow.commit()
    return replace(session, view_as_user_id=None, view_as_until=None), own


def resolve_session(token: str, now: datetime, uow: UnitOfWork) -> ResolvedSession | None:
    if not token:
        return None
    now = as_utc(now)
    with uow:
        record = uow.identity.session_with_user(secret_hash(token))
        if record is None:
            return None
        session, user = record
        if (
            session.revoked_at is not None
            or session.expires_at <= now
            or session.absolute_expires_at <= now
            or not user.active
        ):
            if session.revoked_at is None:
                uow.identity.revoke_session(session.token_hash, now)
                uow.commit()
            return None

        principal = _principal_for(uow, user, admin_mode=_session_admin_mode(session, user, now))
        session, principal = _resolve_view_as(uow, session, principal, now)
        if session.last_seen_at <= now - timedelta(minutes=15):
            session = replace(
                session,
                last_seen_at=now,
                expires_at=min(now + SESSION_TTL, session.absolute_expires_at),
            )
            if not uow.identity.update_session(session):
                return None
            uow.commit()
        return ResolvedSession(session=session, principal=principal)


def csrf_matches(resolved: ResolvedSession, csrf_token: str) -> bool:
    return bool(csrf_token) and secrets.compare_digest(
        resolved.session.csrf_hash,
        secret_hash(csrf_token),
    )


def logout(token: str, actor: Actor, now: datetime, uow: UnitOfWork, *, viewed: Actor | None = None) -> None:
    """`actor` — the person signing out (the viewer while «Смотреть как сотрудник» is on); `viewed` — whom they were
    viewing as: the logout ends that view too, and the journal says so."""
    if not token:
        return
    now = as_utc(now)
    with uow:
        if uow.identity.revoke_session(secret_hash(token), now):
            if viewed is not None:
                _view_as_audit(
                    uow, on=False, target_id=viewed.id, target_name=viewed.name, viewer=actor, now=now,
                    reason="выход из ERP",
                )
            _audit(
                uow,
                aggregate_id=actor.id or UUID(int=0),
                event_type="identity.logout",
                actor=actor,
                now=now,
                details={},
            )
            uow.commit()


def deactivate_user(
    user_id: UUID,
    actor: Actor,
    now: datetime,
    uow: UnitOfWork,
    *,
    actor_level: str | None = None,
) -> IdentityUser:
    from .staff import ensure_admin_remains

    now = as_utc(now)
    with uow:
        ensure_admin_remains(user_id, uow, actor, actor_level)
        user = uow.identity.deactivate_user(user_id)
        if user is None:
            raise KeyError(f"Identity user not found: {user_id}")
        uow.identity.revoke_user_sessions(user_id, now)
        _audit(
            uow,
            aggregate_id=user_id,
            event_type="identity.user_deactivated",
            actor=actor,
            now=now,
            details={"target_login": user.login},
        )
        uow.commit()
        return user


# ── Own profile and password (SUPPLYMAP portalState_ shows role, department, site) ──────────────────


def own_profile(user_id: UUID, uow: UnitOfWork) -> IdentityUser:
    with uow:
        user = uow.identity.user_for_update(user_id)
        if user is None or not user.active:
            raise KeyError("Сотрудник не найден.")
        return user


@dataclass(frozen=True)
class PasswordChanged:
    """`closed_sessions` — the employee's other sessions ended; `session_token` / `csrf_token` — the new secrets of the
    session that made the change (None when it was not a browser session)."""

    closed_sessions: int
    session_token: str | None = None
    csrf_token: str | None = None


def change_own_password(
    user_id: UUID, current: str, new: str, actor: Actor, now: datetime, uow: UnitOfWork,
    *, session: IdentitySession | None = None,
) -> PasswordChanged:
    """The employee changes their own password: the current one must match. SUPPLYMAP had PINs issued by the
    administrator and no self-service change; ERP passwords are still issued by the administrator (no «узнать пароль
    при первом входе»), and the holder may replace theirs.

    Like the administrator's change, it ends every session of the employee (the rule «смена пароля отзывает все
    сессии»: whoever knew the old password or stole a cookie is out). The browser that made the change goes on in a
    fresh session — new token and CSRF secret, the same deadlines; «Режим админа» and «Смотреть как сотрудник» are
    not carried over — so the person is not thrown out of the screen they are on, and the old cookie is dead. API tokens are not sessions and stay as they are."""
    validate_password(new)
    if current == new:
        raise IdentityValidationError("Новый пароль совпадает с текущим.")
    now = as_utc(now)
    with uow:
        encoded = uow.identity.password_hash(user_id)
        if encoded is None or not verify_password(current, encoded):
            raise AuthenticationError("Текущий пароль указан неверно.")
        uow.identity.set_password(user_id, hash_password(new))
        revoked = uow.identity.revoke_user_sessions(user_id, now)
        session_token = csrf_token = None
        if session is not None and session.user_id == user_id:
            session_token = secrets.token_urlsafe(32)
            csrf_token = secrets.token_urlsafe(32)
            # A fresh session: the same deadlines, but no elevated state — «Режим админа» and «Смотреть как
            # сотрудник» are not carried over (the screen re-reads `/me` and shows them off).
            uow.identity.add_session(replace(
                session, id=uuid4(), token_hash=secret_hash(session_token), csrf_hash=secret_hash(csrf_token),
                last_seen_at=now, revoked_at=None, admin_mode_until=None, view_as_user_id=None, view_as_until=None,
            ))
            revoked -= 1  # the changing session itself goes on under the new token
        _audit(
            uow,
            aggregate_id=user_id,
            event_type="identity.own_password_changed",
            actor=actor,
            now=now,
            details={},
        )
        uow.commit()
    return PasswordChanged(max(revoked, 0), session_token, csrf_token)


# ── Токены API (owner 05.10.2026): Claude Code and a server agent call the API without a browser session ────────
#
# The administrator issues a named token with scopes; the plaintext `erp_<random>` is shown once, only its sha256 is
# stored. A request with `Authorization: Bearer erp_…` acts as a service principal: the token's name and scopes, no
# level, no section rights — and the gates admit it only where they name one of its scopes (shared/http_auth.py).

API_TOKEN_PREFIX = "erp_"
# `erp_` + secrets.token_urlsafe(32): 43 base64url characters. Anything else is refused before a unit of work opens.
API_TOKEN_PATTERN = re.compile(r"erp_[A-Za-z0-9_-]{43}")
API_TOKEN_SCOPES: dict[str, str] = {
    "tcgen": "Генератор техкарт",
    "assembly": "Черновики сборки",
    # Справочник (owner 12.10.2026): reading the reference tables, and loading rows into them (references gates).
    "refs:read": "Чтение базы данных",
    "refs:write": "Загрузка в базу данных",
    # Агент печати этикеток на ПК склада (owner 22.10.2026): only the print queue's claim / result routes.
    "labels:print": "Печать этикеток (агент склада)",
    # The same agent scans УПД on the shop scanner (owner 23.10.2026): only the scan queue's claim / result routes. One
    # token may carry both scopes.
    "scan:upload": "Сканирование УПД (агент склада)",
    # Скрипт загрузки рисунков стандартов к строкам СТО (owner 23.10.2026): only PUT /api/techcards/std-figures/{code}.
    "figures:write": "Загрузка рисунков стандартов",
    # Мост станка на его ПК (owner 18.11.2026, «Станки»): only POST /api/production/machines/agent/report — read-only
    # snapshots of the PLC; the first report binds the token and the PC to the ОБ.
    "machine:report": "Снимки станка (мост на ПК станка)",
}
API_TOKEN_MAX_DAYS = 365
API_TOKEN_NAME_MAX = 128
API_TOKEN_TOUCH = timedelta(minutes=1)  # last_used_at is written at most once a minute per token
API_TOKEN_DEPARTMENT = "Токен API"


@dataclass(frozen=True)
class ApiToken:
    id: UUID
    name: str
    token_hash: str
    scopes: frozenset[str]
    created_by: UUID | None
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None = None
    revoked_by: UUID | None = None
    revoked_at: datetime | None = None
    created_by_name: str = ""
    revoked_by_name: str = ""

    def status(self, now: datetime) -> str:
        if self.revoked_at is not None:
            return "revoked"
        return "expired" if self.expires_at <= as_utc(now) else "active"


@dataclass(frozen=True)
class IssuedApiToken:
    token: ApiToken
    secret: str  # the plaintext, returned once and never stored


def _token_scopes(scopes) -> frozenset[str]:
    chosen = frozenset(str(scope).strip() for scope in scopes or ())
    unknown = sorted(chosen - API_TOKEN_SCOPES.keys())
    if unknown:
        raise IdentityValidationError(f"Неизвестная область токена: {', '.join(unknown)}.")
    if not chosen:
        raise IdentityValidationError("Выберите хотя бы одну область токена.")
    return chosen


def issue_api_token(
    name: str,
    scopes,
    days: int,
    actor: Actor,
    now: datetime,
    uow: UnitOfWork,
) -> IssuedApiToken:
    name = " ".join(str(name or "").split())
    if not name or len(name) > API_TOKEN_NAME_MAX:
        raise IdentityValidationError(f"Название токена — от 1 до {API_TOKEN_NAME_MAX} символов.")
    chosen = _token_scopes(scopes)
    if not 1 <= int(days) <= API_TOKEN_MAX_DAYS:
        raise IdentityValidationError(f"Срок токена — от 1 до {API_TOKEN_MAX_DAYS} дней.")
    now = as_utc(now)
    secret = API_TOKEN_PREFIX + secrets.token_urlsafe(32)
    token = ApiToken(
        id=uuid4(),
        name=name,
        token_hash=secret_hash(secret),
        scopes=chosen,
        created_by=actor.id,
        created_at=now,
        expires_at=now + timedelta(days=int(days)),
        created_by_name=actor.name,
    )
    with uow:
        uow.identity.add_api_token(token)
        _audit(
            uow,
            aggregate_id=token.id,
            event_type="identity.api_token_created",  # «Выпущен токен API»
            actor=actor,
            now=now,
            details={
                "name": token.name,
                "scopes": ",".join(sorted(token.scopes)),
                "expires_at": token.expires_at.isoformat(),
            },
        )
        uow.commit()
    return IssuedApiToken(token=token, secret=secret)


def list_api_tokens(uow: UnitOfWork) -> list[ApiToken]:
    with uow:
        tokens = uow.identity.api_tokens()
    return sorted(tokens, key=lambda token: token.created_at, reverse=True)


def revoke_api_token(token_id: UUID, actor: Actor, now: datetime, uow: UnitOfWork) -> ApiToken:
    """Revoking twice keeps the first revocation and writes nothing."""
    now = as_utc(now)
    with uow:
        token = uow.identity.api_token_for_update(token_id)
        if token is None:
            raise KeyError("Токен не найден.")
        if token.revoked_at is not None:
            return token
        uow.identity.revoke_api_token(token_id, actor.id, now)
        _audit(
            uow,
            aggregate_id=token_id,
            event_type="identity.api_token_revoked",  # «Отозван токен API»
            actor=actor,
            now=now,
            details={"name": token.name},
        )
        uow.commit()
        return replace(token, revoked_by=actor.id, revoked_at=now, revoked_by_name=actor.name)


def service_principal(token: ApiToken) -> Principal:
    """The token acts as «API: <name>» (audit rows show it, it cannot pass for a person) with its scopes only —
    never the creator's rights."""
    return Principal(
        actor=Actor(id=token.id, name=f"API: {token.name}", department=API_TOKEN_DEPARTMENT),
        email="",
        roles=frozenset(),
        permissions={},
        service=True,
        scopes=token.scopes & API_TOKEN_SCOPES.keys(),
    )


def is_api_token(value: str) -> bool:
    return API_TOKEN_PATTERN.fullmatch(value) is not None


def resolve_api_token(secret: str, now: datetime, uow: UnitOfWork) -> Principal | None:
    """The service principal of a live token, or None: unknown, revoked, expired, or its creator no longer active."""
    if not is_api_token(secret):
        return None
    digest = secret_hash(secret)
    now = as_utc(now)
    with uow:
        record = uow.identity.api_token_by_hash(digest)
        if record is None:
            return None
        token, creator_active = record
        if (
            not secrets.compare_digest(token.token_hash, digest)
            or token.revoked_at is not None
            or token.expires_at <= now
            or not creator_active
        ):
            return None
        if token.last_used_at is None or token.last_used_at <= now - API_TOKEN_TOUCH:
            uow.identity.touch_api_token(token.id, now)
            uow.commit()
        return service_principal(token)
