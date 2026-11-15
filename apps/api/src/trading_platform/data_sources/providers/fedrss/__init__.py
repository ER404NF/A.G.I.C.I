"""Federal Reserve RSS adapter — primary monetary-policy news.

Source: spec/milestones/M00.md M0.20. RSS feeds for press releases,
monetary policy, speeches, testimony, policy rates, H.15 selected
interest rates, and other releases. This source should outrank general
news for Fed announcements (provider precedence: Federal Reserve official
release > article reporting the release > social post discussing
article) — always `trust_class=TIER_A_PRIMARY_OFFICIAL`, never
`TIER_C_OPEN_AGGREGATOR` the way GDELT items are.

Note (task-packet gap): `spec/tasks/M00/` has no task packet for M0.20 —
same pattern as M0.12/M0.13/M0.14-main/M0.16/M0.17. Implemented anyway
per AGENTS.md.

Reverified live 2026-09-13:
- Feed index `https://www.federalreserve.gov/feeds/feeds.htm` confirmed
  feed paths, including `/feeds/press_monetary.xml` and
  `/feeds/h15.xml`, matching M0.20's listed categories.
- Fetched `https://www.federalreserve.gov/feeds/press_monetary.xml`
  directly and confirmed the real RSS 2.0 `<item>` shape: `title`,
  `link`/`guid` (CDATA-wrapped absolute URLs), `description` (CDATA),
  `category`, `pubDate` (RFC 2822, e.g. "Tue, 25 Aug 2026 18:00:00 GMT").
- M0.20's H.10 (foreign exchange rates) feed was **not** independently
  confirmed this pass — only H.15 was fetched live. Flagged rather than
  assumed identical in shape.
"""
