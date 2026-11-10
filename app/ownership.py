"""Transferencia de propiedad de un servidor (SCRUM-35).

La propiedad no cambia de golpe: el owner propone, el destinatario acepta o
rechaza, y el owner puede cancelar. Las transferencias no se borran al
resolverse, así el owner sabe si se la rechazaron.

Como `moderation`: toca la base, levanta `HTTPException` con el status del
contrato y publica. Ninguna función commitea; commitea el router, y los
eventos se publican después del commit.
"""

import uuid

from sqlalchemy.orm import Session

from app import models
from app.events import EventPublisher

PENDING = "pending"
ACCEPTED = "accepted"
REJECTED = "rejected"
CANCELLED = "cancelled"

TRANSFERRED_EVENT = "community.server.ownership-transferred"
CHANGED_EVENT = "community.server.ownership-transfer-changed"


def lock_server(db: Session, server_id: uuid.UUID) -> models.Server | None:
    """Lee el servidor con `SELECT ... FOR UPDATE`. None si no existe."""
    raise NotImplementedError


def latest(db: Session, server: models.Server, actor_id: uuid.UUID) -> models.OwnershipTransfer:
    """La transferencia más reciente del servidor. 403 si no es el owner, 404 si nunca hubo."""
    raise NotImplementedError


def propose(
    db: Session, server: models.Server, actor_id: uuid.UUID, to_user_id: uuid.UUID
) -> models.OwnershipTransfer:
    """Crea la pendiente. 403, 422 o 409 según el contrato."""
    raise NotImplementedError


def cancel(
    db: Session, server: models.Server, actor_id: uuid.UUID
) -> models.OwnershipTransfer | None:
    """Cancela la pendiente. None si no había."""
    raise NotImplementedError


def accept(
    db: Session, server: models.Server, actor_id: uuid.UUID
) -> models.OwnershipTransfer | None:
    """Pasa la propiedad al destinatario. None si ya era owner y no había pendiente."""
    raise NotImplementedError


def reject(
    db: Session, server: models.Server, actor_id: uuid.UUID
) -> models.OwnershipTransfer | None:
    """Rechaza la pendiente. None si no había una para quien pide."""
    raise NotImplementedError


def pending_for(db: Session, user_id: uuid.UUID) -> list[models.OwnershipTransfer]:
    """Las pendientes cuyo destinatario es `user_id`, con el servidor cargado."""
    raise NotImplementedError


def cancel_on_departure(
    db: Session, server_id: uuid.UUID, user_id: uuid.UUID
) -> models.OwnershipTransfer | None:
    """Cancela la pendiente de quien deja el servidor. None si no tenía."""
    raise NotImplementedError


def announce_changed(
    transfer: models.OwnershipTransfer, correlation_id: str, publisher: EventPublisher
) -> None:
    """Publica `community.server.ownership-transfer-changed`."""
    raise NotImplementedError


def announce_accepted(
    db: Session,
    server: models.Server,
    transfer: models.OwnershipTransfer,
    correlation_id: str,
    publisher: EventPublisher,
) -> None:
    """Publica `community.server.ownership-transferred` y los permisos de los dos."""
    raise NotImplementedError
