import uuid

from sqlalchemy import Column, DateTime, ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import UUID

from app.database import Base, utcnow

PENDING = "pending"
REVIEWED = "reviewed"

TARGET_MESSAGE = "message"
TARGET_USER = "user"


class Report(Base):
    """A member's report on a message or a user, for the server's moderators.

    It has no foreign key to memberships or channels on purpose: the report
    outlives the reporter and the reported user leaving, being kicked or banned,
    and the channel being deleted. Only deleting the server removes it.

    For a message, `community` keeps just its id and its channel: the message is
    `chat`'s, which stores its own copy when it consumes `community.report.created`
    (ADR-0020). The author is not stored here.

    The dates carry a time zone, like `ServerMute.muted_until`: the client sends
    `last_reported_at` back as the review's `upTo`, and both have to be the same
    instant.
    """

    __tablename__ = "reports"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    server_id = Column(
        UUID(as_uuid=True), ForeignKey("servers.id", ondelete="CASCADE"), nullable=False
    )
    reporter_id = Column(UUID(as_uuid=True), nullable=False)
    target_type = Column(String(10), nullable=False)
    target_id = Column(UUID(as_uuid=True), nullable=False)
    channel_id = Column(UUID(as_uuid=True), nullable=True)
    reason = Column(String(2000), nullable=False)
    client_report_id = Column(UUID(as_uuid=True), nullable=False)
    status = Column(String(10), nullable=False, default=PENDING)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    reviewed_by = Column(UUID(as_uuid=True), nullable=True)

    __table_args__ = (
        # A reporter cannot have two pending reports on the same thing in a server.
        # Once reviewed, the row leaves the index and they can report it again.
        Index(
            "uq_reports_pending_per_reporter",
            "server_id",
            "reporter_id",
            "target_type",
            "target_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        # A retry of the same submission, even after it was reviewed.
        Index("uq_reports_client_report_id", "reporter_id", "client_report_id", unique=True),
        Index("ix_reports_server_status_created", "server_id", "status", "created_at"),
    )
