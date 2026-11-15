"""The raw artifact files and the retention rule (CLOSEOUT 04-08; M4.54, M4.62, M4.126; ADR-0086).
No database."""

from __future__ import annotations

import gzip
import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from trading_platform.marketdata.enums import AdjustmentMode
from trading_platform.marketdata.providers.alpaca_rest import AlpacaMarketDataProvider
from trading_platform.marketdata.providers.coinbase_exchange import CoinbaseExchangeProvider
from trading_platform.marketdata.providers.contracts import BarFetchRequest
from trading_platform.marketdata.raw_artifacts import (
    RAW_SUBPATH,
    Candidate,
    RawArtifactError,
    RawArtifactStore,
    RawKind,
    plan_prune,
)

DAY = datetime(2026, 11, 6, 12, 0, tzinfo=UTC)
BODY = b'{"bars": {"AAPL": []}}'


def write(store: RawArtifactStore, body: bytes = BODY, **overrides: object):  # type: ignore[no-untyped-def]
    arguments = {
        "kind": RawKind.REST_BARS,
        "provider_id": "alpaca",
        "feed_id": "iex",
        "day": DAY,
        "body": body,
    }
    arguments.update(overrides)
    return store.write(**arguments)  # type: ignore[arg-type]


class TestTheFiles:
    def test_the_tree_sits_where_the_spec_puts_it(self) -> None:
        assert RAW_SUBPATH == ("raw", "market_data")  # M4.54: data/raw/market_data/

    def test_an_answer_is_stored_compressed_under_its_own_hash(self, tmp_path: Path) -> None:
        store = RawArtifactStore(tmp_path)
        written = write(store)
        digest = hashlib.sha256(BODY).hexdigest()
        assert written.content_sha256 == digest and written.created is True
        assert written.relative_path == (
            f"rest_bars/provider=alpaca/feed=iex/date=2026-11-06/{digest}.json.gz"
        )
        on_disk = (tmp_path / written.relative_path).read_bytes()
        assert gzip.decompress(on_disk) == BODY
        assert (written.raw_bytes, written.stored_bytes) == (len(BODY), len(on_disk))

    def test_the_same_answer_is_one_file_and_says_it_was_not_written_again(
        self, tmp_path: Path
    ) -> None:
        store = RawArtifactStore(tmp_path)
        first, second = write(store), write(store)
        assert (first.created, second.created) == (True, False)
        assert first.relative_path == second.relative_path
        assert len([f for f in tmp_path.rglob("*") if f.is_file()]) == 1

    def test_the_same_body_is_the_same_bytes_whenever_it_is_compressed(
        self, tmp_path: Path
    ) -> None:
        a, b = RawArtifactStore(tmp_path / "a"), RawArtifactStore(tmp_path / "b")
        first, second = write(a), write(b)
        assert (tmp_path / "a" / first.relative_path).read_bytes() == (
            tmp_path / "b" / second.relative_path
        ).read_bytes()

    def test_the_day_is_the_utc_date_and_it_partitions_the_tree(self, tmp_path: Path) -> None:
        store = RawArtifactStore(tmp_path)
        late = datetime(2026, 11, 6, 23, 30, tzinfo=timezone_minus_5())
        assert "date=2026-11-07" in write(store, day=late).relative_path  # 04:30 UTC next day
        assert "date=2026-11-06" in write(store, body=b"[]").relative_path

    def test_no_temp_file_is_left_behind(self, tmp_path: Path) -> None:
        store = RawArtifactStore(tmp_path)
        write(store)
        assert not [f for f in tmp_path.rglob(".tmp-*")]

    def test_a_crash_while_renaming_leaves_no_temp_file_and_no_artifact(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = RawArtifactStore(tmp_path)

        def boom(src: object, dst: object) -> None:
            raise OSError("disk full")

        monkeypatch.setattr("trading_platform.marketdata.raw_artifacts.os.replace", boom)
        with pytest.raises(OSError):
            write(store)
        assert [f for f in tmp_path.rglob("*") if f.is_file()] == []

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("provider_id", "../etc"),
            ("provider_id", "Alpaca"),
            ("provider_id", ""),
            ("provider_id", "a/b"),
            ("feed_id", "iex\\x"),
            ("feed_id", "x" * 41),
            ("feed_id", "feed id"),
        ],
    )
    def test_a_provider_or_feed_that_is_not_a_plain_name_never_reaches_a_path(
        self, tmp_path: Path, field: str, value: str
    ) -> None:
        with pytest.raises(RawArtifactError):
            write(RawArtifactStore(tmp_path), **{field: value})
        assert list(tmp_path.rglob("*")) == []

    def test_an_underscore_and_digits_are_plain_enough(self, tmp_path: Path) -> None:
        written = write(RawArtifactStore(tmp_path), provider_id="coinbase_exchange", feed_id="v2")
        assert "provider=coinbase_exchange/feed=v2" in written.relative_path


