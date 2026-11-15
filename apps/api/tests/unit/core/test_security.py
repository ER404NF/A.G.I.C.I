"""M1.8.2/M1.8.4: password hashing and session/CSRF token construction."""

import base64

from trading_platform.core.security import (
    generate_csrf_token,
    generate_session_token,
    hash_password,
    hash_session_token,
    password_needs_rehash,
    verify_csrf_token,
    verify_password,
)


def test_hash_password_produces_an_argon2id_hash() -> None:
    hashed = hash_password("correct horse battery staple")
    assert hashed.startswith("$argon2id$")


def test_hash_password_uses_a_random_salt_each_time() -> None:
    assert hash_password("same-password") != hash_password("same-password")


def test_verify_password_accepts_the_correct_password() -> None:
    hashed = hash_password("hunter2")
    assert verify_password(hashed, "hunter2") is True


def test_verify_password_rejects_the_wrong_password() -> None:
    hashed = hash_password("hunter2")
    assert verify_password(hashed, "wrong-password") is False


def test_verify_password_never_raises_on_a_malformed_hash() -> None:
    assert verify_password("not-a-real-argon2-hash", "anything") is False


def test_password_needs_rehash_is_false_for_a_freshly_hashed_password() -> None:
    hashed = hash_password("hunter2")
    assert password_needs_rehash(hashed) is False


def test_generate_session_token_is_url_safe_and_high_entropy() -> None:
    token = generate_session_token()
    # secrets.token_urlsafe(32) base64-encodes 32 raw bytes.
    padded = token + "=" * (-len(token) % 4)
    decoded = base64.urlsafe_b64decode(padded)
    assert len(decoded) == 32
    assert all(c.isalnum() or c in "-_" for c in token)


def test_generate_session_token_is_unique_across_calls() -> None:
    assert generate_session_token() != generate_session_token()


def test_generate_csrf_token_is_also_url_safe_and_unique() -> None:
    a, b = generate_csrf_token(), generate_csrf_token()
    assert a != b
    assert all(c.isalnum() or c in "-_" for c in a)


def test_hash_session_token_is_deterministic_for_lookup() -> None:
    token = generate_session_token()
    assert hash_session_token(token) == hash_session_token(token)


def test_hash_session_token_never_reveals_the_raw_token() -> None:
    token = "a-known-raw-token-value"
    hashed = hash_session_token(token)
    assert token not in hashed
    assert len(hashed) == 64  # hex-encoded SHA-256 digest


def test_hash_session_token_pepper_changes_the_digest() -> None:
    token = generate_session_token()
    assert hash_session_token(token) != hash_session_token(token, pepper="server-pepper")


def test_hash_session_token_different_peppers_change_the_digest() -> None:
    token = generate_session_token()
    assert hash_session_token(token, pepper="pepper-a") != hash_session_token(
        token, pepper="pepper-b"
    )


def test_hash_session_token_empty_pepper_behaves_like_no_pepper() -> None:
    token = generate_session_token()
    assert hash_session_token(token, pepper="") == hash_session_token(token, pepper=None)


def test_verify_csrf_token_accepts_a_matching_pair() -> None:
    token = generate_csrf_token()
    assert verify_csrf_token(token, token) is True


def test_verify_csrf_token_rejects_a_mismatched_pair() -> None:
    assert verify_csrf_token(generate_csrf_token(), generate_csrf_token()) is False


def test_verify_csrf_token_rejects_a_missing_provided_token() -> None:
    assert verify_csrf_token(None, generate_csrf_token()) is False
    assert verify_csrf_token("", generate_csrf_token()) is False


def test_verify_csrf_token_rejects_a_missing_expected_token() -> None:
    """A session with no CSRF value associated (e.g. never issued) must
    never satisfy any provided token, however it's spelled — 'missing
    expected value' is never treated as 'CSRF check not applicable'."""

    assert verify_csrf_token(generate_csrf_token(), None) is False
    assert verify_csrf_token(generate_csrf_token(), "") is False
