#!/usr/bin/env bash
# M1.25.2 (Linux/WSL) bootstrap — the scripted form of M1.25.1's steps 2-4
# and 7's dependency install:
#
#   2. create the PostgreSQL secret file (never overwrites an existing one)
#   3. start PostgreSQL via Docker Compose (skipped with --skip-docker, or
#      when Docker isn't installed — a locally installed PostgreSQL that
#      matches .env.example's POSTGRES_* settings works equally well)
#   4. backend deps (`uv sync --locked`) + `alembic upgrade head`
#   7. frontend deps (`pnpm install --frozen-lockfile`)
#
# `create-owner` is deliberately NOT run here: it prompts for a password
# without echo (M1.8.3) and must be typed by a person. The closing hint
# tells you the exact command.
#
# Flags:
#   --skip-docker   don't try `docker compose up -d postgres`
#   --skip-web      don't install frontend dependencies
#   --dry-run       print every step instead of running it (touches nothing)
#
# POSTGRES_PASSWORD_FILE (the same variable Settings reads) overrides where
# the secret lives; default is ./secrets/postgres_password.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SKIP_DOCKER=0
SKIP_WEB=0
DRY_RUN=0

for arg in "$@"; do
    case "$arg" in
        --skip-docker) SKIP_DOCKER=1 ;;
        --skip-web) SKIP_WEB=1 ;;
        --dry-run) DRY_RUN=1 ;;
        -h | --help)
            sed -n '2,25p' "${BASH_SOURCE[0]}"
            exit 0
            ;;
        *)
            echo "Unknown option: $arg (see --help)" >&2
            exit 2
            ;;
    esac
done

run() {
    echo "  \$ $*"
    if [ "$DRY_RUN" -eq 0 ]; then
        "$@"
    fi
}

SECRET_FILE="${POSTGRES_PASSWORD_FILE:-$REPO_ROOT/secrets/postgres_password}"

# `python3` can be a non-working stub (e.g. the Microsoft Store alias under
# Git Bash on Windows) — use the first interpreter that actually runs.
PYTHON=""
for candidate in python3 python; do
    if "$candidate" -c "import sys" >/dev/null 2>&1; then
        PYTHON="$candidate"
        break
    fi
done

echo "==> 1/4 PostgreSQL secret file: $SECRET_FILE"
if [ -f "$SECRET_FILE" ]; then
    echo "  exists — left untouched"
else
    echo "  creating a random 32-byte URL-safe password"
    if [ "$DRY_RUN" -eq 0 ]; then
        [ -n "$PYTHON" ] || { echo "No working python3/python found to generate the secret" >&2; exit 1; }
        mkdir -p "$(dirname "$SECRET_FILE")"
        (umask 077 && "$PYTHON" -c "import secrets, sys; sys.stdout.write(secrets.token_urlsafe(32))" >"$SECRET_FILE")
    fi
fi

echo "==> 2/4 Database"
if [ "$SKIP_DOCKER" -eq 1 ]; then
    echo "  --skip-docker: expecting PostgreSQL to already be running (see .env.example)"
elif command -v docker >/dev/null 2>&1; then
    run docker compose -f "$REPO_ROOT/compose.yaml" up -d postgres
else
    echo "  Docker not found — expecting a locally installed PostgreSQL (see .env.example)"
fi

echo "==> 3/4 Backend"
run uv sync --locked --extra analytics-foundation --directory "$REPO_ROOT/apps/api"
run uv run --directory "$REPO_ROOT/apps/api" alembic upgrade head

if [ "$SKIP_WEB" -eq 1 ]; then
    echo "==> 4/4 Frontend: skipped (--skip-web)"
else
    echo "==> 4/4 Frontend"
    run pnpm --dir "$REPO_ROOT" install --frozen-lockfile
fi

cat <<EOF

Bootstrap complete. Next:
  cd apps/api && uv run trading-platform create-owner --email you@example.com
  scripts/dev.sh        # API + worker + frontend
EOF
