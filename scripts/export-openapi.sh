#!/usr/bin/env bash
# M1.11.1's required generation flow, step 1 (backend half): export the
# current OpenAPI schema via the already-built, already-tested
# `trading-platform export-openapi` CLI command (M1.47/M1.48) — this
# script is just a convenience wrapper, no new logic of its own.
#
# The TS-generation half (`pnpm exec openapi-typescript ...` and the
# combined `pnpm api:generate`) remains unbuilt: it needs `apps/web`
# to exist, which it doesn't yet.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# A relative output path must resolve against the CALLER's original
# working directory, not `apps/api` (where this script cd's next,
# an internal implementation detail the caller shouldn't need to know)
# — found as a real bug by actually running this with a relative path
# and watching it land in apps/api/packages/... instead.
if [ -n "${1:-}" ]; then
    case "$1" in
        /*) OUTPUT="$1" ;;
        *) OUTPUT="$PWD/$1" ;;
    esac
else
    OUTPUT="$REPO_ROOT/packages/contracts/openapi.json"
fi

cd "$REPO_ROOT/apps/api"
uv run trading-platform export-openapi "$OUTPUT"
