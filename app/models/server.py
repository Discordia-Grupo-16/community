import uuid

from sqlalchemy import Boolean, Column, DateTime, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.database import Base, utcnow


class Server(Base):
    __tablename__ = "servers"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(100), nullable=False)
    description = Column(Text, nullable=True)
    owner_id = Column(UUID(as_uuid=True), nullable=False)
    avatar_url = Column(String(500), nullable=True)
    banner_url = Column(String(500), nullable=True)
    is_suspended = Column(Boolean, default=False)
    created_at = Column(DateTime, default=utcnow)

    channels = relationship(
        "Channel", back_populates="server", cascade="all, delete-orphan", passive_deletes=True
    )
    categories = relationship("Category", back_populates="server", cascade="all, delete-orphan")
    members = relationship(
        "ServerMember", back_populates="server", cascade="all, delete-orphan", passive_deletes=True
    )
    roles = relationship(
        "Role", back_populates="server", cascade="all, delete-orphan", passive_deletes=True
    )
    invitations = relationship(
        "Invitation", back_populates="server", cascade="all, delete-orphan", passive_deletes=True
    )
    bans = relationship(
        "BannedMember", back_populates="server", cascade="all, delete-orphan", passive_deletes=True
    )
    mutes = relationship(
        "ServerMute", back_populates="server", cascade="all, delete-orphan", passive_deletes=True
    )
    ownership_transfers = relationship(
        "OwnershipTransfer", back_populates="server", cascade="all, delete-orphan"
    )
