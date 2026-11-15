"""M1.8.1/M1.8.4/M1.8.6/M1.8.8/M1.22: auth service behaviour, in memory."""

from __future__ import annotations

from datetime import timedelta

import pytest

from tests.unit.auth.fakes import (
    PASSWORD,
    T0,
    FakeAuthRepository,
    FakeSession,
    client_info,
)
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.auth.service import (
    AuthService,
    coarse_client_key,
    normalize_email,
)
from trading_platform.core.clock import FrozenClock
from trading_platform.core.rate_limit import InProcessRateLimiter
from trading_platform.core.security import hash_session_token, verify_password
from trading_platform.db.models.user import User


@pytest.fixture
def world(settings_factory):
    settings = settings_factory(login_rate_limit_max_attempts=3)
    clock = FrozenClock(T0)
    repo = FakeAuthRepository()
    session = FakeSession()
    limiter = InProcessRateLimiter(clock)
    service = AuthService(
        repository=repo, session=session, settings=settings, clock=clock, limiter=limiter
    )
    return service, repo, session, clock, settings


def test_normalize_email_and_coarse_client_key() -> None:
    assert normalize_email("  Owner@Example.COM ") == "owner@example.com"
    assert coarse_client_key("203.0.113.7") == "203.0.113.0/24"
    assert coarse_client_key("2001:db8:1:2:3:4:5:6") == "2001:db8:1:2::/64"
    assert coarse_client_key(None) == "unknown"
    assert coarse_client_key("not-an-ip") == "unknown"


async def test_login_success_creates_hashed_session_and_audit(world) -> None:
    service, repo, session, clock, settings = world
    user = repo.add_user()

    result = await service.login(
        email=" OWNER@example.com ", password=PASSWORD, client=client_info()
    )

    assert result.user is user
    assert user.last_login_at == T0
    (stored,) = repo.sessions.values()
    # Only the hash is stored — never the raw token (M1.8.4).
    assert stored.session_token_hash == hash_session_token(
        result.session_token, pepper=settings.session.pepper
    )
    assert result.session_token not in {stored.session_token_hash, stored.user_agent_hash}
    assert stored.user_id == user.id
    assert stored.absolute_expires_at == T0 + timedelta(
        seconds=settings.session_absolute_ttl_seconds
    )
    assert stored.idle_expires_at == T0 + timedelta(seconds=settings.session_idle_ttl_seconds)
    assert stored.user_agent_hash and stored.user_agent_hash != "pytest-agent/1.0"
    assert result.csrf_token == service.csrf_token_for(result.session_token)
    (event,) = repo.audit
    assert (event.category, event.operation, event.outcome) == ("login", "succeeded", "success")
    assert event.actor_user_id == user.id
    assert PASSWORD not in repr(event.metadata_) and result.session_token not in repr(
        event.__dict__
    )
    assert session.commits == 1


async def test_login_failures_share_one_constant_shape(world) -> None:
    service, repo, session, _, _ = world
    repo.add_user()
    repo.add_user("inactive@example.com", is_active=False)

    errors = []
    for email, password in (
        ("owner@example.com", "wrong-password"),
        ("nobody@example.com", PASSWORD),
        ("inactive@example.com", PASSWORD),
    ):
        with pytest.raises(ApiError) as excinfo:
            await service.login(email=email, password=password, client=client_info())
        errors.append(excinfo.value)

    assert {(e.code, e.message, e.status_code) for e in errors} == {
        (ErrorCode.AUTH_INVALID_CREDENTIALS, "Invalid email or password.", 401)
    }
    assert not repo.sessions
    assert [e.outcome for e in repo.audit] == ["failure"] * 3
    assert all(e.operation == "failed" for e in repo.audit)
    assert PASSWORD not in repr([e.metadata_ for e in repo.audit])
    assert session.commits == 3


