"""Password hashing and session/CSRF token construction (M1.8.2/M1.8.4).

Source: spec/milestones/M01.md, M1.8.2 (Password hashing) and M1.8.4
(Session token construction).

``hash_session_token`` takes an explicit optional ``pepper`` keyword
rather than reading ``Settings.session.pepper`` internally, even
though M1.8.2's pseudocode signature is
``def hash_session_token(token: str) -> str``. Reading settings inside
this function would couple a pure hashing primitive to the entire
``Settings``/secrets subsystem (including PostgreSQL secrets that have
nothing to do with token hashing), making this module untestable in
isolation — the same reasoning already applied to
``db/session.py``'s ``get_db_session``. The real call site
(``auth/service.py``) passes ``settings.session.pepper`` explicitly.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError

_password_hasher = PasswordHasher()  # library default: Argon2id, RFC 9106 low-memory profile

_SESSION_TOKEN_BYTES = 32  # M1.8.4: "at least 32 random bytes"


def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    """Never raises — a malformed hash or wrong password both mean
    "not verified", not an exception the caller must remember to catch
    at an authentication boundary."""

    try:
        return _password_hasher.verify(password_hash, password)
    except (Argon2Error, InvalidHashError):
        # InvalidHashError is a ValueError, not an Argon2Error, in
        # argon2-cffi's own hierarchy — caught explicitly rather than
        # widening to a bare `except Exception`.
        return False


def password_needs_rehash(password_hash: str) -> bool:
    """After a successful login, if this is true, re-hash the password
    inside the login transaction (M1.8.2) — not this function's job."""

    return _password_hasher.check_needs_rehash(password_hash)


def generate_session_token() -> str:
    """>=32 random bytes via a CSPRNG, URL-safe encoded (M1.8.4). The
    browser receives this raw value; it is never itself persisted."""

    return secrets.token_urlsafe(_SESSION_TOKEN_BYTES)


def hash_session_token(token: str, *, pepper: str | None = None) -> str:
    """``SHA-256(token || optional server pepper)`` (M1.8.4) — for
    database-at-rest confidentiality of an already-high-entropy random
    token, not password hardening. Argon2 is deliberately not used
    here: sessions require indexed lookup, which a slow, salted KDF
    would defeat.
    """

    material = token.encode("utf-8")
    if pepper:
        material += pepper.encode("utf-8")
    return hashlib.sha256(material).hexdigest()


def generate_csrf_token() -> str:
    return secrets.token_urlsafe(_SESSION_TOKEN_BYTES)


def verify_csrf_token(provided: str | None, expected: str | None) -> bool:
    """M1.8.7's double-submit check: the `X-CSRF-Token` header value
    must match the session-associated value the server issued.
    Constant-time comparison (`secrets.compare_digest`), the same
    discipline used everywhere else a secret-shaped value is compared
    (M1.43: 'CSRF invalid rejected' / 'CSRF missing rejected'). A
    missing header or missing session-associated value is always
    rejected, never treated as "no CSRF token needed"."""

    if not provided or not expected:
        return False
    return secrets.compare_digest(provided, expected)


def derive_csrf_token(session_token: str, *, pepper: str | None = None) -> str:
    """The session-associated CSRF value (M1.8.7's "server verifies it
    against session-associated value or signed token").

    ``HMAC-SHA256(key="csrf" || pepper, msg=raw session token)``. The
    ``auth_sessions`` row deliberately has no CSRF column (M1.7.5's field
    list has none), so the value is *derived* from the raw session
    token instead of stored: the server recomputes it per request, and
    it is stable for the life of the session. The HTTP-only session
    cookie is unreadable by page JavaScript, and HMAC is one-way, so
    possessing this (intentionally script-readable) value never reveals
    the session token — it only proves the caller knew a value bound to
    this session, which a cross-site forger does not.
    """

    key = b"csrf" + (pepper.encode("utf-8") if pepper else b"")
    return hmac.new(key, session_token.encode("utf-8"), hashlib.sha256).hexdigest()


def hash_client_value(value: str, *, pepper: str | None = None) -> str:
    """One-way, pepper-salted digest for client identifiers that must
    never be stored raw (user-agent, IP prefix, IP — M1.7.5's
    ``*_hash`` columns, M1.23's ``ip_hash``). Same primitive as
    ``hash_session_token`` but domain-separated so a digest of one kind
    of value can never be replayed as another."""

    material = b"client:" + value.encode("utf-8")
    if pepper:
        material += pepper.encode("utf-8")
    return hashlib.sha256(material).hexdigest()
