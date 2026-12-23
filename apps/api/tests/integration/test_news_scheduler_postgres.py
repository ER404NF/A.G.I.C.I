"""The registry sync, the polling cycle, health from real records, and the ``news`` commands, on
real PostgreSQL with a scripted HTTP server (M9.37, M9.38, M9.42)."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import yaml
from sqlalchemy import func, select

from tests.integration.conftest import Factory
from trading_platform import cli as root_cli
from trading_platform.core.clock import FrozenClock
from trading_platform.data_sources.directory_fetch import HttpDirectoryFetcher
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.news import cli as news_cli
from trading_platform.news.collector import PollOutcome, PollPolicy
from trading_platform.news.health import SourceHealth
from trading_platform.news.models import NewsIngestionRun, NewsItem, NewsSource
from trading_platform.news.registry import NewsConfig, sync_sources
from trading_platform.news.scheduler import run_cycle
from trading_platform.news.status import feed_statuses

T0 = datetime(2026, 10, 19, 12, 0, tzinfo=UTC)


def rss(*titles: str) -> bytes:
    items = "".join(
        f"<item><title>{t}</title><guid>{t}</guid>"
        "<pubDate>Mon, 19 Oct 2026 11:00:00 GMT</pubDate></item>"
        for t in titles
    )
    return f"<rss><channel><title>x</title>{items}</channel></rss>".encode()


CONFIG = {
    "version": 1,
    "user_agent": "agici-research/0.1 (test)",
    "sources": [
        {
            "source_id": "paper",
            "display_name": "A newspaper",
            "authority_class": "NEWS_PUBLISHER",
            "feeds": [{"url": "https://news.example.com/feed.xml", "poll_interval_seconds": 600}],
        },
        {
            "source_id": "fed_press",
            "display_name": "Fed press",
            "authority_class": "PRIMARY_CENTRAL_BANK",
            "copyright_policy": "STORE_PAYLOAD",
            "terms_note": "US federal government publication, public feed.",
            "feeds": [
                {"url": "https://fed.example.gov/press.xml", "poll_interval_seconds": 600},
                {"url": "https://fed.example.gov/speeches.xml", "poll_interval_seconds": 1800},
            ],
        },
    ],
}


def make_config(**changes: object) -> NewsConfig:
    return NewsConfig.model_validate({**CONFIG, **changes})


class Server:
    def __init__(self, status: dict[str, int] | None = None) -> None:
        self.requests: list[httpx.Request] = []
        self.status = status or {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        code = self.status.get(request.url.path, 200)
        if code != 200:
            return httpx.Response(code)
        return httpx.Response(
            200, content=rss(f"story {request.url.path}"), headers={"ETag": f'"{request.url.path}"'}
        )

    def hosts_in_order(self) -> list[str]:
        return [f"{r.url.host}{r.url.path}" for r in self.requests]


@pytest.fixture
def store(tmp_path: Path) -> RawArtifactStore:
    return RawArtifactStore(tmp_path / "raw")


class Cycle:
    """One scripted collector, with a clock and a recorded sleep."""

    def __init__(self, factory: Factory, store: RawArtifactStore, config: NewsConfig) -> None:
        self.factory, self.store, self.config = factory, store, config
        self.clock = FrozenClock(T0)
        self.sleeps: list[float] = []

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.clock.advance(timedelta(seconds=seconds))

    async def run(self, server: Server, **kwargs):  # type: ignore[no-untyped-def]
        async with HttpDirectoryFetcher(
            allowed_hosts=self.config.allowed_hosts(),
            user_agent=self.config.user_agent,
            transport=httpx.MockTransport(server),
        ) as fetcher:
            return await run_cycle(
                self.factory,
                self.store,
                fetcher,
                self.config,
                clock=self.clock,
                sleep=self.sleep,
                policy=kwargs.pop("policy", PollPolicy(max_attempts=1)),
                **kwargs,
            )


async def synced(factory: Factory, config: NewsConfig) -> None:
    async with factory() as session:
        await sync_sources(session, config)
        await session.commit()


# -- the registry ------------------------------------------------------------------------------
async def test_syncing_creates_updates_and_disables_but_never_deletes(factory: Factory) -> None:
    config = make_config()
    async with factory() as session:
        first = await sync_sources(session, config)
        await session.commit()
    assert (first.created, first.updated, first.unchanged, first.disabled) == (2, 0, 0, ())

    async with factory() as session:
        again = await sync_sources(session, config)
        await session.commit()
    assert (again.created, again.updated, again.unchanged) == (0, 0, 2)

    renamed = make_config(sources=[{**CONFIG["sources"][1], "display_name": "Federal Reserve"}])  # type: ignore[index]
    async with factory() as session:
        result = await sync_sources(session, renamed)
        await session.commit()
        rows = {r.source_id: r for r in (await session.execute(select(NewsSource))).scalars()}
    assert result.updated == 1 and result.disabled == ("paper",)  # in the database, not in the file
    assert rows["fed_press"].display_name == "Federal Reserve"
    assert rows["paper"].enabled is False  # switched off, not deleted: its items are still evidence
    assert rows["fed_press"].copyright_policy == "STORE_PAYLOAD"


# -- the cycle ---------------------------------------------------------------------------------
async def test_a_cycle_polls_official_sources_first_and_spaces_requests_to_one_host(
    factory: Factory, store: RawArtifactStore
) -> None:
    config = make_config()
    await synced(factory, config)
    cycle = Cycle(factory, store, config)
    server = Server()
    entries = await cycle.run(server, host_gap=timedelta(seconds=2))
    assert server.hosts_in_order() == [
        "fed.example.gov/press.xml",  # official before publisher
        "fed.example.gov/speeches.xml",
        "news.example.com/feed.xml",
    ]
    assert [e.result.outcome for e in entries] == [PollOutcome.OK] * 3
    assert cycle.sleeps == [2.0]  # two requests to one host were spaced; a different host was not
    async with factory() as session:
        assert (await session.execute(select(func.count()).select_from(NewsItem))).scalar_one() == 3


async def test_only_due_feeds_are_polled_and_force_polls_them_all(
    factory: Factory, store: RawArtifactStore
) -> None:
    config = make_config()
    await synced(factory, config)
    cycle = Cycle(factory, store, config)
    await cycle.run(Server())
    cycle.clock.advance(timedelta(minutes=11))  # past 10 minutes, short of 30
    second = Server()
    await cycle.run(second)
    assert second.hosts_in_order() == ["fed.example.gov/press.xml", "news.example.com/feed.xml"]
    forced = Server()
    await cycle.run(forced, force=True)
    assert len(forced.requests) == 3
    nothing = Server()
    only = await cycle.run(nothing, only_source="paper", force=True)
    assert [e.source_id for e in only] == ["paper"] and len(nothing.requests) == 1


async def test_one_failing_feed_does_not_stop_the_others_and_force_does_not_open_a_circuit(
    factory: Factory, store: RawArtifactStore
) -> None:
    config = make_config()
    await synced(factory, config)
    cycle = Cycle(factory, store, config)
    policy = PollPolicy(max_attempts=1, failure_threshold=1)
    entries = await cycle.run(Server({"/press.xml": 403}), policy=policy)
    outcomes = {e.feed_url.rsplit("/", 1)[-1]: e.result.outcome for e in entries}
    assert outcomes == {
        "press.xml": PollOutcome.FETCH_FAILED,
        "speeches.xml": PollOutcome.OK,  # a neighbour's refusal did not stop it
        "feed.xml": PollOutcome.OK,
    }
    cycle.clock.advance(timedelta(minutes=20))
    server = Server()
    again = await cycle.run(server, force=True, policy=policy)
    refused = next(e for e in again if e.feed_url.endswith("press.xml"))
    assert refused.result.outcome is PollOutcome.CIRCUIT_OPEN  # force never overrides a breaker
    assert not any(r.url.path == "/press.xml" for r in server.requests)


# -- health from real records -------------------------------------------------------------------
async def test_health_comes_from_what_the_collector_recorded(
    factory: Factory, store: RawArtifactStore
) -> None:
    config = make_config()
    await synced(factory, config)
    cycle = Cycle(factory, store, config)
    async with factory() as session:
        before = {
            s.feed_url.rsplit("/", 1)[-1]: s for s in await feed_statuses(session, config, T0)
        }
    assert all(s.health.state is SourceHealth.STALE for s in before.values())  # never polled

    policy = PollPolicy(max_attempts=1, failure_threshold=5)
    await cycle.run(Server({"/press.xml": 429, "/speeches.xml": 503}), policy=policy)
    async with factory() as session:
        rows = {s.feed_url.rsplit("/", 1)[-1]: s for s in await feed_statuses(session, config, T0)}
    assert rows["feed.xml"].health.state is SourceHealth.HEALTHY
    assert rows["feed.xml"].items_last_24h == 1 and rows["feed.xml"].failures_last_24h == 0
    assert rows["press.xml"].health.state is SourceHealth.RATE_LIMITED
    assert rows["speeches.xml"].health.state is SourceHealth.DEGRADED
    assert rows["speeches.xml"].failures_last_24h == 1


async def test_a_disabled_source_reads_as_disabled(factory: Factory) -> None:
    config = make_config()
    disabled = make_config(sources=[{**CONFIG["sources"][0], "enabled": False}])  # type: ignore[index]
    async with factory() as session:
        statuses = await feed_statuses(session, disabled, T0)
    assert [s.health.state for s in statuses] == [SourceHealth.DISABLED]
    assert config.sources[0].enabled  # the original is untouched


# -- the command line ----------------------------------------------------------------------------
async def run_cli(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    factory: Factory,
    root: Path,
    config_path: Path,
    *argv: str,
) -> tuple[int, str]:
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(
        news_cli,
        "_with_factory",
        lambda work: asyncio.run_coroutine_threadsafe(work(factory, root), loop).result(),
    )
    args = root_cli.build_parser().parse_args(["news", "--config", str(config_path), *argv])
    code = await asyncio.to_thread(args.func, args)
    return code, capsys.readouterr().out


@pytest.fixture
def config_file(tmp_path: Path) -> Path:
    path = tmp_path / "news_sources.yaml"
    path.write_text(yaml.safe_dump(CONFIG), encoding="utf-8")
    return path


async def test_the_commands_sync_poll_and_report_health_end_to_end(
    factory: Factory,
    tmp_path: Path,
    config_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    server = Server({"/speeches.xml": 503})
    monkeypatch.setattr(news_cli, "_transport", httpx.MockTransport(server))
    root = tmp_path / "rawnews"

    code, out = await run_cli(monkeypatch, capsys, factory, root, config_file, "sources", "sync")
    assert code == 0 and "2 source(s) in the config: 2 created" in out

    code, out = await run_cli(monkeypatch, capsys, factory, root, config_file, "poll")
    assert code == 1  # one polled feed failed, so a script can notice
    assert "OK" in out and "FETCH_FAILED" in out and "1 seen, 1 new" in out
    assert root.is_dir()  # the raw store was created where it was pointed

    code, out = await run_cli(monkeypatch, capsys, factory, root, config_file, "poll")
    assert code == 0 and out.strip() == "nothing is due"  # a second call right after polls nothing

    code, out = await run_cli(
        monkeypatch, capsys, factory, root, config_file, "--json", "sources", "list"
    )
    feeds = {f["feed_url"].rsplit("/", 1)[-1]: f for f in json.loads(out)["feeds"]}
    assert code == 0
    assert feeds["feed.xml"]["health"] == "HEALTHY"  # polled a moment ago, on the real clock
    assert feeds["speeches.xml"]["health"] == "DEGRADED"
    assert (
        feeds["speeches.xml"]["failures_last_24h"] == 1
        and feeds["press.xml"]["items_last_24h"] == 1
    )


async def test_the_commands_refuse_bad_input_with_status_2(
    factory: Factory,
    tmp_path: Path,
    config_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = tmp_path / "rawnews"
    missing = tmp_path / "nope.yaml"
    assert (await run_cli(monkeypatch, capsys, factory, root, missing, "sources", "sync"))[0] == 2
    bad = tmp_path / "bad.yaml"
    bad.write_text(yaml.safe_dump({**CONFIG, "version": 9}), encoding="utf-8")
    code, out = await run_cli(monkeypatch, capsys, factory, root, bad, "poll")
    assert code == 2 and out.startswith("error:") and "unsupported" in out
    code, out = await run_cli(
        monkeypatch, capsys, factory, root, config_file, "poll", "--source", "nobody"
    )
    assert code == 2 and "no source 'nobody'" in out
    code, out = await run_cli(
        monkeypatch, capsys, factory, root, config_file, "watch", "--cycle-seconds", "1"
    )
    assert code == 2 and "at least 5" in out
    async with factory() as session:
        assert (
            await session.execute(select(func.count()).select_from(NewsIngestionRun))
        ).scalar_one() == 0


async def test_watching_survives_a_database_that_goes_away_and_a_feed_that_breaks(
    factory: Factory,
    tmp_path: Path,
    config_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = tmp_path / "rawnews"
    monkeypatch.setattr(news_cli, "_transport", httpx.MockTransport(Server({})))
    await run_cli(monkeypatch, capsys, factory, root, config_file, "sources", "sync")
    pauses: list[float] = []

    async def no_wait(seconds: float) -> None:
        pauses.append(seconds)

    monkeypatch.setattr(news_cli.asyncio, "sleep", no_wait)
    real, calls = news_cli._cycle, 0

    async def flaky(*args: object, **kwargs: object) -> list[object]:
        nonlocal calls
        calls += 1
        if calls <= 2:
            raise OSError("password=hunter2")
        return await real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(news_cli, "_cycle", flaky)
    code, out = await run_cli(
        monkeypatch, capsys, factory, root, config_file, "watch", "--cycles", "3"
    )
    assert code == 0 and calls == 3
    assert out.count("OSError; trying again") == 2 and "hunter2" not in out
    assert "1 seen, 1 new" in out


async def test_one_feed_that_breaks_unexpectedly_does_not_stop_the_others(
    factory: Factory, store: RawArtifactStore
) -> None:
    config = make_config()
    await synced(factory, config)
    cycle = Cycle(factory, store, config)
    broken: list[str] = []

    def server(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("press.xml"):
            raise RuntimeError("a bug")
        return Server({})(request)

    entries = await cycle.run(server, on_error=lambda plan, _exc: broken.append(plan.feed.url))
    assert len(broken) == 1 and broken[0].endswith("press.xml")
    assert entries and all(e.result.outcome is PollOutcome.OK for e in entries)
