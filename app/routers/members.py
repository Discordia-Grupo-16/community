import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, joinedload

from app import models
from app.database import get_db
from app.dependencies import get_current_user
from app.schemas import RoleOut, ServerMemberOut

router = APIRouter(prefix="/servers/{server_id}/members", tags=["members"])


@router.get("/", response_model=list[ServerMemberOut])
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
    # consultas como miembros tenga el servidor.
    return [
        ServerMemberOut(
            user_id=member.user_id,
            joined_at=member.joined_at,
            roles=sorted(
                (RoleOut.model_validate(mr.role) for mr in member.member_roles),
                key=lambda role: role.position,
            ),
        )
        for member in members
    ]
