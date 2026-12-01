"""add banned words

Revision ID: 91d2b7c4e6f8
Revises: f1a3c5e7b9d2, a7c9e1b3d5f2
Create Date: 2026-12-01 01:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "91d2b7c4e6f8"
down_revision: tuple[str, str] | None = ("f1a3c5e7b9d2", "a7c9e1b3d5f2")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "banned_words",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("server_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("word", sa.String(length=20), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["server_id"], ["servers.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("server_id", "word", name="uq_banned_words_server_word"),
    )


def downgrade() -> None:
    op.drop_table("banned_words")
