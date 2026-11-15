"""
Request context: the request ID and the HTTP security headers (M1.3 reserved path, M1.18, M1.31).

One module owns the header set, the middleware that stamps it, and the helper the error handlers
use, so the three cannot drift apart. ``main.py`` imports from here; nothing is defined twice.

M1.31 baseline, and where each item lives:

* ``X-Content-Type-Options: nosniff``, ``X-Frame-Options: DENY``, ``Referrer-Policy``,
  ``Permissions-Policy``: every response.
* ``Content-Security-Policy: default-src 'none'; frame-ancestors 'none'``: every response that is
  not an HTML document. This backend serves JSON, and OWASP's guidance for a JSON API is that
  nothing the response says may load or frame anything. The one HTML page this server does produce,
  FastAPI's auto-generated ``/docs`` (Swagger UI, which loads its script and style from a CDN), is
  left without a policy rather than broken by one; the single-page application's own policy belongs
  to whatever serves that document.
* ``Strict-Transport-Security``: only on a request that really arrived over HTTPS. M1.31 says "HSTS
  after HTTPS is correct" and exempts plain local HTTP; sent over HTTP it would be ignored by
  browsers and would claim a guarantee the connection does not give.

The bare-``Exception`` handler is dispatched by Starlette's ``ServerErrorMiddleware``, which sits
outside every ``add_middleware()`` layer, so ``RequestContextMiddleware`` cannot reach that
response; the handler stamps its own response through ``apply_security_headers`` (see
``main.handle_unhandled_exception``).
"""

from __future__ import annotations

import uuid

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from trading_platform.core.ids import new_request_id
from trading_platform.core.logging import bind_log_context

SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
}
JSON_CONTENT_SECURITY_POLICY = "default-src 'none'; frame-ancestors 'none'"
STRICT_TRANSPORT_SECURITY = "max-age=31536000; includeSubDomains"


def is_valid_request_id(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def apply_security_headers(headers: MutableHeaders, *, content_type: str, https: bool) -> None:
    """Stamp the M1.31 headers on ``headers`` without overriding any a route set itself."""

    for name, value in SECURITY_HEADERS.items():
        headers.setdefault(name, value)
    if not content_type.lower().startswith("text/html"):
        headers.setdefault("Content-Security-Policy", JSON_CONTENT_SECURITY_POLICY)
    if https:
        headers.setdefault("Strict-Transport-Security", STRICT_TRANSPORT_SECURITY)


class RequestContextMiddleware:
    """
    Pure ASGI middleware (not ``BaseHTTPMiddleware``). Binds the M1.18 request ID and stamps the
    M1.31 security headers on every normal response and on responses from a *specific-type*
    ``@app.exception_handler`` (``ApiError``, ``RequestValidationError``), which Starlette's
    ``ExceptionMiddleware`` dispatches inside this middleware.

    It cannot reach a response produced by a handler registered for the bare ``Exception`` class
    (see the module docstring); that handler stamps its own response.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = Headers(scope=scope).get("x-request-id")
        request_id = incoming if incoming and is_valid_request_id(incoming) else new_request_id()
        scope["state"] = {**scope.get("state", {}), "request_id": request_id}
        https = scope.get("scheme") == "https"

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                response_headers = MutableHeaders(scope=message)
                response_headers["X-Request-ID"] = request_id
                apply_security_headers(
                    response_headers,
                    content_type=response_headers.get("content-type", ""),
                    https=https,
                )
            await send(message)

        with bind_log_context(request_id=request_id):
            await self.app(scope, receive, send_wrapper)
