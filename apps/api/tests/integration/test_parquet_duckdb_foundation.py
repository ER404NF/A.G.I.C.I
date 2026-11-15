"""M1.35: Parquet + DuckDB foundation.

Not market data yet — this is the tiny end-to-end proof that the
storage technology chosen for later historical datasets actually
works: generate synthetic rows, write Parquet, query through DuckDB,
filter, and verify the result exactly. Temp output cleanup is handled
by pytest's ``tmp_path`` fixture (removed after the test session).
"""

from datetime import UTC, datetime, timedelta

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq


def test_parquet_write_then_duckdb_query_roundtrip(tmp_path) -> None:
    base = datetime(2026, 1, 1, tzinfo=UTC)
    timestamps = [base + timedelta(hours=i) for i in range(10)]
    values = [float(i) * 1.5 for i in range(10)]

    table = pa.table({"timestamp": timestamps, "value": values})
    parquet_path = tmp_path / "synthetic.parquet"
    pq.write_table(table, parquet_path)

    assert parquet_path.is_file()

    filter_threshold_time = base + timedelta(hours=5)
    filter_threshold_value = 6.0

    connection = duckdb.connect(database=":memory:")
    try:
        # Without this, DuckDB returns TIMESTAMPTZ values converted to
        # the *host's* local time zone (observed directly while
        # writing this test) rather than UTC — exactly the kind of
        # machine/deployment-dependent surprise M1.16.2 ("store all
        # machine timestamps in UTC") exists to prevent.
        connection.execute("SET TimeZone='UTC'")

        # Bind the threshold as an ISO string, not a tz-aware datetime
        # object: DuckDB's Python binding lazily imports `pytz` to
        # handle tz-aware datetime *parameters*, which isn't installed
        # (and isn't otherwise needed) — a plain string avoids that
        # path entirely and DuckDB parses it as a UTC timestamp itself.
        rows = connection.execute(
            """
            SELECT timestamp, value
            FROM read_parquet(?)
            WHERE value > ? AND timestamp >= ?::TIMESTAMPTZ
            ORDER BY timestamp
            """,
            [str(parquet_path), filter_threshold_value, filter_threshold_time.isoformat()],
        ).fetchall()
    finally:
        connection.close()

    expected = [
        (ts, val)
        for ts, val in zip(timestamps, values, strict=True)
        if val > filter_threshold_value and ts >= filter_threshold_time
    ]
    assert expected  # sanity: the filter must actually narrow the 10 rows
    assert len(expected) < 10

    assert len(rows) == len(expected)
    for (got_ts, got_val), (expected_ts, expected_val) in zip(rows, expected, strict=True):
        assert got_val == expected_val
        # DuckDB returns TIMESTAMPTZ values converted to its session's
        # local time zone (observed: the sandbox's own zone, not UTC) —
        # `.astimezone(UTC)` converts correctly; `.replace(tzinfo=UTC)`
        # would silently mislabel the wall-clock time instead.
        assert got_ts.astimezone(UTC) == expected_ts
