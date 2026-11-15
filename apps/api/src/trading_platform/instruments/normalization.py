"""Market-specific symbol/name normalization (M3.11.2).

"One global punctuation regex is forbidden." Each market has its own
normalizer, and every one produces TWO derived keys while leaving the stored
official/source spelling untouched:

* ``normalize_for_match``  - a canonical form for equality between spellings of
  the same symbol (``BRK.B`` / ``BRK-B`` / ``BRK/B`` share one match key).
* ``normalize_for_search`` - a looser, lowercase, separator-free key for
  prefix/fuzzy search.

Turkish handling is explicit, not ``str.lower()``: Python lowercases ``İ`` to
``i`` + a combining dot and ``I`` to ``i`` (wrong for Turkish). Every dotted and
dotless I folds to ``i``, and Ş/Ç/Ğ/Ö/Ü fold to s/c/g/o/u. Transliteration exists
only in these derived keys — display and legal names are never rewritten.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Protocol

_TURKISH_FOLD = str.maketrans(
    {
        "İ": "i",
        "I": "i",
        "ı": "i",
        "i": "i",
        "Ş": "s",
        "ş": "s",
        "Ç": "c",
        "ç": "c",
        "Ğ": "g",
        "ğ": "g",
        "Ö": "o",
        "ö": "o",
        "Ü": "u",
        "ü": "u",
    }
)

_COMBINING = re.compile(r"[̀-ͯ]")
_WHITESPACE = re.compile(r"\s+")
# separators that different providers use for the SAME US symbol
_US_SEPARATORS = re.compile(r"[.\-/_\s]+")
_PAIR_SEPARATORS = re.compile(r"[-/_\s]+")
_NAME_PUNCTUATION = re.compile(r"[^0-9a-z\s]+")


class SymbolNormalizer(Protocol):
    def normalize_for_search(self, value: str) -> str: ...

    def normalize_for_match(self, value: str) -> str: ...


def fold_turkish(value: str) -> str:
    """Lowercase + Turkish-aware accent folding (see module docstring)."""

    folded = value.translate(_TURKISH_FOLD).lower()
    decomposed = unicodedata.normalize("NFKD", folded)
    return _COMBINING.sub("", decomposed)


def fold_accents(value: str) -> str:
    """Generic (non-Turkish) accent folding + casefold."""

    decomposed = unicodedata.normalize("NFKD", value.casefold())
    return _COMBINING.sub("", decomposed)


class USListedSymbolNormalizer:
    """``BRK.B`` == ``BRK-B`` == ``BRK/B`` == ``brk b`` for matching, without ever
    overwriting the stored spelling."""

    def normalize_for_match(self, value: str) -> str:
        return _US_SEPARATORS.sub(".", value.strip().upper()).strip(".")

    def normalize_for_search(self, value: str) -> str:
        return _US_SEPARATORS.sub("", value.strip()).lower()


class BistSymbolNormalizer:
    """BIST company codes are ASCII upper-case (``THYAO``); user input may carry
    Turkish letters or lowercase."""

    def normalize_for_match(self, value: str) -> str:
        return fold_turkish(value).replace(" ", "").upper()

    def normalize_for_search(self, value: str) -> str:
        return fold_turkish(value).replace(" ", "")


class CryptoPairNormalizer:
    """``BTC-USD`` / ``BTC/USD`` / ``btc_usd`` share a match key."""

    def normalize_for_match(self, value: str) -> str:
        return _PAIR_SEPARATORS.sub("-", value.strip().upper()).strip("-")

    def normalize_for_search(self, value: str) -> str:
        return _PAIR_SEPARATORS.sub("", value.strip()).lower()


class FxPairNormalizer:
    """``EUR/USD`` / ``EURUSD`` / ``eur-usd`` / ``EUR_USD`` share a match key.

    A bare six-letter code is split 3+3; anything else keeps its separators."""

    def normalize_for_match(self, value: str) -> str:
        cleaned = _PAIR_SEPARATORS.sub("/", value.strip().upper()).strip("/")
        if "/" not in cleaned and len(cleaned) == 6 and cleaned.isalpha():
            return f"{cleaned[:3]}/{cleaned[3:]}"
        return cleaned

    def normalize_for_search(self, value: str) -> str:
        return _PAIR_SEPARATORS.sub("", value.strip()).lower()


class GenericNameNormalizer:
    """For company/instrument names: accent-fold, lowercase, ``&`` -> ``and``,
    drop punctuation, collapse whitespace."""

    def __init__(self, *, turkish: bool = False) -> None:
        self._turkish = turkish

    def _fold(self, value: str) -> str:
        return fold_turkish(value) if self._turkish else fold_accents(value)

    def normalize_for_match(self, value: str) -> str:
        text = self._fold(value.replace("&", " and "))
        return _WHITESPACE.sub(" ", _NAME_PUNCTUATION.sub(" ", text)).strip()

    normalize_for_search = normalize_for_match
