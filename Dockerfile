# syntax=docker/dockerfile:1

# Stage 1: build the React + TypeScript + MapLibre SPA
FROM node:22-slim AS frontend
WORKDIR /app/frontend
RUN corepack enable && corepack prepare pnpm@10 --activate
COPY frontend/package.json frontend/pnpm-lock.yaml frontend/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend/ ./
RUN pnpm run build

# Stage 2: run the standalone FastAPI backend serving the built SPA
FROM python:3.12-slim AS runtime
WORKDIR /app
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev
COPY services/ ./services/
COPY scripts/ ./scripts/
COPY deployment/provenance/reference/places.yaml ./deployment/provenance/reference/places.yaml
COPY --from=frontend /app/frontend/dist ./frontend/dist

ENV VERSO_STATIC_ROOT=/app/frontend/dist
ENV VERSO_DATA_DIR=/data/verso
EXPOSE 4174

CMD ["uv", "run", "--no-sync", "uvicorn", "services.verso.app:app", "--host", "0.0.0.0", "--port", "4174"]
