FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg curl nodejs npm \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv

COPY pyproject.toml uv.lock README.md ./
COPY package.json package-lock.json ./
RUN uv sync --locked --no-dev && npm ci --omit=dev --no-audit --no-fund

COPY src ./src
COPY presets ./presets
COPY scripts ./scripts

ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8766

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8766/healthz || exit 1

CMD ["uv", "run", "python", "-m", "agenttg.main"]
