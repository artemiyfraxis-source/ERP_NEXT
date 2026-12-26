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

from .domain import (
    ADMIN_MODE_LEVEL,
    FULL_ACCESS_LEVELS,
    PIN_RE,
    AccessMode,
    browser_session_id,
    can_admin_mode,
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
from .login_limits import (  # noqa: F401 — the names other modules take from here
    CONFIRMATION,
    KNOWN_AFTER_SIGN_OUT,
    LOCK_RELEASE_HINT,
    LOGIN_FAIL_LIMIT,
    PASSWORD,
    PIN,
    SYSTEM_ACTOR,
    UNKNOWN_CLIENT,
    Attempt,
    AuthenticationError,
    AuthenticationRateLimited,
    Limit,
    Throttle,
    hold,
    login_locks,
    record_miss,
    refuse_closed,
    release_login_locks,
    release_user_login_lock,
    series_over,
    sign_in_attempt,
    sign_in_place,
    signed_in_attempt,
)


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
class SessionSecrets:
    """What the browser keeps of the session it opened, a cookie each; the row holds only their hashes. `browser` is not
    a key to anything: it says this browser has been signed in to before (login_limits.py)."""

    session: str
    csrf: str
    browser: str


@dataclass(frozen=True)
class LoginResult:
    secrets: SessionSecrets
    principal: Principal

    @property
    def session_token(self) -> str:
        return self.secrets.session


@dataclass(frozen=True)
class PinRecord:
    user: IdentityUser
    pin_hash: str | None


@dataclass(frozen=True)
class ApprovalCredentials:
    """A person's secrets for the «разрешительный ПИН» (approval_pin.py): the hashes only, never the values."""
    password_hash: str
    pin_hash: str | None
    approval_pin_hash: str | None
    approval_pin_set_at: datetime | None


class PinRefused(AuthenticationError):
    """Not a failed attempt (no counter moves): what was typed is no PIN, or the approval PIN is not set."""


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
    def drop_ended_sessions(self, before: datetime) -> None: ...
    def end_pin_sessions(self, user_id: UUID, ended_at: datetime) -> int:
        """Ends the open sessions of this employee but those opened by a password; returns how many."""
        ...
    # Counters of wrong attempts (login_limits.py)
    def throttles(self, keys: tuple[str, ...]) -> dict[str, Throttle]: ...
    def staff_throttles(self) -> dict[str, Throttle]:
        """Every counter but those of logins nobody has."""
        ...
    def lock_throttle_keys(self, keys: tuple[str, ...]) -> None: ...
    def add_failure(self, key: str, now: datetime, window: timedelta, *, from_last: bool = False) -> int:
        """One more wrong attempt, atomically; returns how many there are now."""
        ...
    def mark_rate_limit_audited(self, key: str, now: datetime) -> bool: ...
    def drop_forgotten_throttles(self, windows_before: datetime, series_before: datetime) -> None: ...
    def drop_unknown_logins(self, kept: int, *, but: str) -> bool: ...
    def reset_failures(self, key: str) -> None: ...
    def release_throttles(self, keys: tuple[str, ...] | None) -> int:
        """Delete the counters of these accounts with those of their known browsers (None — every counter); returns how
        many there were."""
        ...
    def last_in_browser(self, session_id: UUID, now: datetime, signed_out_after: datetime) -> UUID | None: ...
    def known_browsers(self, now: datetime, signed_out_after: datetime) -> dict[str, int]:
        """Who signed in last → on how many browsers."""
        ...
    def replace_in_browser(self, session_id: UUID, now: datetime) -> None: ...
    def deactivate_user(self, user_id: UUID) -> IdentityUser | None: ...
    def revoke_user_sessions(self, user_id: UUID, revoked_at: datetime) -> int:
        """Ends every session of the user and forgets the browsers they were opened in; returns how many were open."""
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
    # PIN login (Portal.gs portalLogin) and «Режим админа» (portalToggleAdmin)
    def pin_record(self, who: str) -> PinRecord | None: ...
    def set_pin(self, user_id: UUID, pin_hash: str) -> None: ...
    def pin_set_ids(self) -> set[UUID]: ...
    # Разрешительный ПИН (approval_pin.py)
    def approval_credentials(self, user_id: UUID) -> ApprovalCredentials | None: ...
    def set_approval_pin(self, user_id: UUID, pin_hash: str | None, set_at: datetime | None) -> None: ...
    def approval_pin_dates(self) -> dict[UUID, datetime]: ...
    def mark_seen(self, user_id: UUID, now: datetime) -> None: ...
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
SECURITY_STATE_RETENTION = KNOWN_AFTER_SIGN_OUT  # how long an ended session's row is kept: its browser is known by it
DUMMY_PASSWORD_HASH = hash_password("not-a-real-user-password", salt=b"\0" * 16)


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


def signs_in_by_pin(user: IdentityUser) -> bool:
    """The PIN is for the shop's own devices: an account that opens everything — a full level, or one that may switch
    «Режим админа» on — signs in by login and password only."""
    return user_level(user) not in FULL_ACCESS_LEVELS and not can_admin_mode(user.email)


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


# ── Вход: логин и пароль, PIN ──────────────────────────────────────────────────────────────────────────────────
# A sign-in is two short transactions with the check of the secret between them: Argon2 takes tens of milliseconds, and
# while it runs neither a database connection nor the account's counter is held. The first refuses a closed account
# before any work; the second takes the account's turn, looks again — of many attempts sent at once only those within the
# limit count, a right one among the rest included — and settles the attempt. A process works on a few of them at a time
# (`sign_in_place`), so before all that comes one look at the browser: known ones have places of their own.

BAD_LOGIN = "Неверный логин или пароль. Проверьте раскладку и Caps Lock. Забыли пароль — обратитесь к администратору."
PIN_BAD = (
    "Неверный сотрудник или PIN. Проверьте, кто выбран, и введите PIN ещё раз. Забыли PIN — новый назначит администратор."
)
PIN_FORMAT = "Введите PIN — 6–8 цифр."


def _new_secrets() -> SessionSecrets:
    return SessionSecrets(*(secrets.token_urlsafe(32) for _ in range(3)))


def _last_here(uow: UnitOfWork, browser: str, now: datetime) -> UUID | None:
    """Who signed in on this browser last; None — the ERP does not know it."""
    if not browser:
        return None
    with uow:
        return uow.identity.last_in_browser(browser_session_id(browser), now, now - SECURITY_STATE_RETENTION)


def _account_now(uow: UnitOfWork, user_id: UUID, checked: str, limit: Limit) -> IdentityUser | None:
    """The account with its row locked — if the secret just checked is still its secret: the check ran outside the
    transaction, and an administrator could change the secret or the account meanwhile."""
    user = uow.identity.user_for_update(user_id)
    stored = uow.identity.approval_credentials(user_id)
    if user is None or not user.active or stored is None:
        return None
    if limit is PIN:
        return user if stored.pin_hash == checked and signs_in_by_pin(user) else None
    return user if stored.password_hash == checked else None


def _settle(
    uow: UnitOfWork, attempt: Attempt, right: bool, checked: str, now: datetime, *, browser: str, refusal: str,
    reason: str = "",
) -> LoginResult:
    with uow:
        # The employee's row before the turn, as everywhere a secret is typed again.
        user = _account_now(uow, attempt.user.id, checked, attempt.limit) if right and attempt.user is not None else None
        hold(uow, attempt)
        refuse_closed(uow, attempt, now)
        if user is None:
            record_miss(uow, attempt, now, reason=reason)
            raise AuthenticationError(refusal)
        return _open_session(uow, user, attempt, browser, now)


def _open_session(uow: UnitOfWork, user: IdentityUser, attempt: Attempt, browser: str, now: datetime) -> LoginResult:
    kept = _new_secrets()
    session = IdentitySession(
        id=browser_session_id(kept.browser),
        user_id=user.id,
        token_hash=secret_hash(kept.session),
        csrf_hash=secret_hash(kept.csrf),
        created_at=now,
        last_seen_at=now,
        expires_at=now + SESSION_TTL,
        absolute_expires_at=now + SESSION_ABSOLUTE_TTL,
    )
    series_over(uow, attempt)
    uow.identity.drop_ended_sessions(now - SECURITY_STATE_RETENTION)
    if browser:  # its cookies are replaced: one browser — one session
        uow.identity.replace_in_browser(browser_session_id(browser), now)
    uow.identity.add_session(session)
    uow.identity.mark_seen(user.id, now)
    principal = _principal_for(uow, user)
    details = {"client_key": attempt.client_key}
    if attempt.method != "password":
        details["method"] = attempt.method
    if not attempt.trusted:
        details["source"] = attempt.browser
    _audit(
        uow,
        aggregate_id=user.id,
        event_type="identity.login_succeeded",
        actor=principal.actor,
        now=now,
        details=details,
    )
    uow.commit()
    return LoginResult(secrets=kept, principal=principal)


def login(
    login: str,
    password: str,
    now: datetime,
    uow: UnitOfWork,
    *,
    client_key: str,
    browser: str = "",
) -> LoginResult:
    """`browser` — the value this browser keeps from an earlier sign-in (SessionSecrets.browser), "" — it has none."""
    now = as_utc(now)
    typed = normalize_login(login)
    last = _last_here(uow, browser, now)
    with sign_in_place(known=last is not None):
        with uow:
            record = uow.identity.credentials_for_login(typed)
            user = record[0] if record is not None and record[0].active else None
            attempt = sign_in_attempt(PASSWORD, typed, user, last, client_key=client_key)
            refuse_closed(uow, attempt, now)
        encoded = record[1] if user is not None else DUMMY_PASSWORD_HASH
        return _settle(uow, attempt, verify_password(password, encoded), encoded, now, browser=browser, refusal=BAD_LOGIN)


def login_with_pin(
    who: str,
    pin: str,
    now: datetime,
    uow: UnitOfWork,
    *,
    client_key: str,
    browser: str = "",
) -> LoginResult:
    """portalLogin(who, pin): `who` is the employee picked from the list (their id) or an e-mail / login (the
    fallback path). One answer, counted alike, for an employee nobody knows, a wrong PIN, one not assigned and an account
    the PIN does not open (`signs_in_by_pin`): the form tells nothing about whom it was asked for; the journal says why."""
    pin = str(pin if pin is not None else "").strip()
    if not PIN_RE.fullmatch(pin):
        raise PinRefused(PIN_FORMAT)
    now = as_utc(now)
    who = str(who or "").strip()
    last = _last_here(uow, browser, now)
    with sign_in_place(known=last is not None):
        with uow:
            record = uow.identity.pin_record(who)
            user = record.user if record is not None and record.user.active else None
            attempt = sign_in_attempt(PIN, who.casefold(), user, last, client_key=client_key)
            refuse_closed(uow, attempt, now)
        encoded, reason = DUMMY_PASSWORD_HASH, ""
        if user is not None:
            if not signs_in_by_pin(user):
                reason = "администраторы входят только по паролю"
            elif not record.pin_hash:
                reason = "PIN не назначен"
            else:
                encoded = record.pin_hash
        right = verify_password(pin, encoded)
        return _settle(uow, attempt, right, encoded, now, browser=browser, refusal=PIN_BAD, reason=reason)


def end_pin_sessions_of_administrators(uow: UnitOfWork, now: datetime) -> int:
    """A PIN does not sign administrators in (`signs_in_by_pin`), and their sessions opened by one before that was the rule
    end too (issue_logins.py, after every update); the journal says how many. Finds nothing — writes nothing."""
    now = as_utc(now)
    with uow:
        administrators = [user for user in uow.identity.all_users() if not signs_in_by_pin(user)]
        ended = sum(uow.identity.end_pin_sessions(user.id, now) for user in administrators)
        if ended:
            _audit(
                uow, aggregate_id=UUID(int=0), event_type="identity.admin_pin_sessions_ended", actor=SYSTEM_ACTOR, now=now,
                details={"sessions": str(ended), "reason": "администраторы входят только по логину и паролю"},
            )
            uow.commit()
    return ended


def login_staff(uow: UnitOfWork) -> list[IdentityUser]:
    """portalStaffLite_: active employees by name, for the pickers of signed-in screens."""
    with uow:
        users = [user for user in uow.identity.all_users() if user.active]
    return sorted(users, key=lambda user: (user.name.casefold().replace("ё", "е"), user.login))


def pin_staff(uow: UnitOfWork) -> list[IdentityUser]:
    """Whom the PIN screen offers: those a PIN can open the ERP for."""
    return [user for user in login_staff(uow) if signs_in_by_pin(user)]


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
    """`closed_sessions` — the employee's other sessions ended; `secrets` — the new ones of the session that made the
    change (None when it was not a browser session)."""

    closed_sessions: int
    secrets: SessionSecrets | None = None


BAD_CURRENT_PASSWORD = "Текущий пароль указан неверно."


def renew_session(
    uow: UnitOfWork, session: IdentitySession, now: datetime, *, keep_admin_mode: bool = False,
) -> SessionSecrets:
    """The browser whose employee has just got a new password or PIN by their own hand goes on in a fresh session — the
    same deadlines, new secrets — so they are not thrown out of the screen they are on, and a copy of the old cookie is
    dead. «Смотреть как сотрудник» is not carried over; «Режим админа» only for a screen that opens by it (`keep_admin_mode`,
    until the same moment) — elsewhere the screen re-reads `/me` and shows it off."""
    kept = _new_secrets()
    uow.identity.add_session(replace(
        session, id=browser_session_id(kept.browser), token_hash=secret_hash(kept.session),
        csrf_hash=secret_hash(kept.csrf), last_seen_at=now, revoked_at=None,
        admin_mode_until=session.admin_mode_until if keep_admin_mode else None,
        view_as_user_id=None, view_as_until=None,
    ))
    return kept


def change_own_password(
    user_id: UUID, current: str, new: str, actor: Actor, now: datetime, uow: UnitOfWork,
    *, session: IdentitySession | None = None, client_key: str = UNKNOWN_CLIENT,
) -> PasswordChanged:
    """The employee changes their own password: the current one must match (counted as every secret typed again,
    login_limits.CONFIRMATION). SUPPLYMAP had PINs issued by the administrator and no self-service change; ERP passwords
    are still issued by the administrator, and the holder may replace theirs.

    Like the administrator's change, it ends every session of the employee (the rule «смена пароля отзывает все
    сессии»: whoever knew the old password or stole a cookie is out); this browser goes on (`renew_session`). API tokens
    are not sessions and stay as they are."""
    validate_password(new)
    if current == new:
        raise IdentityValidationError("Новый пароль совпадает с текущим.")
    now = as_utc(now)
    with uow:
        # The row lock first: a sign-in with the old password that is being settled now ends before this change or
        # after it, and in the latter case does not open.
        user = uow.identity.user_for_update(user_id)
        if user is None:
            raise AuthenticationError(BAD_CURRENT_PASSWORD)
        attempt = signed_in_attempt(CONFIRMATION, user, client_key=client_key, method="смена своего пароля")
        hold(uow, attempt)
        refuse_closed(uow, attempt, now)
        encoded = uow.identity.password_hash(user_id)
        if encoded is None or not verify_password(current, encoded):
            record_miss(uow, attempt, now)
            raise AuthenticationError(BAD_CURRENT_PASSWORD)
        series_over(uow, attempt)
        uow.identity.set_password(user_id, hash_password(new))
        revoked = uow.identity.revoke_user_sessions(user_id, now)
        kept = None
        if session is not None and session.user_id == user_id:
            kept = renew_session(uow, session, now)
            revoked -= 1  # the changing session itself goes on under the new secrets
        _audit(
            uow,
            aggregate_id=user_id,
            event_type="identity.own_password_changed",
            actor=actor,
            now=now,
            details={},
        )
        uow.commit()
    return PasswordChanged(max(revoked, 0), kept)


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
    "vna:control": "Управление ВАЦ (агент ПК стенда)",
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
