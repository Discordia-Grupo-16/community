"""add_ownership_transfers

Revision ID: e5a9c2d7f4b1
Revises: c3e5f7a9b1d2
Create Date: 2026-11-06 10:00:00.000000

Transferencias de propiedad de un servidor (SCRUM-35). Las resueltas no se
borran, así que la unicidad de la pendiente la da un índice único parcial y
no una restricción sobre `server_id`.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e5a9c2d7f4b1"
down_revision: str | None = "c3e5f7a9b1d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ownership_transfers",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "server_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("servers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("from_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("to_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'rejected', 'cancelled')",
            name="ck_ownership_transfers_status",
        ),
    )
    op.create_index(
        "uq_ownership_transfers_one_pending_per_server",
        "ownership_transfers",
        ["server_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index(
        "ix_ownership_transfers_pending_to_user",
        "ownership_transfers",
        ["to_user_id"],
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index(
        "ix_ownership_transfers_server_created",
        "ownership_transfers",
        ["server_id", sa.text("created_at DESC")],
    )


def downgrade() -> None:
    op.drop_index("ix_ownership_transfers_server_created", table_name="ownership_transfers")
    op.drop_index("ix_ownership_transfers_pending_to_user", table_name="ownership_transfers")
    op.drop_index("uq_ownership_transfers_one_pending_per_server", table_name="ownership_transfers")
    op.drop_table("ownership_transfers")
