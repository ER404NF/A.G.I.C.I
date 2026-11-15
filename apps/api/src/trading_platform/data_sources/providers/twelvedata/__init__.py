"""Twelve Data Basic — optional, quota-limited intraday FX fallback.

Source: spec/milestones/M00.md M0.17. Free Basic plan: 8 API
credits/minute, 800 API credits/day, 8 trial WebSocket credits. Use
cases: temporary gap filling, a few FX symbols, cross-checking another
provider, development convenience — never the backbone for hundreds of
symbols (M0.17).

Note (task-packet gap): `spec/tasks/M00/` has no task packet for M0.17 —
same pattern as M0.12/M0.13/M0.14-main/M0.16. Implemented anyway per
AGENTS.md.

Scope note: M0.17 gives no concrete REST endpoint path or response
schema (unlike M0.7/M0.8/M0.10/M0.11/M0.15/M0.16) — only the credit
quota numbers and the required adapter behavior below. Inventing an
endpoint URL would violate spec/SECURITY.md's "do not invent undocumented
capabilities," so this module implements only what M0.17 actually
specifies: the credit-budget policy. A REST client can be added once a
task actually needs Twelve Data's specific endpoints, at which point that
endpoint must itself be reverified.

Required adapter behavior (M0.17):

    if remaining_daily_credits < safety_threshold:
        provider_status = DEGRADED_QUOTA
        do_not_spend_for_noncritical_queries
"""
