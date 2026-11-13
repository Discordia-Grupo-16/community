"""Transferencia de propiedad de un servidor (SCRUM-35).

La propiedad no cambia de golpe: el owner propone, el destinatario acepta o
rechaza, y el owner puede cancelar. Las transferencias no se borran al
resolverse, así el owner sabe si se la rechazaron.

Como `moderation`: toca la base, levanta `HTTPException` con el status del
contrato y publica. Ninguna función commitea; commitea el router, y los
eventos se publican después del commit.
"""

import uuid

from fastapi import HTTPException
from sqlalchemy.orm import Session, joinedload

from app import models, permissions
from app.database import utcnow
from app.events import EventPublisher

PENDING = "pending"
ACCEPTED = "accepted"
REJECTED = "rejected"
CANCELLED = "cancelled"

TRANSFERRED_EVENT = "community.server.ownership-transferred"
CHANGED_EVENT = "community.server.ownership-transfer-changed"


def lock_server(db: Session, server_id: uuid.UUID) -> models.Server | None:
    """Lee el servidor con `SELECT ... FOR UPDATE`. None si no existe.

    Toda operación que cambia la propiedad o la membresía arranca por acá, así
    no se cruzan: que se proponga a alguien justo cuando se va, o que expulsen
    al destinatario mientras acepta y quede un owner sin membresía.
    """
    return db.query(models.Server).filter(models.Server.id == server_id).with_for_update().first()


def latest(db: Session, server: models.Server, actor_id: uuid.UUID) -> models.OwnershipTransfer:
    """La transferencia más reciente del servidor. 403 si no es el owner, 404 si nunca hubo."""
    _require_owner(server, actor_id)
    transfer = (
        db.query(models.OwnershipTransfer)
        .filter(models.OwnershipTransfer.server_id == server.id)
        .order_by(models.OwnershipTransfer.created_at.desc())
        .first()
    )
    if transfer is None:
        raise HTTPException(
            status_code=404, detail="Este servidor no tiene transferencias de propiedad"
        )
    return transfer


def propose(
    db: Session, server: models.Server, actor_id: uuid.UUID, to_user_id: uuid.UUID
) -> models.OwnershipTransfer:
    """Crea la pendiente. 403, 422 o 409 según el contrato.

    El orden es el del contrato: quién pide, a quién se propone y recién
    después si ya hay otra pendiente.
    """
    _require_owner(server, actor_id)
    if to_user_id == server.owner_id:
        raise HTTPException(
            status_code=422, detail="No podés transferirte la propiedad a vos mismo"
        )
    if not _is_member(db, server.id, to_user_id):
        raise HTTPException(status_code=422, detail="Esa persona no es miembro del servidor")
    if _pending(db, server.id) is not None:
        raise HTTPException(
            status_code=409, detail="Ya hay una transferencia pendiente en este servidor"
        )

    transfer = models.OwnershipTransfer(
        server_id=server.id,
        from_user_id=server.owner_id,
        to_user_id=to_user_id,
        status=PENDING,
        created_at=utcnow(),
    )
    db.add(transfer)
    db.flush()
    return transfer


def cancel(
    db: Session, server: models.Server, actor_id: uuid.UUID
) -> models.OwnershipTransfer | None:
    """Cancela la pendiente. None si no había: cancelar dos veces no es un error."""
    _require_owner(server, actor_id)
    transfer = _pending(db, server.id)
    if transfer is None:
        return None
    return _resolve(db, transfer, CANCELLED)


def accept(
    db: Session, server: models.Server, actor_id: uuid.UUID
) -> models.OwnershipTransfer | None:
    """Pasa la propiedad al destinatario. None si ya era owner y no había pendiente.

    El owner anterior queda con los roles que tenía: sus permisos de owner
    salían de serlo y no de un rol (ADR-0011), así que los pierde sin tocar
    ninguna asignación. Es el CA1 de SCRUM-35 (Transferir propiedad del
    servidor).
    """
    transfer = _pending(db, server.id)
    if transfer is None:
        if server.owner_id == actor_id:
            # Un reintento después de aceptar: el resultado pedido ya se cumple.
            return None
        raise HTTPException(
            status_code=404, detail="No hay una transferencia pendiente en este servidor"
        )
    if transfer.to_user_id != actor_id:
        raise HTTPException(status_code=403, detail="Esta transferencia no es para vos")

    server.owner_id = actor_id
    return _resolve(db, transfer, ACCEPTED)


