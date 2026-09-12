"""add_permissions_to_roles

Revision ID: 7490fe073890
Revises: 644f87bb4f70
Create Date: 2026-09-06 14:51:27.517693

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "7490fe073890"
down_revision: Union[str, None] = "644f87bb4f70"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("roles", sa.Column("permissions", sa.Integer(), nullable=True))
    op.drop_column("roles", "color")


def downgrade() -> None:
    op.add_column("roles", sa.Column("color", sa.String(7), nullable=True))
    op.drop_column("roles", "permissions")
