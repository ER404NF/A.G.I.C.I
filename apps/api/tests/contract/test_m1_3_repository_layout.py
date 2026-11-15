"""M1.3 Repository layout — regression guard for the reserved tree.

Source: spec/milestones/M01.md, M1.3 (Repository layout — exact
target). A full manual pass against this tree has found real gaps
repeatedly this session (SECURITY.md, CONTRIBUTING.md, conftest.py,
config/environments/*, docs/architecture/*, scripts/export-openapi.*,
auth.md/jobs.md) — the same pattern already turned into a permanent
test for other repeatedly-rediscovered bugs (see
test_uv_sync_keeps_analytics_extra.py). This does the same for the
tree itself: once a reserved path is confirmed to exist, it should
never silently disappear again (deleted, missed in a rename, etc.)
without a test catching it.

Every path M1.3 names is asserted below (with M2.51's replacements for the M1
placeholder app/auth files). ``observability/request_context.py`` holds the request-context
middleware and the M1.31 header set since the foundation closeout (CLOSEOUT 01-01). See
docs/PROGRESS.md for the live status.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]

# Every path below was confirmed to exist via a real filesystem walk
# at the time this test was written, not transcribed from memory.
_REQUIRED_FILES = [
    # --- root ---
    ".editorconfig",
    ".gitattributes",
    ".gitignore",
    ".python-version",
    ".env.example",
    "README.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "package.json",
    "pnpm-workspace.yaml",
    "pnpm-lock.yaml",
    "compose.yaml",
    "Makefile",
    # --- apps/api ---
    "apps/api/pyproject.toml",
    "apps/api/uv.lock",
    "apps/api/alembic.ini",
    "apps/api/migrations/env.py",
    "apps/api/migrations/script.py.mako",
    "apps/api/src/trading_platform/__init__.py",
    "apps/api/src/trading_platform/main.py",
    "apps/api/src/trading_platform/cli.py",
    "apps/api/src/trading_platform/api/__init__.py",
    "apps/api/src/trading_platform/api/router.py",
    "apps/api/src/trading_platform/api/errors.py",
    "apps/api/src/trading_platform/core/__init__.py",
    "apps/api/src/trading_platform/core/config.py",
    "apps/api/src/trading_platform/core/constants.py",
    "apps/api/src/trading_platform/core/clock.py",
    "apps/api/src/trading_platform/core/ids.py",
    "apps/api/src/trading_platform/observability/request_context.py",
    "apps/api/src/trading_platform/core/logging.py",
    "apps/api/src/trading_platform/core/security.py",
    "apps/api/src/trading_platform/db/__init__.py",
    "apps/api/src/trading_platform/db/base.py",
    "apps/api/src/trading_platform/db/engine.py",
    "apps/api/src/trading_platform/db/session.py",
    "apps/api/src/trading_platform/db/models/__init__.py",
    "apps/api/src/trading_platform/db/models/user.py",
    "apps/api/src/trading_platform/db/models/auth_session.py",
    "apps/api/src/trading_platform/db/models/audit_event.py",
    "apps/api/src/trading_platform/db/models/job.py",
    "apps/api/src/trading_platform/audit/__init__.py",
    "apps/api/src/trading_platform/audit/service.py",
    "apps/api/src/trading_platform/jobs/__init__.py",
    "apps/api/src/trading_platform/jobs/schemas.py",
    "apps/api/src/trading_platform/health/__init__.py",
    "apps/api/src/trading_platform/health/router.py",
    "apps/api/src/trading_platform/health/service.py",
    "apps/api/src/trading_platform/data_sources/__init__.py",
    "apps/api/src/trading_platform/data_sources/registry.py",
    "apps/api/src/trading_platform/data_sources/contracts.py",
    "apps/api/src/trading_platform/data_sources/config_loader.py",
    "apps/api/src/trading_platform/observability/__init__.py",
    "apps/api/src/trading_platform/observability/telemetry.py",
    "apps/api/src/trading_platform/audit/repository.py",
    "apps/api/src/trading_platform/auth/__init__.py",
    "apps/api/src/trading_platform/auth/router.py",
    "apps/api/src/trading_platform/auth/schemas.py",
    "apps/api/src/trading_platform/auth/service.py",
    "apps/api/src/trading_platform/auth/repository.py",
    "apps/api/src/trading_platform/auth/dependencies.py",
    "apps/api/src/trading_platform/api/dependencies.py",
    "apps/api/src/trading_platform/api/system_ws.py",
    "apps/api/src/trading_platform/jobs/queue.py",
    "apps/api/src/trading_platform/jobs/repository.py",
    "apps/api/src/trading_platform/jobs/worker.py",
    "apps/api/src/trading_platform/jobs/router.py",
    "apps/api/src/trading_platform/jobs/handlers/__init__.py",
    "apps/api/src/trading_platform/jobs/handlers/self_test.py",
    "apps/api/tests/conftest.py",
    # --- apps/web ---
    "apps/web/package.json",
    "apps/web/tsconfig.json",
    "apps/web/tsconfig.app.json",
    "apps/web/vite.config.ts",
    "apps/web/vitest.config.ts",
    "apps/web/playwright.config.ts",
    "apps/web/index.html",
    "apps/web/src/main.tsx",
    "apps/web/src/app/error-boundary.tsx",
    "apps/web/src/api/client.ts",
    "apps/web/src/api/schema.d.ts",
    "apps/web/src/api/websocket.ts",
    "apps/web/src/app/app-bootstrap.tsx",
    "apps/web/src/app/create-app.ts",
    "apps/web/src/app/shell/shell-context.tsx",
    "apps/web/src/app/shell/shell-reducer.ts",
    "apps/web/src/app/shell/shell-actions.ts",
    "apps/web/src/app/shell/shell-selectors.ts",
    "apps/web/src/app/shell/shell.types.ts",
    "apps/web/src/router/router.tsx",
    "apps/web/src/router/routes.ts",
    "apps/web/src/router/auth-loader.ts",
    "apps/web/src/router/protected-layout.tsx",
    "apps/web/src/router/public-only-layout.tsx",
    "apps/web/src/router/route-error-boundary.tsx",
    "apps/web/src/pages/login/login-page.tsx",
    "apps/web/src/pages/login/login-form.tsx",
    "apps/web/src/pages/home/home-page.tsx",
    "apps/web/src/pages/home/empty-home.tsx",
    "apps/web/src/pages/home/populated-home.tsx",
    "apps/web/src/pages/news/news-page.tsx",
    "apps/web/src/pages/settings/settings-layout.tsx",
    "apps/web/src/pages/settings/data-sources-settings.tsx",
    "apps/web/src/components/app-shell/app-shell.tsx",
    "apps/web/src/components/app-shell/header/app-header.tsx",
    "apps/web/src/components/ai/ai-launcher.tsx",
    "apps/web/src/components/capability/capability-strip.tsx",
    "apps/web/src/hooks/use-sidebar-mode.ts",
    "apps/web/src/services/session.service.ts",
    "apps/web/src/services/capabilities.service.ts",
    "apps/web/src/styles/tokens.css",
    "apps/web/src/styles/themes.css",
    "docs/ui/shell.md",
    "docs/ui/accessibility.md",
    "docs/ui/design-tokens.md",
    "docs/ui/testing.md",
    "apps/api/src/trading_platform/meta/service.py",
    "apps/api/src/trading_platform/api/routes/meta.py",
    # --- config ---
    "config/data_sources.yaml",
    "config/environments/development.example.env",
    "config/environments/test.example.env",
    "config/environments/production.example.env",
    # --- data ---
    "data/README.md",
    # --- docs ---
    "docs/architecture/M1-foundation.md",
    "docs/architecture/auth.md",
    "docs/architecture/jobs.md",
    "docs/architecture/data-boundaries.md",
    "docs/runbooks/local-start.md",
    "docs/runbooks/database-reset.md",
    "docs/runbooks/migration-failure.md",
    "docs/runbooks/lost-session.md",
    "docs/decisions/ADR-0001-modular-monolith.md",
    "docs/decisions/ADR-0002-postgres-primary-store.md",
    "docs/decisions/ADR-0003-no-redis-in-M1.md",
    "docs/decisions/ADR-0004-cookie-sessions.md",
    "docs/decisions/ADR-0005-openapi-contract.md",
    "docs/decisions/ADR-0006-parquet-duckdb-for-large-local-history.md",
    # --- scripts ---
    "scripts/bootstrap.ps1",
    "scripts/bootstrap.sh",
    "scripts/dev.ps1",
    "scripts/dev.sh",
    "scripts/check.ps1",
    "scripts/check.sh",
    "scripts/export-openapi.ps1",
    "scripts/export-openapi.sh",
    "scripts/reset-local-db.ps1",
    # --- secrets ---
    "secrets/README.md",
    # --- .github ---
    ".github/workflows/backend.yml",
    ".github/workflows/frontend.yml",
    ".github/workflows/integration.yml",
    ".github/dependabot.yml",
    ".github/pull_request_template.md",
]

_REQUIRED_DIRECTORIES = [
    "apps/api/migrations/versions",
    "apps/api/tests/unit",
    "apps/api/tests/integration",
    "apps/api/tests/contract",
    "apps/web/public",
    "apps/web/src/components",
    "apps/web/src/features",
    "apps/web/src/hooks",
    "apps/web/src/lib",
    "apps/web/src/styles",
    "apps/web/src/test",
    "apps/web/e2e",
    "data/raw",
    "data/normalized",
    "data/parquet",
    "data/imports",
]


def test_every_confirmed_reserved_file_still_exists() -> None:
    missing = [path for path in _REQUIRED_FILES if not (REPO_ROOT / path).is_file()]
    assert not missing, f"M1.3-reserved file(s) went missing: {missing}"


def test_every_confirmed_reserved_directory_still_exists() -> None:
    missing = [path for path in _REQUIRED_DIRECTORIES if not (REPO_ROOT / path).is_dir()]
    assert not missing, f"M1.3-reserved directory(ies) went missing: {missing}"
