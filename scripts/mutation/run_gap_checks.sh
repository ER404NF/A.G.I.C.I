#!/usr/bin/env bash
# Break-checks of the 04-04 modules, one after another (one run per file; never in parallel).
cd /c/Projects/AGICI/apps/api || exit 1
export PYTHONIOENCODING=utf-8
M=../../scripts/mutation
SRC=src/trading_platform/marketdata
run() { python $M/bc_generic.py "$1" "$2" "$M/$3" > "$M/$4" 2>&1; }
run $SRC/gap_scanner.py "tests/integration/test_gap_repair_postgres.py|tests/unit/marketdata/test_gap_repair_logic.py|tests/integration/test_live_runtime_postgres.py" breaks_gap_scanner.json last_gap_scanner.txt
run $SRC/live_runtime.py "tests/integration/test_live_runtime_postgres.py|tests/integration/test_live_runtime_lifespan.py|tests/unit/marketdata/test_live_wiring.py" breaks_live_runtime_gaps.json last_live_runtime_gaps.txt
run $SRC/repository.py "tests/integration/test_gap_repair_postgres.py|tests/integration/test_gap_repair_command_postgres.py" breaks_repairable_gaps.json last_repairable_gaps.txt
run $SRC/cli.py "tests/integration/test_gap_repair_command_postgres.py|tests/integration/test_marketdata_cli_reports_postgres.py" breaks_cli_repair_gaps.json last_cli_repair_gaps.txt
run $SRC/gap_repair_job.py "tests/integration/test_gap_repair_command_postgres.py|tests/unit/marketdata/test_gap_repair_logic.py" breaks_gap_repair_job.json last_gap_repair_job.txt
echo done > $M/last_gap_checks_done.txt
