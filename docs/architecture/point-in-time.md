# Point-in-time requirements

Source: `spec/milestones/M00.md` M0.33 (no task packet — implemented as
documentation of an already-followed rule, not new code).

Every data record used for training/backtesting should be able to answer:

- What does this value describe?
- When did that underlying period occur?
- When was the information published?
- When could our system first have known it?
- When did we ingest it?
- Was it later revised?

## Canonical timestamps

No code should replace all of these with a generic `date` field. Every
canonical contract in `apps/api/src/trading_platform/data_sources/contracts.py`
uses the specific field(s) that apply to it:

| Field           | Used by                                                        |
|-----------------|------------------------------------------------------------------|
| `bar_start`/`bar_end` (event_time) | `OHLCVBar` |
| `timestamp` (event_time)          | `Quote` |
| `period_start`/`period_end`       | `FundamentalFact` |
| `filed_at`                        | `Filing`, `FundamentalFact` |
| `accepted_at`                     | `Filing` (optional) |
| `first_observed_at`               | `Filing` |
| `first_seen_at`/`ingested_at`     | `NewsEventItem` |
| `vintage_start`/`vintage_end` (valid_from/valid_to + revision) | `MacroObservation` |
| `observation_date`/`date`         | `MacroObservation`, `TreasuryYieldPoint` |
| `received_at`                     | `OHLCVBar`, `Quote` (local receipt time, distinct from provider event time) |

Every adapter that maps raw provider data to a canonical contract takes
the relevant "when did we first know this" timestamp as a **required**
argument rather than defaulting it internally — established as a
deliberate pattern starting with the SEC adapter's `observed_at` and
carried through BLS's `ingested_at`, ECB/Frankfurter's `retrieved_at`,
and GDELT/Fed RSS's `first_seen_at`/`ingested_at`. A caller cannot
accidentally backdate or silently stamp "now" without saying so.

## Vintage-aware macro data

`MacroObservation.vintage_start`/`vintage_end` and FRED's
`FredQueryMode.POINT_IN_TIME` (`apps/api/src/trading_platform/data_sources/providers/fred/rest.py`)
implement M0.10.5's REVISED_RESEARCH vs POINT_IN_TIME distinction: a
promotion-grade backtest must use `POINT_IN_TIME` with an explicit
`as_of` date, never today's revised series against a historical decision
point.
