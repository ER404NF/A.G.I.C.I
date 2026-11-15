"""Market-specific normalizers (M3.11.2); Turkish letter handling is explicit."""

from __future__ import annotations

import pytest

from trading_platform.instruments.normalization import (
    BistSymbolNormalizer,
    CryptoPairNormalizer,
    FxPairNormalizer,
    GenericNameNormalizer,
    USListedSymbolNormalizer,
    fold_accents,
    fold_turkish,
)


@pytest.mark.parametrize("value", ["BRK.B", "BRK-B", "BRK/B", "brk b", "brk_b", " BRK.B "])
def test_us_class_share_spellings_share_a_match_key(value: str) -> None:
    assert USListedSymbolNormalizer().normalize_for_match(value) == "BRK.B"


def test_us_search_key_is_separator_free_lowercase() -> None:
    assert USListedSymbolNormalizer().normalize_for_search("BRK.B") == "brkb"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("I", "i"),
        ("İ", "i"),
        ("ı", "i"),
        ("i", "i"),
        ("Ş", "s"),
        ("ç", "c"),
        ("Ğ", "g"),
        ("Ö", "o"),
        ("Ü", "u"),
        ("ŞİŞECAM", "sisecam"),
        ("TÜRK HAVA YOLLARI", "turk hava yollari"),
    ],
)
def test_fold_turkish(raw: str, expected: str) -> None:
    assert fold_turkish(raw) == expected


def test_turkish_name_search_finds_sise_for_sisecam() -> None:
    normalizer = GenericNameNormalizer(turkish=True)
    assert normalizer.normalize_for_search("Şişecam").startswith(
        normalizer.normalize_for_search("sise")
    )
    assert normalizer.normalize_for_match("TURK HAVA") == normalizer.normalize_for_match(
        "Türk Hava"
    )


def test_bist_symbol_matching() -> None:
    n = BistSymbolNormalizer()
    assert n.normalize_for_match("thyao") == "THYAO"
    assert n.normalize_for_match("ŞİSE") == "SISE"


def test_generic_names_fold_accents_and_ampersand() -> None:
    n = GenericNameNormalizer()
    assert n.normalize_for_match("AT&T Inc.") == "at and t inc"
    assert n.normalize_for_match("Nestlé  S.A.") == "nestle s a"
    assert fold_accents("Café") == "cafe"


@pytest.mark.parametrize("value", ["BTC-USD", "btc/usd", "BTC_USD", "btc usd"])
def test_crypto_pair_variants(value: str) -> None:
    assert CryptoPairNormalizer().normalize_for_match(value) == "BTC-USD"


@pytest.mark.parametrize("value", ["EUR/USD", "EURUSD", "eur-usd", "EUR_USD"])
def test_fx_pair_variants(value: str) -> None:
    assert FxPairNormalizer().normalize_for_match(value) == "EUR/USD"
