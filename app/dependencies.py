import uuid
from typing import Annotated

from fastapi import Header, HTTPException, status
from sqlalchemy.orm import Session

from app import permissions
from app.core.error import ProblemException

STAFF_ROLE = "staff"


def get_current_user(x_user_id: str = Header(...)) -> uuid.UUID:
    """
    El API Gateway valida el JWT y propaga el user_id como header.
    Este servicio confía en ese header — la autenticación ocurre en el gateway.
    """
    try:
        return uuid.UUID(x_user_id)
    except ValueError:
        raise HTTPException(status_code=401, detail="Header X-User-Id inválido")


def require_permission(
    db: Session, server, user_id: uuid.UUID, permission: int, detail: str
) -> None:
    """Corta con 403 si el usuario no tiene ese permiso en el servidor.

    Vive acá y no en `app.permissions` para que ese módulo siga siendo solo el
    modelo —sin saber nada de HTTP— y para que los routers no repitan el mismo
    `if` con su propio mensaje.
    """
    if not permissions.member_has(db, server, user_id, permission):
        raise HTTPException(status_code=403, detail=detail)


def require_staff(x_user_role: Annotated[str | None, Header()] = None) -> None:
    """Backoffice endpoints: the gateway forwards the JWT role in X-User-Role."""
    if x_user_role != STAFF_ROLE:
        raise ProblemException(
            status_code=status.HTTP_403_FORBIDDEN,
            title="Acceso denegado",
            detail="Esta acción requiere el rol de staff de la plataforma.",
        )