async def test_rate_limit_blocks_even_the_right_password_then_recovers(world) -> None:
    service, repo, _, clock, settings = world
    repo.add_user()
    client = client_info()

    for _ in range(3):  # login_rate_limit_max_attempts=3
        with pytest.raises(ApiError) as excinfo:
            await service.login(email="owner@example.com", password="bad", client=client)
        assert excinfo.value.code is ErrorCode.AUTH_INVALID_CREDENTIALS

    with pytest.raises(ApiError) as excinfo:
        await service.login(email="owner@example.com", password=PASSWORD, client=client)
    assert excinfo.value.code is ErrorCode.RATE_LIMITED
    assert excinfo.value.status_code == 429
    assert excinfo.value.details and excinfo.value.details["retry_after_seconds"] > 0
    assert repo.audit[-1].metadata_ == {"reason": "rate_limited"}

    # Never a permanent lockout: the window ages out (M1.22).
    clock.advance(timedelta(seconds=settings.login_rate_limit_window_seconds + 1))
    result = await service.login(email="owner@example.com", password=PASSWORD, client=client)
    assert result.session_token


async def test_success_resets_the_account_failure_budget(world) -> None:
    service, repo, _, _, _ = world
    repo.add_user()
    client = client_info()
    for _ in range(2):
        with pytest.raises(ApiError):
            await service.login(email="owner@example.com", password="bad", client=client)
    await service.login(email="owner@example.com", password=PASSWORD, client=client)
    for _ in range(2):  # would have hit the limit without the reset
        with pytest.raises(ApiError) as excinfo:
            await service.login(email="owner@example.com", password="bad", client=client)
        assert excinfo.value.code is ErrorCode.AUTH_INVALID_CREDENTIALS


async def test_rotating_account_names_still_hits_the_client_wide_limit(world) -> None:
    service, _, _, _, _ = world
    client = client_info()
    # 3 per account x4 = 12 client-wide budget; each name is used once.
    for i in range(12):
        with pytest.raises(ApiError) as excinfo:
            await service.login(email=f"user{i}@example.com", password="x", client=client)
        assert excinfo.value.code is ErrorCode.AUTH_INVALID_CREDENTIALS
    with pytest.raises(ApiError) as excinfo:
        await service.login(email="fresh@example.com", password="x", client=client)
    assert excinfo.value.code is ErrorCode.RATE_LIMITED


async def test_login_rehashes_a_stale_password_hash(world, monkeypatch) -> None:
    service, repo, _, _, _ = world
    user = repo.add_user()
    old_hash = user.password_hash
    monkeypatch.setattr("trading_platform.auth.service.password_needs_rehash", lambda _h: True)

    await service.login(email="owner@example.com", password=PASSWORD, client=client_info())

    assert user.password_hash != old_hash
    assert verify_password(user.password_hash, PASSWORD)


async def test_login_rolls_back_if_the_commit_fails(world) -> None:
    service, repo, session, _, _ = world
    repo.add_user()

    async def boom() -> None:
        raise RuntimeError("db down")

    session.commit = boom  # type: ignore[method-assign]
    with pytest.raises(RuntimeError):
        await service.login(email="owner@example.com", password=PASSWORD, client=client_info())
    assert session.rollbacks == 1


async def _login(service: AuthService, repo: FakeAuthRepository) -> tuple[User, str]:
    user = next(iter(repo.users.values()))
    result = await service.login(email=user.email, password=PASSWORD, client=client_info())
    return user, result.session_token


async def test_authenticate_accepts_a_live_session_and_throttles_last_seen(world) -> None:
    service, repo, session, clock, settings = world
    repo.add_user()
    _, token = await _login(service, repo)
    commits_after_login = session.commits

    clock.advance(timedelta(seconds=30))  # inside the 60s write throttle
    auth = await service.authenticate(token)
    assert auth.user.email == "owner@example.com"
    assert auth.session.last_seen_at == T0
    assert session.commits == commits_after_login

    clock.advance(timedelta(seconds=31))  # 61s since last_seen -> write
    auth = await service.authenticate(token)
    assert auth.session.last_seen_at == clock.now()
    assert auth.session.idle_expires_at == clock.now() + timedelta(
        seconds=settings.session_idle_ttl_seconds
    )
    assert session.commits == commits_after_login + 1


