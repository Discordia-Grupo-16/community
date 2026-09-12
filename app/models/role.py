import uuid

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.database import Base, utcnow


class Role(Base):
    __tablename__ = "roles"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    server_id = Column(UUID(as_uuid=True), ForeignKey("servers.id"), nullable=False)
    name = Column(String(100), nullable=False)
    is_default = Column(Boolean, default=False)
    permissions = Column(Integer, default=0)
    position = Column(Integer, default=0)
    created_at = Column(DateTime, default=utcnow)

    server = relationship("Server", back_populates="roles")
    member_roles = relationship(
        "MemberRole", back_populates="role", cascade="all, delete-orphan"
    )
