"""Chart drawings (M7.80-M7.90): owner-scoped market-coordinate objects.

Only MARKET coordinates are persisted (canonical UTC nanosecond time and an exact decimal price),
never pixels. Every drawing type has a strict domain schema; JSONB is a container, not permission
to store anything (M7.82).
"""
