#!/usr/bin/env bash
cd /c/Projects/AGICI/apps/api || exit 1
export PYTHONIOENCODING=utf-8
M=../../scripts/mutation
SRC=src/trading_platform/marketdata
T="tests/unit/marketdata/test_raw_artifacts.py|tests/integration/test_raw_artifacts_postgres.py"
run() { python $M/bc_generic.py "$1" "$2" "$M/$3" > "$M/$4" 2>&1; }
run $SRC/raw_artifacts.py "$T" breaks_raw_artifacts.json last_raw_artifacts.txt
run $SRC/repository.py "$T" breaks_raw_repository.json last_raw_repository.txt
run $SRC/backfill.py "$T" breaks_raw_backfill.json last_raw_backfill.txt
run $SRC/providers/alpaca_rest.py "tests/unit/marketdata/test_raw_artifacts.py" breaks_raw_adapters.json last_raw_adapters_alpaca.txt
run $SRC/cli.py "$T" breaks_raw_cli.json last_raw_cli.txt
echo done > $M/last_raw_done.txt
