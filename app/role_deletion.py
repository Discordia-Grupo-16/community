"""Eliminar un rol de un servidor (SCRUM-64, Eliminar rol).

Como `ownership`: toca la base, levanta `HTTPException` con el status del
contrato y publica aparte. No commitea: commitea el router, y los eventos se
publican después del commit.
"""

import uuid

from sqlalchemy.orm import Session

from app import models
from app.events import EventPublisher

ROLE_DELETED_EVENT = "community.role.deleted"


def lock_role(db: Session, server_id: uuid.UUID, role_id: uuid.UUID) -> models.Role | None:
    """El rol del servidor con SELECT ... FOR UPDATE. None si no existe."""
    raise NotImplementedError


def delete(
    db: Session, server: models.Server, actor_id: uuid.UUID, role_id: uuid.UUID
) -> list[uuid.UUID]:
    """Chequea en el orden del contrato y borra el rol con sus asignaciones, sin commitear.

    Devuelve los user_id que tenían el rol (vacía si no lo tenía nadie).
    403, 404 o 409 con el detail de la spec.
    """
    raise NotImplementedError


def announce_deleted(
    db: Session,
    server: models.Server,
    role_id: uuid.UUID,
    affected: list[uuid.UUID],
    correlation_id: str,
    publisher: EventPublisher,
) -> None:
    """Después del commit: permissions-changed si affected no está vacía, y siempre ROLE_DELETED_EVENT."""
    raise NotImplementedError
