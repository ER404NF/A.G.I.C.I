# ADR-0069 --- M01 security headers: a JSON-scoped CSP, HSTS on real HTTPS, and one module for the request context

Status: Accepted (foundation closeout, items 01-01 and 01-02)

Date: 2026-11-03

## Context

Two earlier decisions in `main.py` were recorded as deliberate deviations: the request-context middleware
stayed in `main.py` instead of the reserved `observability/request_context.py` (M1.3), and no
`Content-Security-Policy` was set because a blanket policy would break FastAPI's `/docs` page. The
M1.31 text lists CSP, frame-ancestors and HSTS "after HTTPS is correct"; the earlier comment itself named
a route-scoped `default-src 'none'` policy for JSON as "a real, buildable follow-up". The closeout asked
for both to be built and checked live.

## Source requirements

`spec/milestones/M01.md` M1.3 (reserved tree), M1.18 (request ID), M1.31 (secure HTTP baseline).

## Decision

1. **One module.** `observability/request_context.py` owns `SECURITY_HEADERS`, `apply_security_headers`,
   the policy constants and `RequestContextMiddleware`. `main.py` imports them; the error handlers call the
   same `apply_security_headers`. The old objection (a duplicated constant) disappears because there is a
   single definition. The layout test now requires the path.
2. **CSP by content type, not by URL.** Every response that is not `text/html` carries
   `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`. That covers every JSON success
   and error response, including the bare-`Exception` path. `/docs` (HTML, scripts from a CDN) has none.
   A header a route sets itself is never overwritten.
3. **HSTS only on a request that arrived over HTTPS** (`scope["scheme"] == "https"`),
   `max-age=31536000; includeSubDomains`, no `preload`. Plain local HTTP is the exemption M1.31 states;
   behind a TLS-terminating proxy the proxy sets it until proxy headers are configured.
4. The old test `test_no_content_security_policy_is_set_yet` pinned the previous decision and was replaced
   by tests for the new behaviour (policy on JSON, none on HTML, HSTS only on HTTPS, own headers kept).

## Alternatives considered

* A CSP on every response. Rejected: it blanks Swagger UI.
* A policy chosen by URL prefix (`/api/`). Rejected: the health, OpenAPI and 404 responses are JSON too.
* Trust `X-Forwarded-Proto` for HSTS. Rejected until trusted-proxy handling is designed (a spoofed header
  would make the app claim HTTPS).

## Consequences

Anything that serves HTML from this app must set its own policy. The single-page application's policy
belongs to whatever serves its document.

## Security/risk impact

Positive: JSON responses can no longer be framed or used to load content. No new data is exposed.

## Migration/rollback

No schema or API change. Revert by restoring `main.py`'s inline class; the layout test would then fail,
which is intended.

## Revisit trigger

Trusted-proxy support; serving the SPA from this app; an HTML page other than `/docs`.

## Verification sources

`spec/milestones/M01.md` M1.31; live response headers of `/health/live`, `/api/v1/*`, `/openapi.json` and
`/docs` from the running `api-e2e` server on 2026-11-03.
