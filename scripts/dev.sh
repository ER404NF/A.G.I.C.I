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
    kill "${API_PID:-}" "${WORKER_PID:-}" "${RUST_WORKER_PID:-}" "${WEB_PID:-}" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo "==> API:      http://127.0.0.1:8000"
(cd "$REPO_ROOT/apps/api" && uv run uvicorn trading_platform.main:create_app --factory --reload) &
API_PID=$!

echo "==> Worker:   (background jobs)"
(cd "$REPO_ROOT/apps/api" && uv run trading-platform worker) &
WORKER_PID=$!

# The Rust worker (ADR-0097, slice 2.7c) owns Coinbase backfills: the Python worker leaves them queued. It is
# built on first use. Without cargo or the binary, everything else still runs and Coinbase backfills wait.
RUST_WORKER="$REPO_ROOT/target/release/agici-worker"
if [ ! -x "$RUST_WORKER" ] && command -v cargo >/dev/null 2>&1; then
    echo "==> Building the Rust worker (first run only)"
    (cd "$REPO_ROOT" && cargo build --release --locked -p agici-worker)
fi
if [ -x "$RUST_WORKER" ]; then
    echo "==> Rust worker: (Coinbase backfills)"
    (cd "$REPO_ROOT" && "$RUST_WORKER") &
    RUST_WORKER_PID=$!
else
    echo "WARNING: Rust worker not available (install Rust, or run: cargo build --release -p agici-worker)." >&2
    echo "         Coinbase backfill jobs will stay queued." >&2
fi

echo "==> Frontend: http://127.0.0.1:5173"
(cd "$REPO_ROOT/apps/web" && pnpm dev) &
WEB_PID=$!

wait
