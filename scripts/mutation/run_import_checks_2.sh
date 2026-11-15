#!/usr/bin/env bash
cd /c/Projects/AGICI/apps/api || exit 1
export PYTHONIOENCODING=utf-8
M=../../scripts/mutation
SRC=src/trading_platform
T="tests/integration/test_manual_import_postgres.py|tests/integration/test_manual_import_serving_postgres.py|tests/integration/test_manual_import_more_postgres.py"
run() { python $M/bc_generic.py "$1" "$2" "$M/$3" > "$M/$4" 2>&1; }
run $SRC/marketdata/manual_import.py "$T" breaks_manual_import_2.json last_manual_import_2.txt
run $SRC/marketdata/query_service.py "$T|tests/integration/test_marketdata_query_postgres.py" breaks_manual_query_2.json last_manual_query_2.txt
run $SRC/instruments/alpaca_mapping.py "tests/unit/instruments/test_alpaca_mapping.py|tests/integration/test_alpaca_mapping_postgres.py" breaks_alpaca_mapping.json last_alpaca_mapping.txt
run $SRC/marketdata/providers/alpaca_assets.py "tests/unit/marketdata/test_alpaca_assets_client.py" breaks_alpaca_assets_client.json last_alpaca_assets_client.txt
echo done > $M/last_import2_done.txt
