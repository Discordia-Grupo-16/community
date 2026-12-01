"""add_reports

Revision ID: b8d0f2a4c6e9
Revises: a7c9e1b3d5f2
Create Date: 2026-12-01 10:00:00.000000

Reportes de mensajes y usuarios (ADR-0020). Sin FK a membresías ni a canales:
el reporte se conserva aunque quien reporta o el reportado se vayan, y aunque se
borre el canal. Solo lo borra el borrado del servidor.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b8d0f2a4c6e9"
down_revision: str | None = "a7c9e1b3d5f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "reports",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "server_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("servers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("reporter_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("target_type", sa.String(10), nullable=False),
        sa.Column("target_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("channel_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reason", sa.String(2000), nullable=False),
        sa.Column("client_report_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_index(
        "uq_reports_pending_per_reporter",
        "reports",
        ["server_id", "reporter_id", "target_type", "target_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index(
        "uq_reports_client_report_id",
        "reports",
        ["reporter_id", "client_report_id"],
        unique=True,
    )
    op.create_index(
        "ix_reports_server_status_created",
        "reports",
        ["server_id", "status", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_reports_server_status_created", table_name="reports")
    op.drop_index("uq_reports_client_report_id", table_name="reports")
    op.drop_index("uq_reports_pending_per_reporter", table_name="reports")
    op.drop_table("reports")
