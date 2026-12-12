"""reasons for the extractor and the embedding model

Revision ID: 0002
Revises: 0001
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("extractor_reason", sa.String(length=600), nullable=True))
    op.add_column("documents", sa.Column("embedding_reason", sa.String(length=600), nullable=True))


def downgrade() -> None:
    op.drop_column("documents", "embedding_reason")
    op.drop_column("documents", "extractor_reason")
