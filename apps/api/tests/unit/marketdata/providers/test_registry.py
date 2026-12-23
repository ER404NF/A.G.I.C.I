"""Which adapters exist, and whether they can be built (M4.79, M4.91; CLOSEOUT 04-01).

Every test points the settings' ``.env`` at an empty temporary file and clears the two Alpaca
variables first, so the result never depends on the keys of whoever runs the suite.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from trading_platform.core.config import (
    Settings,
    provider_credentials_present,
    read_provider_credentials,
)
from trading_platform.marketdata.enums import SessionKind
from trading_platform.marketdata.providers import registry
from trading_platform.marketdata.providers.alpaca_rest import AlpacaMarketDataProvider
from trading_platform.marketdata.providers.coinbase_exchange import CoinbaseExchangeProvider

KEY_ID = "PKTESTKEYID0001"  # made-up values, not credentials
SECRET = "test-secret-value-0002-not-real"
NAMES = registry.ALPACA_CREDENTIALS


@pytest.fixture
def dotenv(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """An empty ``.env`` the settings read instead of the repository's, with no Alpaca variables."""

    path = tmp_path / ".env"
    path.write_text("", encoding="utf-8")
    monkeypatch.setitem(Settings.model_config, "env_file", str(path))
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)
    password = tmp_path / "postgres_password"  # the settings need one to load; never used
    password.write_text("x", encoding="utf-8")
    monkeypatch.setenv("POSTGRES_PASSWORD_FILE", str(password))
    return path


