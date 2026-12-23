"""The exposure report: one self-contained HTML page, or the sites as a CSV (ADR-0105).

It is made on this computer and holds the user's own holdings, which it says at the top. The page
loads nothing: no script, no picture, no address other than the sources it names as text.
"""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime
from decimal import Decimal
from html import escape
from typing import Final

from trading_platform.exposure.industries import industry
from trading_platform.exposure.view import Evidence, ExposureView, OwnerShare, SiteHit

GENERAL_LIMITS: Final = (
    "Covers only US sites that report large greenhouse-gas emissions to EPA: mostly power, oil and "
    "gas, chemicals, metals, cement and waste. Offices, shops, warehouses and sites abroad are not "
    "in it.",
    "“No known site” does not mean “not exposed”.",
    "Being inside an affected area is not proof of damage. Nothing here says what happened at a "
    "site.",
    "Owner names are EPA's text for the year shown. Later sales are not in it.",
    "EPA does not say when a year's list came out. This app assumes 1 November of the following "
    "year when it looks from an earlier moment.",
    "This is not financial advice and gives no estimate of money at risk.",
)
_KIND_LIMITS: Final = {
    "EARTHQUAKE": "Shaking is USGS's estimate at the nearest point of its map, not a measurement "
    "at the site. Different USGS maps of the same earthquake can give different counts.",
    "WEATHER_ALERT": "The area is the National Weather Service's own warning area. Alerts that "
    "name only forecast zones, without an area of their own, are not listed.",
    "STORM": "The area is the storm's wind extent at one advisory. It is the furthest reach in "
    "each quarter, so parts inside it had less wind. The forecast cone is not used.",
}
EVIDENCE_TEXT: Final = {
    Evidence.OBSERVED: "Observed: saved by this app at the time",
    Evidence.RECONSTRUCTED: "Reconstructed: today's copy of an older record",
}
OWNER_NOTES: Final = {
    "NONE_GIVEN": "EPA lists no owner",
    "SHARE_UNREADABLE": "a share is missing in EPA's record",
    "SHARES_NOT_100": "EPA's shares do not add up to 100%",
}
_CREDITS: Final = (
    "Facilities: US Environmental Protection Agency. Earthquakes: U.S. Geological Survey. Weather "
    "alerts: National Weather Service. Storms: National Hurricane Center. None of them has checked "
    "or endorsed this report."
)


def limits(kind: str) -> list[str]:
    return [*GENERAL_LIMITS, _KIND_LIMITS[kind]]


def value_label(kind: str) -> str:
    return {"EARTHQUAKE": "Shaking (MMI)", "STORM": "Wind (knots, at least)"}.get(kind, "In area")


def value_text(kind: str, value: float | None) -> str:
    if value is None:
        return "Inside the area"
    return f"{value:.1f}" if kind == "EARTHQUAKE" else f"{value:.0f}"


