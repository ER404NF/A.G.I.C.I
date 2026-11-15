"""Corporate actions, as the provider states them (CLOSEOUT 04-06; M4.8, M4.40, M4.41; ADR-0085).

Alpaca's ``GET https://data.alpaca.markets/v1/corporate-actions`` (docs.alpaca.markets, "Corporate
actions", read 2026-11-06) answers ``{"corporate_actions": {<plural type key>: [...]},
"next_page_token": str | null}``. This module is the PURE half: it turns that answer into canonical
rows and never touches the network or the database. A type key this build does not know, an item
that cannot be read, and a field the page does not define are all COUNTED and reported; nothing is
dropped silently and nothing is guessed.

Timing (M4.41). The provider gives ``ex_date`` / ``record_date`` / ``payable_date`` /
``effective_date`` / ``process_date``; it gives NO creation time (the page says Alpaca "has no
guarantees on the creation time of corporate actions"), so ``provider_created_at`` stays empty and
``first_seen_at`` (when THIS system first saw the action) is the only honest "known since". The
repository stamps ``first_seen_at`` and ``ingested_at``.

``effective_date`` here is the date from which the action changes what a share is worth: the
provider's own ``effective_date`` where it has one (mergers, reorganizations, unit splits), else the
``ex_date`` (splits, dividends, spin-offs, rights).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any


class CorporateActionType(StrEnum):
    CAPITAL_GAINS_DISTRIBUTION = "CAPITAL_GAINS_DISTRIBUTION"
    CASH_DIVIDEND = "CASH_DIVIDEND"
    CASH_MERGER = "CASH_MERGER"
    FORWARD_SPLIT = "FORWARD_SPLIT"
    NAME_CHANGE = "NAME_CHANGE"
    PARTIAL_CALL = "PARTIAL_CALL"
    REDEMPTION = "REDEMPTION"
    REORGANIZATION = "REORGANIZATION"
    REVERSE_SPLIT = "REVERSE_SPLIT"
    RIGHTS_DISTRIBUTION = "RIGHTS_DISTRIBUTION"
    SPIN_OFF = "SPIN_OFF"
    STOCK_AND_CASH_MERGER = "STOCK_AND_CASH_MERGER"
    STOCK_DIVIDEND = "STOCK_DIVIDEND"
    STOCK_MERGER = "STOCK_MERGER"
    UNIT_SPLIT = "UNIT_SPLIT"
    WORTHLESS_REMOVAL = "WORTHLESS_REMOVAL"


#: the response's plural key -> our type, exactly as the documentation names the keys
RESPONSE_KEYS: dict[str, CorporateActionType] = {
    "capital_gains_distributions": CorporateActionType.CAPITAL_GAINS_DISTRIBUTION,
    "cash_dividends": CorporateActionType.CASH_DIVIDEND,
    "cash_mergers": CorporateActionType.CASH_MERGER,
    "forward_splits": CorporateActionType.FORWARD_SPLIT,
    "name_changes": CorporateActionType.NAME_CHANGE,
    "partial_calls": CorporateActionType.PARTIAL_CALL,
    "redemptions": CorporateActionType.REDEMPTION,
    "reorganizations": CorporateActionType.REORGANIZATION,
    "reverse_splits": CorporateActionType.REVERSE_SPLIT,
    "rights_distributions": CorporateActionType.RIGHTS_DISTRIBUTION,
    "spin_offs": CorporateActionType.SPIN_OFF,
    "stock_and_cash_mergers": CorporateActionType.STOCK_AND_CASH_MERGER,
    "stock_dividends": CorporateActionType.STOCK_DIVIDEND,
    "stock_mergers": CorporateActionType.STOCK_MERGER,
    "unit_splits": CorporateActionType.UNIT_SPLIT,
    "worthless_removals": CorporateActionType.WORTHLESS_REMOVAL,
}

#: the request's singular ``types`` filter value for each type
REQUEST_TYPES: dict[CorporateActionType, str] = {
    CorporateActionType.CAPITAL_GAINS_DISTRIBUTION: "capital_gains_distribution",
    CorporateActionType.CASH_DIVIDEND: "cash_dividend",
    CorporateActionType.CASH_MERGER: "cash_merger",
    CorporateActionType.FORWARD_SPLIT: "forward_split",
    CorporateActionType.NAME_CHANGE: "name_change",
    CorporateActionType.PARTIAL_CALL: "partial_call",
    CorporateActionType.REDEMPTION: "redemption",
    CorporateActionType.REORGANIZATION: "reorganization",
    CorporateActionType.REVERSE_SPLIT: "reverse_split",
    CorporateActionType.RIGHTS_DISTRIBUTION: "rights_distribution",
    CorporateActionType.SPIN_OFF: "spin_off",
    CorporateActionType.STOCK_AND_CASH_MERGER: "stock_and_cash_merger",
    CorporateActionType.STOCK_DIVIDEND: "stock_dividend",
    CorporateActionType.STOCK_MERGER: "stock_merger",
    CorporateActionType.UNIT_SPLIT: "unit_split",
    CorporateActionType.WORTHLESS_REMOVAL: "worthless_removal",
}

#: which field names the symbol the action is ABOUT (the security whose holders it affects)
_SYMBOL_FIELDS: dict[CorporateActionType, tuple[str, str]] = {
    CorporateActionType.NAME_CHANGE: ("old_symbol", "old_cusip"),
    CorporateActionType.UNIT_SPLIT: ("old_symbol", "old_cusip"),
    CorporateActionType.SPIN_OFF: ("source_symbol", "source_cusip"),
    CorporateActionType.RIGHTS_DISTRIBUTION: ("source_symbol", "source_cusip"),
    CorporateActionType.CASH_MERGER: ("acquiree_symbol", "acquiree_cusip"),
    CorporateActionType.STOCK_MERGER: ("acquiree_symbol", "acquiree_cusip"),
    CorporateActionType.STOCK_AND_CASH_MERGER: ("acquiree_symbol", "acquiree_cusip"),
    CorporateActionType.REVERSE_SPLIT: ("symbol", "old_cusip"),
}
_DEFAULT_SYMBOL_FIELDS = ("symbol", "cusip")
_DATE_FIELDS = ("ex_date", "effective_date", "process_date", "record_date", "payable_date")
_RATE_FIELDS = ("rate", "old_rate", "new_rate", "cash_rate")
#: the splits whose ``old_rate`` / ``new_rate`` change the share count and the price per share
SPLIT_TYPES = frozenset({CorporateActionType.FORWARD_SPLIT, CorporateActionType.REVERSE_SPLIT})


class CorporateActionError(ValueError):
    """An item that cannot be read; the message is safe to show."""


@dataclass(frozen=True)
class CorporateAction:
    provider_id: str
    provider_action_id: str
    action_type: CorporateActionType
    symbol: str
    cusip: str | None
    ex_date: date | None
    effective_date: date | None
    process_date: date
    record_date: date | None
    payable_date: date | None
    rate: Decimal | None
    old_rate: Decimal | None
    new_rate: Decimal | None
    cash_rate: Decimal | None
    details: Mapping[str, Any]  # the provider's own object, numbers as strings
    content_hash: str
    provider_created_at: None = None  # the provider states none (see the module docstring)

    @property
    def split_ratio(self) -> Decimal | None:
        """Shares after per share before (4 for a 4-for-1 forward split, 0.1 for a 1-for-10 reverse
        split); None for anything that is not a split with usable rates."""

        if self.action_type not in SPLIT_TYPES or self.old_rate is None or self.new_rate is None:
            return None
        if self.old_rate <= 0 or self.new_rate <= 0:
            return None
        return self.new_rate / self.old_rate


@dataclass
class ParsedCorporateActions:
    actions: list[CorporateAction] = field(default_factory=list)
    next_page_token: str | None = None
    unparsable: int = 0
    unknown_types: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def _date(value: object, name: str) -> date | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise CorporateActionError(f"{name} is not a date string")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise CorporateActionError(f"{name} is not a date") from exc


def _decimal(value: object, name: str) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise CorporateActionError(f"{name} is not a number")
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise CorporateActionError(f"{name} is not a number") from exc
    if not number.is_finite():
        raise CorporateActionError(f"{name} is not finite")
    return number


def _plain(value: Any) -> Any:
    """The provider's object with every number as an exact, normalised string, ready for JSON
    (never a float; ``4``, ``4.0`` and ``4.00`` are one number and so one content hash)."""

    if isinstance(value, Decimal):
        return format(value.normalize(), "f") if value.is_finite() else str(value)
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


def content_hash(plain: Mapping[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(plain, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def parse_item(provider_id: str, action_type: CorporateActionType, item: object) -> CorporateAction:
    if not isinstance(item, dict):
        raise CorporateActionError("an item is not an object")
    action_id = item.get("id")
    if not isinstance(action_id, str) or not action_id.strip():
        raise CorporateActionError("an item has no id")
    symbol_field, cusip_field = _SYMBOL_FIELDS.get(action_type, _DEFAULT_SYMBOL_FIELDS)
    symbol = item.get(symbol_field)
    if not isinstance(symbol, str) or not symbol.strip():
        raise CorporateActionError(f"an item has no {symbol_field}")
    cusip = item.get(cusip_field)
    dates = {name: _date(item.get(name), name) for name in _DATE_FIELDS}
    process_date = dates["process_date"]
    if process_date is None:
        raise CorporateActionError("an item has no process_date")
    rates = {name: _decimal(item.get(name), name) for name in _RATE_FIELDS}
    plain = _plain(item)
    return CorporateAction(
        provider_id=provider_id,
        provider_action_id=action_id,
        action_type=action_type,
        symbol=symbol.strip().upper(),
        cusip=cusip if isinstance(cusip, str) and cusip.strip() else None,
        ex_date=dates["ex_date"],
        effective_date=dates["effective_date"] or dates["ex_date"],
        process_date=process_date,
        record_date=dates["record_date"],
        payable_date=dates["payable_date"],
        rate=rates["rate"],
        old_rate=rates["old_rate"],
        new_rate=rates["new_rate"],
        cash_rate=rates["cash_rate"],
        details=plain,
        content_hash=content_hash(plain),
    )


def parse_alpaca_corporate_actions(
    body: bytes, *, provider_id: str = "alpaca"
) -> ParsedCorporateActions:
    """One page of the answer. A body that is not the documented envelope raises
    ``CorporateActionError``; a bad item is counted in ``unparsable`` and the rest is kept."""

    try:
        payload = json.loads(body, parse_float=Decimal)
    except ValueError as exc:
        raise CorporateActionError("the answer is not JSON") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("corporate_actions"), dict):
        raise CorporateActionError("the answer has no corporate_actions object")
    token = payload.get("next_page_token")
    if token is not None and not isinstance(token, str):
        raise CorporateActionError("next_page_token is not a string")
    result = ParsedCorporateActions(next_page_token=token or None)
    for key, items in payload["corporate_actions"].items():
        action_type = RESPONSE_KEYS.get(key)
        if action_type is None:
            count = len(items) if isinstance(items, list) else 1
            result.unknown_types[key] = result.unknown_types.get(key, 0) + count
            continue
        if not isinstance(items, list):
            raise CorporateActionError(f"{key} is not a list")
        for item in items:
            try:
                result.actions.append(parse_item(provider_id, action_type, item))
            except CorporateActionError:
                result.unparsable += 1
    if result.unknown_types:
        result.warnings.append(
            "type(s) this build does not know were not stored: "
            + ", ".join(f"{key} ({n})" for key, n in sorted(result.unknown_types.items()))
        )
    if result.unparsable:
        result.warnings.append(f"{result.unparsable} item(s) could not be read and were not stored")
    return result
