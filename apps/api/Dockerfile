# syntax=docker/dockerfile:1
# M1.24: one image for the API and the worker (they share every line of code; compose picks the command).
# Build context is the repository root:  docker build -f apps/api/Dockerfile .
# NOT VERIFIED BY A BUILD: Docker is not installed on the development host (OWNER-ACTIONS 4).
# Base images and the uv tag were confirmed to exist in their registries on 2026-11-03.

FROM ghcr.io/astral-sh/uv:0.12.13 AS uv

FROM python:3.13-slim-bookworm AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never
WORKDIR /app/apps/api
# dependencies first: this layer is rebuilt only when the lock file changes
COPY apps/api/pyproject.toml apps/api/uv.lock apps/api/README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-default-groups --extra analytics-foundation --no-install-project
COPY apps/api/alembic.ini ./
COPY apps/api/migrations ./migrations
COPY apps/api/src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-default-groups --extra analytics-foundation

FROM python:3.13-slim-bookworm AS runtime
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /app --shell /usr/sbin/nologin app
WORKDIR /app/apps/api
COPY --from=build --chown=app:app /app/apps/api /app/apps/api
COPY --chown=app:app config /app/config
RUN mkdir -p /app/data && chown app:app /app/data
ENV PATH="/app/apps/api/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DATA_ROOT=/app/data \
    DATA_SOURCE_CONFIG=/app/config/data_sources.yaml
USER app
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=3).status == 200 else 1)"]
CMD ["trading-platform", "api", "--host", "0.0.0.0", "--port", "8000"]
