"""Alpaca's asset list as a provider mapping of the instrument master (CLOSEOUT 03-02; M3.5.7,
M3.8; ADR-0088).

Alpaca names a U.S. equity by its own ``id`` and ``symbol``. That is PROVIDER knowledge: it is
stored in ``provider_instruments`` beside the instrument and never replaces the instrument's
identity, symbol or aliases ("Alpaca mapping stays provider-specific"). One instrument may have
several provider mappings, one provider asset maps to one instrument.

Conservative, like the SEC enrichment:

* matching is by the U.S.-normalised symbol AND the venue: Alpaca's ``exchange`` is turned into a
  MIC by the project mapping below (an exchange this build does not map, such as ``OTC``, is
  counted and left alone, never matched by symbol alone);
* ONE active instrument on that venue with that symbol is mapped; none is reported ``unmatched``;
  several are ``ambiguous`` and never guessed;
* an Alpaca asset id that is already mapped to a DIFFERENT instrument is a conflict: reported,
  never relinked;
* a mapping Alpaca stops listing keeps its row (provider availability is temporal and never deletes
  identity): it is counted as ``not_listed_now`` and its stored status is not rewritten, because
  Alpaca said nothing new about it;
* ``data_available`` stays empty: the asset list does not say whether market data exists for the
  asset, and ``tradable`` (what it does say) is stored as ``tradable``;
* re-running is idempotent; a changed field is an update, an unchanged asset only moves
  ``last_seen_at``.

Nothing here contacts Alpaca: the raw answer comes in as bytes.
"""

from __future__ import annotations

import json
import uuid
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.instruments.enums import LifecycleStatus
from trading_platform.instruments.models import Instrument, ProviderInstrument, Venue
from trading_platform.instruments.normalization import USListedSymbolNormalizer

PROVIDER_ID = "alpaca"
#: Project mapping of Alpaca's documented ``exchange`` values to MICs. The documentation lists AMEX,
#: ARCA, BATS, NYSE, NASDAQ, NYSEARCA, OTC and TXSE for U.S. equities; OTC and TXSE have no mapping
#: here (no venue in the master to match against), so those assets are counted, not matched.
EXCHANGE_TO_MIC: Mapping[str, str] = {
    "NASDAQ": "XNAS",
    "NYSE": "XNYS",
    "AMEX": "XASE",
    "ARCA": "ARCX",
    "NYSEARCA": "ARCX",
    "BATS": "BATS",
}
WARNING_AMBIGUOUS = "ALPACA_SYMBOL_AMBIGUOUS"
WARNING_CONFLICT = "ALPACA_ASSET_CONFLICT"
_SYMBOLS = USListedSymbolNormalizer()


class AlpacaAssetsError(ValueError):
    """The answer is not the documented array; the message is safe to show."""


@dataclass(frozen=True)
class AlpacaAsset:
    asset_id: str
    asset_class: str
    exchange: str
    symbol: str
    name: str
    status: str
    tradable: bool
    marginable: bool
    shortable: bool
    fractionable: bool
    cusip: str | None = None
    borrow_status: str | None = None
    attributes: tuple[str, ...] = ()

    def metadata(self) -> dict[str, Any]:
        found: dict[str, Any] = {
            "name": self.name,
            "marginable": self.marginable,
            "shortable": self.shortable,
            "fractionable": self.fractionable,
            "attributes": list(self.attributes),
        }
        if self.cusip is not None:
            found["cusip"] = self.cusip
        if self.borrow_status is not None:
            found["borrow_status"] = self.borrow_status
        return found


@dataclass
class ParsedAssets:
    assets: list[AlpacaAsset] = field(default_factory=list)
    unparsable: int = 0
    warnings: list[str] = field(default_factory=list)


def _text(item: dict[str, Any], key: str) -> str:
    value = item.get(key)
    if not isinstance(value, str) or not value.strip():
        raise AlpacaAssetsError(f"an asset has no {key}")
    return value.strip()


def _flag(item: dict[str, Any], key: str) -> bool:
    value = item.get(key)
    if not isinstance(value, bool):
        raise AlpacaAssetsError(f"an asset's {key} is not true or false")
    return value


