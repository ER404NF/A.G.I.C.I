#!/usr/bin/env bash
# Break-checks of the 04-10 modules, one after another (one run per file; never in parallel).
cd /c/Projects/AGICI/apps/api || exit 1
export PYTHONIOENCODING=utf-8
M=../../scripts/mutation
SRC=src/trading_platform/marketdata
T="tests/integration/test_manual_import_postgres.py|tests/integration/test_manual_import_serving_postgres.py"
run() { python $M/bc_generic.py "$1" "$2" "$M/$3" > "$M/$4" 2>&1; }
run $SRC/manual_import.py "$T" breaks_manual_import.json last_manual_import.txt
run $SRC/providers/resolver.py "$T|tests/unit/marketdata" breaks_manual_resolver.json last_manual_resolver.txt
run $SRC/query_service.py "$T|tests/integration/test_marketdata_query_postgres.py" breaks_manual_query.json last_manual_query.txt
run $SRC/cli.py "$T" breaks_manual_cli.json last_manual_cli.txt
echo done > $M/last_import_done.txt
