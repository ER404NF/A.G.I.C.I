"""The four source readers, on small saved pieces of real answers (ADR-0105)."""

from __future__ import annotations

import io
import json
import zipfile
from decimal import Decimal
from pathlib import Path

import pytest

from trading_platform.data_sources.providers.epa import facilities as epa
from trading_platform.data_sources.providers.nhc import storms as nhc
from trading_platform.data_sources.providers.nws import alerts as nws
from trading_platform.data_sources.providers.usgs import earthquakes as usgs

DATA = Path(__file__).resolve().parents[2] / "fixtures" / "data" / "exposure"


def read(name: str) -> bytes:
    return (DATA / name).read_bytes()


# -- EPA -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "owners", "note"),
    [
        ("PUGET HOLDINGS LLC (100%)", [("PUGET HOLDINGS LLC", "100")], None),
        ("A CORP (50%); B LLC (50%)", [("A CORP", "50"), ("B LLC", "50")], None),
        ("A CORP (33.3%);B LLC (66.7%); ", [("A CORP", "33.3"), ("B LLC", "66.7")], None),
        # brackets that belong to the name
        ("MITSUBISHI CORP (AMERICAS) (100%)", [("MITSUBISHI CORP (AMERICAS)", "100")], None),
        ("US GOVERNMENT (%)", [("US GOVERNMENT", None)], "SHARE_UNREADABLE"),
        ("SMITH, JONES & CO", [("SMITH, JONES & CO", None)], "SHARE_UNREADABLE"),
        ("A CORP (900%)", [("A CORP", None)], "SHARE_UNREADABLE"),
        ("A CORP (60%)", [("A CORP", "60")], "SHARES_NOT_100"),
        # listed twice by EPA: shown as it is, never added up or merged
        ("D CORP (96%); D CORP (96%)", [("D CORP", "96"), ("D CORP", "96")], "SHARES_NOT_100"),
        (None, [], "NONE_GIVEN"),
        (" ; ", [], "NONE_GIVEN"),
    ],
)
def test_owner_text_is_read_strictly(
    text: str | None, owners: list[tuple[str, str | None]], note: str | None
) -> None:
    found, flagged = epa.parse_owners(text)
    assert [(o.name, o.share) for o in found] == [
        (name, None if share is None else Decimal(share)) for name, share in owners
    ]
    assert flagged == note


def test_facilities_keep_the_raw_owner_text() -> None:
    rows = {f.facility_id: f for f in epa.parse_facilities(read("epa_2021.json"), 2021)}
    assert len(rows) == 18
    shared = rows[1013418]
    assert (
        shared.parent_text
        == "EAGLECLAW MIDSTREAM SERVICES LLC (80%); SILVERBACK MIDSTREAM LLC (20%)"
    )
    assert [o.share for o in shared.owners] == [80, 20]
    assert rows[1000647].owner_note == epa.OwnerNote.NONE_GIVEN


@pytest.mark.parametrize(
    "change",
    [
        lambda rows: rows[0].update(year=2020),
        lambda rows: rows[0].update(facility_id=None),
        lambda rows: rows.append(rows[0]),
        lambda rows: rows.clear(),
    ],
)
def test_a_facility_file_that_is_not_as_expected_is_refused_whole(change) -> None:  # type: ignore[no-untyped-def]
    rows = json.loads(read("epa_2021.json"))
    change(rows)
    with pytest.raises(epa.EpaFormatError):
        epa.parse_facilities(json.dumps(rows).encode(), 2021)


def test_an_unusable_location_is_left_out_and_not_guessed() -> None:
    row = {"facility_id": 1, "facility_name": "X", "year": 2021}
    for lat, lon in ((None, 5), (0, 0), (91, 5), ("31", "5")):
        (site,) = epa.parse_facilities(
            json.dumps([{**row, "latitude": lat, "longitude": lon}]).encode(), 2021
        )
        assert (site.latitude, site.longitude) == (None, None)


def test_the_row_count() -> None:
    assert epa.parse_count(b'[{"TOTALQUERYRESULTS": 11281}]') == 11281
    with pytest.raises(epa.EpaFormatError):
        epa.parse_count(b"<html>busy</html>")


# -- USGS ------------------------------------------------------------------------------------------


def test_the_feed_says_which_events_have_a_shaking_map() -> None:
    quakes = usgs.parse_feed(read("usgs_feed.json"))
    assert [q.has_shakemap for q in quakes] == [True, True, True, False, False]


