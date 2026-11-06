"""Lo que comparten sacar a alguien de un servidor por expulsión y por baneo.

Las dos acciones autorizan igual —el permiso que corresponda más la jerarquía—,
borran la membresía y publican el mismo evento con un `reason` distinto. Vive
acá y no en `app.permissions` porque toca HTTP y el bus, y ese módulo es solo el
modelo.

Expulsar es SCRUM-68 (optativa) y todavía no existe: cuando entre, es un
endpoint que llama a estas dos funciones con `KICK_MEMBERS` y `reason="kicked"`.
"""

import uuid

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app import models, permissions
from app.dependencies import require_permission
from app.events import EventPublisher

#: Los valores que puede tomar el `reason` de community.member.left (D3 del
#: plan del sprint). El baneo y la expulsión reutilizan ese evento en vez de
#: publicar uno nuevo, así `chat` ya corta el acceso sin tocar nada.
REASON_LEFT = "left"
REASON_KICKED = "kicked"
REASON_BANNED = "banned"

MEMBER_LEFT_EVENT = "community.member.left"


def authorize_removal(
    db: Session,
    server: models.Server,
    actor_id: uuid.UUID,
    target_id: uuid.UUID,
    permission: int,
    detail: str,
) -> models.ServerMember:
    """Chequea que `actor` pueda sacar a `target`, y devuelve su membresía.

    El permiso antes que el 404, como en el resto de los endpoints: si no,
    alguien sin permiso puede averiguar quién es miembro por el código de
    respuesta.

    La jerarquía es la regla 4 del ADR-0011: hace falta estar estrictamente por
    encima, empatar no alcanza, y el owner no es blanco válido para nadie. Es el
    CA2 de SCRUM-69.
    """
    require_permission(db, server, actor_id, permission, detail)

    if not permissions.can_act_on(db, server, actor_id, target_id):
        raise HTTPException(
            status_code=403,
            detail="No podés moderar a un miembro con jerarquía igual o superior a la tuya",
        )

    member = (
        db.query(models.ServerMember)
        .filter(
            models.ServerMember.server_id == server.id,
            models.ServerMember.user_id == target_id,
        )
        .first()
    )
    if member is None:
        raise HTTPException(status_code=404, detail="El usuario no es miembro de este servidor")
    return member


def announce_member_left(
    server_id: uuid.UUID,
    user_id: uuid.UUID,
    reason: str,
    correlation_id: str,
    publisher: EventPublisher,
) -> None:
    """Publica community.member.left con su motivo.

    Después del commit, como el resto: un evento de algo que todavía podría
    fallar es peor que uno que llega tarde.
    """
    publisher.publish(
        MEMBER_LEFT_EVENT,
        {"serverId": str(server_id), "userId": str(user_id), "reason": reason},
        correlation_id,
    )