def reject(
    db: Session, server: models.Server, actor_id: uuid.UUID
) -> models.OwnershipTransfer | None:
    """Rechaza la pendiente. None si no había una: la propiedad igual no cambia."""
    transfer = _pending(db, server.id)
    if transfer is None:
        return None
    if transfer.to_user_id != actor_id:
        raise HTTPException(status_code=403, detail="Esta transferencia no es para vos")
    return _resolve(db, transfer, REJECTED)


def pending_for(db: Session, user_id: uuid.UUID) -> list[models.OwnershipTransfer]:
    """Las pendientes cuyo destinatario es `user_id`, con el servidor cargado."""
    return (
        db.query(models.OwnershipTransfer)
        .options(joinedload(models.OwnershipTransfer.server))
        .filter(
            models.OwnershipTransfer.to_user_id == user_id,
            models.OwnershipTransfer.status == PENDING,
        )
        .order_by(models.OwnershipTransfer.created_at)
        .all()
    )


def cancel_on_departure(
    db: Session, server_id: uuid.UUID, user_id: uuid.UUID
) -> models.OwnershipTransfer | None:
    """Cancela la pendiente de quien deja el servidor. None si no tenía.

    Corre en la misma transacción que borra la membresía, así nunca queda una
    pendiente hacia alguien que no es miembro (CA2 de SCRUM-35).
    """
    transfer = _pending(db, server_id)
    if transfer is None or transfer.to_user_id != user_id:
        return None
    return _resolve(db, transfer, CANCELLED)


def announce_changed(
    transfer: models.OwnershipTransfer, correlation_id: str, publisher: EventPublisher
) -> None:
    """Publica `community.server.ownership-transfer-changed`.

    Le avisa a los dos involucrados que cambió la pendiente; cada uno relee su
    fuente. No se publica al aceptar (ver `announce_accepted`) ni al borrar el
    servidor.
    """
    publisher.publish(
        CHANGED_EVENT,
        {
            "serverId": str(transfer.server_id),
            "fromUserId": str(transfer.from_user_id),
            "toUserId": str(transfer.to_user_id),
        },
        correlation_id,
    )


def announce_accepted(
    db: Session,
    server: models.Server,
    transfer: models.OwnershipTransfer,
    correlation_id: str,
    publisher: EventPublisher,
) -> None:
    """Publica `community.server.ownership-transferred` y los permisos de los dos.

    Los permisos cambian para ambos: el nuevo owner pasa a tenerlos todos y el
    anterior queda con los de sus roles.
    """
    publisher.publish(
        TRANSFERRED_EVENT,
        {
            "serverId": str(server.id),
            "previousOwnerId": str(transfer.from_user_id),
            "newOwnerId": str(transfer.to_user_id),
        },
        correlation_id,
    )
    publisher.publish(
        permissions.CHANGED_EVENT,
        permissions.changed_event(db, server, [transfer.from_user_id, transfer.to_user_id]),
        correlation_id,
    )


def _require_owner(server: models.Server, actor_id: uuid.UUID) -> None:
    # Solo el owner, aunque otro tenga ADMINISTRATOR: la propiedad no es un permiso.
    if server.owner_id != actor_id:
        raise HTTPException(status_code=403, detail="Solo el owner puede transferir la propiedad")


def _is_member(db: Session, server_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    return (
        db.query(models.ServerMember)
        .filter(
            models.ServerMember.server_id == server_id,
            models.ServerMember.user_id == user_id,
        )
        .first()
        is not None
    )


def _pending(db: Session, server_id: uuid.UUID) -> models.OwnershipTransfer | None:
    return (
        db.query(models.OwnershipTransfer)
        .filter(
            models.OwnershipTransfer.server_id == server_id,
            models.OwnershipTransfer.status == PENDING,
        )
        .first()
    )


def _resolve(
    db: Session, transfer: models.OwnershipTransfer, status: str
) -> models.OwnershipTransfer:
    transfer.status = status
    transfer.resolved_at = utcnow()
    db.flush()
    return transfer