def parse_alpaca_assets(body: bytes) -> ParsedAssets:
    """The documented array of assets. A body that is not an array raises ``AlpacaAssetsError``; a
    bad item is counted in ``unparsable`` and the rest is kept."""

    try:
        payload = json.loads(body)
    except ValueError as exc:
        raise AlpacaAssetsError("the answer is not JSON") from exc
    if not isinstance(payload, list):
        raise AlpacaAssetsError("the answer is not an array of assets")
    result = ParsedAssets()
    seen: set[str] = set()
    for item in payload:
        try:
            if not isinstance(item, dict):
                raise AlpacaAssetsError("an asset is not an object")
            attributes = item.get("attributes") or []
            if not isinstance(attributes, list) or not all(isinstance(a, str) for a in attributes):
                raise AlpacaAssetsError("an asset's attributes are not a list of words")
            cusip, borrow = item.get("cusip"), item.get("borrow_status")
            asset = AlpacaAsset(
                asset_id=_text(item, "id"),
                asset_class=_text(item, "class"),
                exchange=_text(item, "exchange"),
                symbol=_text(item, "symbol"),
                name=_text(item, "name"),
                status=_text(item, "status"),
                tradable=_flag(item, "tradable"),
                marginable=_flag(item, "marginable"),
                shortable=_flag(item, "shortable"),
                fractionable=_flag(item, "fractionable"),
                cusip=cusip if isinstance(cusip, str) and cusip.strip() else None,
                borrow_status=borrow if isinstance(borrow, str) and borrow.strip() else None,
                attributes=tuple(attributes),
            )
        except AlpacaAssetsError:
            result.unparsable += 1
            continue
        if asset.asset_id in seen:
            result.unparsable += 1  # one asset id is one asset
            continue
        seen.add(asset.asset_id)
        result.assets.append(asset)
    if result.unparsable:
        result.warnings.append(f"{result.unparsable} asset(s) could not be read and were skipped")
    return result


@dataclass(frozen=True)
class InstrumentRef:
    instrument_id: str
    symbol: str
    mic: str | None


@dataclass(frozen=True)
class ExistingMapping:
    asset_id: str
    instrument_id: str
    symbol: str
    status: str | None
    tradable: bool | None
    exchange: str | None
    asset_class: str | None
    metadata: Mapping[str, Any]


@dataclass(frozen=True)
class MappingWarning:
    code: str
    message: str
    asset_id: str


@dataclass
class MappingPlan:
    creates: list[tuple[AlpacaAsset, str]] = field(default_factory=list)  # (asset, instrument_id)
    updates: list[tuple[AlpacaAsset, str]] = field(default_factory=list)
    unchanged: list[tuple[AlpacaAsset, str]] = field(default_factory=list)
    unmatched: int = 0
    unmapped_exchange: dict[str, int] = field(default_factory=dict)
    not_listed_now: int = 0
    warnings: list[MappingWarning] = field(default_factory=list)

    def summary(self) -> dict[str, int]:
        return {
            "created": len(self.creates),
            "updated": len(self.updates),
            "unchanged": len(self.unchanged),
            "unmatched": self.unmatched,
            "unmapped_exchange": sum(self.unmapped_exchange.values()),
            "not_listed_now": self.not_listed_now,
            "ambiguous": sum(1 for w in self.warnings if w.code == WARNING_AMBIGUOUS),
            "conflicts": sum(1 for w in self.warnings if w.code == WARNING_CONFLICT),
        }


def _same(existing: ExistingMapping, asset: AlpacaAsset) -> bool:
    return (
        existing.symbol == asset.symbol
        and existing.status == asset.status
        and existing.tradable == asset.tradable
        and existing.exchange == asset.exchange
        and existing.asset_class == asset.asset_class
        and dict(existing.metadata) == asset.metadata()
    )


def plan_alpaca_mapping(
    assets: Sequence[AlpacaAsset],
    instruments: Sequence[InstrumentRef],
    existing: Sequence[ExistingMapping],
    exchange_to_mic: Mapping[str, str] = EXCHANGE_TO_MIC,
) -> MappingPlan:
    plan = MappingPlan()
    by_symbol: dict[str, list[InstrumentRef]] = defaultdict(list)
    for ref in instruments:
        by_symbol[_SYMBOLS.normalize_for_match(ref.symbol)].append(ref)
    known = {m.asset_id: m for m in existing}
    listed: set[str] = set()
    for asset in assets:
        listed.add(asset.asset_id)
        mic = exchange_to_mic.get(asset.exchange)
        if mic is None:
            plan.unmapped_exchange[asset.exchange] = (
                plan.unmapped_exchange.get(asset.exchange, 0) + 1
            )
            continue
        candidates = [
            c for c in by_symbol.get(_SYMBOLS.normalize_for_match(asset.symbol), []) if c.mic == mic
        ]
        if not candidates:
            plan.unmatched += 1  # a listing the master does not know is not created here
            continue
        if len(candidates) > 1:
            plan.warnings.append(
                MappingWarning(
                    WARNING_AMBIGUOUS,
                    f"{asset.symbol} ({asset.exchange}) matches {len(candidates)} instruments; "
                    "not mapped",
                    asset.asset_id,
                )
            )
            continue
        target = candidates[0].instrument_id
        current = known.get(asset.asset_id)
        if current is not None and current.instrument_id != target:
            plan.warnings.append(
                MappingWarning(
                    WARNING_CONFLICT,
                    f"Alpaca asset {asset.asset_id} ({asset.symbol}) is already mapped to another "
                    "instrument; not relinked",
                    asset.asset_id,
                )
            )
            continue
        if current is None:
            plan.creates.append((asset, target))
        elif _same(current, asset):
            plan.unchanged.append((asset, target))
        else:
            plan.updates.append((asset, target))
    plan.not_listed_now = sum(1 for asset_id in known if asset_id not in listed)
    return plan


