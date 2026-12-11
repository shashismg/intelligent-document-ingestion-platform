from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import CurrentPrincipal, DbSession, get_settings_dep
from app.core.config import Settings
from app.core.security import create_access_token
from app.schemas.auth import LoginRequest, MeResponse, TokenResponse
from app.services.auth.service import authenticate

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=TokenResponse)
def login(
    body: LoginRequest,
    session: DbSession,
    settings: Annotated[Settings, Depends(get_settings_dep)],
) -> TokenResponse:
    """Exchange email + password for a short-lived access token.

    Local development implementation (ADR-0005). Production should use an OIDC provider.
    """
    principal = authenticate(session, body.email, body.password)
    issued = create_access_token(principal.user_id, settings)
    return TokenResponse(access_token=issued.token, expires_in=issued.expires_in_seconds)


@router.get("/me", response_model=MeResponse)
def me(principal: CurrentPrincipal) -> MeResponse:
    return MeResponse(
        user_id=principal.user_id,
        email=principal.email,
        role=principal.role,
        tenant_id=principal.tenant_id,
        tenant_name=principal.tenant_name,
    )
