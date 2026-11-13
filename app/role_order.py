"""Reordenar la jerarquía de roles de un servidor (SCRUM-65, Reordenar jerarquía de roles).

Como `role_deletion`: toca la base, levanta `HTTPException` con el status del
contrato y publica aparte. No commitea: commitea el router, y el evento se
publica después del commit.

Ver `docs/adr/0002-reordenar-la-jerarquia-de-roles.md`.
"""

import hashlib
import uuid

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app import models, ownership, permissions
from app.dependencies import require_permission
from app.events import EventPublisher

ROLES_REORDERED_EVENT = "community.server.roles-reordered"

_CHANGED = (
    "La lista de roles cambió mientras la ordenabas. Revisá el orden actual y volvé a intentar"
)


def lock_roles(db: Session, server_id: uuid.UUID) -> list[models.Role]:
    """Los roles del servidor con SELECT ... FOR UPDATE, ordenados por (position, id).

    El desempate por id hace que el orden, y con él el ETag, sea el mismo en
    dos lecturas aunque haya posiciones repetidas de datos viejos.
    """
    return (
        db.query(models.Role)
        .filter(models.Role.server_id == server_id)
        .order_by(models.Role.position, models.Role.id)
        .with_for_update()
        .all()
    )


def order_etag(roles: list[models.Role]) -> str:
    """El ETag fuerte del orden: un hash de los ids en el orden recibido, entre comillas.

    Cambia al reordenar, crear o eliminar un rol; no al editar permisos ni el rol por defecto.
    """
    digest = hashlib.sha256(",".join(str(role.id) for role in roles).encode()).hexdigest()
    return f'"{digest[:32]}"'


def reorder(
    db: Session,
    server: models.Server,
    actor_id: uuid.UUID,
    role_ids: list[uuid.UUID],
    if_match: str | None,
) -> tuple[list[models.Role], bool]:
    """Chequea en el orden del contrato y renumera las posiciones, sin commitear.

    if_match es el header tal como llegó; None si no vino.
    Devuelve los roles en el orden resultante (del más bajo al más alto) y si
    algo cambió. Con el orden ya aplicado, devuelve la lista actual y False.
    403, 412, 422 o 428 con el detail de la spec. Toma lock_server antes de leer.
    """
    require_permission(
        db, server, actor_id, permissions.MANAGE_ROLES, "No tenés permiso para reordenar roles"
    )

    if len(set(role_ids)) != len(role_ids):
        raise HTTPException(status_code=422, detail="La lista de roles tiene repetidos")

    versions = _versions(if_match)
    if not versions:
        raise HTTPException(
            status_code=428, detail="Falta la versión de la lista de roles. Volvé a cargarla"
        )

    # El lock del servidor serializa el reorden con la creación de un rol, que
    # no tiene una fila que bloquear hasta que existe.
    if ownership.lock_server(db, server.id) is None:
        raise HTTPException(status_code=404, detail="Servidor no encontrado")
    current = lock_roles(db, server.id)

    # Antes que el If-Match: el reintento de un guardado que ya se aplicó trae
    # una versión vieja, pero pide el orden que ya hay y tiene que terminar bien.
    if [role.id for role in current] == role_ids:
        return current, False

    if {role.id for role in current} != set(role_ids):
        raise HTTPException(status_code=412, detail=_CHANGED)

    by_id = {role.id: role for role in current}
    wanted = [by_id[role_id] for role_id in role_ids]

    # La jerarquía va antes de la versión: si a quien reordena le movieron su
    # rol más alto, el mensaje que le explica qué pasó es el de la jerarquía.
    if server.owner_id != actor_id:
        _check_hierarchy(db, server, actor_id, current, wanted)

    if order_etag(current) not in versions:
        raise HTTPException(status_code=412, detail=_CHANGED)

    for position, role in enumerate(wanted):
        role.position = position
    db.flush()
    return wanted, True


def announce_reordered(
    server: models.Server, correlation_id: str, publisher: EventPublisher
) -> None:
    """Después del commit, y solo si cambió algo: ROLES_REORDERED_EVENT con { serverId }.

    No va acompañado de permissions-changed: el permiso efectivo es el OR de los
    roles y no depende del orden (ADR-0011).
    """
    publisher.publish(ROLES_REORDERED_EVENT, {"serverId": str(server.id)}, correlation_id)


def _versions(if_match: str | None) -> set[str]:
    """Los ETag que trae If-Match. Vacío si no vino, vino vacío o es `*`.

    `*` en HTTP significa "cualquier versión", y aceptarlo dejaría saltearse la
    detección de cambios. Un ETag débil (`W/"..."`) nunca coincide, porque
    If-Match compara en forma fuerte.
    """
    if if_match is None:
        return set()
    versions = {part.strip() for part in if_match.split(",")} - {""}
    if "*" in versions:
        return set()
    return versions


def _check_hierarchy(
    db: Session,
    server: models.Server,
    actor_id: uuid.UUID,
    current: list[models.Role],
    wanted: list[models.Role],
) -> None:
    """403 si el orden pedido toca la zona fija de quien reordena.

    La zona fija son su rol más alto y los que están por encima, según la base
    en este momento. Con una permutación no se puede saber qué rol "se movió",
    pero sí si la zona fija quedó igual: sus roles tienen que conservar el
    orden entre ellos y seguir ocupando los lugares de arriba.
    """
    highest = permissions.highest_position(db, server, actor_id)
    locked = [role for role in current if (role.position or 0) >= highest]

    if [role for role in wanted if role in locked] != locked:
        raise HTTPException(
            status_code=403,
            detail="No podés mover un rol que está a tu altura o por encima en la jerarquía",
        )
    if locked and set(wanted[-len(locked) :]) != set(locked):
        raise HTTPException(
            status_code=403, detail="No podés subir un rol hasta tu altura o por encima"
        )
