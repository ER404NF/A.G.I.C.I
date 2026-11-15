"""Cases the break-check of the 04-08 modules showed the first test files did not pin (CLOSEOUT
04-08; ADR-0086)."""

from __future__ import annotations

import gzip
import struct
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from tests.integration import test_raw_artifacts_postgres as base
from tests.integration.conftest import Factory
from tests.integration.test_raw_artifacts_postgres import (
    BTC,
    FEED,
    NOW,
    PROVIDER,
    Fake,
    backfill,
    capture,
    manifest,
    request,
    seed,
)
from tests.unit.marketdata.test_canonical_models import MIN, T0
from trading_platform.marketdata import cli
from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.raw_artifacts import (
    RawArtifactStore,
    RawKind,
    execute_prune,
    make_raw_sink,
    plan_prune,
    prune_candidates,
)


class Written:
    def __init__(self, name: str) -> None:
        self.relative_path = f"rest_bars/{name}.json.gz"
        self.content_sha256 = (name.encode().hex() * 64)[:64]
        self.raw_bytes = 1
        self.stored_bytes = 1


async def register(factory: Factory, name: str, **overrides: Any) -> None:
    values: dict[str, Any] = dict(
        kind="REST_BARS",
        provider_id=PROVIDER,
        feed_id=FEED,
        instrument_id=BTC,
        timeframe_seconds=60,
        window_start_ns=T0 + 500 * MIN,
        window_end_ns=T0 + 505 * MIN,
        written=Written(name),
        request={},
        http_status=200,
        created_at=NOW - timedelta(days=9),
    )
    values.update(overrides)
    async with factory() as session:
        await repo.register_raw_artifact(session, **values)
        await session.commit()


class TestTheFilesMore:
    def test_the_compressed_header_carries_no_time(self, tmp_path: Path) -> None:
        store = RawArtifactStore(tmp_path)
        written = store.write(
            kind=RawKind.REST_BARS, provider_id="p", feed_id="f", day=NOW, body=b"[1,2,3]"
        )
        header = (tmp_path / written.relative_path).read_bytes()[:10]
        assert struct.unpack("<I", header[4:8])[0] == 0  # MTIME: equal bodies are equal bytes

    def test_a_damaged_file_with_the_same_name_is_written_again(self, tmp_path: Path) -> None:
        store = RawArtifactStore(tmp_path)
        arguments: dict[str, Any] = dict(
            kind=RawKind.REST_BARS, provider_id="p", feed_id="f", day=NOW, body=b"[1,2,3]"
        )
        first = store.write(**arguments)
        path = tmp_path / first.relative_path
        path.write_bytes(path.read_bytes()[:-5])  # cut short: another size, same name
        again = store.write(**arguments)
        assert again.created is True and store.read(first.relative_path) == b"[1,2,3]"

    def test_a_file_cut_short_does_not_match_instead_of_raising(self, tmp_path: Path) -> None:
        store = RawArtifactStore(tmp_path)
        written = store.write(
            kind=RawKind.REST_BARS, provider_id="p", feed_id="f", day=NOW, body=b"x" * 5000
        )
        path = tmp_path / written.relative_path
        path.write_bytes(gzip.compress(b"x" * 5000, mtime=0)[:-20])
        assert store.matches(written.relative_path, written.content_sha256) is False

    def test_a_tree_under_its_cap_is_not_over_it_by_a_negative_amount(self) -> None:
        plan = plan_prune([], total_bytes=400, cap_bytes=1000)
        assert plan.over_cap_bytes == 0 and plan.remaining_bytes == 400


