"""Protects the loopback server from other web pages (DNS rebinding and cross-origin requests).

Loopback binding alone does not stop a page on another site from calling 127.0.0.1. Three checks do:
the Host header must be ours, the Origin of an API call must be ours, and API calls must carry a
per-process cookie that only our own page receives (SameSite=Strict, HttpOnly).
Other programs running as the same user are out of scope: they can already read the database.
"""

import secrets

from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import cookie_parser
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# img-src has no remote hosts on purpose: an image URL written by the model could otherwise carry
# cluster data to another server as soon as it renders.
CSP = (
    "default-src 'self'; img-src 'self' data: blob:; font-src 'self' data:; "
    "style-src 'self' 'unsafe-inline'; connect-src 'self'; object-src 'none'; "
    "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
)

NEVER_CACHED = "/api/inspector"  # can hold what was sent to the model


class LocalOnlyMiddleware:
    """Plain ASGI, because a wrapping middleware would hide client disconnects from streams."""

    def __init__(self, app: ASGIApp, port: int) -> None:
        self.app = app
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.cookie = f"kubescryer_{port}"
        self.token = secrets.token_urlsafe(32)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        problem = self._problem(scope["path"], headers)
        if problem:
            await JSONResponse({"detail": problem}, status_code=403)(scope, receive, send)
            return

        async def send_secured(message: Message) -> None:
            if message["type"] == "http.response.start":
                out = MutableHeaders(scope=message)
                out["Content-Security-Policy"] = CSP
                out["X-Content-Type-Options"] = "nosniff"
                out["Referrer-Policy"] = "no-referrer"
                if out.get("content-type", "").startswith("text/html"):
                    # Without this, browsers may keep showing the page of an older build, and
                    # its cookie from a server that has since restarted.
                    out["Cache-Control"] = "no-cache"
                if scope["path"].startswith(NEVER_CACHED):
                    out["Cache-Control"] = "no-store"
                if not scope["path"].startswith("/api/"):
                    out.append(
                        "Set-Cookie",
                        f"{self.cookie}={self.token}; Path=/; HttpOnly; SameSite=Strict",
                    )
            await send(message)

        await self.app(scope, receive, send_secured)

    def _problem(self, path: str, headers: Headers) -> str | None:
        if headers.get("host") not in self.hosts:
            return "Unexpected Host header"
        if not path.startswith("/api/"):
            return None
        origin = headers.get("origin")
        if origin is not None and origin.removeprefix("http://") not in self.hosts:
            return "Cross-origin requests are not allowed"
        sent = cookie_parser(headers.get("cookie", "")).get(self.cookie, "")
        if not secrets.compare_digest(sent.encode(), self.token.encode()):
            return "Reload the page: this server has restarted"
        return None
