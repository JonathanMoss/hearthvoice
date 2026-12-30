# syntax=docker/dockerfile:1

FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HEARTHVOICE_DATA_DIR=/data \
    HEARTHVOICE_ONNX_THREADS=2 \
    HEARTHVOICE_ONNX_ALLOW_SPINNING=false \
    OMP_NUM_THREADS=2 \
    ORT_DISABLE_ALL_ARENA=1

# System dependencies: ffmpeg for MP3 export, espeak-ng for phonemization, curl for healthcheck
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    espeak-ng \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Create non-root runtime user and persistent data directory
RUN groupadd --gid 1000 hearthvoice \
    && useradd --uid 1000 --gid hearthvoice --create-home --shell /bin/sh hearthvoice \
    && mkdir -p /data/audio /data/models /data/previews /data/ephemeral \
    && chown -R hearthvoice:hearthvoice /data

WORKDIR /app

COPY pyproject.toml README.md ./
COPY app ./app

RUN pip install --upgrade pip \
    && pip install ".[kokoro]" \
    && chown -R hearthvoice:hearthvoice /app

# Dedicated containerized test stage (excluded from final runtime image)
FROM base AS test

RUN pip install ".[dev]"
COPY tests ./tests
RUN chown -R hearthvoice:hearthvoice /app/tests

USER hearthvoice

CMD ["pytest", "--cov=app", "--cov-report=term-missing"]

# Lean production runtime stage (default build target)
FROM base AS runtime

USER hearthvoice

EXPOSE 8080

VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8080/api/health || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers"]
