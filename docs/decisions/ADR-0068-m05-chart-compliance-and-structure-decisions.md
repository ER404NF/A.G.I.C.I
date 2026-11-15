# ADR-0068 --- M05 chart: licence attribution, and three structure decisions the gate relies on

Status: Accepted (foundation closeout, items 05-01 and 05-02)

Date: 2026-11-03

## Context

Writing `docs/evidence/M05-gate.md` (one row per M5.238 box and per M5.239 test) showed that four facts
about the chart were true in the code but written down nowhere, and one obligation of the library licence
had no file behind it.

## Source requirements

`spec/milestones/M05.md` M5.1, M5.3, M5.4, M5.6, M5.24, M5.164, M5.238, M5.239 items 1-7 and 186-190.

## Decision

1. **Attribution.** The repository has a root `NOTICE` carrying the Lightweight Charts notice the spec
   quotes ("TradingView Lightweight Charts(TM) / Copyright (c) TradingView, Inc."), and the chart controller
   passes `layout.attributionLogo: true` explicitly. The package's own typings say the logo satisfies the
   licence's link requirement and that the default is `true`; the default is not relied on because a
   default can change between versions. No claim is made that the attribution is unnecessary
   (M5.3).
2. **Compliance is a test, not a promise.** `chart-compliance.test.ts` pins: the exact version in
   `package.json` and in the lockfile, the v5 `addSeries` API with no v4 factory, the NOTICE text, no CDN or
   non-registry dependency, no raw-HTML writes, no string evaluation, and the only build-time variable read
   by the app. Each assertion was break-checked.
3. **Volume is a strip on the price pane, not a pane of its own.** The controller draws volume as a
   histogram on an overlay price scale occupying a fixed fraction (25%) of the price pane. Indicators that
   need their own scale get panes (`chart-indicators`). Consequence for M5.239 items 39 and 40: there is
   no user-resizable volume pane, so "pane resize obeys bounds" is tested for the indicator panes, and
   "ratio survives an instrument switch" is a controller test that the margins are unchanged.
4. **Daily bars are drawn at their UTC-second coordinate**, like every other timeframe; the time zone is
   applied to labels only (already decided in M5.164 handling). The business-day helper exists and is
   tested for labels and date display, not used as the series coordinate, because one coordinate scheme
   for all timeframes keeps the canonical lookup (`ChartTimeIndex`) uniform.

## Alternatives considered

* Rely on the library default for the logo. Rejected: a later default change would silently remove
  attribution.
* A separate volume pane. Rejected for M5: it halves the price pane on small screens and the spec's
  mobile policy (M5.239 item 165) auto-hides volume under constraint.

## Consequences

Anyone changing the library version, the logo option or the dependency declaration fails a unit test and
must change this ADR. Volume cannot be resized by the user until a pane-based design replaces item 3.

## Security/risk impact

None beyond the integrity checks the new test adds (no HTML sinks, no code evaluation, no credentials read
from the build environment).

## Migration/rollback

Additive: one file (`NOTICE`), one option, one test file. Revert by deleting them.

## Revisit trigger

A library upgrade; a request for a resizable volume pane; a change of the daily coordinate scheme.

## Verification sources

`apps/web/node_modules/lightweight-charts/dist/typings.d.ts:3165-3176` and `README.md` (licence section),
read 2026-11-03; `spec/milestones/M05.md` M5.3.
