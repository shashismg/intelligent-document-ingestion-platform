"""FastAPI application factory."""

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import auth, health
from app.api.errors import register_exception_handlers
from app.api.middleware import REQUEST_ID_HEADER, RequestContextMiddleware
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.services.health import DependencyCheck, default_checks


def create_app(
    settings: Settings | None = None,
    readiness_checks: list[DependencyCheck] | None = None,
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
    app.state.readiness_checks = (
        readiness_checks if readiness_checks is not None else default_checks()
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,  # bearer tokens, not cookies
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Authorization", "Content-Type", REQUEST_ID_HEADER],
        expose_headers=[REQUEST_ID_HEADER],
    )
    # Outermost, so every response (including CORS and errors) carries a request ID.
    app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(app)

    api = APIRouter(prefix=settings.api_prefix)
    api.include_router(health.router)
    api.include_router(auth.router)
    app.include_router(api)
    return app


app = create_app()
