"""FastAPI application factory.

Run with: uvicorn app.main:create_app --factory
"""

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import auth, documents, health, jobs, metrics
from app.api.errors import register_exception_handlers
from app.api.middleware import (
    REQUEST_ID_HEADER,
    BodySizeLimitMiddleware,
    RequestContextMiddleware,
)
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.services.health import DependencyCheck, default_checks
from app.services.ingestion.queue import CeleryJobQueue, JobQueue
from app.services.storage import ObjectStorage, build_storage
from app.services.vector_store import VectorStore, build_vector_store
from app.workers.celery_app import build_celery


def create_app(
    settings: Settings | None = None,
    readiness_checks: list[DependencyCheck] | None = None,
    storage: ObjectStorage | None = None,
    queue: JobQueue | None = None,
    vector_store: VectorStore | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    settings.require_jwt_secret()  # fail fast on a missing/weak signing key
    configure_logging(settings)

    app = FastAPI(
        title="Document Ingestion Platform API",
        version="0.1.0",
        openapi_url=f"{settings.api_prefix}/openapi.json",
        docs_url=f"{settings.api_prefix}/docs",
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.storage = storage or build_storage(settings)
    app.state.queue = queue or CeleryJobQueue(build_celery(settings))
    app.state.vector_store = vector_store or build_vector_store(settings)
    app.state.readiness_checks = (
        readiness_checks
        if readiness_checks is not None
        else [
            *default_checks(),
            DependencyCheck("object_storage", app.state.storage.check),
            DependencyCheck("queue", app.state.queue.check),
            DependencyCheck("vector_store", app.state.vector_store.check),
        ]
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,  # bearer tokens, not cookies
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Authorization", "Content-Type", REQUEST_ID_HEADER],
        expose_headers=[REQUEST_ID_HEADER],
    )
    # Whole-request cap: all files at the per-file limit plus multipart overhead.
    app.add_middleware(
        BodySizeLimitMiddleware,
        max_bytes=settings.max_upload_bytes * settings.max_files_per_upload + 1024 * 1024,
    )
    # Outermost, so every response (including CORS and errors) carries a request ID.
    app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(app)

    api = APIRouter(prefix=settings.api_prefix)
    api.include_router(health.router)
    api.include_router(auth.router)
    api.include_router(documents.router)
    api.include_router(jobs.router)
    api.include_router(metrics.router)
    app.include_router(api)
    return app
