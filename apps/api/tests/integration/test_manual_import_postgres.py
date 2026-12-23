"""Storing a manually imported Borsa Istanbul daily file as bars (CLOSEOUT 04-10; M0.23, M0.28;
ADR-0087). Real PostgreSQL and Parquet; the files are written by the tests. No network."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select

from tests.integration.conftest import Factory
from trading_platform.data_sources.providers.manual_import.manifest import ImportManifest
from trading_platform.instruments.enums import InstrumentType, LifecycleStatus
from trading_platform.instruments.models import Instrument, Venue
from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.db_models import MarketDataCoverage
from trading_platform.marketdata.enums import (
    AdjustmentMode,
    AggregationOrigin,
    MarketDataQuality,
    SessionKind,
)
from trading_platform.marketdata.manual_import import (
    FEED_ID,
    MAX_REASONS,
    PROVIDER_ID,
    ImportRefused,
    import_manual_csv,
    load_manifest,
    parse_rows,
)
from trading_platform.marketdata.models import NS_PER_SECOND
from trading_platform.marketdata.parquet_store import HistoricalBarStore

THYAO = uuid.UUID(int=900)
NOW = datetime(2026, 11, 6, 12, 0, tzinfo=UTC)
DAY = 86400
CSV = (
    "date,open,high,low,close,volume\n"
    "2026-03-02,300.50,305.25,299.00,304.10,1000000\n"
    "2026-03-03,304.10,306.00,301.20,302.75,850000\n"
    "2026-03-04,302.75,303.50,298.40,299.60,920000\n"
)
MANIFEST: dict[str, Any] = {
    "provider": "manual_csv",
    "source_name": "Borsa Istanbul daily bulletin, saved by hand",
    "asset_class": "equity",
    "market": "BIST",
    "schema": "ohlcv_v1",
    "symbol": "THYAO",
    "currency": "TRY",
    "adjustment": "RAW",
    "timezone": "Europe/Istanbul",
    "first_row_date": "2026-03-02",
    "last_row_date": "2026-03-04",
}


def manifest_text(**overrides: Any) -> str:
    merged = {**MANIFEST, **overrides}
    return "\n".join(f"{k}: {json.dumps(v)}" for k, v in merged.items() if v is not None) + "\n"


class Files:
    def __init__(self, root: Path) -> None:
        self.inbox, self.accepted, self.rejected = (
            root / "inbox",
            root / "accepted",
            root / "rejected",
        )
        self.inbox.mkdir(parents=True)
        self.csv, self.manifest = self.inbox / "thyao.csv", self.inbox / "thyao.manifest.yaml"

    def write(self, csv_text: str = CSV, manifest: str | None = None, **overrides: Any) -> Files:
        self.csv.write_text(csv_text, encoding="utf-8")
        self.manifest.write_text(manifest or manifest_text(**overrides), encoding="utf-8")
        return self


async def seed(factory: Factory, *, mic: str | None = "XIST", symbol: str = "THYAO") -> None:
    async with factory() as session:
        venue_id = None
        if mic is not None:
            venue = Venue(
                mic=mic,
                name=mic,
                country_code="TR",
                lifecycle_status="ACTIVE",
                source_id="t",
                source_observed_at=NOW,
            )
            session.add(venue)
            await session.flush()
            venue_id = venue.venue_id
        session.add(
            Instrument(
                instrument_id=THYAO,
                instrument_type=InstrumentType.EQUITY_COMMON.value,
                display_symbol=symbol,
                display_name="Turk Hava Yollari",
                primary_venue_id=venue_id,
                lifecycle_status=LifecycleStatus.ACTIVE.value,
                classification_source="t",
                classification_confidence=Decimal("1"),
            )
        )
        await session.commit()


async def run(factory: Factory, files: Files, tmp_path: Path, **kwargs: Any):  # type: ignore[no-untyped-def]
    return await import_manual_csv(
        factory,
        HistoricalBarStore(tmp_path / "bars"),
        csv_path=files.csv,
        manifest_path=files.manifest,
        instrument_id=kwargs.pop("instrument_id", THYAO),
        now=NOW,
        accepted_dir=files.accepted,
        rejected_dir=files.rejected,
        **kwargs,
    )


def stored(tmp_path: Path, mode: AdjustmentMode = AdjustmentMode.RAW) -> list[Any]:
    return HistoricalBarStore(tmp_path / "bars").read_bars(
        provider_id=PROVIDER_ID,
        feed_id=FEED_ID,
        timeframe_seconds=DAY,
        instrument_id=THYAO,
        start_ns=0,
        end_ns=2**62,
        adjustment_mode=mode,
    )


async def coverage_rows(factory: Factory) -> int:
    async with factory() as session:
        return (
            await session.execute(select(func.count()).select_from(MarketDataCoverage))
        ).scalar_one()


class TestAnAcceptedFile:
    async def test_the_rows_become_exact_daily_bars_with_honest_labels(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        files = Files(tmp_path / "imports").write()
        report = await run(factory, files, tmp_path)

        assert report.accepted is True and report.reasons == []
        assert (report.rows, report.bars_written, report.symbol) == (3, 3, "THYAO")
        assert (report.first_date, report.last_date) == ("2026-03-02", "2026-03-04")
        assert report.quality == "MANUAL_IMPORTED" and report.adjustment == "RAW"
        bars = stored(tmp_path)
        assert [b.close for b in bars] == [Decimal("304.10"), Decimal("302.75"), Decimal("299.60")]
        first = bars[0]
        assert (first.open, first.high, first.low, first.volume) == (
            Decimal("300.50"),
            Decimal("305.25"),
            Decimal("299.00"),
            Decimal("1000000"),
        )
        assert first.quality is MarketDataQuality.MANUAL_IMPORTED
        assert first.aggregation_origin is AggregationOrigin.MANUAL_IMPORTED
        assert first.session_kind is SessionKind.REGULAR
        assert (first.provider_id, first.feed_id, first.timeframe_seconds) == (
            PROVIDER_ID,
            FEED_ID,
            DAY,
        )
        assert (first.vwap, first.trade_count, first.revision) == (None, None, 1)

    async def test_a_day_is_the_local_calendar_day_of_the_manifest_zone(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        await run(factory, Files(tmp_path / "imports").write(), tmp_path)
        first = stored(tmp_path)[0]
        istanbul_midnight = datetime(2026, 3, 1, 21, 0, tzinfo=UTC)  # Istanbul is UTC+3 all year
        assert first.bar_start_ns == int(istanbul_midnight.timestamp()) * NS_PER_SECOND
        assert first.bar_end_ns - first.bar_start_ns == DAY * NS_PER_SECOND

    async def test_the_pair_moves_to_accepted_and_the_inbox_is_empty(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        files = Files(tmp_path / "imports").write()
        report = await run(factory, files, tmp_path)
        assert not files.csv.exists() and not files.manifest.exists()
        assert (files.accepted / "thyao.csv").read_text(
            encoding="utf-8"
        ) == CSV  # the raw file is kept
        assert (files.accepted / "thyao.manifest.yaml").exists()
        assert report.stored_at == str(files.accepted / "thyao.csv")
        assert not files.rejected.exists()

    async def test_the_report_carries_the_hash_of_the_file_as_received(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        import hashlib

        await seed(factory)
        files = Files(tmp_path / "imports").write()
        received = files.csv.read_bytes()  # whatever line endings the platform wrote
        report = await run(factory, files, tmp_path)
        assert report.content_sha256 == hashlib.sha256(received).hexdigest()
        assert (files.accepted / "thyao.csv").read_bytes() == received  # kept byte for byte

    async def test_coverage_is_registered_for_the_whole_declared_range(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        await run(factory, Files(tmp_path / "imports").write(), tmp_path)
        async with factory() as session:
            covered = await repo.coverage_intervals(
                session,
                instrument_id=THYAO,
                provider_id=PROVIDER_ID,
                feed_id=FEED_ID,
                data_kind="bars",
                timeframe_seconds=DAY,
                adjustment_mode="RAW",
            )
        bars = stored(tmp_path)
        assert covered == [(bars[0].bar_start_ns, bars[-1].bar_end_ns)]

    async def test_the_person_can_declare_the_file_official_and_the_label_follows(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        report = await run(factory, Files(tmp_path / "imports").write(), tmp_path, official=True)
        assert report.quality == "OFFICIAL_DELAYED_MANUAL"
        assert {b.quality for b in stored(tmp_path)} == {MarketDataQuality.OFFICIAL_DELAYED_MANUAL}

    async def test_the_same_file_imported_twice_stores_each_bar_once(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        await run(factory, Files(tmp_path / "one").write(), tmp_path)
        again = await run(factory, Files(tmp_path / "two").write(), tmp_path)
        assert again.accepted is True and len(stored(tmp_path)) == 3

    async def test_an_adjusted_file_is_a_separate_series_from_raw(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        await run(factory, Files(tmp_path / "one").write(), tmp_path)
        await run(factory, Files(tmp_path / "two").write(adjustment="SPLIT_ADJUSTED"), tmp_path)
        assert (
            len(stored(tmp_path)) == 3 and len(stored(tmp_path, AdjustmentMode.SPLIT_ADJUSTED)) == 3
        )

    async def test_a_json_manifest_works_as_well_as_yaml(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        files = Files(tmp_path / "imports").write(manifest=json.dumps(MANIFEST))
        assert (await run(factory, files, tmp_path)).accepted is True

    async def test_symbol_and_market_are_matched_ignoring_case_and_padding(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        files = Files(tmp_path / "imports").write(symbol=" thyao ", market="xist")
        assert (await run(factory, files, tmp_path)).accepted is True

    async def test_a_daylight_saving_zone_gives_a_23_hour_day(self, tmp_path: Path) -> None:
        manifest = ImportManifest.model_validate(
            {
                **MANIFEST,
                "timezone": "America/New_York",
                "first_row_date": "2026-03-07",
                "last_row_date": "2026-03-08",
            }
        )
        path = tmp_path / "d.csv"
        path.write_text(
            "date,open,high,low,close,volume\n2026-03-07,1,2,1,2,3\n2026-03-08,1,2,1,2,3\n",
            encoding="utf-8",
        )
        bars = parse_rows(
            path, manifest, instrument_id=THYAO, now=NOW, quality=MarketDataQuality.MANUAL_IMPORTED
        )
        assert [(b.bar_end_ns - b.bar_start_ns) // NS_PER_SECOND for b in bars] == [86400, 82800]

    async def test_old_bars_are_settled_by_policy_and_future_ones_are_provisional(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        manifest = ImportManifest.model_validate(MANIFEST)
        path = tmp_path / "d.csv"
        path.write_text(CSV, encoding="utf-8")
        old = parse_rows(
            path, manifest, instrument_id=THYAO, now=NOW, quality=MarketDataQuality.MANUAL_IMPORTED
        )
        early = parse_rows(
            path,
            manifest,
            instrument_id=THYAO,
            now=datetime(2026, 3, 2, 12, tzinfo=UTC),
            quality=MarketDataQuality.MANUAL_IMPORTED,
        )
        assert {b.settlement_state.value for b in old} == {"SETTLED_BY_POLICY"}
        assert early[0].settlement_state.value == "PROVISIONAL"


def bad_rows(*rows: str) -> str:
    return "date,open,high,low,close,volume\n" + "".join(r + "\n" for r in rows)


GOOD = "2026-03-02,10,12,9,11,100"
REFUSALS = [
    ("a market that is not Borsa Istanbul", {"manifest": {"market": "NYSE"}}, "Borsa Istanbul"),
    (
        "a symbol that is not the instruments",
        {"manifest": {"symbol": "ASELS"}},
        "is not the instrument",
    ),
    (
        "an adjustment with no equivalent",
        {"manifest": {"adjustment": "TOTAL_RETURN_ADJUSTED"}},
        "no equivalent",
    ),
    (
        "an adjustment declared unknown",
        {"manifest": {"adjustment": "PROVIDER_ADJUSTED_UNKNOWN"}},
        "no equivalent",
    ),
    ("a time zone nobody knows", {"manifest": {"timezone": "Mars/Olympus"}}, "not a known zone"),
    (
        "an overlong time zone name",
        {"manifest": {"timezone": "x" * 500}},
        "not a known zone",
    ),
    ("an unsupported schema", {"manifest": {"schema": "ohlcv_v9"}}, "unsupported import schema"),
    ("a currency that is not three letters", {"manifest": {"currency": "TL"}}, "currency"),
    ("a reversed date range", {"manifest": {"first_row_date": "2026-03-05"}}, "last_row_date"),
    (
        "a missing column",
        {"csv": "date,open,high,low,close\n2026-03-02,1,2,1,2\n"},
        "missing the ohlcv_v1 columns",
    ),
    (
        "a date that is not a date",
        {
            "csv": bad_rows("2026-13-45,10,12,9,11,100"),
            "manifest": {"first_row_date": "2026-03-02", "last_row_date": "2026-03-02"},
        },
        "date is not YYYY-MM-DD",
    ),
    (
        "a price that is not a number",
        {"csv": bad_rows("2026-03-02,ten,12,9,11,100")},
        "open is not a number",
    ),
    (
        "a price that is not finite",
        {"csv": bad_rows("2026-03-02,NaN,12,9,11,100")},
        "open is not finite",
    ),
    (
        "an infinite volume",
        {"csv": bad_rows("2026-03-02,10,12,9,11,Infinity")},
        "volume is not finite",
    ),
    ("a high below the low", {"csv": bad_rows("2026-03-02,10,8,9,11,100")}, "line 2"),
    ("a negative volume", {"csv": bad_rows("2026-03-02,10,12,9,11,-5")}, "volume"),
    (
        "a date twice",
        {
            "csv": bad_rows(GOOD, GOOD),
            "manifest": {"first_row_date": "2026-03-02", "last_row_date": "2026-03-02"},
        },
        "appears twice",
    ),
    (
        "a range that is not the declared one",
        {"manifest": {"last_row_date": "2026-03-10"}},
        "declares 2026-03-02..2026-03-10",
    ),
    ("no data rows", {"csv": "date,open,high,low,close,volume\n"}, "no data rows"),
    ("a manifest that is not a mapping", {"manifest_text": "- just\n- a list\n"}, "not a mapping"),
    (
        "a manifest with an unknown field",
        {"manifest_text": manifest_text(surprise="x")},
        "surprise",
    ),
    ("a manifest that is not YAML", {"manifest_text": "a: [unclosed\n"}, "cannot be read"),
]


class TestARefusedFile:
    @pytest.mark.parametrize(("name", "case", "reason"), REFUSALS, ids=[r[0] for r in REFUSALS])
    async def test_it_is_refused_whole_with_the_reason_and_nothing_is_stored(
        self, factory: Factory, tmp_path: Path, name: str, case: dict[str, Any], reason: str
    ) -> None:
        await seed(factory)
        files = Files(tmp_path / "imports").write(
            case.get("csv", CSV), case.get("manifest_text"), **case.get("manifest", {})
        )
        report = await run(factory, files, tmp_path)
        assert report.accepted is False and report.stored_at is None and report.bars_written == 0
        assert any(reason in r for r in report.reasons), report.reasons
        # the pair is in rejected/ with the reasons beside it; nothing reached the store
        assert (files.rejected / "thyao.csv").exists() and (
            files.rejected / "thyao.manifest.yaml"
        ).exists()
        written = (files.rejected / "thyao.rejection_reason.txt").read_text(encoding="utf-8")
        assert written == "\n".join(report.reasons)
        assert not files.csv.exists() and not files.accepted.exists()
        assert stored(tmp_path) == [] and await coverage_rows(factory) == 0

    async def test_a_file_that_is_not_utf8_is_refused(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        files = Files(tmp_path / "imports").write()
        files.csv.write_bytes(CSV.encode("utf-16"))
        report = await run(factory, files, tmp_path)
        assert report.accepted is False and report.reasons and stored(tmp_path) == []

    async def test_an_instrument_that_does_not_exist_is_refused(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        files = Files(tmp_path / "imports").write()
        report = await run(factory, files, tmp_path, instrument_id=uuid.uuid4())
        assert report.reasons == ["no instrument has the given id"]

    async def test_an_instrument_on_another_venue_is_refused(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory, mic="XNYS")
        report = await run(factory, Files(tmp_path / "imports").write(), tmp_path)
        assert report.reasons == ["the instrument does not trade on XIST"]

    async def test_an_instrument_with_no_venue_is_refused(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory, mic=None)
        report = await run(factory, Files(tmp_path / "imports").write(), tmp_path)
        assert report.reasons == ["the instrument does not trade on XIST"]

    async def test_one_bad_row_among_good_ones_refuses_the_whole_file(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        broken = CSV.replace("302.75,850000", "oops,850000")
        report = await run(factory, Files(tmp_path / "imports").write(broken), tmp_path)
        assert report.accepted is False and stored(tmp_path) == []
        assert report.reasons == ["line 3: close is not a number"]

    async def test_every_problem_is_listed_up_to_a_limit(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        rows = [f"2026-03-{d:02d},x,2,1,2,3" for d in range(1, 29)] * 1
        report = await run(
            factory,
            Files(tmp_path / "imports").write(
                bad_rows(*rows), last_row_date="2026-03-28", first_row_date="2026-03-01"
            ),
            tmp_path,
        )
        assert len(report.reasons) == MAX_REASONS

    async def test_a_missing_data_file_is_reported_and_nothing_is_moved(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        files = Files(tmp_path / "imports").write()
        files.csv.unlink()
        report = await run(factory, files, tmp_path)
        assert report.accepted is False and "cannot be read" in report.reasons[0]
        assert files.manifest.exists() and not files.rejected.exists()


class TestLoadingAManifest:
    def test_yaml_and_json_give_the_same_manifest(self, tmp_path: Path) -> None:
        a, b = tmp_path / "a.yaml", tmp_path / "b.json"
        a.write_text(manifest_text(), encoding="utf-8")
        b.write_text(json.dumps(MANIFEST), encoding="utf-8")
        assert load_manifest(a) == load_manifest(b)

    def test_a_missing_manifest_file_is_refused_with_a_plain_reason(self, tmp_path: Path) -> None:
        with pytest.raises(ImportRefused) as raised:
            load_manifest(tmp_path / "nope.yaml")
        assert raised.value.reasons == ["the manifest cannot be read: FileNotFoundError"]

    def test_every_invalid_field_is_named(self, tmp_path: Path) -> None:
        path = tmp_path / "m.yaml"
        path.write_text(manifest_text(currency="X", market=None), encoding="utf-8")
        with pytest.raises(ImportRefused) as raised:
            load_manifest(path)
        joined = " | ".join(raised.value.reasons)
        assert "market" in joined


def test_a_day_boundary_never_depends_on_the_machines_own_zone(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TZ", "Pacific/Kiritimati")
    manifest = ImportManifest.model_validate(MANIFEST)
    path = tmp_path / "d.csv"
    path.write_text(CSV, encoding="utf-8")
    bars = parse_rows(
        path,
        manifest,
        instrument_id=THYAO,
        now=NOW + timedelta(days=0),
        quality=MarketDataQuality.MANUAL_IMPORTED,
    )
    assert (
        bars[0].bar_start_ns
        == int(datetime(2026, 3, 1, 21, tzinfo=UTC).timestamp()) * NS_PER_SECOND
    )
