"""GDELT DOC 2.0 API adapter — general global news discovery.

Source: spec/milestones/M00.md M0.19. Discovery, not a substitute for
licensed full-text journalism (M0.19.1). Discovering a URL through GDELT
does not grant rights to ingest/reproduce the linked publisher's full
text (M0.19.4). Always `trust_class=TIER_C_OPEN_AGGREGATOR`.

Reverified live 2026-09-13 against
`https://api.gdeltproject.org/api/v2/doc/doc?query=apple&mode=artlist&maxrecords=3&format=json`:
confirmed the exact response shape is
`{"articles": [{"url","url_mobile","title","seendate","socialimage",
"domain","language","sourcecountry"}, ...]}`.
`seendate` uses the compact format `YYYYMMDDTHHMMSSZ`.
"""
