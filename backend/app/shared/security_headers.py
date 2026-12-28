"""Security response headers for the cookie-authenticated browser application."""

import re

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# What Vite writes into /assets/: `name-<8 characters of hash>.ext`.
_ASSET = re.compile(r"/assets/(?P<name>[^/]+)-(?P<hash>[A-Za-z0-9_-]{8})\.(?P<ext>[A-Za-z0-9]+)")


def _named_by_content(path: str) -> bool:
    """A file that never changes under this address: its successor has another name. A hash holds a capital or a digit —
    else `legacy-fallback.js` would pass for one. `index-….js` and `polyfills-….js` are not such files: vite.config.ts
    (`legacyWithoutInlineScripts`) rewrites them after their hash is taken."""
    found = _ASSET.fullmatch(path)
    return (found is not None and re.search("[A-Z0-9]", found["hash"]) is not None
            and not (found["ext"] == "js" and found["name"] in ("index", "polyfills")))


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app
        self.content_security_policy = "; ".join(
            (
                "default-src 'self'",
                "base-uri 'self'",
                "object-src 'none'",
                "form-action 'self'",
                "frame-ancestors 'none'",
                "frame-src 'none'",
                "script-src 'self'",
                "style-src 'self'",
                "img-src 'self' data:",
                "font-src 'self'",
                "connect-src 'self'",
            )
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                # A stored file carries its own, stricter policy (shared/stored_files.py) — keep it.
                if "content-security-policy" not in headers:
                    headers["Content-Security-Policy"] = self.content_security_policy
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "no-referrer"
                headers["Permissions-Policy"] = (
                    "camera=(), microphone=(), geolocation=(), payment=()"
                )
                headers["Cross-Origin-Opener-Policy"] = "same-origin"
                content_type = headers.get("content-type", "")
                path = str(scope.get("path", ""))
                if path.startswith("/p/"):
                    # Include framework errors (for example unsupported methods), not only successful passports.
                    headers["X-Robots-Tag"] = "noindex, nofollow"
                    headers["Cache-Control"] = "no-store"
                # A route may let the viewer's own browser keep an immutable picture (`private, …`: never a shared
                # cache) — the standard figures and connector pictures; every other API answer is no-store.
                # index.html (text/html) and /version.json (the build the open tabs compare against) are never kept:
                # a cached copy would point a reloaded tab at chunks the release removed.
                own = headers.get("cache-control", "")
                # The screen's files: one named by its content is kept a year without asking again, any other is asked
                # about each time (ETag → 304). A refusal (a chunk the release removed) says nothing and is not kept.
                if path.startswith("/assets/") and message["status"] in (200, 304):
                    headers["Cache-Control"] = "public, max-age=31536000, immutable" if _named_by_content(path) else "no-cache"
                if (path.startswith("/api") and not own.startswith("private")) or content_type.startswith("text/html") \
                        or path == "/version.json":
                    headers["Cache-Control"] = "no-store"
                if scope.get("scheme") == "https":
                    headers["Strict-Transport-Security"] = (
                        "max-age=31536000; includeSubDomains"
                    )
            await send(message)

        await self.app(scope, receive, send_with_headers)
