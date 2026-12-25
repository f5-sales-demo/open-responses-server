# syntax=docker/dockerfile:1@sha256:572cebbc2b15e6f84c077742952674889cb63cd5e9b80abdffcbe587b6f19183
FROM python:3.12-slim AS builder

# Some dependencies build from source on ARM.
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc build-essential libffi-dev \
    && rm -rf /var/lib/apt/lists/*
RUN python -m pip install --no-cache-dir uv==0.14.0

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY src/ ./src/
RUN uv sync --locked --no-dev --no-editable --no-managed-python

FROM python:3.12-slim AS runtime
WORKDIR /app

COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /usr/local/bin/uv /usr/local/bin/uvx /usr/local/bin/
COPY --from=builder /app/src /app/src

ARG OPENAI_BASE_URL_INTERNAL=http://localhost:8000
ARG OPENAI_BASE_URL=http://localhost:8080
ARG OPENAI_API_KEY=sk-fakekey
ARG API_ADAPTER_HOST=0.0.0.0
ARG API_ADAPTER_PORT=8080
ARG LOG_LEVEL=INFO
ARG LOG_FILE_PATH=/app/log/api_adapter.log

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    OPENAI_BASE_URL_INTERNAL=${OPENAI_BASE_URL_INTERNAL} \
    OPENAI_BASE_URL=${OPENAI_BASE_URL} \
    OPENAI_API_KEY=${OPENAI_API_KEY} \
    API_ADAPTER_HOST=${API_ADAPTER_HOST} \
    API_ADAPTER_PORT=${API_ADAPTER_PORT} \
    LOG_LEVEL=${LOG_LEVEL} \
    LOG_FILE_PATH=${LOG_FILE_PATH} \
    MCP_SERVERS_CONFIG_PATH=/app/src/open_responses_server/servers_config.docker.json

RUN printf '%s\n' '#!/bin/sh' \
    'exec uvicorn open_responses_server.server_entrypoint:app --host "$API_ADAPTER_HOST" --port "$API_ADAPTER_PORT" "$@"' \
    > /app/entrypoint.sh \
    && chmod +x /app/entrypoint.sh \
    && adduser --disabled-password --gecos "" appuser \
    && install -d -o appuser -g appuser /app/data /app/log
COPY --chown=appuser:appuser test.db /app/data/test.db

USER appuser
RUN --network=none --mount=type=bind,source=test_tools/smoke_container.py,target=/tmp/smoke_container.py \
    python /tmp/smoke_container.py

CMD ["sh", "/app/entrypoint.sh"]
