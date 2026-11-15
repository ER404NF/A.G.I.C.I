"""US Treasury par yield curve adapter.

Source: spec/milestones/M00.md M0.14 (US Treasury rates / government
bonds) and M0.14.1 (corporate-bonds limitation).

For a $0 prototype, fixed-income coverage begins with government yield
curves, not individual corporate-bond tick data: FINRA states that full
real-time/historical TRACE data products are subscription products, so
individual corporate-bond transaction history is explicitly **not** a
required M0 $0 dependency (M0.14.1). The FINRA Developer Query API does
expose some public aggregate fixed-income datasets (Treasury aggregates,
fixed-income breadth/sentiment); those may be added later as secondary
context but are out of scope here.

Note (task-packet gap): `spec/tasks/M00/` has a task packet for M0.14.1
but none for M0.14's own main section — same pattern as the missing
M0.12/M0.13 packets (see docs/evidence/M00.md). The main section's
content (the actual Treasury CSV endpoint and canonical yield-point model)
is implemented here anyway, since the milestone source is authoritative
regardless of task-packet coverage (AGENTS.md).

Reverified 2026-09-13 against
https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve:
the CSV download path and standard-maturity column headers (1 Mo, 1.5 Mo,
2 Mo, 3 Mo, 4 Mo, 6 Mo, 1 Yr, 2 Yr, 3 Yr, 5 Yr, 7 Yr, 10 Yr, 20 Yr, 30 Yr)
still match this milestone's research-time assumptions.
"""
