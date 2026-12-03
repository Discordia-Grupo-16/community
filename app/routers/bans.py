import uuid

from fastapi import APIRouter, Depends, Form, Header, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import audit_log, models, moderation, ownership, permissions
from app.database import get_db
from app.dependencies import get_current_user, require_permission
from app.events import EventPublisher, get_event_publisher
from app.schemas import BanOut, DataResponse

router = APIRouter(prefix="/servers/{server_id}/bans", tags=["bans"])

#: Largo máximo del motivo. La columna es `Text`, así que sin este tope una
#: llamada directa a la API guarda cualquier cosa: el corte del front no es una
#: validación, es una comodidad. El contrato ya declaraba `maxLength: 500` y
#: nadie lo cumplía.
MAX_REASON_LENGTH = 500


@router.get("/", response_model=DataResponse[list[BanOut]])
def list_bans(
    server_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
):
    """Lists the bans of the server, newest first (SCRUM-70).

    Asks for BAN_MEMBERS, the same bit as banning and revoking: being a member
    is not enough, because who is banned and why is moderation data. Only
    whoever can revoke a ban gets to see the list.

    No names: the client resolves both `user_id` and `banned_by` with
    `GET /users?ids=` in `identity`.
    """
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=404, detail="Servidor no encontrado")

    require_permission(
        db,
        server,
        current_user,
        permissions.BAN_MEMBERS,
        "No tenés permiso para ver los baneos de este servidor",
    )

    bans = (
        db.query(models.BannedMember)
        .filter(models.BannedMember.server_id == server_id)
        .order_by(models.BannedMember.created_at.desc())
        .all()
    )
    return {"data": bans}


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_ban(
    server_id: uuid.UUID,
    user_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
    publisher: EventPublisher = Depends(get_event_publisher),
):
    """Revokes a ban (SCRUM-70).

    CA1: deleting the row is enough. Accepting an invitation checks this same
    table, so without the row any valid invitation works again. It does NOT
    make them a member: they have to accept an invitation themselves.

    Idempotent, as the PUT on the same resource: it asserts "not banned", so a
    missing ban answers 204 too. The permission goes first, so a 204 or a 403
    never tells someone without BAN_MEMBERS whether the user is banned.

    It takes the server's lock, like banning: two moderators revoking at once
    both get 204, the second one's DELETE matches no rows, and only the one
    that deleted the ban leaves an entry in the audit log. That entry, and
    `community.audit-entry.recorded` after the commit, are the only trace a
    revocation leaves; coming back publishes `community.member.joined` like any
    other join.

    No hierarchy check: the banned user is no longer a member and has no roles
    to compare against.
    """
    server = ownership.lock_server(db, server_id)
    if not server:
        raise HTTPException(status_code=404, detail="Servidor no encontrado")

    require_permission(
        db,
        server,
        current_user,
        permissions.BAN_MEMBERS,
        "No tenés permiso para revocar baneos en este servidor",
    )

    deleted = (
        db.query(models.BannedMember)
        .filter(
            models.BannedMember.server_id == server_id,
            models.BannedMember.user_id == user_id,
        )
        .delete(synchronize_session=False)
    )
    entry = audit_log.record_unban(db, server_id, current_user, user_id) if deleted else None
    db.commit()

    if entry is not None:
        audit_log.announce_recorded(entry, x_correlation_id, publisher)


@router.put("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def ban_member(
    server_id: uuid.UUID,
    user_id: uuid.UUID,
    reason: str | None = Form(default=None),
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
    publisher: EventPublisher = Depends(get_event_publisher),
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

    El baneo que se guarda deja su entrada en el registro de auditoría, con el
    motivo, en la misma transacción. Un baneo repetido no deja otra.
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

    server = ownership.lock_server(db, server_id)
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
    transfer = ownership.cancel_on_departure(db, server_id, user_id)
    entry = audit_log.record_ban(db, server_id, current_user, user_id, reason or None)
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

    moderation.announce_member_left(
        server_id, user_id, moderation.REASON_BANNED, x_correlation_id, publisher
    )
    if transfer is not None:
        ownership.announce_changed(transfer, x_correlation_id, publisher)
    audit_log.announce_recorded(entry, x_correlation_id, publisher)
