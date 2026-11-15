"""
EIA (U.S. Energy Information Administration) open-data API v2 adapter: energy time series.

Source: spec/milestones/M00.md M0.13. Use it only when a strategy actually depends on energy-market
fundamentals; do not ingest the whole catalogue (M0.13).

Built from EIA's own technical documentation, https://www.eia.gov/opendata/documentation.php (the
page's change log runs to v2.1.11, January 2026; read 2026-11-03), and its FAQ at
https://www.eia.gov/opendata/faqs.php. What those pages fix, and this adapter follows:

* base ``https://api.eia.gov/v2/<route>`` with the free key as ``api_key`` in the URL (it is never
  read from headers); a route without ``/data`` returns metadata (frequencies, facets, data columns
  with their units, start and end period), a route with ``/data/`` returns rows;
* parameters: ``frequency``, ``data[]`` (the columns), ``facets[<id>][]``, ``start``, ``end``,
  ``sort[0][column]`` / ``sort[0][direction]``, ``offset`` and ``length``; at most 5000 rows come
  back per request, so a larger answer is paged with ``offset``;
* a bad request answers ``{"error": "...", "code": 400}`` with a matching HTTP status (since
  v2.1.10);
* the response is ``{"response": {"total": "<n>", "dateFormat": "YYYY-MM", "frequency": ..., "data":
  [...]}, "request": {...}, "apiVersion": ...}``; each row has a ``period`` plus facet ids and
  descriptions plus the requested data columns;
* throttling: EIA publishes no number ("due to cybersecurity concerns"), only that a sustained rate
  below about 9,000 requests an hour and a burst below 5 a second should not be throttled; a
  throttled key is suspended for a short cool-down and the answer says so. The adapter limits itself
  to 2 requests a second and does not retry a refusal.

NOT verified: no real response has been read, because the API needs the owner's free key
(OWNER-ACTIONS #2d). Fixtures follow the documentation's examples with invented values. Row fields
differ per dataset, so rows are kept as dictionaries and the mapper checks only the ``period`` and
the one value column it is asked for.
"""
