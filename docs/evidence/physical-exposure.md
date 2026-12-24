# Physical exposure prototype: evidence

ADR-0105. Closes no milestone row. Recorded 2026-12-24 on the branch `claude/physical-exposure-2b255d`,
in the running app, on a separate database.

## Replay of two real earthquakes

Downloaded live by the app's own collector from EPA and USGS, then read through the API.

| Event | EPA year | Map | Sites in the mapped area | At 4+ | At 5+ | Strongest |
|---|---|---|---|---|---|---|
| M7.1 Ridgecrest, `ci38457511` | 2017 | atlas, version 1 (the app's choice) | 646 | **126** | 7 | 7.2, Searles Valley Minerals and ACE Cogeneration |
| same | 2017 | us, version 7 (the app's choice as of 2019-09-01) | 646 | 131 | 7 | 6.9 |
| same | 2017 | ci, version 1, updated 2026-12-03 | 467 | 105 | 9 | 7.7 |
| same | 2017 | cgs, version 10 | 429 | 33 | 4 | 7.2, Ridgecrest-Inyokern landfill |
| M5.4 Coalson Draw, `tx2022wmmd` | 2021 | us (only one) | 307 | **50** | 2 | 6.0, Delaware Compressor Station (Regency) |

The bold rows equal the evaluation's numbers. The others show how much the answer depends on which
map is used. The page therefore names the map in use and lets the user switch.

## Measured

- First run: 20 shaking maps, 282 MB, plus three EPA years. Done in about two minutes.
- Database after the first run, with three EPA years: 28 MB.
- Newest EPA year with data: 2023 (11,281 rows).
- One event is answered in under 0.1 seconds.
- The browser contacted no host other than the app.
- National Weather Service at the first check: 207 alerts named only forecast zones and are not shown.
  The page says how many.

## Found while running it

- The event list called an event "Observed" when only its record was fresh and its map was an old
  copy. The list now uses the same rule as the event itself: observed only when every part is.

- The new header link squeezed the header on phone-width screens until the logo covered the Search
  button. An existing browser test caught it. Search now keeps its width.
- The first version of the accessibility test never switched to dark mode. It now checks that the
  theme changed.

## Live weather

On 2026-12-24 the running app listed current National Weather Service warnings. A flash flood warning
for Houston County, Alabama reached 2 sites (Dothan landfill; Georgia-Pacific Cedar Springs) and was
labelled observed: event, area and site list had all been saved in time.

## Migration

- From an empty database, and from the previous version (`a1c3e5f70033`) with a user and a note in it:
  every existing table was byte-identical afterwards. Down and up again worked. `alembic check` found
  no difference.

## Not proven

- No storm was active, so the storm path has been run only on saved National Hurricane Center
  examples, never on a live storm.
- Only a few days of alerts have been seen. How large the database grows over months is unknown.
- Owner names are EPA's text. Whether a confirmed match is right depends on the person confirming it.
- The saved screenshots in `apps/web/e2e/visual.spec.ts-snapshots` could not judge this change. They
  differ from today's app by 94% to 99% on every page, the login page included, so they are older
  than the current design. They were not updated.
- On screens around 1024 pixels wide the search field in the header is now narrow (about 100 pixels,
  216 before).
- The feature has not been run inside the packaged Windows app.
