"""M0.19.5 Deduplication.

Primary key: `SHA256(normalized_url)`. Secondary fuzzy check: normalized
headline similarity above a threshold AND publication-time delta under a
window — two syndicated copies on different domains must not be treated
as independent evidence.

M0.19.5 names the dedup key and the fuzzy-match *inputs* but not an exact
URL-normalization algorithm or similarity function; `normalize_url` below
is a reasonable, documented interpretation (lowercase scheme/host, drop
fragment and common tracking params, strip trailing slash), and
`headline_similarity` uses stdlib `difflib` rather than a new dependency.
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from difflib import SequenceMatcher
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_TRACKING_PARAM_PREFIXES = ("utm_",)
_TRACKING_PARAMS = {"fbclid", "gclid", "ref"}


def normalize_url(url: str) -> str:
    parts = urlsplit(url.strip())
    query_pairs = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith(_TRACKING_PARAM_PREFIXES) and k.lower() not in _TRACKING_PARAMS
    ]
    query_pairs.sort()
    path = parts.path.rstrip("/") or "/"
    normalized = urlunsplit(
        (
            parts.scheme.lower(),
            parts.netloc.lower(),
            path,
            urlencode(query_pairs),
            "",  # drop fragment
        )
    )
    return normalized


def dedup_key(url: str) -> str:
    """M0.19.5: SHA256(normalized_url)."""
    return hashlib.sha256(normalize_url(url).encode("utf-8")).hexdigest()


def headline_similarity(a: str, b: str) -> float:
    return SequenceMatcher(a=a.strip().lower(), b=b.strip().lower()).ratio()


def is_probable_duplicate(
    *,
    headline_a: str,
    published_at_a: datetime,
    headline_b: str,
    published_at_b: datetime,
    similarity_threshold: float = 0.9,
    time_window_seconds: float = 3600.0,
) -> bool:
    """M0.19.5 fuzzy duplicate: similar headline AND close publication time."""
    time_delta = abs((published_at_a - published_at_b).total_seconds())
    if time_delta >= time_window_seconds:
        return False
    return headline_similarity(headline_a, headline_b) >= similarity_threshold
