"""Suggestions, CSV reading, shapes and the choice of records for a moment (ADR-0105)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from trading_platform.core.geometry import Area, Box, checked_ring, grid_from_values
from trading_platform.exposure.holdings import (
    HoldingError,
    MatchReason,
    OwnerName,
    read_csv,
    suggest,
)
from trading_platform.exposure.models import EventVersionRow, FacilitySnapshotRow, FootprintRow
from trading_platform.exposure.policy import in_region
from trading_platform.exposure.report import _safe_cell
from trading_platform.exposure.view import (
    Evidence,
    ViewError,
    choose_footprint,
    choose_snapshot,
    choose_version,
)
from trading_platform.news.entity_resolver import normalize

T = datetime(2026, 1, 10, tzinfo=UTC)
DAY = timedelta(days=1)


def _owners(*names: str) -> list[OwnerName]:
    return [OwnerName(name, normalize(name), 1, 2023) for name in names]


def _reasons(holding: str, *names: str) -> dict[str, MatchReason]:
    return {s.owner.name: s.reason for s in suggest(holding, _owners(*names))}


def test_suggestions_state_why() -> None:
    names = ("EXXON MOBIL CORP", "EXXONMOBIL OIL CORP", "THE SOUTHERN CO", "CHEVRON CORP")
    assert _reasons("Exxon Mobil Corporation", *names) == {
        "EXXON MOBIL CORP": MatchReason.SAME_NAME,
        "EXXONMOBIL OIL CORP": MatchReason.SIMILAR_SPELLING,
    }
    assert _reasons("Southern Company", *names) == {"THE SOUTHERN CO": MatchReason.SAME_NAME}


def test_an_old_name_is_not_guessed() -> None:
    """APA was called Apache. The spelling does not say so, and nothing pretends it does."""

    assert _reasons("Apache", "APA CORP", "APACHE CORP") == {"APACHE CORP": MatchReason.SAME_NAME}


def test_a_shared_first_word_is_only_a_suggestion_with_its_own_reason() -> None:
    assert _reasons("Delta", "DELTA AIR LINES INC", "DELTA ENERGY LLC", "DELTAIC CORP") == {
        "DELTA AIR LINES INC": MatchReason.STARTS_ALIKE,
        "DELTA ENERGY LLC": MatchReason.STARTS_ALIKE,
    }


def test_a_csv_with_and_without_titles() -> None:
    titled = "Symbol;Company;Weight %\nXOM;Exxon Mobil;12,5%\n;No Ticker Inc;\n"
    lines = read_csv("\ufeff" + titled, [])
    assert [(x.name, x.ticker, x.weight, x.problem) for x in lines] == [
        ("Exxon Mobil", "XOM", Decimal("12.5"), None),
        ("No Ticker Inc", None, None, None),
    ]
    plain = read_csv("Exxon Mobil,xom,5\nChevron\n", [])
    assert [(x.line, x.name, x.ticker) for x in plain] == [
        (1, "Exxon Mobil", "XOM"),
        (2, "Chevron", None),
    ]


def test_each_bad_line_says_why_and_the_good_ones_stay() -> None:
    text = "name,ticker,weight\nExxon,XOM,abc\nChevron,CVX,101\n,ABC,1\nHeld Co,,\nBP,,1\nbp.,,2\n"
    lines = read_csv(text, [normalize("Held Co")])
    assert [x.problem for x in lines] == [
        "the weight is not a number",
        "the weight must be between 0 and 100 percent",
        "a company name is needed",
        "already in the list",
        None,
        "already in the list",
    ]
    with pytest.raises(HoldingError):
        read_csv('name\n"never closed', [])


def test_a_spreadsheet_cannot_be_made_to_run_a_name() -> None:
    assert [_safe_cell(x) for x in ("=1+1", "@x", "-2", "Plain")] == [
        "'=1+1",
        "'@x",
        "'-2",
        "Plain",
    ]


def test_an_area_with_a_hole() -> None:
    outer = checked_ring([(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)])
    hole = checked_ring([(4, 4), (6, 4), (6, 6), (4, 6), (4, 4)])
    area = Area([outer, hole])
    assert area.contains(2, 2) and not area.contains(5, 5) and not area.contains(11, 5)
    for bad in ([(0, 0), (1, 1), (0, 0)], [(0, 0), (1, 0), (1, 1), (0, 1)]):
        with pytest.raises(ValueError):
            checked_ring(bad)


def test_the_drawing_covers_every_shaken_point() -> None:
    values: list[float | None] = [3.0] * 100
    values[37] = 6.4
    values[38] = None
    grid = grid_from_values(Box(0, 9, 0, 9), 10, 10, values)
    assert grid.at(6, 7) == 6.4 and grid.at(6, 8) is None
    for cells in (160, 4):  # full detail, and thinned
        bands = grid.bands(4, most_cells=cells)
        assert list(bands) == [6]
        west, south, east, north = bands[6][0]
        assert west <= 7 <= east and south <= 6 <= north


def test_the_region_is_the_united_states_and_its_territories() -> None:
    for lat, lon in ((35.8, -117.6), (61.2, -149.9), (21.3, -157.8), (18.2, -66.5), (13.4, 144.8)):
        assert in_region(lat, lon)
    assert not in_region(35.6, 139.7) and not in_region(-33.4, -70.6)


# -- what was known at a moment --------------------------------------------------------------------


def _map(product: str, weight: int, updated: datetime, observed: datetime) -> FootprintRow:
    return FootprintRow(
        footprint_id=uuid.uuid4(),
        kind="SHAKEMAP",
        product_id=product,
        weight=weight,
        source_updated_at=updated,
        observed_at=observed,
        skipped_reason=None,
    )


def test_a_map_saved_as_published_is_observed_and_a_late_copy_is_reconstructed() -> None:
    live = _map("us/a", 1, T, T + timedelta(hours=1))
    late = _map("us/a", 1, T, T + 30 * DAY)
    now = T + 60 * DAY
    for row, label in ((live, Evidence.OBSERVED), (late, Evidence.RECONSTRUCTED)):
        chosen = choose_footprint([row], now, None)
        assert chosen is not None and chosen.evidence is label


def test_an_earlier_moment_never_sees_a_later_map() -> None:
    first = _map("us/a", 1, T, T)
    second = _map("us/a", 1, T + 5 * DAY, T + 5 * DAY)
    preferred = _map("atlas/a", 9, T + 300 * DAY, T + 301 * DAY)
    rows = [preferred, first, second]
    at = {
        days: (choose_footprint(rows, T + days * DAY, None) or pytest.fail("no map")).row
        for days in (1, 6, 400)
    }
    assert at == {1: first, 6: second, 400: preferred}
    assert choose_footprint(rows, T - DAY, None) is None
    with pytest.raises(ViewError):
        choose_footprint(rows, T + DAY, second.footprint_id)


def test_what_was_saved_then_goes_before_a_later_copy_of_a_better_map() -> None:
    saved = _map("us/a", 1, T, T)
    copied_later = _map("atlas/a", 9, T, T + 90 * DAY)
    chosen = choose_footprint([copied_later, saved], T + DAY, None)
    assert chosen is not None and chosen.row is saved and chosen.evidence is Evidence.OBSERVED


def test_an_old_event_replayed_today_is_reconstructed_even_when_its_record_is_newer() -> None:
    row = EventVersionRow(source_updated_at=T + 900 * DAY, observed_at=T + 901 * DAY)
    chosen = choose_version([row], T + DAY)
    assert chosen.row is row and chosen.evidence is Evidence.RECONSTRUCTED


def _list(year: int, observed: datetime) -> FacilitySnapshotRow:
    return FacilitySnapshotRow(snapshot_id=uuid.uuid4(), reporting_year=year, observed_at=observed)


def test_the_facility_list_is_the_one_that_could_be_known() -> None:
    saved = datetime(2026, 12, 1, tzinfo=UTC)
    lists = [_list(year, saved) for year in (2017, 2018, 2019, 2023)]
    quake = datetime(2019, 7, 6, tzinfo=UTC)

    def year_at(moment: datetime) -> int:
        chosen = choose_snapshot(lists, started_at=quake, moment=moment, year=None)
        assert chosen is not None and chosen.evidence is Evidence.RECONSTRUCTED
        return chosen.row.reporting_year

    assert year_at(quake + 5 * DAY) == 2017  # 2018 was not out yet
    assert year_at(datetime(2019, 12, 1, tzinfo=UTC)) == 2018
    assert year_at(saved + DAY) == 2019  # the event's own year, not the newest
    with pytest.raises(ViewError):
        choose_snapshot(lists, started_at=quake, moment=quake, year=2023)


def test_a_list_already_here_when_the_event_happened_is_observed() -> None:
    chosen = choose_snapshot([_list(2023, T)], started_at=T + DAY, moment=T + 2 * DAY, year=None)
    assert chosen is not None and chosen.evidence is Evidence.OBSERVED
    late = choose_snapshot([_list(2023, T + DAY)], started_at=T, moment=T + 2 * DAY, year=None)
    assert late is not None and late.evidence is Evidence.RECONSTRUCTED
