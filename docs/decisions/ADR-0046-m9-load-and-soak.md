# ADR-0046 --- M9 load and soak

Status: Accepted

Date: 2026-10-19

## Context

M9.41 lists, among the required tests, the **10k-item batch**, the **100-event/min burst**, cursor
stability during live inserts, source-outage isolation and parser-version reprocessing; M9.42 step 47 is
"run load/soak suite" and M9.45 lists a `load/soak` gate. M9.39 sets the initial local targets
(observe-to-persist p95 under 2 s, persist-to-WebSocket p95 under 500 ms; both an inference in the spec).
Nothing tested volume: every other test used a handful of items.

## Source requirements

`spec/milestones/M09.md` M9.37-M9.39, M9.41, M9.42 step 47, M9.45.

## Decision

1. **Two layers.** (a) `tests/integration/test_news_load_postgres.py`, against real PostgreSQL and the
   real collector, API and publisher. (b) The doctor gate `load/soak`, which uses fixtures only (no
   database, nothing written): a 10,000-item feed must parse to exactly its items with distinct
   identities; 2,000 items of template headlines must group into exactly their 200 stories (ADR-0045); a
   100-event burst must reach 50 open sockets once and in order, and a socket that never reads must be
   told to resync, not buffered without limit. The gate is a WARN, not a PASS, if a step takes more than
   30 s, and a FAIL if anything is wrong; its detail names the database tests it is not.
2. **The database tests** (each at any size):
   * *Batch.* One poll stores a large feed once per item (items, revisions, observations all equal to the
     item count) at no less than 25 items/s (a floor, not a goal); a 304 costs nothing; the same feed
     again with no validator reads every item and adds no row (no observation per repeat); a few edited
     headlines become revisions of the same items; every item's `first_observed_at` is unchanged
     afterwards (a hash of all of them); the four runs are recorded with their counts.
   * *Paging.* A large feed is read by cursor, 100 at a time, while items arrive between pages (items
     that share every first-seen time of the items being read, and items newer than all of them): no
     repeat, every item that was there when reading began is seen, and the newer ones are not.
   * *Soak.* Many polls of a rolling feed (items drop off, new ones appear, two headlines are edited each
     time) leave exactly the rows the changes explain, with no first-seen time ever moving.
   * *Burst.* Events written at random moments over the burst reach five sockets exactly once and in the
     order they were written; persist-to-socket p95 is under 0.5 s both as the API measures it
     (`LiveStats`) and as a reader sees it; the poll interval is asserted to be at most half the target.
   * *Slow socket.* A socket that never reads is told to resync (`None`), and its queue stays bounded.
3. **Sizes.** By default the tests run scaled (400 items, 20 edits, 30 events over 6 s, 12 soak cycles)
   so ordinary runs stay quick; `RUN_LOAD_TESTS=1` (`make news-load`) runs the spec's sizes (10,000 items,
   100 changes, 100 events in 60 s, 60 cycles). The scaled run is part of the normal suite, so the code
   cannot rot; the full run is for a person to start.
4. **Measured at the spec's sizes** (development machine, PostgreSQL local): the first poll of 10,000
   items (a 4 MB feed) about 59 s (about 170 items/s); the same feed again, unchanged, about 49 s (each
   item is looked up one at a time); 100 edited headlines among 10,000 about 45 s; paging 10,000 items in
   100 requests with arrivals between pages passes; 60 soak cycles of 150 items 17 s; the burst of 100
   events in 60 s delivered every event to five sockets with p95 0.24 s (median 0.14 s); the whole file
   took 296 s.
5. **Findings the tests forced.** (i) The 1 s live poll missed M9.39's target (p95 0.98 s); the default is
   now 0.25 s (ADR-0042 amendment). (ii) Clustering was quadratic in template headlines (24 s and 600 MB
   for 2,000 items); it is now linear in items and bounded in distinct headlines (ADR-0045 amendment).
   (iii) A dependency that raised in one gate crashed the whole doctor; a gate that raises is now a FAIL
   line named after the gate, and the others still report.
6. **No optimization of the ingest path yet.** Ingest is one item at a time (about 5 ms each, found or
   new). A 10,000-item first import takes about a minute and is done once; a normal poll (tens of items)
   is not noticeable. Looking existing items up in one query per poll would make a repeat poll of a very
   large feed cheap; it is deferred until a real feed is large enough to need it.

## Alternatives considered

* A benchmark framework or a load generator. Not built: the question is correctness under volume with
  floors for time, and pytest on real PostgreSQL answers it; a generator would also need a server.
* Full-size tests in the default suite. Rejected: four minutes would be added to every run.
* Mocking the database for speed. Rejected: the cost is the database.
* A latency target for the whole batch. Rejected: M9.39's p95 under 2 s is for one item's write; a batch
  of 10,000 is a throughput question, so it has a floor.

## Consequences

Volume has tests, with the spec's sizes available on demand. The first run found two real defects and a
doctor weakness. The soak here is minutes, not hours: nothing yet watches the API process's memory over a
long run or two pollers at once.

## Security/risk impact

Test and read-only code; the doctor gate writes nothing and calls nothing outside the process. No
credential, provider or network.

## Migration/rollback

No schema change. Remove the test file, the gate and the Makefile target.

## Revisit trigger

A feed large enough that the one-at-a-time lookup matters; a measured regression in the floor; a
long-running soak of the API (memory, open sockets, connections over hours); more than one API process
(each would run its own publisher and poll); the parser-version reprocessing test M9.41 lists, which
needs a reprocessing feature that does not exist.

## Verification sources

`spec/milestones/M09.md` M9.39, M9.41, M9.42 step 47; `tests/integration/test_news_load_postgres.py` (5,
scaled by default; full size with `RUN_LOAD_TESTS=1`), the doctor tests (`load/soak` passing and
failing: a feed that parses short, loses identities or skips items; clusters that are wrong, short or
incomplete; a hub that drops, repeats or reorders messages; a queue too small for the burst; a slow
step; a crashing gate).
