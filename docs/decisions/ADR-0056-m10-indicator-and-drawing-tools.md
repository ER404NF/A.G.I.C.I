# ADR-0056 --- M10 indicator and drawing tools: `get_indicator_values`, `get_drawing_objects`

Status: Accepted (prototype; see ADR-0051)

Date: 2026-10-20

## Context

M10.12 lists `get_indicator_values` and `get_drawing_objects` among the read-only tools. M10.17 says
M6 remains the source of truth for indicators and names RSI, MACD, EMA, SMA, Bollinger and ATR; the
assistant must not recalculate them in prose when deterministic values exist, and the output carries
definition and version, parameters, latest value, visible-range values if requested, warm-up status
and the source bars/build id. M10.18 says M7 drawings are semantic objects (type, anchors, ratios,
labels, visibility, calculation mode), never pixel geometry, and that the assistant may describe a
drawing only from stored M7 geometry. M10.26-M10.27 say point-in-time is enforced by the tool layer.
M6 holds the engine (`IndicatorService`), M7 the drawings (`chart_drawings`).

## Source requirements

`spec/milestones/M10.md` M10.12, M10.17, M10.18, M10.26-M10.27, M10.29-M10.30;
`spec/milestones/M06.md` M6.212-M6.213 (AI semantics separation and tool contract);
`spec/milestones/M07.md` M7.103 (style is presentation), M7.116 (drawings and AI).

## Decision

1. **`get_indicator_values(instrument_id, timeframe, from, to, indicators[1..6], series?, max_points?)`
   is a closed menu.** The indicator is one of `sma`, `ema`, `rsi`, `macd`, `bb`, `atr` (M10.17's six;
   `vwap` needs session anchors that exist only for continuous markets, and the engine's other
   indicators were not asked for). The settings are the engine's own (`length`, `fast`, `slow`,
   `signal`, `multiplier`, `basis`, and `source`), with the engine's own bounds read from its
   registry, not retyped. Each is resolved by the engine (`resolve_spec`) before anything is read:
   defaults are filled and returned, and a setting the engine refuses (an unknown setting for that
   indicator, `fast` not below `slow`, a price source for ATR) comes back as `calculated: false` with
   a message per indicator. Nothing is calculated with a guessed value; a range that does not run
   forward, or has too many points for an interactive request, is reported the same way.
2. **The values are the engine's.** The result carries, per indicator, the algorithm version, the
   resolved parameters and source, the specification hash, the outputs, the warm-up facts (first
   valid time, bars required, bars available), the quality facts (gap quality, provisional, revised)
   and the engine's error if one indicator could not run. `latest` is the newest point in the range
   (its state says WARMUP, VALID, TAINTED_INPUT_GAP ...); `points` are returned only with
   `series=true` (default 50, at most 200; the newest are kept), and a result over its byte
   budget moves its oldest points out until it fits, with `points_omitted` saying how many (refused,
   not emptied, if one point cannot fit). Values are shown at ten significant digits and never as
   NaN or infinity.
3. **Point in time is the tool's job, and it reaches below the tool.** The indicator service asks its
   bar source for its own windows (the visible range plus a pre-roll it widens), so the rules are
   applied to the source it is given: `PointInTimeBars` ends every window at the decision time and, in
   point-in-time mode, leaves out a bar still open then and withholds a revised bar (revision above 1;
   the store keeps only the latest revision and no time for each). A withheld bar is reported to the
   engine as a gap, so a value that depended on it is marked `TAINTED_INPUT_GAP` rather than trusted,
   and the result counts `withheld_revised` and `open_bars_left_out`. The store's own gap list is not
   passed on in point-in-time mode (which gaps exist is learned later). `to` is reported as the
   effective end. The session policy is the open chart's, never the model's.
4. **`get_drawing_objects(instrument_id, limit?)` returns the user's own drawings as stored semantic
   geometry:** type, scope, hidden and locked, price basis, anchors (UTC time and exact price text),
   the options that change the geometry (extension, reverse, calculation mode), Fibonacci levels
   (ratio and whether shown), the timeframe visibility policy and creation/update times. Colours,
   widths and line styles are presentation (M7.103) and are not returned. The user's typed text and a
   level's label are fenced under `untrusted` (cleaned, flagged). The owner is the turn's principal,
   never an argument; deleted drawings are never returned; `limit` defaults to and is at most 50, and
   what the limit or the byte budget leaves out is counted.
5. **Drawings in a replay.** The store keeps a drawing's current state only. In point-in-time mode a
   drawing created after the decision time does not exist; one deleted before it is gone; and one
   changed after it (any edit, move or delete: every change bumps `updated_at`) is WITHHELD and counted
   in `withheld_changed_since`, because its state then is not known. A drawing created or last
   changed exactly at the decision time is known then.
6. **Shared pieces.** `assistant/tools/shared.py` holds the instrument-exists authorizer and the
   chart-derived session policy; `assistant/pit_bars.py` holds `split_known` (closed and unrevised
   bars) and `PointInTimeBars`.
7. **Not built:** indicators beyond the six; crossovers and signals (M6: the strategy milestone);
   `create_drawing_draft` (a mutation; M10 tools are read-only); drawing history; revision-time-aware
   bars (needs the store to record when each revision was published).

## Alternatives considered

* Letting the model name any registry indicator. Rejected: M10.17 names six; VWAP cannot run without
  anchors; a smaller menu is easier to verify and to describe to the model.
* A free-form `parameters` object. Rejected: the schema subset requires closed objects, and a closed
  list of named settings with the engine's bounds lets the schema do most of the refusing.
* Dropping revised bars silently in a replay. Rejected: a gap that is flagged tainted is honest; a
  hole that is not is a wrong value presented as right.
* Returning the drawing's style. Rejected: colour has no trading meaning, and it costs tokens.
* Showing a later-edited drawing in a replay with its current geometry. Rejected: the user may have
  moved it after seeing the market move; that would leak the future into the replay.

## Consequences

The assistant can quote an indicator value with its parameters, version and quality, cannot compute
one, and cannot receive one built on a bar that was unknown or still open at the replay time without
being told. It can describe the user's drawings from their stored geometry, and a replay never shows
how a drawing looks now. Drawings edited after a replay point are absent from it, and the result says
how many.

## Security/risk impact

Read only. No tool takes a time, a session policy, an owner or a file path from the model. The
instrument is checked before anything is read. Text the user typed is fenced; nothing in a drawing or
an indicator result is an instruction.

## Migration/rollback

No schema change.

## Revisit trigger

The store records when each bar revision was published (then revised bars can be shown as of their
time and `PointInTimeBars` can stop withholding); drawings gain a history (then a replay can show
the geometry as of its time); live use shows the budgets are wrong; the menu needs VWAP or another
indicator.

## Verification sources

`spec/milestones/M10.md` M10.12, M10.17, M10.18, M10.26-M10.27;
`tests/integration/test_assistant_indicator_tools_postgres.py` (the engine's values and quality, defaults, order,
series and its limits, refused settings and ranges, the closed menu, permissions, the chart's session
policy, no bars, point-in-time: stop at the decision time, open bar, revised bar marked tainted, the range
wholly after it, size to the byte), `tests/integration/test_assistant_drawing_tools_postgres.py` (stored
geometry and what is left out, Fibonacci levels, fenced text, visibility, ownership and deletion, order,
limits and budget, point-in-time creation, edit, delete and boundary cases),
`tests/unit/assistant/test_indicator_tools_pure.py` (the point-in-time bar source, number formatting, the
settings schema, one indicator's body).
