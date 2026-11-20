# syntax=docker/dockerfile:1.7
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
WORKDIR /app

FROM base AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-project

FROM base AS runtime
RUN groupadd --system --gid 10001 app && useradd --system --uid 10001 --gid app --no-create-home app
COPY --from=builder /app/.venv /app/.venv
COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
# Default upload location (STORAGE_LOCAL_PATH); compose and Kubernetes mount a volume here.
RUN mkdir -p /data/uploads && chown 10001:10001 /data/uploads
ENV PATH="/app/.venv/bin:$PATH"
# Hugging Face caches the dataset manifest here; /tmp is the only writable path in Kubernetes.
ENV HF_HOME=/tmp/huggingface HF_HUB_DISABLE_TELEMETRY=1
USER 10001
EXPOSE 8000
# Same image runs the API, Celery worker, Celery beat and the migration Job (see deploy/).
# Client IP is derived in-app from X-Forwarded-For using TRUSTED_PROXY_HOPS, so uvicorn must not rewrite it.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers", "--no-server-header"]
