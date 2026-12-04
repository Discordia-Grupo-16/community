import uuid

from sqlalchemy import Column, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.database import Base


class ServerMute(Base):
    """El silencio temporal de un miembro (SCRUM-71).

    Guarda el instante hasta el que dura, no un flag: al vencer no hay nada que
    apagar, lo que cambia es el resultado de comparar con la hora actual. La fila
    no depende de la membresía (N4): quien se va y vuelve sigue silenciado. Las
    filas vencidas no se limpian; la próxima vez que se silencia al miembro se
    pisan.
    """

    __tablename__ = "server_mutes"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    server_id = Column(
        UUID(as_uuid=True), ForeignKey("servers.id", ondelete="CASCADE"), nullable=False
    )
    user_id = Column(UUID(as_uuid=True), nullable=False)
    # A diferencia de las demás columnas de fecha del servicio (naive), esta lleva
    # zona horaria (N1): se compara contra "ahora" en community, en chat y en el
    # cliente, y sin zona el navegador la leería como hora local.
    muted_until = Column(DateTime(timezone=True), nullable=False)
    muted_by = Column(UUID(as_uuid=True), nullable=False)

    __table_args__ = (UniqueConstraint("server_id", "user_id"),)

    server = relationship("Server", back_populates="mutes")
