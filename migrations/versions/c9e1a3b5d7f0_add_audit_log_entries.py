"""add_audit_log_entries

Revision ID: c9e1a3b5d7f0
Revises: b8d0f2a4c6e9
Create Date: 2026-12-03 10:00:00.000000

El registro de auditoría de moderación. Sin FK a membresías ni a roles: la
entrada se conserva aunque quien actuó o el afectado se vayan, y aunque se
elimine el rol. Solo la borra el borrado del servidor. No carga entradas de
acciones anteriores.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c9e1a3b5d7f0"
down_revision: str | None = "b8d0f2a4c6e9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FIELDS_PER_ACTION = """
(action IN ('kick', 'ban', 'unban', 'mute', 'unmute', 'role_delete'))
AND ((action = 'role_delete') = (target_user_id IS NULL))
AND ((action = 'role_delete') = (target_role_name IS NOT NULL))
AND (action = 'ban' OR ban_reason IS NULL)
AND ((action = 'mute') = (mute_duration_seconds IS NOT NULL))
AND ((action = 'mute') = (muted_until IS NOT NULL))
"""


def upgrade() -> None:
    op.create_table(
        "audit_log_entries",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "server_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("servers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("actor_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("action", sa.String(20), nullable=False),
        sa.Column("target_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("target_role_name", sa.String(100), nullable=True),
        sa.Column("ban_reason", sa.Text(), nullable=True),
        sa.Column("mute_duration_seconds", sa.Integer(), nullable=True),
        sa.Column("muted_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("clock_timestamp()"),
        ),
        sa.CheckConstraint(_FIELDS_PER_ACTION, name="ck_audit_log_entries_fields_per_action"),
    )
    op.create_index(
        "ix_audit_log_entries_server_created_id",
        "audit_log_entries",
        ["server_id", sa.text("created_at DESC"), sa.text("id DESC")],
    )


def downgrade() -> None:
    op.drop_index("ix_audit_log_entries_server_created_id", table_name="audit_log_entries")
    op.drop_table("audit_log_entries")
