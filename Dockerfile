FROM node:24-slim@sha256:01d566e8d94d8c619591d78652babfccd3c6992a3dffa9ed5ab39e11cf6c70e9 AS web
WORKDIR /web
COPY web/package*.json ./
RUN npm ci --no-audit --no-fund --ignore-scripts
COPY web/ ./
RUN npm run build

FROM ghcr.io/astral-sh/uv:0.12.17@sha256:10787c682e4184e4f290de1171fd4703dc63de99221f10fe1c99002ce7fa9acc AS uv
FROM python:3.14-slim@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0 AS base
COPY --from=uv /uv /usr/local/bin/uv
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:$PATH"
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-cache
COPY alembic.ini .
COPY migrations migrations
COPY resolve resolve

FROM base AS checks
RUN uv sync --locked --no-cache
COPY tests tests
COPY walkthrough.py .
CMD ["sh", "-ec", "ruff format --check . && ruff check . && mypy && alembic upgrade head && alembic check && pytest -q"]

FROM base AS runtime
COPY --from=web /web/node_modules/@picocss/pico web/node_modules/@picocss/pico
COPY --from=web /web/dist web/dist
USER 10001
CMD ["sh", "-ec", "alembic upgrade head && exec uvicorn resolve.api:create_app --factory --host 0.0.0.0 --port 8000 --no-access-log"]
