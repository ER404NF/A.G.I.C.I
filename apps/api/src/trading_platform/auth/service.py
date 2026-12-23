"""Login / session / logout logic (M1.8.1, M1.8.4, M1.8.6, M1.8.8).

Framework-free: takes a repository, a session (only to commit/roll
back — the service owns the transaction, M1.7.3), settings, a ``Clock``
(M1.16.1) and a rate limiter, and raises ``ApiError``. Cookies and
headers are the router's job.

Design points fixed by the spec, and where they live:

* Opaque token, only its SHA-256(+pepper) stored (M1.8.4) —
  ``_open_session``.
* Constant-shape failure for unknown user / wrong password / inactive
  user, including a dummy Argon2 verification so the unknown-user path
  costs the same as the wrong-password one (M1.8.8) — ``login``.
* Failed-login rate limit per normalized account + coarse client key,
  plus a wider per-client key so rotating account names from one client
  doesn't sidestep it (M1.22). The limiter is in-process (its limits
  are documented on ``InProcessRateLimiter``); attempts age out, no
  account is ever permanently locked.
* Re-hash inside the login transaction when Argon2 parameters moved on
  (M1.8.2).
* Idle + absolute expiry; ``last_seen_at`` writes throttled to once per
  ``_LAST_SEEN_WRITE_INTERVAL``; the absolute deadline is never
  extended (M1.8.6) — ``authenticate``.
* Audit rows written in the same transaction as the state change
  (M1.23), never containing the password or raw token.
"""

from __future__ import annotations

import ipaddress
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import cache
from typing import Protocol

from trading_platform.api.dependencies import ClientInfo
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.audit.service import AuditEventName, build_audit_event
from trading_platform.auth.repository import AuthRepository
from trading_platform.core.clock import Clock
from trading_platform.core.config import Settings
from trading_platform.core.logging import LogEvent, log_event
from trading_platform.core.rate_limit import InProcessRateLimiter, RateLimitRule
from trading_platform.core.security import (
    derive_csrf_token,
    generate_session_token,
    hash_client_value,
    hash_password,
    hash_session_token,
    password_needs_rehash,
    verify_password,
)
from trading_platform.db.models.auth_session import AuthSession
from trading_platform.db.models.user import User

logger = logging.getLogger(__name__)

# M1.8.6: "no more than once every 60 seconds".
_LAST_SEEN_WRITE_INTERVAL = timedelta(seconds=60)

# A client-wide (not per-account) budget is this many times the
# per-account one: generous enough not to punish one household/office
# NAT, tight enough that account-name rotation is still throttled.
_CLIENT_WIDE_MULTIPLIER = 4

_INVALID_CREDENTIALS_MESSAGE = "Invalid email or password."


class SessionCommitter(Protocol):
    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...


@dataclass(frozen=True)
class LoginResult:
    user: User
    session_token: str
    csrf_token: str


@dataclass(frozen=True)
class AuthenticatedSession:
    user: User
    session: AuthSession
    session_token: str


@cache
def _dummy_password_hash() -> str:
    """A throwaway valid Argon2 hash, computed lazily once, so the
    unknown-user login path still pays one full verification."""

    return hash_password("timing-equalization-placeholder")


def normalize_email(email: str) -> str:
    """The single normalization rule (users.email always stores this
    form, see ``db/models/user.py``)."""

    return email.strip().lower()


def coarse_client_key(ip: str | None) -> str:
    """/24 for IPv4, /64 for IPv6 — a "coarse client key" (M1.22) that
    also serves as the stored ``ip_prefix_hash`` input."""

    if not ip:
        return "unknown"
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return "unknown"
    prefix = 24 if address.version == 4 else 64
    return str(ipaddress.ip_network(f"{address}/{prefix}", strict=False))


def login_rate_keys(email: str, ip: str | None) -> tuple[str, str]:
    """The two counters of failed sign-ins: this account from here, and anything from here."""

    coarse = coarse_client_key(ip)
    return f"login:acct:{email}|{coarse}", f"login:client:{coarse}"


