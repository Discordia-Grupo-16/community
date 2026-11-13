import uuid

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, Integer, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.database import Base, utcnow


class Role(Base):
    __tablename__ = "roles"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    server_id = Column(
        UUID(as_uuid=True), ForeignKey("servers.id", ondelete="CASCADE"), nullable=False
    )
    name = Column(String(100), nullable=False)
    is_default = Column(Boolean, default=False)
    permissions = Column(Integer, default=0)
    position = Column(Integer, default=0)
    created_at = Column(DateTime, default=utcnow)

    # Un solo rol por defecto por servidor. Va acá además de en la migración
    # para que una base creada con `create_all` —los tests, y cualquier entorno
    # que no corra Alembic— tenga la misma garantía que una migrada.
    __table_args__ = (
        Index(
            "uq_roles_one_default_per_server",
            "server_id",
            unique=True,
            postgresql_where=text("is_default IS TRUE"),
        ),
    )

    server = relationship("Server", back_populates="roles")
    member_roles = relationship(
        "MemberRole", back_populates="role", cascade="all, delete-orphan", passive_deletes=True
    )
