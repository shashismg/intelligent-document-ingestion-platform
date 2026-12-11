import uuid
from dataclasses import dataclass

from app.models.enums import UserRole


@dataclass(frozen=True)
class Principal:
    """The authenticated caller. ``tenant_id`` comes from the database, never the request."""

    user_id: uuid.UUID
    tenant_id: uuid.UUID
    role: UserRole
    email: str
    tenant_name: str

    @property
    def is_tenant_admin(self) -> bool:
        return self.role in (UserRole.TENANT_ADMIN, UserRole.PLATFORM_ADMIN)
