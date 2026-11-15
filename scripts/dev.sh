#!/usr/bin/env bash
# M1.25.2's dev script - starts the API (M1.5.3), the background worker
# (M1.15.5) and the frontend dev server (M1.12) concurrently, killing all
# three together on Ctrl-C. PostgreSQL is NOT started here: run
# `scripts/bootstrap.sh` first (or start your own PostgreSQL matching
# .env.example), then create the owner once with
# `uv run trading-platform create-owner`.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

cleanup() {
    echo "Stopping dev servers..."
    kill "${API_PID:-}" "${WORKER_PID:-}" "${WEB_PID:-}" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo "==> API:      http://127.0.0.1:8000"
(cd "$REPO_ROOT/apps/api" && uv run uvicorn trading_platform.main:create_app --factory --reload) &
API_PID=$!

echo "==> Worker:   (background jobs)"
(cd "$REPO_ROOT/apps/api" && uv run trading-platform worker) &
WORKER_PID=$!

echo "==> Frontend: http://127.0.0.1:5173"
(cd "$REPO_ROOT/apps/web" && pnpm dev) &
WEB_PID=$!

wait
