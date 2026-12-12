# syntax=docker/dockerfile:1.7
# Targets: "api" and "worker". Same code; the worker adds the parsing and model libraries.
FROM python:3.12-slim-bookworm AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv
WORKDIR /app

FROM base AS deps
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-project

FROM base AS api
RUN groupadd --system app && useradd --system --gid app --home-dir /app app
COPY --from=deps /opt/venv /opt/venv
COPY alembic.ini ./
COPY alembic ./alembic
COPY app ./app
ENV PATH="/opt/venv/bin:$PATH"
USER app
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --retries=5 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=2).status == 200 else 1)"
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]

# --- worker: parsing libraries and models baked in, so nothing is downloaded at runtime ---
FROM deps AS worker-deps
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --group worker --no-install-project

FROM worker-deps AS models
ARG OCR_LANGUAGES=eng
ARG EMBEDDING_MODEL=BAAI/bge-small-en-v1.5
ENV OCR_LANGUAGES=${OCR_LANGUAGES} EMBEDDING_MODEL=${EMBEDDING_MODEL} PATH="/opt/venv/bin:$PATH"
# Only the files the download needs, so that code changes do not repeat it.
COPY app/__init__.py app/fetch_models.py ./app/
COPY app/core/__init__.py app/core/config.py ./app/core/
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*
RUN python -m app.fetch_models /opt/models

FROM api AS worker
USER root
# Shared libraries used by OpenCV (a Docling dependency) and ONNX Runtime.
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=worker-deps /opt/venv /opt/venv
COPY --from=models /opt/models /opt/models
ARG OCR_LANGUAGES=eng
ENV OCR_LANGUAGES=${OCR_LANGUAGES} \
    DOCLING_ARTIFACTS_PATH=/opt/models/docling \
    TESSDATA_PATH=/opt/models/tessdata \
    EMBEDDING_CACHE_PATH=/opt/models/embeddings \
    HF_HUB_OFFLINE=1
USER app
HEALTHCHECK NONE
CMD ["celery", "-A", "app.workers.main", "worker", "--concurrency", "1"]
