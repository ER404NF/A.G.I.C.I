#!/usr/bin/env bash
cd /c/Projects/AGICI/apps/api || exit 1
export PYTHONIOENCODING=utf-8
M=../../scripts/mutation
SRC=src/trading_platform/marketdata
T="tests/unit/marketdata/test_raw_artifacts.py|tests/integration/test_raw_artifacts_postgres.py|tests/integration/test_raw_artifacts_more_postgres.py"
run() { python $M/bc_generic.py "$1" "$2" "$M/$3" > "$M/$4" 2>&1; }
run $SRC/raw_artifacts.py "$T" breaks_raw2_artifacts.json last_raw2_artifacts.txt
run $SRC/repository.py "$T" breaks_raw2_repository.json last_raw2_repository.txt
run $SRC/backfill.py "$T" breaks_raw2_backfill.json last_raw2_backfill.txt
run $SRC/cli.py "$T|tests/integration/test_marketdata_cli_reports_postgres.py" breaks_raw2_cli.json last_raw2_cli.txt
echo done > $M/last_raw2_done.txt
