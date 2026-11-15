"""URL identity for news items (M9.15).

A URL is one of the signals that two observations are the same item, so it has to be reduced to a
canonical form WITHOUT changing which page it names. The rule is conservative on purpose:

* only ``http`` and ``https`` are accepted: anything else (``javascript:``, ``file:``, ``data:``) is
  refused, so a hostile item cannot smuggle a scheme into a link or a fetch
* the scheme and host are lower-cased, a default port is dropped, an international host is converted
  to its ASCII form, a fragment is dropped, and credentials in the URL are removed and flagged
* a query parameter is removed only if it is on the short list of known TRACKING parameters below;
  every other parameter is functional until proven otherwise and stays ("canonicalization may remove
  known tracking parameters but must not remove arbitrary functional query parameters")
* the remaining parameters are sorted, so ``?a=1&b=2`` and ``?b=2&a=1`` are one URL
* the path is NOT rewritten (a trailing slash can name a different page); an empty path becomes
  ``/``

The older M0 GDELT helper strips ``ref`` and trailing slashes; those are functional on some sites,
so
this module does not.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

# Known tracking parameters: they say how a visitor arrived, never which page it is.
TRACKING_PARAMS = frozenset(
    {
        "fbclid",
        "gclid",
        "dclid",
        "msclkid",
        "yclid",
        "igshid",
        "mc_cid",
        "mc_eid",
        "_hsenc",
        "_hsmi",
    }
)
TRACKING_PREFIXES = ("utm_",)
_DEFAULT_PORTS = {"http": 80, "https": 443}
MAX_URL_LENGTH = 2048


class UnsafeUrlError(ValueError):
    """The text is not a URL this system will store, follow or show as a link."""


@dataclass(frozen=True)
class CanonicalUrl:
    url: str
    flags: tuple[str, ...]  # what was changed beyond case and ordering, so it is auditable

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.url.encode("utf-8")).hexdigest()


def _is_tracking(name: str) -> bool:
    lowered = name.lower()
    return lowered in TRACKING_PARAMS or lowered.startswith(TRACKING_PREFIXES)


def canonicalize_url(raw: str) -> CanonicalUrl:
    text = raw.strip()
    if not text or len(text) > MAX_URL_LENGTH:
        raise UnsafeUrlError("empty or over-long URL")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text):
        raise UnsafeUrlError("control characters in URL")
    try:
        parts = urlsplit(text)
        port = parts.port  # raises ValueError for a non-numeric or out-of-range port
    except ValueError as exc:
        raise UnsafeUrlError(f"malformed URL: {exc}") from exc
    scheme = parts.scheme.lower()
    if scheme not in _DEFAULT_PORTS:
        raise UnsafeUrlError(
            f"only http and https URLs are accepted, not {scheme or 'a bare path'!r}"
        )
    host = parts.hostname
    if not host:
        raise UnsafeUrlError("URL has no host")

    flags: list[str] = []
    try:
        host = host.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise UnsafeUrlError("host is not a valid domain name") from exc
    if parts.username is not None or parts.password is not None:
        flags.append("CREDENTIALS_REMOVED")
    if port is not None and port != _DEFAULT_PORTS[scheme]:
        netloc = f"{host}:{port}"
    else:
        netloc = host
    if ":" in host:  # an IPv6 literal needs its brackets back
        netloc = f"[{host}]" + (f":{port}" if port not in (None, _DEFAULT_PORTS[scheme]) else "")

    pairs = parse_qsl(parts.query, keep_blank_values=True)
    kept = [(k, v) for k, v in pairs if not _is_tracking(k)]
    if len(kept) != len(pairs):
        flags.append("TRACKING_PARAMS_REMOVED")
    query = urlencode(sorted(kept), quote_via=quote)
    path = parts.path or "/"
    return CanonicalUrl(urlunsplit((scheme, netloc, path, query, "")), tuple(flags))
