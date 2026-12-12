# ADR-0001: Stack and runtime

**Status:** Accepted — 2026-12-11

## Context
Greenfield repository. CLAUDE.md lists defaults: FastAPI, PostgreSQL, Celery + Redis, Qdrant, MinIO, React + TypeScript, Docker Compose. The machine has Python 3.14; the parsing and ONNX libraries we need have the most reliable wheels on 3.12.

## Decision
- Python **3.12**, managed with `uv` (`uv.lock` committed), same version in the Docker image.
- FastAPI + Pydantic v2; SQLAlchemy 2.0 (typed ORM) + Alembic; psycopg 3; PostgreSQL 16.
- Celery + Redis. Tasks get only a `job_id`, so the task layer is a thin adapter over the orchestrator and can be replaced. `acks_late=True`, `worker_prefetch_multiplier=1`, soft/hard time limits.
- Object storage behind `ObjectStorage`: S3 adapter (boto3) used with MinIO in compose and S3 in production; local-filesystem adapter for tests and Docker-less development.
- React + TypeScript + Vite for the portal, with no UI framework.
- Tooling: `ruff` (lint + format), `mypy --strict` on `app/`, `pytest`; `tsc --noEmit` + ESLint for the frontend.

## Consequences
Two processes (API, worker) built from one image with different commands. The full stack needs a container runtime.