class AuthService:
    def __init__(
        self,
        *,
        repository: AuthRepository,
        session: SessionCommitter,
        settings: Settings,
        clock: Clock,
        limiter: InProcessRateLimiter,
    ) -> None:
        self._repo = repository
        self._session = session
        self._settings = settings
        self._clock = clock
        self._limiter = limiter
        self._account_rule = RateLimitRule(
            max_attempts=settings.login_rate_limit_max_attempts,
            window=timedelta(seconds=settings.login_rate_limit_window_seconds),
        )
        self._client_rule = RateLimitRule(
            max_attempts=settings.login_rate_limit_max_attempts * _CLIENT_WIDE_MULTIPLIER,
            window=self._account_rule.window,
        )

    # -- helpers ---------------------------------------------------------

    @property
    def _pepper(self) -> str | None:
        return self._settings.session.pepper

    def csrf_token_for(self, session_token: str) -> str:
        return derive_csrf_token(session_token, pepper=self._pepper)

    def _audit(
        self,
        event: AuditEventName,
        *,
        client: ClientInfo,
        outcome: str,
        severity: str,
        actor_user_id: uuid.UUID | None,
        resource_id: uuid.UUID | None = None,
        metadata: dict[str, str] | None = None,
    ) -> None:
        self._repo.add_audit_event(
            build_audit_event(
                event,
                occurred_at=self._clock.now(),
                outcome=outcome,
                severity=severity,
                actor_type="user" if actor_user_id else "anonymous",
                actor_user_id=actor_user_id,
                request_id=client.request_id,
                resource_type="auth_session" if resource_id else None,
                resource_id=str(resource_id) if resource_id else None,
                ip_hash=(hash_client_value(client.ip, pepper=self._pepper) if client.ip else None),
                metadata=metadata,
            )
        )

    # -- login -----------------------------------------------------------

    async def login(self, *, email: str, password: str, client: ClientInfo) -> LoginResult:
        normalized = normalize_email(email)
        account_key, client_key = login_rate_keys(normalized, client.ip)

        account_gate = await self._limiter.peek(account_key, self._account_rule)
        client_gate = await self._limiter.peek(client_key, self._client_rule)
        if not (account_gate.allowed and client_gate.allowed):
            retry_after = max(
                (d.retry_after for d in (account_gate, client_gate) if d.retry_after),
                default=self._account_rule.window,
            )
            log_event(
                logger,
                logging.WARNING,
                LogEvent.SECURITY_RATE_LIMIT_TRIGGERED,
                "login rate limit triggered",
            )
            self._audit(
                AuditEventName.LOGIN_FAILED,
                client=client,
                outcome="failure",
                severity="warning",
                actor_user_id=None,
                metadata={"reason": "rate_limited"},
            )
            await self._session.commit()
            raise ApiError(
                ErrorCode.RATE_LIMITED,
                "Too many failed login attempts. Try again later.",
                details={"retry_after_seconds": int(retry_after.total_seconds()) + 1},
            )

        candidate = await self._repo.get_user_by_email(normalized)
        user: User | None = None
        if candidate is None or not candidate.is_active:
            verify_password(_dummy_password_hash(), password)  # equalize cost
        elif verify_password(candidate.password_hash, password):
            user = candidate

        if user is None:
            await self._limiter.check(account_key, self._account_rule)
            await self._limiter.check(client_key, self._client_rule)
            log_event(logger, logging.INFO, LogEvent.AUTH_LOGIN_FAILED, "login failed")
            self._audit(
                AuditEventName.LOGIN_FAILED,
                client=client,
                outcome="failure",
                severity="warning",
                actor_user_id=candidate.id if candidate else None,
                metadata={"reason": "invalid_credentials"},
            )
            await self._session.commit()
            raise ApiError(ErrorCode.AUTH_INVALID_CREDENTIALS, _INVALID_CREDENTIALS_MESSAGE)

        now = self._clock.now()
        try:
            if password_needs_rehash(user.password_hash):
                user.password_hash = hash_password(password)
                user.updated_at = now
            user.last_login_at = now
            token, auth_session = self._open_session(user, client, now)
            self._repo.add_session(auth_session)
            self._audit(
                AuditEventName.LOGIN_SUCCEEDED,
                client=client,
                outcome="success",
                severity="info",
                actor_user_id=user.id,
                resource_id=auth_session.id,
            )
            await self._session.commit()
        except Exception:
            await self._session.rollback()
            raise

        await self._limiter.reset(account_key)
        log_event(logger, logging.INFO, LogEvent.AUTH_LOGIN_SUCCEEDED, "login succeeded")
        return LoginResult(user=user, session_token=token, csrf_token=self.csrf_token_for(token))

    def _open_session(
        self, user: User, client: ClientInfo, now: datetime
    ) -> tuple[str, AuthSession]:
        session_settings = self._settings.session
        absolute = now + timedelta(seconds=session_settings.absolute_ttl_seconds)
        idle = min(now + timedelta(seconds=session_settings.idle_ttl_seconds), absolute)
        token = generate_session_token()
        return token, AuthSession(
            id=uuid.uuid4(),
            session_token_hash=hash_session_token(token, pepper=self._pepper),
            user_id=user.id,
            created_at=now,
            last_seen_at=now,
            idle_expires_at=idle,
            absolute_expires_at=absolute,
            revoked_at=None,
            user_agent_hash=(
                hash_client_value(client.user_agent, pepper=self._pepper)
                if client.user_agent
                else None
            ),
            ip_prefix_hash=(
                hash_client_value(coarse_client_key(client.ip), pepper=self._pepper)
                if client.ip
                else None
            ),
        )

    # -- per-request authentication -------------------------------------

    async def authenticate(self, session_token: str, *, touch: bool = True) -> AuthenticatedSession:
        """Resolve a raw cookie value to a live session + active user, or
        raise. Unknown/revoked tokens and unknown/inactive users are all
        ``AUTH_REQUIRED`` (nothing to tell an attacker about which);
        only a genuinely expired session says so.

        ``touch=False`` is a read-only validity check that never writes
        ``last_seen_at`` — used by long-lived connections (the system
        WebSocket's heartbeat) so background liveness can't keep an
        otherwise-idle session alive past its idle timeout (M1.8.6)."""

        token_hash = hash_session_token(session_token, pepper=self._pepper)
        auth_session = await self._repo.get_session_by_token_hash(token_hash)
        if auth_session is None or auth_session.revoked_at is not None:
            raise ApiError(ErrorCode.AUTH_REQUIRED, "Authentication required.")

        now = self._clock.now()
        if now >= auth_session.absolute_expires_at or now >= auth_session.idle_expires_at:
            log_event(logger, logging.INFO, LogEvent.AUTH_SESSION_EXPIRED, "session expired")
            raise ApiError(ErrorCode.AUTH_SESSION_EXPIRED, "Session expired. Please sign in again.")

        user = await self._repo.get_user_by_id(auth_session.user_id)
        if user is None or not user.is_active:
            raise ApiError(ErrorCode.AUTH_REQUIRED, "Authentication required.")

        if touch and now - auth_session.last_seen_at >= _LAST_SEEN_WRITE_INTERVAL:
            auth_session.last_seen_at = now
            # Sliding idle window, capped by — never extending — the
            # absolute deadline (M1.8.6).
            auth_session.idle_expires_at = min(
                now + timedelta(seconds=self._settings.session.idle_ttl_seconds),
                auth_session.absolute_expires_at,
            )
            await self._session.commit()

        return AuthenticatedSession(user=user, session=auth_session, session_token=session_token)

    # -- logout / CSRF ---------------------------------------------------

    async def logout(self, auth: AuthenticatedSession, *, client: ClientInfo) -> None:
        now = self._clock.now()
        try:
            await self._repo.revoke_session(auth.session.id, now)
            self._audit(
                AuditEventName.LOGOUT,
                client=client,
                outcome="success",
                severity="info",
                actor_user_id=auth.user.id,
                resource_id=auth.session.id,
            )
            await self._session.commit()
        except Exception:
            await self._session.rollback()
            raise
        log_event(logger, logging.INFO, LogEvent.AUTH_LOGOUT, "logout")

    async def record_csrf_rejection(
        self, auth: AuthenticatedSession, *, client: ClientInfo, reason: str
    ) -> None:
        self._audit(
            AuditEventName.CSRF_REJECTED,
            client=client,
            outcome="failure",
            severity="warning",
            actor_user_id=auth.user.id,
            resource_id=auth.session.id,
            metadata={"reason": reason},
        )
        await self._session.commit()
        log_event(logger, logging.WARNING, LogEvent.CSRF_REJECTED, "csrf rejected")