# -- database side ---------------------------------------------------------------------------
class AssetsSource(Protocol):
    async def fetch(self, asset_class: str = "us_equity") -> bytes: ...


async def load_state(
    session: AsyncSession,
) -> tuple[list[InstrumentRef], list[ExistingMapping]]:
    refs = [
        InstrumentRef(str(instrument.instrument_id), instrument.display_symbol, venue.mic)
        for instrument, venue in (
            await session.execute(
                select(Instrument, Venue)
                .join(Venue, Venue.venue_id == Instrument.primary_venue_id)
                .where(Instrument.lifecycle_status == LifecycleStatus.ACTIVE.value)
            )
        ).all()
    ]
    existing = [
        ExistingMapping(
            asset_id=row.provider_asset_id,
            instrument_id=str(row.instrument_id),
            symbol=row.provider_symbol,
            status=row.provider_status,
            tradable=row.tradable,
            exchange=row.provider_exchange,
            asset_class=row.provider_asset_class,
            metadata=row.metadata_,
        )
        for row in (
            await session.execute(
                select(ProviderInstrument).where(
                    ProviderInstrument.provider_id == PROVIDER_ID,
                    ProviderInstrument.provider_asset_id.is_not(None),
                )
            )
        )
        .scalars()
        .all()
        if row.provider_asset_id is not None
    ]
    return refs, existing


async def apply_mapping(
    session: AsyncSession, plan: MappingPlan, *, observed_at: datetime
) -> dict[str, int]:
    """Write the plan in the caller's transaction (the caller commits)."""

    for asset, instrument_id in plan.creates:
        session.add(
            ProviderInstrument(
                instrument_id=uuid.UUID(instrument_id),
                provider_id=PROVIDER_ID,
                provider_symbol=asset.symbol,
                provider_asset_id=asset.asset_id,
                provider_exchange=asset.exchange,
                provider_asset_class=asset.asset_class,
                provider_status=asset.status,
                tradable=asset.tradable,
                data_available=None,
                metadata_=asset.metadata(),
                first_seen_at=observed_at,
                last_seen_at=observed_at,
            )
        )
    for asset, _ in plan.updates:
        row = (
            await session.execute(
                select(ProviderInstrument).where(
                    ProviderInstrument.provider_id == PROVIDER_ID,
                    ProviderInstrument.provider_asset_id == asset.asset_id,
                )
            )
        ).scalar_one()
        row.provider_symbol = asset.symbol
        row.provider_exchange = asset.exchange
        row.provider_asset_class = asset.asset_class
        row.provider_status = asset.status
        row.tradable = asset.tradable
        row.metadata_ = asset.metadata()
        row.last_seen_at = observed_at
    for asset, _ in plan.unchanged:
        row = (
            await session.execute(
                select(ProviderInstrument).where(
                    ProviderInstrument.provider_id == PROVIDER_ID,
                    ProviderInstrument.provider_asset_id == asset.asset_id,
                )
            )
        ).scalar_one()
        row.last_seen_at = observed_at
    await session.flush()
    return plan.summary()


@dataclass
class AssetRefreshReport:
    assets_returned: int = 0
    unparsable: int = 0
    summary: dict[str, int] = field(default_factory=dict)
    unmapped_exchange: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    error: str | None = None


async def refresh_alpaca_mapping(
    session: AsyncSession, source: AssetsSource, *, observed_at: datetime, execute: bool
) -> AssetRefreshReport:
    """Fetch, parse, plan and (with ``execute``) write. A failed fetch or an unreadable answer
    changes nothing and says why."""

    report = AssetRefreshReport()
    try:
        body = await source.fetch()
        parsed = parse_alpaca_assets(body)
    except AlpacaAssetsError as exc:
        report.error = f"the answer could not be read: {exc}"
        return report
    except Exception as exc:  # noqa: BLE001 - a ProviderError already carries a safe message
        report.error = str(exc) or type(exc).__name__
        return report
    report.assets_returned = len(parsed.assets)
    report.unparsable = parsed.unparsable
    report.warnings.extend(parsed.warnings)
    refs, existing = await load_state(session)
    plan = plan_alpaca_mapping(parsed.assets, refs, existing)
    report.summary = plan.summary()
    report.unmapped_exchange = dict(plan.unmapped_exchange)
    report.warnings.extend(f"{w.code}: {w.message}" for w in plan.warnings)
    if plan.unmapped_exchange:
        report.warnings.append(
            "exchange(s) with no venue mapping were left alone: "
            + ", ".join(f"{k} ({n})" for k, n in sorted(plan.unmapped_exchange.items()))
        )
    if execute:
        await apply_mapping(session, plan, observed_at=observed_at)
    return report
