# ADR-0055 --- M10 chart and instrument tools: the workspace, `get_visible_bars`, `get_instrument_profile`

Status: Accepted (prototype; see ADR-0051)

Date: 2026-10-20

## Context

M10.12 lists `get_active_workspace`, `get_chart_snapshot`, `get_visible_bars` and
`get_instrument_profile` among the read-only tools. M10.14 says the assistant reads a server- or
client-approved snapshot of the chart and never infers canonical prices from pixels; M10.15 lists the
snapshot's fields; M10.16 the bars tool (canonical values, a hard cap on size, aggregation or a
narrower range when too large); M10.26-M10.27 that point-in-time is enforced by the tool layer. M4
holds the bars (`MarketDataQueryService`), M3 the instrument master (`get_instrument_details`).

## Source requirements

`spec/milestones/M10.md` M10.12, M10.14-M10.16, M10.26-M10.27, M10.29-M10.30;
`spec/milestones/M05.md` M5.60 (the chart's scale modes); `spec/milestones/M04.md` (RAW bars, revisions).

## Decision

1. **The chart is the server's account of it.** The browser may say what the chart shows
   (`ChartRequest`: instrument, timeframe, visible range, session mode, scale mode); that is a claim.
   `build_chart_context` checks it and builds the `ChartAiContext` (M10.15): the instrument must exist,
   the visible range is clamped to the decision time (a chart entirely after it is refused), and the
   symbol, venue (MIC), the newest bar the assistant may see, the data's source and its quality come
   from the instrument master and the market data store, never from the claim. The adjustment mode is
   `RAW`, the chart's own. The snapshot rides to the tools in `ToolContext.workspace` (set from
   `TurnRequest.workspace`); `get_active_workspace` and `get_chart_snapshot` take **no arguments**, so
   the model cannot ask about a chart that is not open, and they fail closed if a snapshot is later than
   the turn's point in time.
2. **`get_visible_bars(instrument_id, timeframe, from, to, max_bars?)`** returns the store's bars as
   exact decimal text (trailing zeros dropped, value unchanged), oldest first, with revision,
   settlement state and session kind, from one resolved source. The session policy comes from the
   workspace's session mode (default regular-only), not from the model. A range with more than
   `max_bars` (default 200, at most 500) returns the NEWEST bars plus a deterministic
   `earlier_bars_summary` (count, span, first open, last close, highest high, lowest low, total volume);
   a result over its byte budget moves its oldest shown bars into the summary until it fits (M10.16: aggregate,
   summarize, narrow).
3. **Point in time is the tool's job.** The window ends at the decision time (the turn's `as_of`, else
   now), so a future `to` is clamped and a range wholly after it is empty without asking the store.
   In point-in-time mode a bar still open at that moment is left out (its values include later trades), a
   bar the store has REVISED (revision above 1) is withheld and counted (the store keeps only the
   latest revision and no time for each, so corrected values might not have been known then), and
   coverage and gap facts, which are learned later, are not reported. The model cannot supply a time.
   Outside point-in-time mode the forming bar is included, as the chart shows it.
4. **`get_instrument_profile(instrument_id)` is identity, and says it is not time-aware.** The
   instrument master is not versioned by time, so a name, a status or a redirect known today could leak
   the future into a replay: the tool declares `honors_as_of=False` and is unavailable in
   point-in-time mode (a model that names it anyway is `POLICY_VIOLATION`). It returns type, status,
   currency, venue, aliases (dated), identifiers, issuers and the redirect a merged id came through; it
   omits provider mappings, provider ids and raw payloads (nothing a provider assigned or sent). Names
   and codes that came from a data vendor go under `untrusted` (cleaned, flagged); a symbol, alias,
   identifier, currency or MIC is shown plainly only if it has the shape of a ticker or a code, else it
   is fenced. Aliases and identifiers are capped at 20 each with the number omitted.
5. **Authorized before read.** `get_visible_bars` and `get_instrument_profile` need an instrument that
   exists (a merged id is accepted through its redirect for the profile); permissions are
   `market_data.read`, `instruments.read` and `workspace.read`.
6. **Not built:** indicator values and drawings (next packet), the HTTP endpoint that receives the
   browser's `ChartRequest`, a daily-calendar-aware session mode, and revision-time-aware bars (needs the
   store to keep when each revision was published).

## Alternatives considered

* Letting the model pass the chart's instrument and timeframe to `get_chart_snapshot` (as the M10.9
  example shows). Rejected: a parameter that must equal the open chart is a parameter the model can get
  wrong; with none, it cannot.
* Showing a revised bar's corrected values in a replay. Rejected: it can leak a later correction; a
  counted gap is honest.
* Reporting coverage in point-in-time mode. Rejected: the gap list is what is known today.
* Honouring `as_of` in the profile by hiding fields. Rejected for now: names and symbols change over
  time and the master keeps no history, so any answer would be a guess dressed as a fact.

## Consequences

The assistant can see the chart the user sees and read its bars with no way to reach past the point in
time or misstate a symbol or a source. A replay cannot ask what an instrument is (the chart snapshot
carries the symbol as the server resolved it). Bars the store revised after the fact are absent from
replays, and the result says how many.

## Security/risk impact

Read only; no tool takes a time, a provider, a session policy or a file path from the model; instrument ids
are validated and authorized; provider payloads and ids never leave the profile layer; outside text is
fenced.

## Migration/rollback

No schema change. `ToolContext` gained `workspace`; `TurnRequest` gained `workspace`.

## Revisit trigger

The master gets temporal versions (then the profile can honour `as_of`); the store records when each
revision was published (then revised bars can be shown as of their time); live use shows the budgets are
wrong; a second chart or a layout becomes part of the workspace.

## Verification sources

`spec/milestones/M10.md` M10.12, M10.14-M10.16, M10.26-M10.27;
`tests/integration/test_assistant_market_tools_postgres.py` (the chart request and context against real
PostgreSQL and the bar store; every tool, its limits and refusals; point-in-time behaviour for open and
revised bars; session policy from the workspace; gaps; size handling; the profile's identity, redirect,
fencing and the absence of provider secrets), `tests/integration/test_assistant_market_tools_more_postgres.py` (the chart's
modes, the live view with a revised and a forming bar, the cap on gaps, bars of an unknown session, the byte budget exact to the
byte and refused rather than emptied, permissions that do not stand in for each other, and the profile's currency, type, identifier
cap, sources, warnings and market), `tests/unit/assistant/test_tool_common.py`. About 80 breaks over `market_tools.py`; the
misses became tests, and a size guard the executor already enforces was removed.