def test_one_earthquake_can_have_several_maps() -> None:
    quake, products = usgs.parse_event(read("usgs_ci38457511.json"))
    assert (quake.event_id, quake.magnitude) == ("ci38457511", 7.1)
    assert [(p.product_id, p.weight, p.version) for p in products] == [
        ("atlas/ci38457511", 322, "1"),
        ("ci/ci38457511", 231, "1"),
        ("us/ci38457511", 124, "7"),
        ("cgs/ci38457511", 122, "10"),
    ]
    assert all(p.grid_sha256 is not None and len(p.grid_sha256) == 64 for p in products)
    assert products[0].max_intensity == 8.73


def test_shaking_is_read_at_the_nearest_grid_point() -> None:
    grid = usgs.parse_grid(read("shakemap_atlas_window.xml"))
    # Searles Valley Minerals, the hardest-hit site of the Ridgecrest replay
    assert grid.at(35.7633, -117.3803) == 7.2
    assert grid.at(35.6029, -117.7388) is not None
    assert grid.at(40.0, -117.0) is None  # outside the mapped area is not "no shaking"


def test_a_grid_survives_storage_exactly() -> None:
    grid = usgs.parse_grid(read("shakemap_tx_window.xml"))
    again = type(grid).unpack(grid.spec(), grid.pack())
    assert again == grid
    assert again.at(31.59566, -104.07326) == 6.0  # Delaware Compressor Station


def test_a_damaged_or_hostile_grid_is_refused() -> None:
    good = read("shakemap_tx_window.xml")
    middle = good.index(b"\n", good.index(b"<grid_data>") + 5000)
    for bad in (
        good.replace(b"<shakemap_grid", b'<!DOCTYPE x [<!ENTITY a "b">]><shakemap_grid', 1),
        good[:middle] + good[good.index(b"\n", middle + 1) :],  # one line missing
        good.replace(b'name="MMI"', b'name="OTHER"'),
        good.replace(b'nlat="49"', b'nlat="99999999"'),
        good.replace(b"</grid_data>", b""),
        b"<html>not found</html>",
    ):
        with pytest.raises(usgs.UsgsFormatError):
            usgs.parse_grid(bad)


def test_an_event_address_is_only_built_from_a_real_event_id() -> None:
    assert usgs.event_url("https://x", "tx2022wmmd").endswith("eventid=tx2022wmmd")
    for bad in ("", "ci1&x=2", "../etc", "CI38457511", "a" * 60):
        with pytest.raises(usgs.UsgsFormatError):
            usgs.event_url("https://x", bad)


# -- weather ---------------------------------------------------------------------------------------


def test_only_alerts_with_their_own_area_are_used_and_the_rest_are_counted() -> None:
    page = nws.parse_alerts(read("nws_alerts.json"))
    assert len(page.alerts) == 2 and page.zone_only == 2
    alert = page.alerts[0]
    assert alert.severity == "Severe" and alert.ends_at is not None
    lon, lat = alert.areas[0].rings[0][0]
    assert -130 < lon < -60 and 20 < lat < 50


def test_weather_that_is_not_as_expected_is_refused() -> None:
    page = json.loads(read("nws_alerts.json"))
    page["features"][0]["geometry"]["coordinates"][0][0] = [500, 40]
    for bad in (json.dumps(page).encode(), b"[]", b"<html>"):
        with pytest.raises(nws.NwsFormatError):
            nws.parse_alerts(bad)


def test_a_storm_uses_its_current_wind_and_never_its_cone() -> None:
    (storm,) = nhc.parse_storms(read("nhc_storms.json"))
    assert (storm.name, storm.wind_knots, storm.advisory) == ("Gert", 25.0, "011")
    assert storm.wind_url is not None and "initialradii" in storm.wind_url
    source = Path(nhc.__file__).read_text(encoding="utf-8")
    code = source.split('"""', 2)[2]
    assert "trackCone" not in code and "_CONE" not in code


def test_the_wind_extent_has_three_speeds() -> None:
    areas = nhc.parse_wind_extent(read("nhc_irma_wind.kmz"))
    assert [a.value for a in areas] == [34.0, 50.0, 64.0]
    # Irma's centre in NHC's own advisory 20, 16.9N 52.3W: inside all three
    assert all(area.contains(16.9, -52.3) for area in areas)
    assert not any(area.contains(30.0, -52.3) for area in areas)


def test_a_wind_file_with_other_contents_is_refused() -> None:
    def packed(**files: bytes) -> bytes:
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as archive:
            for name, content in files.items():
                archive.writestr(name.replace("_", "."), content)
        return out.getvalue()

    hostile = b'<!DOCTYPE k [<!ENTITY a "b">]><kml/>'
    for bad in (
        b"not a zip",
        packed(a_txt=b"x"),
        packed(a_kml=b"<a/>", b_kml=b"<a/>"),
        packed(a_kml=hostile),
    ):
        with pytest.raises(nhc.NhcFormatError):
            nhc.parse_wind_extent(bad)
