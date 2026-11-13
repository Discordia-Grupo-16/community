import uuid

from sqlalchemy import Column, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.database import Base, utcnow


class ServerMember(Base):
    __tablename__ = "server_members"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    server_id = Column(
        UUID(as_uuid=True), ForeignKey("servers.id", ondelete="CASCADE"), nullable=False
    )
    user_id = Column(UUID(as_uuid=True), nullable=False)
    joined_at = Column(DateTime, default=utcnow)

    __table_args__ = (UniqueConstraint("server_id", "user_id"),)

    server = relationship("Server", back_populates="members")
    member_roles = relationship(
        "MemberRole", back_populates="member", cascade="all, delete-orphan", passive_deletes=True
    )
