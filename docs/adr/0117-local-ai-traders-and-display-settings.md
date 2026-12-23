# ADR-0117 --- Local AI check, AI trader roster, wallet tabs, news display and watchlist sections

Status: Accepted

Date: 2026-12-20

## Context

The redesigned app needs: a computer check that recommends a local model and sets starting limits; named AI traders each bound to a demo wallet, with a retirement review that deletes nothing; wallet tabs; a way to show old news short; watchlist sections and market notes. None of these may give an AI execution authority, reach a broker, or alter stored evidence.

## Decision

- **Local AI check** (`local_ai/`): reads RAM, graphics memory (through NVIDIA's own library, no process started), CPU and free disk; recommends one model from a fixed list; starting limits for chats, agent browsers and AI traders come from simple tiers. The Ollama client talks only to a loopback `http` address and may download only models on the fixed list, one at a time.
- **Wallet tabs**: `sort_order` and `archived_at` on demo wallets. Archiving is refused while a position or working order exists, and an archived wallet cannot trade. Nothing is deleted.
- **AI traders** (`traders/`): one live trader per wallet, a count limited by the computer check, a model from the fixed list. A trader only holds a name, a model, a playbook and a status; it places no order. Retiring needs a flat wallet, the owner's written lessons and playbook, halts the wallet, and stores a history snapshot. Every order, fill and note stays.
- **Agent status and browsers** (`browsers/`): a `BrowserPort` seam and a `BrowserPool` limit. The default engine reports "not connected"; no engine is assumed. The assistant's concurrent-chat limit follows the computer check at startup.
- **News display setting**: per-owner `shrink_after_days` (default 2, or never). It only shortens what the News table shows; stored summaries, revisions and hashes are never changed, so point-in-time evidence is intact.
- **Watchlist sections and market notes**: sections only group the display and never change the watchlist's items, order or version. A note by the news agent must cite a real article.

## Consequences and trade-offs

- Limits are starting estimates, not measurements, and are tunable in one file.
- News "storage" saves no disk space by itself; deleting stored text would break point-in-time evidence and was deliberately not done.
- Browsers cannot be opened until an engine is connected.
- No AI trader trades yet: running one needs a local model provider and an order-proposal loop behind the existing risk limits (separate decisions).

## Verification

- `apps/api/tests/unit/local_ai/`, `apps/api/tests/unit/browsers/`, `apps/api/tests/unit/news/test_compact.py`
- `apps/api/tests/integration/test_wallet_tabs_postgres.py`, `test_ai_traders_postgres.py`, `test_news_storage_postgres.py`, `test_watchlist_sections_postgres.py`
- `apps/api/tests/contract/test_m1_32_security_boundaries.py` (the Ollama client is the one new HTTP importer, by exact path)

## Revisit trigger

Connecting a browser engine, adding an AI order-proposal loop, or pruning stored news text.
