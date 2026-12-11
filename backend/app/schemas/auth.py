import uuid
from typing import Literal

from pydantic import BaseModel, Field

from app.models.enums import UserRole


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=1024)


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105 (OAuth2 token type, not a secret)
    expires_in: int


class MeResponse(BaseModel):
    user_id: uuid.UUID
    email: str
    role: UserRole
    tenant_id: uuid.UUID
    tenant_name: str