def _instant(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def share_text(share: Decimal | None) -> str:
    if share is None:
        return "share not given"
    return f"{format(share.normalize(), 'f')}%"


def _owner(owner: OwnerShare) -> str:
    return f"{owner.name} ({share_text(owner.share)})"


def _place(hit: SiteHit) -> str:
    return ", ".join(part for part in (hit.site.city, hit.site.state) if part)


def _safe_cell(value: str) -> str:
    """A spreadsheet runs a cell that starts with one of these as a formula."""

    return f"'{value}" if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


def sites_csv(view: ExposureView) -> str:
    names = {h.holding.holding_id: h.holding.name for h in view.holdings}
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(
        ["Site", "City", "State", "Industry", "NAICS code", value_label(view.event.kind)]
        + ["Owners (EPA)", "Your holdings", "Latitude", "Longitude", "EPA facility ID"]
        + ["EPA year", "Evidence"]
    )
    year = view.snapshot.row.reporting_year if view.snapshot else ""
    for hit in view.hits:
        site = hit.site
        cells = [
            site.name,
            site.city or "",
            site.state or "",
            industry(site.naics_code)[1],
            site.naics_code or "",
            value_text(view.event.kind, hit.value),
            "; ".join(map(_owner, site.owners)),
            "; ".join(names[h] for h in hit.holdings),
        ]
        numbers = [str(site.latitude), str(site.longitude), str(site.facility_id), str(year)]
        writer.writerow([*map(_safe_cell, cells), *numbers, view.evidence.value])
    return "\ufeff" + out.getvalue()


_STYLE = """
body{font:15px/1.5 system-ui,sans-serif;color:#1a1a1a;background:#fff;max-width:1000px;
margin:32px auto;padding:0 20px}
h1{font-size:26px;margin:0 0 4px}h2{font-size:18px;margin:28px 0 8px}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{text-align:left;vertical-align:top;padding:6px 8px;border-bottom:1px solid #d5d5d5}
th{background:#f3f3f3}td.n{text-align:right;white-space:nowrap}
.private{border:1px solid #1a1a1a;padding:8px 12px;font-weight:600}
code{font-size:12px;overflow-wrap:anywhere}thead{display:table-header-group}
"""


def _table(head: list[str], rows: list[list[str]]) -> str:
    """Cells are escaped here, once, so no caller can forget."""

    top = "".join(f'<th scope="col">{escape(cell)}</th>' for cell in head)
    body = "".join(
        "<tr>" + "".join(f"<td>{escape(cell)}</td>" for cell in row) + "</tr>" for row in rows
    )
    return f"<table><thead><tr>{top}</tr></thead><tbody>{body}</tbody></table>"


def _bullets(items: list[str]) -> str:
    return "<ul>" + "".join(f"<li>{escape(item)}</li>" for item in items) + "</ul>"


def report_html(view: ExposureView, *, now: datetime) -> str:
    kind = view.event.kind
    names = {h.holding.holding_id: h.holding.name for h in view.holdings}
    parts: list[str] = []
    add = parts.append
    title = view.version.row.title
    add(f"<h1>Exposure report: {escape(title)}</h1>")
    add(f"<p>Started {_instant(view.event.started_at)}. Report made {_instant(now)}.</p>")
    add('<p class="private">This report names your holdings. Share it only on purpose.</p>')
    add(f"<p><strong>{escape(EVIDENCE_TEXT[view.evidence])}.</strong> ")
    moment = (
        f"Seen as of {_instant(view.as_of)}."
        if view.as_of
        else "Uses everything saved until the report was made."
    )
    add(f"{escape(moment)}</p>")

    add("<h2>Your holdings</h2>")
    if view.holdings:
        rows = []
        for held in view.holdings:
            weight = (
                f"{format(held.holding.weight.normalize(), 'f')}%" if held.holding.weight else ""
            )
            note = "Added or matched after the moment shown" if held.known_later else ""
            highest = value_text(kind, held.highest)
            rows.append(
                [held.holding.name, held.holding.ticker or "", weight, str(held.sites)]
                + [highest, note]
            )
        head = ["Holding", "Ticker", "Weight you gave", "Sites", "Highest: " + value_label(kind)]
        add(_table([*head, "Note"], rows))
    else:
        add("<p>No site here is linked to one of your holdings by a match you confirmed.</p>")

    if view.coverage is not None:
        c = view.coverage
        counts = [
            f"{c.sites_affected} sites affected"
            + (f" (at {view.minimum:g} or more)" if view.minimum is not None else "")
            + f", of {c.sites_in_mapped_area} in the mapped area and {c.sites_in_year} in EPA's "
            "list for the year.",
            f"{c.sites_without_location} sites in that list have no usable location and cannot "
            "appear.",
            f"{c.affected_without_owner} affected sites have no owner in EPA's list.",
            f"{c.holdings_without_match} of your {c.holdings} holdings have no confirmed owner "
            "name, so they cannot appear.",
        ]
        add("<h2>What was counted</h2>" + _bullets(counts))
    else:
        add("<h2>What was counted</h2><p>There is no map or no facility list for this moment.</p>")

    add("<h2>Sources, times and versions</h2>")
    version = view.version
    sources = [
        [
            "Event",
            f"{view.event.source_id}: {view.event.source_event_id}",
            _instant(version.row.source_updated_at),
            _instant(version.row.observed_at),
            EVIDENCE_TEXT[version.evidence],
        ]
    ]
    if view.footprint is not None:
        row = view.footprint.row
        label = f"{row.product_id}" + (
            f", version {row.product_version}" if row.product_version else ""
        )
        detail = f"{label} | {row.source_url or ''} | SHA-256 {row.content_sha256 or 'not kept'}"
        sources.append(
            ["Affected area", detail, _instant(row.source_updated_at), _instant(row.observed_at)]
            + [EVIDENCE_TEXT[view.footprint.evidence]]
        )
    if view.snapshot is not None:
        snap = view.snapshot.row
        detail = (
            f"EPA year {snap.reporting_year} | {snap.source_url} | SHA-256 {snap.content_sha256}"
        )
        sources.append(
            ["Facilities and owners", detail, "Not stated by EPA", _instant(snap.observed_at)]
            + [EVIDENCE_TEXT[view.snapshot.evidence]]
        )
    add(_table(["Part", "Record", "Published", "Saved here", "Evidence"], sources))
    others = [
        f"{row.product_id}, version {row.product_version or 'not stated'}, published "
        f"{_instant(row.source_updated_at)}"
        + (f": not saved. {row.skipped_reason}" if row.skipped_reason else "")
        + ("" if evidence else ": not available at the moment shown")
        for row, evidence in view.footprints
        if view.footprint is None or row.footprint_id != view.footprint.row.footprint_id
    ]
    if others:
        add("<p>Other maps of this event that were not used:</p>" + _bullets(others))

    add("<h2>Affected sites</h2>")
    site_rows = [
        [
            hit.site.name,
            _place(hit),
            industry(hit.site.naics_code)[1],
            value_text(kind, hit.value),
            "; ".join(map(_owner, hit.site.owners))
            + (f" [{OWNER_NOTES[hit.site.owner_note]}]" if hit.site.owner_note else ""),
            "; ".join(names[h] for h in hit.holdings),
        ]
        for hit in view.hits
    ]
    head = ["Site", "Place", "Industry", value_label(kind), "Owners (EPA)", "Your holdings"]
    add(_table(head, site_rows) if site_rows else "<p>None.</p>")

    add("<h2>Owners not linked to a holding</h2>")
    owner_rows = [[owner.name, str(owner.sites)] for owner in view.unmatched]
    add(
        _table(["Owner in EPA's list", "Affected sites"], owner_rows)
        if owner_rows
        else "<p>None.</p>"
    )

    add("<h2>Limits</h2>" + _bullets(limits(kind)))
    add(f"<p>{escape(_CREDITS)}</p>")
    body = "\n".join(parts)
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        "style-src 'unsafe-inline'\">"
        f"<title>Exposure report: {escape(title)}</title><style>{_STYLE}</style></head>"
        f"<body>{body}</body></html>"
    )
