"""add_topic_to_channels

Revision ID: d4e8b2f1a3c5
Revises: 7490fe073890
Create Date: 2026-09-08 11:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d4e8b2f1a3c5"
down_revision: str | None = "7490fe073890"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("channels", sa.Column("topic", sa.Text(), nullable=True))
    op.add_column("channels", sa.Column("topic", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("channels", "topic")
    op.drop_column("channels", "topic")
