#!/usr/bin/env bash
cd /c/Projects/AGICI/apps/api || exit 1
export PYTHONIOENCODING=utf-8
M=../../scripts/mutation
SRC=src/trading_platform/marketdata
run() { python $M/bc_generic.py "$1" "$2" "$M/$3" > "$M/$4" 2>&1; }
run $SRC/corporate_actions.py "tests/unit/marketdata/test_corporate_actions.py|tests/unit/marketdata/test_corporate_actions_more.py|tests/integration/test_corporate_actions_postgres.py" breaks_ca_2_parser.json last_ca_2_parser.txt
run $SRC/providers/alpaca_corporate_actions.py "tests/unit/marketdata/test_alpaca_corporate_actions_client.py" breaks_ca_2_client.json last_ca_2_client.txt
run $SRC/corporate_action_fetch.py "tests/integration/test_corporate_actions_postgres.py|tests/integration/test_corporate_actions_more_postgres.py" breaks_ca_2_fetch.json last_ca_2_fetch.txt
run $SRC/adjusted_series.py "tests/unit/marketdata/test_adjusted_series.py|tests/integration/test_corporate_actions_postgres.py|tests/integration/test_corporate_actions_more_postgres.py" breaks_ca_2_adjusted.json last_ca_2_adjusted.txt
run $SRC/repository.py "tests/integration/test_corporate_actions_postgres.py|tests/integration/test_corporate_actions_more_postgres.py" breaks_ca_2_store.json last_ca_2_store.txt
run $SRC/cli.py "tests/integration/test_corporate_actions_postgres.py|tests/integration/test_corporate_actions_more_postgres.py" breaks_ca_2_cli.json last_ca_2_cli.txt
echo done > $M/last_ca2_done.txt