class TestWithoutKeys:
    def test_the_registry_lists_both_built_in_adapters(self, dotenv: Path) -> None:
        assert registry.registered_ids() == ["alpaca", "coinbase_exchange"]
        assert not registry.ADAPTER_FACTORIES  # fakes still start from empty

    def test_alpaca_is_unavailable_and_the_reason_names_both_missing_variables(
        self, dotenv: Path
    ) -> None:
        reason = registry.unavailable_reason("alpaca")
        assert reason is not None
        assert "ALPACA_API_KEY_ID" in reason and "ALPACA_API_SECRET_KEY" in reason
        assert not registry.has_adapter("alpaca")
        assert registry.build_adapter("alpaca") is None

    def test_one_missing_variable_is_the_only_one_named(
        self, dotenv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ALPACA_API_KEY_ID", KEY_ID)
        reason = registry.unavailable_reason("alpaca") or ""
        assert "ALPACA_API_SECRET_KEY" in reason and "ALPACA_API_KEY_ID" not in reason

    def test_a_blank_value_is_not_a_key(
        self, dotenv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ALPACA_API_KEY_ID", "   ")
        monkeypatch.setenv("ALPACA_API_SECRET_KEY", "")
        assert not registry.has_adapter("alpaca")

    def test_the_reason_never_contains_a_value(
        self, dotenv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ALPACA_API_KEY_ID", KEY_ID)
        assert KEY_ID not in (registry.unavailable_reason("alpaca") or "")

    @pytest.mark.usefixtures("coinbase_on")
    def test_coinbase_needs_no_keys(self, dotenv: Path) -> None:
        assert registry.unavailable_reason("coinbase_exchange") is None
        assert registry.has_adapter("coinbase_exchange")
        assert isinstance(registry.build_adapter("coinbase_exchange"), CoinbaseExchangeProvider)

    def test_an_unknown_provider_has_no_adapter_and_says_so(self, dotenv: Path) -> None:
        assert (
            registry.unavailable_reason("yfinance")
            == "no adapter for yfinance exists in this build"
        )
        assert not registry.has_adapter("yfinance")
        assert registry.build_adapter("yfinance") is None


class TestWithKeys:
    def test_both_variables_in_the_environment_make_alpaca_available(
        self, dotenv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ALPACA_API_KEY_ID", KEY_ID)
        monkeypatch.setenv("ALPACA_API_SECRET_KEY", SECRET)
        assert registry.unavailable_reason("alpaca") is None and registry.has_adapter("alpaca")
        built = registry.build_adapter("alpaca")
        assert isinstance(built, AlpacaMarketDataProvider)
        assert KEY_ID not in repr(built) and SECRET not in repr(built)

    def test_each_key_goes_into_its_own_documented_header(
        self, dotenv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ALPACA_API_KEY_ID", KEY_ID)
        monkeypatch.setenv("ALPACA_API_SECRET_KEY", SECRET)
        built = registry.build_adapter("alpaca")
        assert isinstance(built, AlpacaMarketDataProvider)
        assert built._headers["APCA-API-KEY-ID"] == KEY_ID
        assert built._headers["APCA-API-SECRET-KEY"] == SECRET

    def test_keys_in_the_dotenv_file_count_too(self, dotenv: Path) -> None:
        dotenv.write_text(
            f"# comment\nALPACA_API_KEY_ID={KEY_ID}\nALPACA_API_SECRET_KEY='{SECRET}'\n",
            encoding="utf-8",
        )
        assert registry.has_adapter("alpaca")
        assert isinstance(registry.build_adapter("alpaca"), AlpacaMarketDataProvider)

    def test_the_calendar_classifier_reaches_the_adapter(
        self, dotenv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ALPACA_API_KEY_ID", KEY_ID)
        monkeypatch.setenv("ALPACA_API_SECRET_KEY", SECRET)

        def classify(ns: int) -> SessionKind:
            return SessionKind.REGULAR

        built = registry.build_adapter("alpaca", session_classifier=classify)
        assert isinstance(built, AlpacaMarketDataProvider)
        assert built._classify is classify

    @pytest.mark.usefixtures("coinbase_on")
    def test_coinbase_ignores_a_classifier(self, dotenv: Path) -> None:
        built = registry.build_adapter(
            "coinbase_exchange", session_classifier=lambda ns: SessionKind.REGULAR
        )
        assert isinstance(built, CoinbaseExchangeProvider)


class TestFakesWin:
    def test_a_registered_fake_stands_in_for_a_built_in_even_without_keys(
        self, dotenv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sentinel = object()
        monkeypatch.setitem(registry.ADAPTER_FACTORIES, "alpaca", lambda: sentinel)  # type: ignore[arg-type,return-value]
        assert registry.has_adapter("alpaca") and registry.unavailable_reason("alpaca") is None
        assert registry.build_adapter("alpaca") is sentinel

    def test_a_fake_with_a_new_name_is_listed(
        self, dotenv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setitem(registry.ADAPTER_FACTORIES, "fake", lambda: None)  # type: ignore[arg-type,return-value]
        assert registry.registered_ids() == ["alpaca", "coinbase_exchange", "fake"]


class TestReadingCredentials:
    def test_values_come_back_as_secrets_that_do_not_print(
        self, dotenv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ALPACA_API_KEY_ID", KEY_ID)
        monkeypatch.setenv("ALPACA_API_SECRET_KEY", SECRET)
        found = read_provider_credentials(NAMES)
        assert set(found) == set(NAMES)
        assert found["ALPACA_API_KEY_ID"].get_secret_value() == KEY_ID
        shown = f"{found} {found['ALPACA_API_SECRET_KEY']!s} {found['ALPACA_API_KEY_ID']!r}"
        assert KEY_ID not in shown and SECRET not in shown

    def test_the_environment_wins_over_the_dotenv_file(
        self, dotenv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        dotenv.write_text("ALPACA_API_KEY_ID=from-the-file\n", encoding="utf-8")
        monkeypatch.setenv("ALPACA_API_KEY_ID", KEY_ID)
        assert (
            read_provider_credentials(("ALPACA_API_KEY_ID",))[
                "ALPACA_API_KEY_ID"
            ].get_secret_value()
            == KEY_ID
        )

    def test_a_value_of_only_whitespace_is_no_value_and_padding_is_trimmed(
        self, dotenv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ALPACA_API_KEY_ID", " \t ")
        monkeypatch.setenv("ALPACA_API_SECRET_KEY", f"  {SECRET}  ")
        found = read_provider_credentials(NAMES)
        assert set(found) == {"ALPACA_API_SECRET_KEY"}
        assert found["ALPACA_API_SECRET_KEY"].get_secret_value() == SECRET
        dotenv.write_text(f"ALPACA_API_KEY_ID=   {KEY_ID}   \n", encoding="utf-8")
        monkeypatch.delenv("ALPACA_API_KEY_ID")
        assert read_provider_credentials(NAMES)["ALPACA_API_KEY_ID"].get_secret_value() == KEY_ID

    def test_a_whitespace_only_environment_value_falls_back_to_the_dotenv_file(
        self, dotenv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        dotenv.write_text(f"ALPACA_API_KEY_ID={KEY_ID}\n", encoding="utf-8")
        monkeypatch.setenv("ALPACA_API_KEY_ID", "   ")
        assert read_provider_credentials(NAMES)["ALPACA_API_KEY_ID"].get_secret_value() == KEY_ID

    def test_names_without_a_value_are_left_out(self, dotenv: Path) -> None:
        dotenv.write_text("ALPACA_API_KEY_ID=\n", encoding="utf-8")
        assert read_provider_credentials(NAMES) == {}

    def test_it_agrees_with_the_presence_check_for_every_combination(
        self, dotenv: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for key in ("", KEY_ID):
            for secret in ("", SECRET):
                monkeypatch.setenv("ALPACA_API_KEY_ID", key)
                monkeypatch.setenv("ALPACA_API_SECRET_KEY", secret)
                present = provider_credentials_present(NAMES)
                assert set(read_provider_credentials(NAMES)) == {
                    n for n, ok in present.items() if ok
                }