class TestVerificationMore:
    async def test_a_window_with_a_start_and_no_end_is_unverified_and_harmless(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        await backfill(
            factory,
            tmp_path,
            Fake(),
            request(),
            raw_sink=make_raw_sink(factory, tmp_path / "raw", now=NOW),
        )
        await register(factory, "noend", window_end_ns=None)
        async with factory() as session:
            verdicts = {c.relative_path: c.verified for c in await prune_candidates(session)}
        assert verdicts["rest_bars/noend.json.gz"] is False
        assert sum(verdicts.values()) == 1  # the real one is still verified

    async def test_the_same_window_at_another_timeframe_is_not_covered_by_this_one(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        await backfill(
            factory,
            tmp_path,
            Fake(),
            request(500, 505),
            raw_sink=make_raw_sink(factory, tmp_path / "raw", now=NOW),
        )
        await register(
            factory, "fiveminute", timeframe_seconds=300
        )  # same window, never fetched at 300 s
        async with factory() as session:
            verdicts = {c.relative_path: c.verified for c in await prune_candidates(session)}
        assert verdicts["rest_bars/fiveminute.json.gz"] is False
        assert sum(verdicts.values()) == 1

    async def test_a_pruned_artifact_is_no_longer_a_candidate(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        helper = base.TestBoundedRetention()
        store = await helper.fill(factory, tmp_path)
        found = await helper.candidates(factory)
        plan = plan_prune(found, total_bytes=store.size_bytes(), cap_bytes=store.size_bytes() - 1)
        await execute_prune(factory, store, plan, now=NOW)
        remaining = {c.relative_path for c in await helper.candidates(factory)}
        assert found[0].relative_path not in remaining and len(remaining) == 2

    async def test_a_sink_with_no_exception_type_of_its_own_still_leaves_a_note_for_any_failure(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)

        async def broken(answers: Any, req: Any, window: Any) -> None:
            raise RuntimeError("the database blinked")

        result = await backfill(factory, tmp_path, Fake(), request(), raw_sink=broken)
        assert result.bars_written == 10
        assert result.notes == ["raw provider answer not stored: RuntimeError"]

    async def test_one_note_however_many_answers_failed(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)

        async def broken(answers: Any, req: Any, window: Any) -> None:
            raise OSError("full")

        class Two(Fake):
            async def fetch_bars(self, req: Any):  # type: ignore[no-untyped-def]
                result = await super().fetch_bars(req)
                return type(result)(bars=result.bars, raw=[*result.raw, *result.raw])

        result = await backfill(factory, tmp_path, Two(), request(), raw_sink=broken)
        assert result.notes == ["raw provider answer not stored: OSError"]

    async def test_no_note_and_no_raw_without_a_sink(
        self, factory: Factory, tmp_path: Path
    ) -> None:
        await seed(factory)
        result = await backfill(factory, tmp_path, Fake(), request())
        assert result.notes == [] and await manifest(factory) == []


class TestCommandMore:
    async def setup_tree(self, *args: Any, **kwargs: Any):  # type: ignore[no-untyped-def]
        return await base.TestTheCommand().setup_tree(*args, **kwargs)

    async def test_unverified_artifacts_are_counted_in_the_plan_and_kept(
        self, factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = await self.setup_tree(factory, tmp_path, monkeypatch, cap=1)
        await register(factory, "orphan")
        work = capture(monkeypatch, cli._cmd_raw_artifacts, prune=True, execute=False)
        report = await work(factory, tmp_path)
        assert report["kept_unverified"] == 1 and report["would_delete"] == 3
        assert report["unverified_artifacts"] == 1 and store.size_bytes() > 0

    async def test_an_execute_that_deletes_nothing_reports_no_change(
        self, factory: Factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await self.setup_tree(factory, tmp_path, monkeypatch, cap=10**9)  # within the cap
        work = capture(monkeypatch, cli._cmd_raw_artifacts, prune=True, execute=True)
        report = await work(factory, tmp_path)
        assert report["deleted"] == 0 and report["mutated"] is False


def test_the_cap_setting_is_in_gibibytes_like_the_parquet_cap(
    settings_factory,
    monkeypatch: pytest.MonkeyPatch,  # type: ignore[no-untyped-def]
) -> None:
    from trading_platform.core import config

    monkeypatch.setattr(
        config, "get_settings", lambda: settings_factory(market_data_raw_max_local_gb=3)
    )
    assert cli._raw_cap_bytes() == 3 * 1024**3


def test_the_raw_tree_sits_under_the_data_root(
    settings_factory,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,  # type: ignore[no-untyped-def]
) -> None:
    from trading_platform.core import config

    monkeypatch.setattr(config, "get_settings", lambda: settings_factory(data_root=tmp_path))
    assert cli._raw_root() == tmp_path / "raw" / "market_data"
