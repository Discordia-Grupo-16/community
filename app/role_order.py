"""Reordenar la jerarquía de roles de un servidor (SCRUM-65, Reordenar jerarquía de roles).

Como `role_deletion`: toca la base, levanta `HTTPException` con el status del
contrato y publica aparte. No commitea: commitea el router, y el evento se
publica después del commit.

Ver `docs/adr/0002-reordenar-la-jerarquia-de-roles.md`.
"""

import uuid

from sqlalchemy.orm import Session

from app import models
from app.events import EventPublisher

ROLES_REORDERED_EVENT = "community.server.roles-reordered"


def lock_roles(db: Session, server_id: uuid.UUID) -> list[models.Role]:
    """Los roles del servidor con SELECT ... FOR UPDATE, ordenados por (position, id)."""
    raise NotImplementedError


def order_etag(roles: list[models.Role]) -> str:
    """El ETag fuerte del orden: un hash de los ids en el orden recibido, entre comillas.

    Cambia al reordenar, crear o eliminar un rol; no al editar permisos ni el rol por defecto.
    """
    raise NotImplementedError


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
    raise NotImplementedError


def announce_reordered(
    server: models.Server, correlation_id: str, publisher: EventPublisher
) -> None:
    """Después del commit, y solo si cambió algo: ROLES_REORDERED_EVENT con { serverId }."""
    raise NotImplementedError
