import uuid

from fastapi import APIRouter, Depends, Form, Header, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models, moderation, permissions
from app.database import get_db
from app.dependencies import get_current_user, require_permission

router = APIRouter(prefix="/servers/{server_id}/bans", tags=["bans"])

#: Largo máximo del motivo. La columna es `Text`, así que sin este tope una
#: llamada directa a la API guarda cualquier cosa: el corte del front no es una
#: validación, es una comodidad. El contrato ya declaraba `maxLength: 500` y
#: nadie lo cumplía.
MAX_REASON_LENGTH = 500


@router.put("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def ban_member(
    server_id: uuid.UUID,
    user_id: uuid.UUID,
    reason: str | None = Form(default=None),
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
):
    """Banea a un miembro del servidor (SCRUM-69).

    El CA1 tiene dos mitades: el miembro pierde el acceso —se le borra la
    membresía, y con ella sus roles— y no puede volver por ninguna invitación,
    que es lo que ya chequea el endpoint de aceptar una invitación contra esta
    misma tabla.

    Publica `community.member.left` con `reason: banned` en vez de un evento
    nuevo (D3 del plan): `chat` ya corta el acceso con ese evento, así que no
    hace falta tocar Go.

    Idempotente: banear a alguien que ya está baneado deja el mismo estado y
    responde igual. El chequeo va antes de la jerarquía porque responde "¿el
    estado que se pide ya es el actual?", y para eso alcanza con tener el
    permiso.
    """
    # El 422 va antes que todo lo demás, como en `create_role`: es validación de
    # entrada pura, no depende del estado del servidor, así que no puede filtrar
    # nada y falla rápido.
    reason = (reason or "").strip()
    if len(reason) > MAX_REASON_LENGTH:
        raise HTTPException(
            status_code=422,
            detail=f"El motivo no puede superar los {MAX_REASON_LENGTH} caracteres",
        )

    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=404, detail="Servidor no encontrado")

    detail = "No tenés permiso para banear miembros de este servidor"
    already = (
        db.query(models.BannedMember)
        .filter(
            models.BannedMember.server_id == server_id,
            models.BannedMember.user_id == user_id,
        )
        .first()
    )
    if already:
        require_permission(db, server, current_user, permissions.BAN_MEMBERS, detail)
        return

    member = moderation.authorize_removal(
        db, server, current_user, user_id, permissions.BAN_MEMBERS, detail
    )

    db.delete(member)
    db.add(
        models.BannedMember(
            server_id=server_id,
            user_id=user_id,
            banned_by=current_user,
            reason=reason or None,
        )
    )
    try:
        db.commit()
    except IntegrityError:
        # Dos baneos simultáneos del mismo miembro: los dos pasaron el chequeo de
        # "ya está baneado" con None y el segundo choca con la constraint
        # `(server_id, user_id)`. El rollback deshace también el borrado de la
        # membresía, pero el estado final es el correcto igual: la request que
        # ganó ya la borró, ya registró el baneo y ya anunció el evento. Por eso
        # acá se responde 204 y no se vuelve a anunciar: es la misma idempotencia
        # que promete el contrato, no un parche.
        db.rollback()
        return

    moderation.announce_member_left(server_id, user_id, moderation.REASON_BANNED, x_correlation_id)
