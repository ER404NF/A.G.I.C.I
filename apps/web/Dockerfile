# syntax=docker/dockerfile:1
# M1.24: the web container is the Vite development server (compose profile "web"), not a production host:
# the spec asks for "web (optional profile or dev container)". Recommended local mode is still the
# native dev server (`pnpm dev:web`) for fast reload.
# Build context is the repository root:  docker build -f apps/web/Dockerfile .
# NOT VERIFIED BY A BUILD: Docker is not installed on the development host (OWNER-ACTIONS 4).

FROM node:24-slim
ENV CI=true PNPM_HOME=/pnpm
ENV PATH="${PNPM_HOME}:${PATH}"
# the pinned version of the root package.json "packageManager" field
RUN corepack enable && corepack prepare pnpm@12.10.0 --activate
WORKDIR /app
COPY package.json pnpm-workspace.yaml pnpm-lock.yaml ./
COPY apps/web/package.json ./apps/web/
RUN --mount=type=cache,target=/pnpm/store pnpm install --frozen-lockfile --filter web...
COPY apps/web ./apps/web
RUN chown -R node:node /app
USER node
WORKDIR /app/apps/web
EXPOSE 5173
# --host so the published port reaches the server; API_PROXY_TARGET points /api/v1 at the api service
CMD ["pnpm", "exec", "vite", "--host", "0.0.0.0", "--port", "5173"]
