"""add_banner_url_to_servers

Revision ID: e5f9c3a2b4d6
Revises: d4e8b2f1a3c5
Create Date: 2026-11-07 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e5f9c3a2b4d6"
down_revision: str | None = "d4e8b2f1a3c5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("servers", sa.Column("banner_url", sa.String(500), nullable=True))


def downgrade() -> None:
    op.drop_column("servers", "banner_url")
