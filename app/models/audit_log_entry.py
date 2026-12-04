import uuid

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import UUID

from app.database import Base

# Each action carries exactly its fields: the user it affected (every action but
# role_delete), the role's name (only role_delete), the ban reason (only ban, and
# it may be missing) and the mute's duration and end (only mute, both present).
_FIELDS_PER_ACTION = """
(action IN ('kick', 'ban', 'unban', 'mute', 'unmute', 'role_delete'))
AND ((action = 'role_delete') = (target_user_id IS NULL))
AND ((action = 'role_delete') = (target_role_name IS NOT NULL))
AND (action = 'ban' OR ban_reason IS NULL)
AND ((action = 'mute') = (mute_duration_seconds IS NOT NULL))
AND ((action = 'mute') = (muted_until IS NOT NULL))
"""


class AuditLogEntry(Base):
    """One moderation action in a server's audit log.

    It has no foreign key to memberships or roles on purpose: the entry outlives
    whoever acted and whoever was affected leaving, being kicked or banned, and the
    role being deleted. Only deleting the server removes it. A deleted role is kept
    by the name it had, not by its id: the entry is not linked to any live role.

    `created_at` is set by Postgres with `clock_timestamp()` when the row is
    inserted, not when the transaction began, so the newest-first order follows
    the order in which the actions were written.
    """

    __tablename__ = "audit_log_entries"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    server_id = Column(
        UUID(as_uuid=True), ForeignKey("servers.id", ondelete="CASCADE"), nullable=False
    )
    actor_id = Column(UUID(as_uuid=True), nullable=False)
    action = Column(String(20), nullable=False)
    target_user_id = Column(UUID(as_uuid=True), nullable=True)
    target_role_name = Column(String(100), nullable=True)
    ban_reason = Column(Text, nullable=True)
    mute_duration_seconds = Column(Integer, nullable=True)
    muted_until = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )

    __table_args__ = (
        CheckConstraint(_FIELDS_PER_ACTION, name="ck_audit_log_entries_fields_per_action"),
        Index(
            "ix_audit_log_entries_server_created_id",
            "server_id",
            text("created_at DESC"),
            text("id DESC"),
        ),
    )