async def test_absolute_deadline_is_never_extended(world) -> None:
    service, repo, _, clock, settings = world
    repo.add_user()
    _, token = await _login(service, repo)
    (stored,) = repo.sessions.values()
    absolute = stored.absolute_expires_at

    # Stay active every 20 minutes (< 30 min idle) until just before the deadline.
    while clock.now() + timedelta(minutes=20) < absolute:
        clock.advance(timedelta(minutes=20))
        await service.authenticate(token)
    assert stored.absolute_expires_at == absolute
    assert stored.idle_expires_at <= absolute

    clock.set(absolute)
    with pytest.raises(ApiError) as excinfo:
        await service.authenticate(token)
    assert excinfo.value.code is ErrorCode.AUTH_SESSION_EXPIRED


async def test_idle_expiry_rejects(world) -> None:
    service, repo, _, clock, settings = world
    repo.add_user()
    _, token = await _login(service, repo)
    clock.advance(timedelta(seconds=settings.session_idle_ttl_seconds))
    with pytest.raises(ApiError) as excinfo:
        await service.authenticate(token)
    assert excinfo.value.code is ErrorCode.AUTH_SESSION_EXPIRED


async def test_unknown_revoked_and_inactive_are_plain_auth_required(world) -> None:
    service, repo, _, _, _ = world
    user = repo.add_user()
    _, token = await _login(service, repo)

    with pytest.raises(ApiError) as excinfo:
        await service.authenticate("not-a-real-token")
    assert excinfo.value.code is ErrorCode.AUTH_REQUIRED

    user.is_active = False
    with pytest.raises(ApiError) as excinfo:
        await service.authenticate(token)
    assert excinfo.value.code is ErrorCode.AUTH_REQUIRED
    user.is_active = True

    auth = await service.authenticate(token)
    await service.logout(auth, client=client_info())
    with pytest.raises(ApiError) as excinfo:
        await service.authenticate(token)
    assert excinfo.value.code is ErrorCode.AUTH_REQUIRED


async def test_logout_revokes_once_and_audits(world) -> None:
    service, repo, session, clock, _ = world
    repo.add_user()
    _, token = await _login(service, repo)
    auth = await service.authenticate(token)

    clock.advance(timedelta(seconds=5))
    await service.logout(auth, client=client_info())
    revoked_at = auth.session.revoked_at
    assert revoked_at == clock.now()
    assert (repo.audit[-1].category, repo.audit[-1].operation) == ("logout", "logout")

    clock.advance(timedelta(seconds=5))
    await service.logout(auth, client=client_info())  # idempotent: keeps the first time
    assert auth.session.revoked_at == revoked_at


async def test_logout_rolls_back_on_failure(world) -> None:
    service, repo, session, _, _ = world
    repo.add_user()
    _, token = await _login(service, repo)
    auth = await service.authenticate(token)

    async def boom() -> None:
        raise RuntimeError("db down")

    session.commit = boom  # type: ignore[method-assign]
    with pytest.raises(RuntimeError):
        await service.logout(auth, client=client_info())
    assert session.rollbacks == 1


async def test_csrf_rejection_is_audited(world) -> None:
    service, repo, _, _, _ = world
    repo.add_user()
    _, token = await _login(service, repo)
    auth = await service.authenticate(token)
    await service.record_csrf_rejection(auth, client=client_info(), reason="missing_token")
    event = repo.audit[-1]
    assert (event.category, event.operation, event.outcome) == ("csrf", "rejected", "failure")
    assert event.metadata_ == {"reason": "missing_token"}