def timezone_minus_5():  # type: ignore[no-untyped-def]
    from datetime import timezone

    return timezone(timedelta(hours=-5))


class TestReadingAndChecking:
    def test_read_returns_the_original_body(self, tmp_path: Path) -> None:
        store = RawArtifactStore(tmp_path)
        assert store.read(write(store).relative_path) == BODY

    def test_a_file_matches_only_its_own_hash(self, tmp_path: Path) -> None:
        store = RawArtifactStore(tmp_path)
        written = write(store)
        assert store.matches(written.relative_path, written.content_sha256) is True
        assert store.matches(written.relative_path, "0" * 64) is False
        assert store.matches(written.relative_path, "not a hash") is False

    def test_a_missing_or_damaged_file_does_not_match(self, tmp_path: Path) -> None:
        store = RawArtifactStore(tmp_path)
        written = write(store)
        path = tmp_path / written.relative_path
        path.write_bytes(b"this is not gzip")
        assert store.matches(written.relative_path, written.content_sha256) is False
        path.write_bytes(gzip.compress(b"other bytes"))
        assert store.matches(written.relative_path, written.content_sha256) is False
        path.unlink()
        assert store.matches(written.relative_path, written.content_sha256) is False

    @pytest.mark.parametrize(
        "relative",
        ["../outside.json.gz", "rest_bars/../../x.json.gz", "rest_bars/x.txt", "/abs.json.gz"],
    )
    def test_a_manifest_path_outside_the_tree_or_of_another_kind_is_refused(
        self, tmp_path: Path, relative: str
    ) -> None:
        store = RawArtifactStore(tmp_path / "raw")
        with pytest.raises(RawArtifactError):
            store.path_of(relative)
        assert store.matches(relative, "0" * 64) is False

    def test_delete_removes_the_file_and_is_quiet_when_it_is_already_gone(
        self, tmp_path: Path
    ) -> None:
        store = RawArtifactStore(tmp_path)
        written = write(store)
        store.delete(written.relative_path)
        store.delete(written.relative_path)
        assert not (tmp_path / written.relative_path).exists()

    def test_size_is_the_sum_of_the_stored_files(self, tmp_path: Path) -> None:
        store = RawArtifactStore(tmp_path / "raw")
        assert store.size_bytes() == 0  # the tree does not exist yet
        a, b = write(store), write(store, body=b'{"other": true}')
        assert store.size_bytes() == a.stored_bytes + b.stored_bytes


def candidate(name: str, size: int, age_days: int, verified: bool = True) -> Candidate:
    return Candidate(
        artifact_id=uuid.uuid4(),
        relative_path=name,
        content_sha256="0" * 64,
        stored_bytes=size,
        created_at=DAY - timedelta(days=age_days),
        verified=verified,
    )


