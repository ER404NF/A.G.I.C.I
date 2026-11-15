"""Errors whose message is safe to show as it is.

A provider error normally says only its type when it is reported (a health result, a log line): an
httpx message holds the request URL and a URL can hold a key. An error that derives from
``SafeProviderError`` promises its message was written without any URL, header or credential in it,
so it may be shown, for example BEA's own error code and description.
"""

from __future__ import annotations


class SafeProviderError(RuntimeError):
    """Its message contains no URL, header value or credential, by construction."""
