import uuid

from fastapi import APIRouter, Depends, Form, Header, HTTPException, status
from sqlalchemy.orm import Session

from app import models, moderation, permissions
from app.database import get_db
from app.dependencies import get_current_user, require_permission
from app.schemas import BanOut

router = APIRouter(prefix="/servers/{server_id}/bans", tags=["bans"])


@router.get("/", response_model=list[BanOut])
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

    return (
        db.query(models.BannedMember)
        .filter(models.BannedMember.server_id == server_id)
        .order_by(models.BannedMember.created_at.desc())
        .all()
    )


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_ban(
    server_id: uuid.UUID,
    user_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
):
    """Revokes a ban (SCRUM-70).

    CA1: deleting the row is enough. Accepting an invitation checks this same
    table, so without the row any valid invitation works again. It does NOT
    make them a member: they have to accept an invitation themselves.

    Idempotent, as the PUT on the same resource: it asserts "not banned", so a
    missing ban answers 204 too. The permission goes first, so a 204 or a 403
    never tells someone without BAN_MEMBERS whether the user is banned.

    One DELETE statement and not a lookup plus an ORM delete: two moderators
    revoking at once both get 204, and the second one simply matches no rows.

    No hierarchy check: the banned user is no longer a member and has no roles
    to compare against. No event either: nobody would consume it, and coming
    back publishes `community.member.joined` like any other join.
    """
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=404, detail="Servidor no encontrado")

    require_permission(
        db,
        server,
        current_user,
        permissions.BAN_MEMBERS,
        "No tenés permiso para revocar baneos en este servidor",
    )

    db.query(models.BannedMember).filter(
        models.BannedMember.server_id == server_id,
        models.BannedMember.user_id == user_id,
    ).delete(synchronize_session=False)
    db.commit()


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
            reason=(reason or "").strip() or None,
        )
    )
    db.commit()

    moderation.announce_member_left(server_id, user_id, moderation.REASON_BANNED, x_correlation_id)
