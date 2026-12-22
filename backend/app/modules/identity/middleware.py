"""Resolve opaque server sessions and enforce CSRF on cookie-authenticated writes; resolve `Bearer erp_…` API tokens
into service principals (no cookies, no CSRF). A session in «Смотреть как сотрудник» reads only: every write is refused
here, in one place, before any route runs — except the exit from the view and the logout."""

from collections.abc import Callable

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.shared.clock import moscow_now

from .application import UnitOfWork, csrf_matches, is_api_token, resolve_api_token, resolve_session


SESSION_COOKIE = "erp_session"
CSRF_COOKIE = "erp_csrf"
BROWSER_COOKIE = "erp_browser"  # «known browser» (login_limits.py): stays after signing out, opens nothing by itself
HOST_SESSION_COOKIE = "__Host-erp_session"
HOST_CSRF_COOKIE = "__Host-erp_csrf"
HOST_BROWSER_COOKIE = "__Host-erp_browser"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})
VIEW_ONLY_DETAIL = "Режим просмотра: изменения недоступны"
# The only writes a viewing session makes: «Вернуться к себе» and «Выйти».
VIEW_AS_WRITES = frozenset({("DELETE", "/api/auth/view-as"), ("POST", "/api/auth/logout")})


# Two tabs on one computer share the cookie (SHELL-04): after someone else signs in in one tab, the other still shows the
# first person. The screen sends the id of the person it shows (`X-ERP-User`); a request whose session now belongs to
# someone else is refused before any route runs, so nothing is read or written under a name the screen does not show.
# The sign-in, sign-out and «who am I» routes stay open: they are how the screen learns who is signed in now.
SESSION_USER_HEADER = "x-erp-user"
SESSION_CHANGED = "session_changed"
SESSION_CHANGED_TEXT = "В этом браузере вошёл другой сотрудник — экран обновится под него."
SESSION_CHECK_EXEMPT = frozenset({
    "/api/auth/me", "/api/auth/login", "/api/auth/pin-login", "/api/auth/logout", "/api/auth/login-staff",
})


def session_changed(request: Request, principal) -> bool:
    """The screen named a person (`X-ERP-User`) and the session is someone else's. In «Смотреть как сотрудник» the
    person is the viewer — the administrator who signed in."""
    expected = request.headers.get(SESSION_USER_HEADER, "").strip()
    if not expected or request.url.path in SESSION_CHECK_EXEMPT:
        return False
    signed_in = principal.viewer if principal.viewer is not None else principal.actor
    return expected != str(signed_in.id)


def cookie_names(secure: bool) -> tuple[str, str]:
    if secure:
        return HOST_SESSION_COOKIE, HOST_CSRF_COOKIE
    return SESSION_COOKIE, CSRF_COOKIE


def browser_cookie_name(secure: bool) -> str:
    return HOST_BROWSER_COOKIE if secure else BROWSER_COOKIE


BY_ADDRESS = "auto"


def cookie_setting(value: str) -> bool | str:
    """ERP_COOKIE_SECURE: `1` — every address of the ERP is https, `0` — cookies go over http too, `auto` — the address
    decides (`cookie_kinds`)."""
    value = value.strip().lower()
    return value if value == BY_ADDRESS else value not in {"0", "false", "no"}


def cookie_kinds(request: Request) -> tuple[bool, ...]:
    """Which cookies are read from this browser, and first the kind it is given: `Secure` with the `__Host-` names (True)
    or plain (False). `auto` is for a server that answers both http://<IP> in the shop and an https name: https gives the
    secure kind; a browser that has it already keeps it where the proxy does not pass the scheme on (X-Forwarded-Proto)
    and the same https name reads as http; one signed in earlier goes on with its plain cookies."""
    setting = getattr(request.app.state, "cookie_secure", True)
    if setting != BY_ADDRESS:
        return (bool(setting),)
    has_secure = any(name in request.cookies for name in (*cookie_names(True), browser_cookie_name(True)))
    return (True, False) if has_secure or request.url.scheme == "https" else (False, True)


def session_cookies(request: Request) -> tuple[str, str]:
    """The session token and the CSRF secret, both of one kind; empty — not signed in."""
    for secure in cookie_kinds(request):
        session_cookie, csrf_cookie = cookie_names(secure)
        if token := security_cookie(request, session_cookie):
            return token, security_cookie(request, csrf_cookie)
    return "", ""


def browser_cookie(request: Request) -> str:
    values = (security_cookie(request, browser_cookie_name(secure)) for secure in cookie_kinds(request))
    return next((value for value in values if 1 <= len(value) <= 128), "")


def security_cookie(request: Request, name: str) -> str:
    values = []
    for header in request.headers.getlist("cookie"):
        for item in header.split(";"):
            key, separator, value = item.strip().partition("=")
            if separator and key == name:
                values.append(value)
    return values[0] if len(values) == 1 else ""


class IdentitySessionMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Public passport bearer links have their own token and pre-database limiter. Resolving an ERP
        # session here would update last_seen and query identity before that limiter, even on a public read.
        if str(scope.get("path", "")).startswith("/p/") and scope.get("method") in {"GET", "HEAD"}:
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        factory: Callable[[], UnitOfWork] | None = getattr(
            request.app.state,
            "identity_uow_factory",
            None,
        )
        clock = getattr(request.app.state, "identity_clock", moscow_now)
        scheme, _, credential = request.headers.get("authorization", "").partition(" ")
        if scheme.casefold() == "bearer":
            # Токен API: no cookies are read, so there is nothing to forge cross-site and no CSRF check. An unknown,
            # expired or revoked token is refused here; the token itself is never logged or echoed.
            credential = credential.strip()
            principal = None
            if callable(factory) and is_api_token(credential):
                principal = await run_in_threadpool(resolve_api_token, credential, clock(), factory())
            if principal is None:
                response = JSONResponse(
                    {"detail": "Токен API недействителен"},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )
                await response(scope, receive, send)
                return
            scope.setdefault("state", {})["principal"] = principal
            await self.app(scope, receive, send)
            return

        token, csrf_cookie = session_cookies(request)
        resolved = None
        if callable(factory) and 1 <= len(token) <= 128:
            resolved = await run_in_threadpool(resolve_session, token, clock(), factory())
        if resolved is not None:
            scope.setdefault("state", {})["principal"] = resolved.principal
            scope["state"]["identity_session"] = resolved.session
            if session_changed(request, resolved.principal):
                response = JSONResponse({"detail": {"code": SESSION_CHANGED, "message": SESSION_CHANGED_TEXT}}, status_code=409)
                await response(scope, receive, send)
                return
            if request.method not in SAFE_METHODS:
                csrf_header = request.headers.get("x-csrf-token", "")
                if (
                    len(csrf_cookie) > 128
                    or len(csrf_header) > 128
                    or not csrf_cookie
                    or not secrets_match(csrf_cookie, csrf_header)
                    or not csrf_matches(resolved, csrf_header)
                ):
                    response = JSONResponse(
                        {"detail": "Проверка CSRF не пройдена"},
                        status_code=403,
                    )
                    await response(scope, receive, send)
                    return
                if (
                    resolved.principal.viewer is not None
                    and (request.method, scope.get("path", "")) not in VIEW_AS_WRITES
                ):
                    response = JSONResponse({"detail": VIEW_ONLY_DETAIL}, status_code=403)
                    await response(scope, receive, send)
                    return
        await self.app(scope, receive, send)


def secrets_match(left: str, right: str) -> bool:
    import secrets

    return bool(left and right) and secrets.compare_digest(left, right)
