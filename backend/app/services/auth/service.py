"""Authentication use cases: login and resolving a principal from a token subject."""

import logging
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AuthenticationError
from app.core.security import hash_password, needs_rehash, verify_password
from app.models import Tenant, User
from app.models.enums import TenantStatus, UserRole, UserStatus
from app.services.auth.principal import Principal

logger = logging.getLogger(__name__)

INVALID_CREDENTIALS = "Invalid email or password."


def normalize_email(email: str) -> str:
    return email.strip().lower()


def _load_active(session: Session, user: User | None) -> Principal | None:
    if user is None or user.status != UserStatus.ACTIVE:
        return None
    tenant = session.get(Tenant, user.tenant_id)
    if tenant is None or tenant.status != TenantStatus.ACTIVE:
        return None
    return Principal(
        user_id=user.id,
        tenant_id=tenant.id,
        role=UserRole(user.role),
        email=user.email,
        tenant_name=tenant.name,
    )


def authenticate(session: Session, email: str, password: str) -> Principal:
    """Check credentials. All failure cases raise the same error, with equalised timing."""
    user = session.scalar(select(User).where(User.email == normalize_email(email)))
    password_ok = verify_password(password, user.password_hash if user else None)
    principal = _load_active(session, user) if password_ok else None
    if principal is None or user is None:
        logger.info("login failed")  # no email in logs: it is personal data
        raise AuthenticationError(INVALID_CREDENTIALS, code="INVALID_CREDENTIALS")
    if user.password_hash and needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
        session.commit()
    return principal


def resolve_principal(session: Session, user_id: uuid.UUID) -> Principal:
    """Reload the user and tenant for every request; disabled users are rejected at once."""
    principal = _load_active(session, session.get(User, user_id))
    if principal is None:
        raise AuthenticationError()
    return principal
