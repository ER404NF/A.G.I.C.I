"""Keys typed into the installed app (ADR-0103): what is accepted, and what the file becomes."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from trading_platform.core import config
from trading_platform.core.private_file import write_private_text
from trading_platform.meta.provider_keys import (
    KEY_SETS,
    InvalidKeyValue,
    offered,
    remove,
    save,
    validate,
)

FOREX, SEC = KEY_SETS["forex"], KEY_SETS["sec_filings"]


@pytest.mark.parametrize(
    "value",
    ["", "  ", "a\nLIVE=1", "a\rb", "a b", "a\x00b", "${HOME}", "$X", 'a"b', "a'b", "a#b", "a\\n"]
    + ["é", "a\u2028b", "x" * 513],
)
def test_nothing_that_could_add_or_expand_a_setting_is_accepted(value: str) -> None:
    with pytest.raises(InvalidKeyValue) as refused:
        validate(FOREX, {"TIINGO_API_KEY": value})
    assert value.strip() == "" or value not in str(refused.value)


def test_only_the_fields_of_the_connection_can_be_set() -> None:
    for values in ({}, {"APP_ENV": "test"}, {"TIINGO_API_KEY": "ok", "DESKTOP_MODE": "false"}):
        with pytest.raises(InvalidKeyValue):
            validate(FOREX, values)
    assert validate(FOREX, {"TIINGO_API_KEY": " abc-1 "}) == {"TIINGO_API_KEY": "abc-1"}


@pytest.mark.parametrize("value", ["me", "me@home", "a b@c.de", "me@c.de\nX=1"])
def test_the_contact_must_look_like_an_email_address(value: str) -> None:
    with pytest.raises(InvalidKeyValue):
        validate(SEC, {"SEC_USER_AGENT_CONTACT_EMAIL": value})


def test_saving_and_removing_touch_only_their_own_lines(tmp_path: Path) -> None:
    path = tmp_path / "settings.env"
    path.write_text("# mine\nOTHER=1\nTIINGO_API_KEY=old\nexport TIINGO_API_KEY=x\n", "utf-8")
    save(path, {"TIINGO_API_KEY": "new"})
    assert path.read_text("utf-8") == "# mine\nOTHER=1\nTIINGO_API_KEY=new\n"
    remove(path, FOREX)
    assert path.read_text("utf-8") == "# mine\nOTHER=1\n"


def test_a_failed_write_leaves_the_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "settings.env"
    path.write_text("A=1\n", "utf-8")

    def full(*_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("trading_platform.core.private_file._replace", full)
    with pytest.raises(OSError):
        save(path, {"TIINGO_API_KEY": "new"})
    assert path.read_text("utf-8") == "A=1\n"
    assert [p.name for p in tmp_path.iterdir()] == ["settings.env"]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows access list")
def test_the_file_is_readable_by_its_owner_only(tmp_path: Path) -> None:
    path = tmp_path / "Şükrü 日本.env"
    write_private_text(path, "x")
    listed = subprocess.run(["icacls", str(path)], capture_output=True, check=True).stdout
    assert listed.count(b":(") == 1 and b"(I)" not in listed and b"(F)" in listed


def _with_file(monkeypatch: pytest.MonkeyPatch, path: Path, desktop: str) -> None:
    monkeypatch.setitem(config.Settings.model_config, "env_file", str(path))
    monkeypatch.setenv("DESKTOP_MODE", desktop)


def test_a_saved_key_is_found_and_blocked_providers_are_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_alpaca_keys: None
) -> None:
    path = tmp_path / "settings.env"
    names = ["TIINGO_API_KEY", "ALPACA_API_KEY_ID", "ALPACA_API_SECRET_KEY", "FRED_API_KEY"]
    path.write_text("".join(f"{name}=v\n" for name in names), "utf-8")
    monkeypatch.setenv("FRED_API_KEY", "from-the-environment")
    _with_file(monkeypatch, path, "true")
    assert config.provider_credentials_present(names) == {
        "TIINGO_API_KEY": True,
        "ALPACA_API_KEY_ID": False,
        "ALPACA_API_SECRET_KEY": False,
        "FRED_API_KEY": False,
    }
    assert set(config.read_provider_credentials(names)) == {"TIINGO_API_KEY"}
    _with_file(monkeypatch, path, "false")
    assert all(config.provider_credentials_present(names).values())


def test_the_app_offers_no_form_for_a_blocked_provider() -> None:
    assert list(offered()) == ["forex", "ai_nvidia"]


def test_the_installed_app_never_has_an_identity_for_the_sec(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SEC_USER_AGENT_CONTACT_EMAIL", "me@example.com")
    monkeypatch.setenv("SEC_USER_AGENT_APP_NAME", "AGICI")
    _with_file(monkeypatch, tmp_path / "none.env", "true")
    assert config.sec_user_agent() is None
    monkeypatch.setenv("DESKTOP_MODE", "false")
    assert config.sec_user_agent() == "AGICI me@example.com"
