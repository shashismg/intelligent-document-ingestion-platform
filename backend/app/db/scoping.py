"""Tenant scoping for queries.

Every query on tenant-owned data must go through ``scope_to_tenant``. Repositories take
a ``Principal`` (or an explicit tenant ID from a trusted server-side source such as a
job record) and never accept a tenant ID from request input.
"""

import uuid
from typing import Any

from sqlalchemy import Select

from app.db.base import Base


class UnscopedModelError(TypeError):
    """Raised when scoping is requested for a model that has no tenant_id column."""


def scope_to_tenant[T: tuple[Any, ...]](
    stmt: Select[T], model: type[Base], tenant_id: uuid.UUID
) -> Select[T]:
    column = getattr(model, "tenant_id", None)
    if column is None:
        raise UnscopedModelError(f"{model.__name__} is not tenant-scoped")
    if not isinstance(tenant_id, uuid.UUID):  # guard against strings from request input
        raise TypeError("tenant_id must be a UUID from the authenticated principal")
    return stmt.where(column == tenant_id)
