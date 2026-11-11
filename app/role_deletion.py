"""Eliminar un rol de un servidor (SCRUM-64, Eliminar rol).

Como `ownership`: toca la base, levanta `HTTPException` con el status del
contrato y publica aparte. No commitea: commitea el router, y los eventos se
publican después del commit.
"""

import uuid

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app import models, permissions
from app.dependencies import require_permission
from app.events import EventPublisher

ROLE_DELETED_EVENT = "community.role.deleted"


def lock_role(db: Session, server_id: uuid.UUID, role_id: uuid.UUID) -> models.Role | None:
    """El rol del servidor con SELECT ... FOR UPDATE. None si no existe.

    El lock serializa dos eliminaciones del mismo rol: la segunda espera, no
    encuentra la fila y responde 404, así el rol se borra y se anuncia una sola vez.
    """
    return (
        db.query(models.Role)
        .filter(models.Role.id == role_id, models.Role.server_id == server_id)
        .with_for_update()
        .first()
    )


def delete(
    db: Session, server: models.Server, actor_id: uuid.UUID, role_id: uuid.UUID
) -> list[uuid.UUID]:
    """Chequea en el orden del contrato y borra el rol con sus asignaciones, sin commitear.

    Devuelve los user_id que tenían el rol (vacía si no lo tenía nadie).
    403, 404 o 409 con el detail de la spec.

    El permiso va antes que la existencia del rol, para no contarle a quien no
    puede eliminar roles cuáles existen.
    """
    require_permission(
        db, server, actor_id, permissions.MANAGE_ROLES, "No tenés permiso para eliminar roles"
    )

    role = lock_role(db, server.id, role_id)
    if role is None:
        raise HTTPException(status_code=404, detail="Ese rol ya no existe")

    if not permissions.can_assign_role(db, server, actor_id, role):
        raise HTTPException(
            status_code=403,
            detail="No podés eliminar un rol que está a tu altura o por encima en la jerarquía",
        )

    if role.is_default:
        raise HTTPException(
            status_code=409,
            detail="Es el rol por defecto. Elegí otro rol por defecto antes de eliminarlo",
        )

    # Se mira el resultado efectivo: si otro rol le sigue dando ADMINISTRATOR,
    # se elimina. Al owner no le pasa, porque sus permisos no salen de un rol.
    if permissions.member_has(db, server, actor_id, permissions.ADMINISTRATOR):
        without = permissions.effective_if_role_changes(
            db, server, actor_id, role.id, permissions.NONE
        )
        if not permissions.has(without, permissions.ADMINISTRATOR):
            raise HTTPException(
                status_code=409,
                detail="No podés eliminar este rol: es el que te da la administración del servidor",
            )

    affected = members_with_role(db, role.id)
    # La cascada del modelo borra las asignaciones antes que el rol. Ningún otro
    # rol cambia de posición y nadie recibe otro rol en reemplazo.
    db.delete(role)
    db.flush()
    return affected


def announce_deleted(
    db: Session,
    server: models.Server,
    role_id: uuid.UUID,
    affected: list[uuid.UUID],
    correlation_id: str,
    publisher: EventPublisher,
) -> None:
    """Después del commit: permissions-changed si affected no está vacía, y siempre ROLE_DELETED_EVENT.

    El aviso de la eliminación va aunque nadie tuviera el rol: es lo que les
    dice a todos los miembros que ya no está (ADR-0017).
    """
    if affected:
        publisher.publish(
            permissions.CHANGED_EVENT,
            permissions.changed_event(db, server, affected),
            correlation_id,
        )
    publisher.publish(
        ROLE_DELETED_EVENT,
        {"serverId": str(server.id), "roleId": str(role_id)},
        correlation_id,
    )


def members_with_role(db: Session, role_id: uuid.UUID) -> list[uuid.UUID]:
    rows = (
        db.query(models.ServerMember.user_id)
        .join(models.MemberRole, models.MemberRole.member_id == models.ServerMember.id)
        .filter(models.MemberRole.role_id == role_id)
        .all()
    )
    return [row[0] for row in rows]
