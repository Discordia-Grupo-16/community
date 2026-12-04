import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session, joinedload

from app import audit_log, models, moderation, mutes, ownership, permissions
from app.database import get_db
from app.dependencies import get_current_user
from app.events import EventPublisher, get_event_publisher
from app.schemas import DataResponse, RoleOut, ServerMemberOut

router = APIRouter(prefix="/servers/{server_id}/members", tags=["members"])


@router.get("/", response_model=DataResponse[list[ServerMemberOut]])
def list_members(
    server_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
):
    """Lista los miembros del servidor con los roles que tiene cada uno.

    Es lo que hace posible asignar un rol desde una pantalla (SCRUM-62): sin
    esto el cliente conoce los roles del servidor pero no a quién dárselos.

    Alcanza con ser miembro, no se pide MANAGE_ROLES: ver quién está en el
    servidor no es gestionarlo, y es el permiso que ya pide `GET /servers/{id}`
    para lo mismo. Quien quiera *cambiar* un rol choca con MANAGE_ROLES y con
    la jerarquía en los endpoints de asignación.

    No devuelve nombres ni avatares: esos son de `identity`, y el servicio no
    guarda copia de datos que no son suyos. El cliente los resuelve con
    `GET /users?ids=`.
    """
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=404, detail="Servidor no encontrado")

    members = (
        db.query(models.ServerMember)
        .options(joinedload(models.ServerMember.member_roles).joinedload(models.MemberRole.role))
        .filter(models.ServerMember.server_id == server_id)
        .order_by(models.ServerMember.joined_at)
        .all()
    )

    if not any(member.user_id == current_user for member in members):
        raise HTTPException(status_code=403, detail="No sos miembro de este servidor")

    # Los roles se traen en la misma consulta: uno por miembro serían tantas
    # consultas como miembros tenga el servidor. Con los silencios pasa lo mismo:
    # una consulta para toda la lista (SCRUM-71).
    muted_until = mutes.active_until(db, server_id, [member.user_id for member in members])
    return {
        "data": [
            ServerMemberOut(
                user_id=member.user_id,
                joined_at=member.joined_at,
                muted_until=muted_until.get(member.user_id),
                roles=sorted(
                    (RoleOut.model_validate(mr.role) for mr in member.member_roles),
                    key=lambda role: role.position,
                ),
            )
            for member in members
        ]
    }


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def kick_member(
    server_id: uuid.UUID,
    user_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
    publisher: EventPublisher = Depends(get_event_publisher),
):
    """Kicks a member out of the server (SCRUM-68).

    CA1: the member loses the membership and its roles, but is NOT written to
    `banned_members`, so any valid invitation brings them back. That is what
    sets a kick apart from a ban.

    CA2 and CA3 are the shared `authorize_removal` asked with KICK_MEMBERS:
    permission first, then hierarchy, and only then the 404.

    Publishes `community.member.left` with `reason: "kicked"` after the commit
    (D3), the same event as leaving and banning.

    The kick leaves its entry in the audit log in the same transaction, and
    `community.audit-entry.recorded` after the commit.
    """
    server = ownership.lock_server(db, server_id)
    if not server:
        raise HTTPException(status_code=404, detail="Servidor no encontrado")

    member = moderation.authorize_removal(
        db,
        server,
        current_user,
        user_id,
        permissions.KICK_MEMBERS,
        "No tenés permiso para expulsar miembros de este servidor",
    )

    db.delete(member)
    transfer = ownership.cancel_on_departure(db, server_id, user_id)
    entry = audit_log.record_kick(db, server_id, current_user, user_id)
    db.commit()

    moderation.announce_member_left(
        server_id, user_id, moderation.REASON_KICKED, x_correlation_id, publisher
    )
    if transfer is not None:
        ownership.announce_changed(transfer, x_correlation_id, publisher)
    audit_log.announce_recorded(entry, x_correlation_id, publisher)
