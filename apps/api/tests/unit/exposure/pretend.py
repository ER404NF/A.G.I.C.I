"""A pretend internet: small saved pieces of real records, and a list of what was asked for."""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from trading_platform.data_sources.directory_fetch import FetchedBody, FetchError

DATA = Path(__file__).resolve().parents[2] / "fixtures" / "data" / "exposure"
GRIDS = {
    "atlas/ci38457511": "shakemap_atlas_window.xml",
    "us/ci38457511": "shakemap_us_window.xml",
    "us/tx2022wmmd": "shakemap_tx_window.xml",
}


def _quake(name: str) -> bytes:
    """The saved record, pointing at the small grids with their real checksums."""

    record = json.loads((DATA / name).read_bytes())
    maps = record["properties"]["products"]["shakemap"]
    kept = []
    for product in maps:
        file = GRIDS.get(f"{product['source']}/{product['code']}")
        if file is None and len(maps) > 1:
            continue
        content = (DATA / (file or "shakemap_tx_window.xml")).read_bytes()
        product["contents"]["download/grid.xml"].update(
            length=len(content), sha256=base64.b64encode(hashlib.sha256(content).digest()).decode()
        )
        kept.append(product)
    record["properties"]["products"]["shakemap"] = kept
    return json.dumps(record).encode()


@dataclass
class Internet:
    asked: list[str] = field(default_factory=list)
    answers: dict[str, bytes] = field(default_factory=dict)  # part of an address -> answer
    down: bool = False

    async def fetch(self, url: str) -> FetchedBody:
        self.asked.append(url)
        if self.down:
            raise FetchError("no network", transient=True)
        for part, content in self.answers.items():
            if part in url:
                return FetchedBody(url=url, content=content, etag=None, last_modified=None)
        raise FetchError("not found", status_code=404)


def pretend_internet() -> Internet:
    ridgecrest, texas = _quake("usgs_ci38457511.json"), _quake("usgs_tx2022wmmd.json")
    net = Internet()
    for record in (ridgecrest, texas):
        for product in json.loads(record)["properties"]["products"]["shakemap"]:
            file = GRIDS.get(f"{product['source']}/{product['code']}", "shakemap_tx_window.xml")
            url = product["contents"]["download/grid.xml"]["url"]
            net.answers[url] = (DATA / file).read_bytes()
    years = {year: (DATA / f"epa_{year}.json").read_bytes() for year in (2017, 2021)}
    for year in range(2010, 2030):
        rows = len(json.loads(years[year])) if year in years else 0
        count = json.dumps([{"TOTALQUERYRESULTS": rows}]).encode()
        net.answers[f"/{year}/COUNT"] = count
        net.answers[f"/{year}/count"] = count
        if year in years:
            net.answers[f"/{year}/"] = years[year]
    net.answers["eventid=ci38457511"] = ridgecrest
    net.answers["eventid=tx2022wmmd"] = texas
    net.answers["all_month.geojson"] = b'{"type":"FeatureCollection","features":[]}'
    net.answers["api.weather.gov"] = (DATA / "nws_alerts.json").read_bytes()
    net.answers["CurrentStorms.json"] = (DATA / "nhc_storms.json").read_bytes()
    net.answers[".kmz"] = (DATA / "nhc_irma_wind.kmz").read_bytes()
    return net
