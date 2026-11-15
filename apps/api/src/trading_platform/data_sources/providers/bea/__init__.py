"""BEA (Bureau of Economic Analysis) data API adapter: GDP and the national accounts.

Source: spec/milestones/M00.md M0.12. FRED is the default route for ordinary macro context; use
BEA when source-level national-account detail is needed.

Built from BEA's own "BEA API for Data Retrieval User Guide" (edition dated April 20, 2026),
downloaded 2026-11-03 from https://apps.bea.gov/api/_pdf/bea_web_service_api_user_guide.pdf, the
file the API page https://apps.bea.gov/API/docs/index.htm links to. What that guide fixes, and
this adapter follows:

* one URI, ``https://apps.bea.gov/api/data``, GET only, always with ``UserID`` (a 36-character
  key from a free registration with a non-disposable email) and ``method``;
* five methods: GetDatasetList, GetParameterList, GetParameterValues, GetParameterValuesFiltered
  and GetData; the result is JSON (default) or XML, root ``BEAAPI`` with ``Request`` and
  ``Results``;
* an invalid request answers HTTP 200 with ``Results.Error`` (``APIErrorCode`` and
  ``APIErrorDescription``);
* throttling at 100 requests, 100 MB or 30 errors in a minute: HTTP 429 with a ``Retry-After``
  header (about 60 seconds) and ``APIErrorCode`` 7. The guide asks clients to pause for the
  timeout instead of retrying (so a 429 is not retried here), to prefer serial requests and to
  avoid the ``ALL`` and ``X`` values;
* NIPA is requested by ``TableName`` + ``Frequency`` (A, Q, M) + ``Year``. Each data element
  carries ``TableName, SeriesCode, LineNumber, LineDescription, TimePeriod, METRIC_NAME,
  CL_UNIT, UNIT_MULT, DataValue, NoteRef``; the time period is ``YYYY``, ``YYYYQn`` or
  ``YYYYMnn``.

NOT verified: no real response has been read, because the API needs the owner's key
(OWNER-ACTIONS #2c). The fixtures are built from the guide's documented structure with invented
values. The guide writes the metric column ``Metric_Name`` in its NIPA appendix; the models accept
that and ``METRIC_NAME`` and refuse anything else, so the first real response either matches or
fails loudly naming the field (M0.46).
"""
