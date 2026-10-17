"""Lo que comparten las tres formas de dejar de ser miembro de un servidor.

Irse por voluntad propia, ser expulsado y ser baneado terminan igual: se borra
la membresía y se publica el mismo evento con un `reason` distinto. Vive acá y
no en `app.permissions` porque toca el bus, y ese módulo es solo el modelo.
"""

import uuid

from app.rabbitmq import publish

#: Los valores que puede tomar el `reason` de community.member.left (D3 del
#: plan del sprint). El baneo y la expulsión reutilizan ese evento en vez de
#: publicar uno nuevo, así `chat` ya corta el acceso sin tocar nada.
REASON_LEFT = "left"
REASON_KICKED = "kicked"
REASON_BANNED = "banned"

MEMBER_LEFT_EVENT = "community.member.left"


def announce_member_left(
    server_id: uuid.UUID, user_id: uuid.UUID, reason: str, correlation_id: str
) -> None:
    """Publica community.member.left con su motivo.

    Después del commit, como el resto: un evento de algo que todavía podría
    fallar es peor que uno que llega tarde.
    """
    publish(
        MEMBER_LEFT_EVENT,
        {"serverId": str(server_id), "userId": str(user_id), "reason": reason},
        correlation_id,
    )
