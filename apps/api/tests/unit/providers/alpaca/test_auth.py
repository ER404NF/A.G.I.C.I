import pytest

from trading_platform.data_sources.providers.alpaca.auth import build_auth_headers


def test_build_auth_headers_returns_expected_header_names() -> None:
    headers = build_auth_headers("key-id", "secret")
    assert headers == {
        "APCA-API-KEY-ID": "key-id",
        "APCA-API-SECRET-KEY": "secret",
    }


@pytest.mark.parametrize("key_id,secret", [("", "secret"), ("key-id", ""), ("  ", "secret")])
def test_build_auth_headers_rejects_empty_credentials(key_id: str, secret: str) -> None:
    with pytest.raises(ValueError):
        build_auth_headers(key_id, secret)
