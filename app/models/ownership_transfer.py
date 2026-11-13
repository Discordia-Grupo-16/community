import uuid

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.database import Base, utcnow


class OwnershipTransfer(Base):
    """Una transferencia de propiedad de un servidor (SCRUM-35).

    No se borra al resolverse: queda con su `status`, para que el owner pueda
    distinguir un rechazo de una cancelación. Se borra solo con el servidor.
    """

    __tablename__ = "ownership_transfers"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    server_id = Column(
        UUID(as_uuid=True), ForeignKey("servers.id", ondelete="CASCADE"), nullable=False
    )
    from_user_id = Column(UUID(as_uuid=True), nullable=False)
    to_user_id = Column(UUID(as_uuid=True), nullable=False)
    status = Column(String(16), nullable=False, default="pending")
    created_at = Column(DateTime, default=utcnow, nullable=False)
    resolved_at = Column(DateTime, nullable=True)

    # Van acá además de en la migración para que una base creada con
    # `create_all` —los tests— tenga las mismas garantías que una migrada.
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'accepted', 'rejected', 'cancelled')",
            name="ck_ownership_transfers_status",
        ),
        # Una sola pendiente por servidor, aunque dos propuestas lleguen a la vez.
        Index(
            "uq_ownership_transfers_one_pending_per_server",
            "server_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        Index(
            "ix_ownership_transfers_pending_to_user",
            "to_user_id",
            postgresql_where=text("status = 'pending'"),
        ),
        Index("ix_ownership_transfers_server_created", "server_id", text("created_at DESC")),
    )

    server = relationship("Server", back_populates="ownership_transfers")
