#!/usr/bin/env bash
# Break-checks of the 04-06 modules, one after another (one run per file; never in parallel).
cd /c/Projects/AGICI/apps/api || exit 1
export PYTHONIOENCODING=utf-8
M=../../scripts/mutation
SRC=src/trading_platform/marketdata
T_PARSE="tests/unit/marketdata/test_corporate_actions.py|tests/integration/test_corporate_actions_postgres.py"
run() { python $M/bc_generic.py "$1" "$2" "$M/$3" > "$M/$4" 2>&1; }
run $SRC/corporate_actions.py "$T_PARSE" breaks_corporate_actions.json last_corporate_actions.txt
run $SRC/providers/alpaca_corporate_actions.py "tests/unit/marketdata/test_alpaca_corporate_actions_client.py" breaks_alpaca_corporate_actions.json last_alpaca_corporate_actions.txt
run $SRC/corporate_action_fetch.py "tests/integration/test_corporate_actions_postgres.py" breaks_corporate_action_fetch.json last_corporate_action_fetch.txt
run $SRC/adjusted_series.py "tests/unit/marketdata/test_adjusted_series.py|tests/integration/test_corporate_actions_postgres.py" breaks_adjusted_series.json last_adjusted_series.txt
run $SRC/repository.py "tests/integration/test_corporate_actions_postgres.py" breaks_store_corporate_actions.json last_store_corporate_actions.txt
run $SRC/cli.py "tests/integration/test_corporate_actions_postgres.py" breaks_cli_corporate_actions.json last_cli_corporate_actions.txt
echo done > $M/last_ca_checks_done.txt
