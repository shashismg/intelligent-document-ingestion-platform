"""Request dependencies: database session, authenticated principal, role checks."""

from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.config import Settings
from app.core.context import bind_log_context
from app.core.errors import AuthenticationError, PermissionDeniedError
from app.core.security import InvalidTokenError, decode_access_token
from app.db.session import get_db_session
from app.models.enums import UserRole
from app.services.auth.principal import Principal
from app.services.auth.service import resolve_principal

_bearer = HTTPBearer(auto_error=False, description="Access token from POST /auth/login")

DbSession = Annotated[Session, Depends(get_db_session)]


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


async def get_current_principal(
    session: DbSession,
    settings: Annotated[Settings, Depends(get_settings_dep)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    # async so that the log-context binding below is visible to the rest of the request.
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AuthenticationError()
    try:
        user_id = decode_access_token(credentials.credentials, settings)
    except InvalidTokenError as exc:
        raise AuthenticationError("Your session is invalid or has expired.") from exc
    principal = await run_in_threadpool(resolve_principal, session, user_id)
    bind_log_context(tenant_id=principal.tenant_id, user_id=principal.user_id)
    return principal


CurrentPrincipal = Annotated[Principal, Depends(get_current_principal)]


def require_roles(*roles: UserRole) -> Callable[..., Coroutine[Any, Any, Principal]]:
    allowed = frozenset(roles)

    async def checker(principal: CurrentPrincipal) -> Principal:
        if principal.role not in allowed:
            raise PermissionDeniedError()
        return principal

    return checker
