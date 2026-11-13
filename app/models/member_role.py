import uuid

from sqlalchemy import Column, ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.database import Base


class MemberRole(Base):
    __tablename__ = "member_roles"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    member_id = Column(
        UUID(as_uuid=True), ForeignKey("server_members.id", ondelete="CASCADE"), nullable=False
    )
    role_id = Column(UUID(as_uuid=True), ForeignKey("roles.id", ondelete="CASCADE"), nullable=False)

    __table_args__ = (UniqueConstraint("member_id", "role_id"),)

    member = relationship("ServerMember", back_populates="member_roles")
    role = relationship("Role", back_populates="member_roles")