class TestThePrunePlan:
    def test_nothing_is_pruned_while_the_tree_fits_the_cap_however_old(self) -> None:
        plan = plan_prune([candidate("old", 100, 900)], total_bytes=1000, cap_bytes=1000)
        assert plan.selected == [] and plan.over_cap_bytes == 0 and plan.remaining_bytes == 1000

    def test_the_oldest_go_first_and_only_until_the_tree_fits(self) -> None:
        items = [candidate("new", 100, 1), candidate("oldest", 100, 30), candidate("mid", 100, 10)]
        plan = plan_prune(items, total_bytes=1150, cap_bytes=1000)
        assert [c.relative_path for c in plan.selected] == ["oldest", "mid"]  # 150 over: two
        assert plan.remaining_bytes == 950 and plan.over_cap_bytes == 150

    def test_exactly_at_the_cap_after_a_removal_stops_there(self) -> None:
        items = [candidate("a", 100, 3), candidate("b", 100, 2), candidate("c", 100, 1)]
        plan = plan_prune(items, total_bytes=1100, cap_bytes=1000)
        assert [c.relative_path for c in plan.selected] == ["a"] and plan.remaining_bytes == 1000

    def test_an_unverified_artifact_is_never_selected_and_is_reported(self) -> None:
        items = [candidate("unverified", 100, 30, verified=False), candidate("ok", 100, 10)]
        plan = plan_prune(items, total_bytes=1100, cap_bytes=1000)
        assert [c.relative_path for c in plan.selected] == ["ok"]
        assert [c.relative_path for c in plan.kept_unverified] == ["unverified"]

    def test_when_only_unverified_ones_remain_the_tree_stays_over_the_cap(self) -> None:
        items = [candidate("a", 100, 30, verified=False), candidate("b", 100, 20, verified=False)]
        plan = plan_prune(items, total_bytes=1500, cap_bytes=1000)
        assert plan.selected == [] and len(plan.kept_unverified) == 2
        assert plan.remaining_bytes == 1500 and plan.over_cap_bytes == 500

    def test_equal_ages_are_ordered_by_path_so_the_plan_is_repeatable(self) -> None:
        items = [candidate("b", 100, 5), candidate("a", 100, 5)]
        plan = plan_prune(items, total_bytes=1100, cap_bytes=1000)
        assert [c.relative_path for c in plan.selected] == ["a"]

    def test_the_plan_does_not_depend_on_the_order_it_is_given(self) -> None:
        items = [candidate(str(i), 10, i) for i in range(6)]
        forward = plan_prune(items, total_bytes=200, cap_bytes=170)
        backward = plan_prune(list(reversed(items)), total_bytes=200, cap_bytes=170)
        assert (
            [c.relative_path for c in forward.selected]
            == [c.relative_path for c in backward.selected]
            == ["5", "4", "3"]
        )


# -- the adapters keep the answer they parsed -----------------------------------------------------
INSTRUMENT = uuid.UUID(int=1)
T0 = 1_700_000_040 * 10**9


class TestTheAdaptersKeepTheirRawAnswers:
    async def test_alpaca_keeps_every_page_with_its_request_and_no_credential(self) -> None:
        pages = iter(
            [
                {
                    "bars": {
                        "AAPL": [
                            {
                                "t": "2026-03-06T15:00:00Z",
                                "o": 10,
                                "h": 12,
                                "l": 9,
                                "c": 11,
                                "v": 100,
                            }
                        ]
                    },
                    "next_page_token": "p2",
                },
                {"bars": {"AAPL": []}, "next_page_token": None},
            ]
        )
        client = httpx.AsyncClient(
            base_url="https://data.alpaca.markets",
            transport=httpx.MockTransport(lambda r: httpx.Response(200, json=next(pages))),
        )
        provider = AlpacaMarketDataProvider(
            "PKTESTKEYID0001", "test-secret-value-0002-not-real", client=client
        )
        start = int(datetime(2026, 3, 6, tzinfo=UTC).timestamp()) * 10**9
        result = await provider.fetch_bars(
            BarFetchRequest(INSTRUMENT, "AAPL", 60, start, start + 86400 * 10**9)
        )
        assert len(result.raw) == 2 and result.request_count == 2
        first = result.raw[0]
        assert first.status == 200 and json.loads(first.body)["next_page_token"] == "p2"
        assert first.request["method"] == "GET" and first.request["path"] == "/v2/stocks/bars"
        assert first.request["feed"] == "iex" and first.request["symbols"] == "AAPL"
        assert "page_token" not in first.request and result.raw[1].request["page_token"] == "p2"
        flat = repr([dict(r.request) for r in result.raw])
        assert "PKTESTKEYID0001" not in flat and "test-secret-value" not in flat
        assert "APCA" not in flat

    async def test_coinbase_keeps_one_answer_per_window(self) -> None:
        body = [[T0 // 10**9, 9, 12, 10, 11, 100]]
        client = httpx.AsyncClient(
            base_url="https://api.exchange.coinbase.com",
            transport=httpx.MockTransport(lambda r: httpx.Response(200, json=body)),
        )
        provider = CoinbaseExchangeProvider(client=client)
        result = await provider.fetch_bars(
            BarFetchRequest(
                INSTRUMENT, "BTC-USD", 60, T0, T0 + 500 * 60 * 10**9, AdjustmentMode.RAW
            )
        )
        assert len(result.raw) == result.request_count == 2  # 500 candles = two 300-candle windows
        assert result.raw[0].request["path"] == "/products/BTC-USD/candles"
        assert result.raw[0].request["granularity"] == "60"
        assert gzip.decompress(gzip.compress(result.raw[0].body)) == result.raw[0].body
        assert b"100" in result.raw[0].body
