"""add_banner_url_to_servers

Revision ID: e5f9c3a2b4d6
Revises: 88cd5362f849, e5a9c2d7f4b1
Create Date: 2026-11-07 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e5f9c3a2b4d6"
down_revision: tuple[str, ...] | None = ("88cd5362f849", "e5a9c2d7f4b1")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("servers", sa.Column("banner_url", sa.String(500), nullable=True))


def downgrade() -> None:
    op.drop_column("servers", "banner_url")
