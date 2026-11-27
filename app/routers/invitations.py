import secrets
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Form, Header, HTTPException, status
from sqlalchemy.orm import Session

from app import models, permissions
from app.database import get_db
from app.dependencies import get_current_user
from app.events import EventPublisher, get_event_publisher
from app.schemas import DataResponse, InvitationOut, MemberOut

router = APIRouter(prefix="/servers/{server_id}/invitations", tags=["invitations"])
join_router = APIRouter(prefix="/invites", tags=["invitations"])


def _get_server_or_404(server_id: uuid.UUID, db: Session):
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=404, detail="Servidor no encontrado")
    return server


def _require_invite_permission(db: Session, server, current_user: uuid.UUID):
    # "Generar invitación" la pide un "miembro con permisos para invitar". El
    # owner y los administradores pasan porque tienen todos los bits; el resto,
    # solo si algún rol suyo tiene CREATE_INVITE.
    if not permissions.member_has(db, server, current_user, permissions.CREATE_INVITE):
        raise HTTPException(
            status_code=403,
            detail="No tenés permiso para gestionar las invitaciones de este servidor",
        )


def _generate_unique_code(db: Session) -> str:
    for _ in range(5):
        code = secrets.token_urlsafe(12)[:20]
        if not db.query(models.Invitation).filter(models.Invitation.code == code).first():
            return code
    raise HTTPException(status_code=500, detail="No se pudo generar un código de invitación único")


@router.post("/", response_model=DataResponse[InvitationOut], status_code=status.HTTP_201_CREATED)
def create_invitation(
    server_id: uuid.UUID,
    expires_in_hours: int | None = Form(None),
    max_uses: int | None = Form(None),
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
):
    if expires_in_hours is not None and expires_in_hours <= 0:
        raise HTTPException(status_code=422, detail="expires_in_hours debe ser un número positivo")
    if max_uses is not None and max_uses <= 0:
        raise HTTPException(status_code=422, detail="max_uses debe ser un número positivo")

    server = _get_server_or_404(server_id, db)
    _require_invite_permission(db, server, current_user)

    expires_at = None
    if expires_in_hours:
        expires_at = datetime.now(timezone.utc) + timedelta(hours=expires_in_hours)

    code = _generate_unique_code(db)

    invitation = models.Invitation(
        server_id=server_id,
        code=code,
        created_by=current_user,
        expires_at=expires_at,
        max_uses=max_uses,
        uses=0,
    )
    db.add(invitation)
    db.commit()
    db.refresh(invitation)
    return {"data": invitation}


@router.get("/", response_model=DataResponse[list[InvitationOut]])
def list_invitations(
    server_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
):
    server = _get_server_or_404(server_id, db)
    _require_invite_permission(db, server, current_user)
    invitations = db.query(models.Invitation).filter(models.Invitation.server_id == server_id).all()
    return {"data": invitations}


@router.delete("/{code}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_invitation(
    server_id: uuid.UUID,
    code: str,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
):
    server = _get_server_or_404(server_id, db)
    _require_invite_permission(db, server, current_user)

    invitation = (
        db.query(models.Invitation)
        .filter(
            models.Invitation.code == code,
            models.Invitation.server_id == server_id,
        )
        .first()
    )
    if not invitation:
        raise HTTPException(status_code=404, detail="Invitación no encontrada")

    db.delete(invitation)
    db.commit()


@join_router.post(
    "/{code}/accept", response_model=DataResponse[MemberOut], status_code=status.HTTP_200_OK
)
def join_server(
    code: str,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
    publisher: EventPublisher = Depends(get_event_publisher),
):
    invitation = db.query(models.Invitation).filter(models.Invitation.code == code).first()

    # CA 2: invalid invitation (not found, expired, or max uses reached)
    if not invitation:
        raise HTTPException(status_code=404, detail="Invitación no encontrada o no válida")

    now = datetime.now(timezone.utc)
    if invitation.expires_at and invitation.expires_at.replace(tzinfo=timezone.utc) < now:
        raise HTTPException(status_code=410, detail="La invitación ha expirado")

    if invitation.max_uses is not None and invitation.uses >= invitation.max_uses:
        raise HTTPException(status_code=410, detail="La invitación alcanzó el máximo de usos")

    # CA 4: banned user
    banned = (
        db.query(models.BannedMember)
        .filter(
            models.BannedMember.server_id == invitation.server_id,
            models.BannedMember.user_id == current_user,
        )
        .first()
    )
    if banned:
        raise HTTPException(status_code=403, detail="Estás baneado de este servidor")

    # CA 3: already a member — return existing membership without error
    existing = (
        db.query(models.ServerMember)
        .filter(
            models.ServerMember.server_id == invitation.server_id,
            models.ServerMember.user_id == current_user,
        )
        .first()
    )
    if existing:
        return {"data": existing}

    # CA 1: join server
    member = models.ServerMember(server_id=invitation.server_id, user_id=current_user)
    db.add(member)

    # CA1 de SCRUM-63: el rol por defecto se asigna al entrar. Antes del
    # commit, para que el evento de permisos de más abajo ya lleve el bitmask
    # que le corresponde y no un cero que se corrige en el evento siguiente.
    default = permissions.default_role(db, invitation.server_id)
    if default is not None:
        db.flush()
        db.add(models.MemberRole(member_id=member.id, role_id=default.id))

    invitation.uses += 1
    db.commit()
    db.refresh(member)
    publisher.publish(
        "community.member.joined",
        {"serverId": str(invitation.server_id), "userId": str(current_user)},
        x_correlation_id,
    )
    # Un miembro recién llegado entra sin permisos hasta que exista el rol por
    # defecto (SCRUM-63). Se publica igual: `chat` necesita el bitmask desde el
    # primer momento, y no tenerlo no es lo mismo que tenerlo en cero.
    server = _get_server_or_404(invitation.server_id, db)
    publisher.publish(
        permissions.CHANGED_EVENT,
        permissions.changed_event(db, server, [current_user]),
        x_correlation_id,
    )
    return {"data": member}
