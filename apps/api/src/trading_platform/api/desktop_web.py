"""The installed app's web side (ADR-0103): the built web app, and the Host check.

One process on ``127.0.0.1`` serves both the API and the page, so there is no second server and no
CORS.

* **Files.** The build is listed once at start-up; a request is looked up in that list. No request
  path is ever turned into a file path, so there is nothing to traverse.
* **App routes.** An unknown address that could be a page gets ``index.html`` (the browser router
  shows the page). ``/api`` and ``/health`` never do, nor does a missing file: those stay 404 JSON.
* **Host.** A website can point its own name at 127.0.0.1 (DNS rebinding) and would then share an
  origin with this app. Such a request carries that name in ``Host``, so any name but ours is
  refused, for HTTP and WebSocket alike.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI
from starlette.datastructures import Headers
from starlette.responses import FileResponse, JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from trading_platform.api.errors import ErrorBody, ErrorCode, ErrorEnvelope
from trading_platform.observability.request_context import apply_security_headers

# Written down rather than asked of the operating system: Windows takes these from the registry,
# where another program may have made .js "text/plain", which browsers refuse to run.
_CONTENT_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".ico": "image/x-icon",
    ".jpg": "image/jpeg",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json",
    ".map": "application/json",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".txt": "text/plain; charset=utf-8",
    ".wasm": "application/wasm",
    ".webmanifest": "application/manifest+json",
    ".webp": "image/webp",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
}
# Vite puts a hash of the content in every name under assets/, so the name changes with the file
_ASSETS_PREFIX = "/assets/"
_CACHE_FOREVER = "public, max-age=31536000, immutable"
_CACHE_CHECK = "no-cache"
_SERVER_PREFIXES = ("/api", "/health")
# The page asks this one address, and only when the user presses "Check for updates".
_UPDATE_CHECK_URL = "https://api.github.com/repos/ER404NF/A.G.I.C.I/releases/latest"


def content_security_policy(port: int) -> str:
    """Scripts only from this app. Inline STYLE is allowed because the chart library and the
    dialog components add ``<style>`` elements while running; inline script is not."""

    return "; ".join(
        (
            "default-src 'none'",
            "script-src 'self'",
            "style-src 'self' 'unsafe-inline'",
            "img-src 'self' data: blob:",
            "font-src 'self' data:",
            f"connect-src 'self' ws://127.0.0.1:{port} ws://localhost:{port} {_UPDATE_CHECK_URL}",
            "manifest-src 'self'",
            "object-src 'none'",
            "form-action 'self'",
            "base-uri 'none'",
            "frame-ancestors 'none'",
        )
    )


@dataclass(frozen=True)
class _WebFile:
    path: Path
    content_type: str
    cache_control: str


def _list_files(root: Path) -> dict[str, _WebFile]:
    files: dict[str, _WebFile] = {}
    resolved_root = root.resolve()
    for path in resolved_root.rglob("*"):
        content_type = _CONTENT_TYPES.get(path.suffix.lower())
        if content_type is None or not path.is_file():
            continue
        if not path.resolve().is_relative_to(resolved_root):  # a link that leaves the folder
            continue
        url_path = "/" + path.relative_to(resolved_root).as_posix()
        cache = _CACHE_FOREVER if url_path.startswith(_ASSETS_PREFIX) else _CACHE_CHECK
        files[url_path] = _WebFile(path, content_type, cache)
    return files


def _belongs_to_server(path: str) -> bool:
    return any(path == prefix or path.startswith(f"{prefix}/") for prefix in _SERVER_PREFIXES)


def serve_web_build(app: FastAPI, root: Path, *, port: int) -> None:
    """Answer what no API route matched. Installed as the router's not-found handler, so an API
    route always wins and a wrong method on one is still a 405."""

    files = _list_files(root)
    index = files["/index.html"]
    policy = content_security_policy(port)
    not_found = app.router.default

    async def answer(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in ("GET", "HEAD"):
            await not_found(scope, receive, send)
            return
        path: str = scope["path"]
        found = files.get(path)
        if found is None:
            looks_like_a_file = "." in path.rsplit("/", 1)[-1] or path.startswith(_ASSETS_PREFIX)
            if _belongs_to_server(path) or looks_like_a_file:
                await not_found(scope, receive, send)
                return
            found = index
        headers = {"Cache-Control": found.cache_control}
        if found.content_type.startswith("text/html"):
            headers["Content-Security-Policy"] = policy
        response = FileResponse(found.path, headers=headers, media_type=found.content_type)
        await response(scope, receive, send)

    app.router.default = answer


class DesktopHostMiddleware:
    def __init__(self, app: ASGIApp, *, port: int) -> None:
        self.app = app
        self._allowed = frozenset({f"127.0.0.1:{port}", f"localhost:{port}"})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        hosts = Headers(scope=scope).getlist("host")
        if len(hosts) == 1 and hosts[0].lower() in self._allowed:
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await receive()
            await send({"type": "websocket.close", "code": 1008})
            return
        body = ErrorEnvelope(
            error=ErrorBody(code=ErrorCode.AUTH_FORBIDDEN, message="Unknown host name.")
        )
        response = JSONResponse(status_code=403, content=body.model_dump())
        apply_security_headers(response.headers, content_type="application/json", https=False)
        await response(scope, receive, send)
