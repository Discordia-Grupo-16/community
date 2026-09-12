"""add_topic_to_channels

Revision ID: d4e8b2f1a3c5
Revises: 7490fe073890
Create Date: 2026-09-08 11:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d4e8b2f1a3c5"
down_revision: Union[str, None] = "7490fe073890"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("channels", sa.Column("topic", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("channels", "topic")
