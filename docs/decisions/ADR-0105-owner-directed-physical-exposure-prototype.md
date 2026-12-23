# ADR-0105 --- Owner-directed prototype: private physical exposure

Status: Accepted

Date: 2026-12-23

## Context

The spec is frozen and no M18 is authorised. The owner looked at two open-source world maps and rejected a live map alone. They asked instead for a page that, after a disaster, shows which industrial sites behind their own holdings were hit, how hard, who owns them, what was known at the time and on what evidence, without the holdings leaving the computer. The evaluation is in `docs/product/physical-exposure-evaluation.md`. As with ADR-0101, this is an owner-directed prototype. It closes no milestone row.

## Decision

**The join.** Event footprint → facility → owner → private holding. Every step keeps its source, its time and its version.

- **Facilities** come from EPA's greenhouse-gas reporting table (`PUB_DIM_FACILITY`), one whole reporting year at a time. The newest year is found by asking for the row count, never assumed (2023 on 2026-12-23). The owner text is parsed strictly and the raw text is kept. Shares that do not add up to 100% are flagged, not corrected.
- **Earthquakes** come from the USGS M4.5+ month feed. Shaking at a site is the value at the nearest point of the ShakeMap grid. One event can have several ShakeMaps: Ridgecrest has four, and with EPA 2017 three of them give 126, 105 and 131 sites at intensity 4+. So every version received is kept, the page says which one is shown, and the user can choose another. By default the one USGS prefers is used.
- **Severe weather** uses National Weather Service alerts that carry their own polygon, and the National Hurricane Center's *current* wind extent. The forecast cone is never used: it shows where the storm's centre may go, not where damage is.
- **Holdings** are typed or imported by the user: a name, optionally a ticker and a weight. No price or instrument list is needed.
- **Owner matches** are suggested with a reason and used only after the user confirms them. A match carries a stated basis, optional first and last days, and can be undone. Undoing keeps the record.

**Privacy.**

- Off until the user turns it on; before that no new service is contacted.
- What is downloaded follows fixed public rules (`exposure/policy.py`), never the holdings. The collector has no code path that reads them, and a test compares the requests made with and without holdings.
- Whole feeds and whole years only. Two requests follow a user's action and say so on the page: replaying a past earthquake by its USGS ID, and downloading another EPA year.
- Holdings, tickers and owner searches are sent to the local server in request bodies, never in addresses, and never written to logs or audit records. The assistant has no tool for them.

**Time.** For a viewed moment, a record counts as **observed** when the app had saved it by then and had saved it as it was published (within 48 hours; for the facility list, before the event). Anything else is **reconstructed**: today's copy of an older record. Both labels are shown per part, and a view is called observed only if every part is. A record its source published after the viewed moment is not used, except the event's own time and place when nothing earlier is held, which is then labelled reconstructed. EPA does not state when a year was first published; the app assumes 1 November of the following year and says so.

**The map** is drawn by the app as SVG from Natural Earth outlines shipped with it. MapLibre GL 6.23.1 (BSD-3-Clause) was checked and not used: about 271 KB compressed plus a 507 KB worker, WebGL, and a separately served worker file, for a map that shows outlines, one footprint and a few hundred points. It can be added later without changing the data. No map tiles are used, because they reveal where the user is looking. The content security policy is unchanged. No code was taken from Osiris (MIT) or World Monitor (AGPL).

## Not in this slice

Other countries' facilities, Global Energy Monitor, IMF PortWatch, GDACS, live flights, ships, cameras and satellite images. Alerts that name only forecast zones without a polygon (most of them) are counted and stated, not drawn. No money at risk, no advice, no automatic matching.

## Consequences and trade-offs

- US large industrial and energy sites only. "No known site" does not mean "not exposed", and being inside an affected area is not proof of damage. The page and the report say both.
- Owner names are EPA's text for that year. A sale after that year is not in it.
- Only the shaking intensity (MMI) of each ShakeMap is stored, with the file's address and hash; the other columns are not.
- Collection runs only while the app is open, so versions published and replaced while it was closed are missed.
- Four more public services see the user's internet address once the feature is on.

## Verification

- `apps/api/tests/unit/exposure/`, `apps/api/tests/integration/test_exposure_postgres.py`
- `apps/web/src/pages/exposure/`, `apps/web/e2e/exposure.spec.ts`
- Replay of `ci38457511` and `tx2022wmmd`: `docs/evidence/physical-exposure.md`

## Revisit trigger

The owner wants another country or source, wants this in a release, or a source changes its format or terms.
