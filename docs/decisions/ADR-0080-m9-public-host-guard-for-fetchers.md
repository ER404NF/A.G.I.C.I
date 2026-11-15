# ADR-0080 --- M9: fetchers refuse hosts that resolve to non-public addresses

Status: Accepted (foundation closeout, 2026-11-03; M1.32 rule 4, M9.40)

Date: 2026-11-03

## Context

M1.32 rule 4: external URLs are fetched only through adapters "with SSRF controls". M9.40 lists "SSRF
protection, private/loopback/link-local/metadata IP blocking, redirect revalidation". The directory fetcher
(`data_sources/directory_fetch.py`, used by the news collector and the instrument-master refresh) already
allowed only https to an explicit host list and re-checked redirects against it, but a name on that list that
RESOLVED to a private address (a mistaken or hijacked DNS record, a configuration pointing at an internal
service) would still have been fetched.

## Source requirements

`spec/milestones/M01.md` M1.32 rule 4; `spec/milestones/M09.md` M9.40; `docs/evidence/M09-gate.md` rows M9.41
25-26 and M9.40 1-3, 5.

## Decision

1. `data_sources/url_guard.py` `PublicHostGuard`: resolve the host (IP literals are checked directly) and
   refuse unless every address is public. Refused: loopback, private ranges, unique-local IPv6, link-local
   (including the metadata address 169.254.169.254), shared address space (100.64.0.0/10), unspecified,
   multicast, reserved, and IPv4 addresses inside IPv6. An unresolvable name is an error, never a pass.
2. `HttpDirectoryFetcher` calls the guard before the first request and before every redirect hop. The guard is
   on by default whenever the fetcher uses the real network; a test that supplies a fake transport has no real
   DNS to ask and may inject a guard or none.
3. The decoded-size limit already covers decompression bombs (the stream is decoded before it is counted);
   a test now proves it with a few kilobytes that expand to 5 MB.

## Alternatives considered

* Connect to the resolved IP to close the gap between check and connect (DNS rebinding): needs a custom
  transport; the remaining mitigations (host allowlist, https with certificate verification, a private service
  cannot present a valid certificate for a public name) were judged sufficient for fixed, configured feeds.
* Block by name patterns: misses DNS answers.

## Consequences

A feed on a host that resolves privately (a corporate mirror, a local test server) is refused; use the manual
import route. The resolution check adds one lookup per request.

## Security/risk impact

Positive. Not covered by this guard: the `ProviderHttp` provider clients (ADR-0066), which are synchronous and
whose base URLs are fixed values in the provider registry rather than feed URLs from configuration; the guard
is asynchronous, so using it there needs a synchronous variant, which has not been written.

## Migration/rollback

Additive. Remove the guard parameter to roll back.

## Revisit trigger

Rebinding becoming a concern; user-supplied URLs (none exist).

## Verification sources

`tests/unit/data_sources/test_url_guard.py` (37 tests, break-checked).
