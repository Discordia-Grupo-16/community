import uuid

from fastapi import APIRouter, Depends, Form, Header, HTTPException, status
from sqlalchemy.orm import Session

from app import models, permissions
from app.database import get_db
from app.dependencies import get_current_user
from app.rabbitmq import publish
from app.schemas import RoleOut, RolePermissionsUpdate

router = APIRouter(prefix="/servers/{server_id}/roles", tags=["roles"])


def _get_server_or_404(server_id: uuid.UUID, db: Session):
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=404, detail="Servidor no encontrado")
    return server


def _get_role_or_404(role_id: uuid.UUID, server_id: uuid.UUID, db: Session):
    role = (
        db.query(models.Role)
        .filter(models.Role.id == role_id, models.Role.server_id == server_id)
        .first()
    )
    if not role:
        raise HTTPException(status_code=404, detail="Rol no encontrado")
    return role


def _members_with_role(db: Session, role_id: uuid.UUID) -> list[uuid.UUID]:
    rows = (
        db.query(models.ServerMember.user_id)
        .join(models.MemberRole, models.MemberRole.member_id == models.ServerMember.id)
        .filter(models.MemberRole.role_id == role_id)
        .all()
    )
    return [row[0] for row in rows]


def _require_owner(server, current_user: uuid.UUID):
    # Until a full permission system is in place, only the server owner can manage roles.
    if server.owner_id != current_user:
        raise HTTPException(status_code=403, detail="Solo el owner puede gestionar los roles")


@router.post("/", response_model=RoleOut, status_code=status.HTTP_201_CREATED)
def create_role(
    server_id: uuid.UUID,
    name: str = Form(...),
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
):
    name = name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="El nombre del rol no puede estar vacío")
    if len(name) > 100:
        raise HTTPException(
            status_code=422, detail="El nombre del rol no puede superar los 100 caracteres"
        )

    server = _get_server_or_404(server_id, db)
    _require_owner(server, current_user)

    position = db.query(models.Role).filter(models.Role.server_id == server_id).count()

    role = models.Role(
        server_id=server_id,
        name=name,
        permissions=0,
        position=position,
    )
    db.add(role)
    db.commit()
    db.refresh(role)
    return role


@router.patch("/{role_id}", response_model=RoleOut)
def update_role_permissions(
    server_id: uuid.UUID,
    role_id: uuid.UUID,
    payload: RolePermissionsUpdate,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
):
    """Edita los permisos de un rol (SCRUM-61).

    El cuerpo va en JSON y no como formulario, a diferencia del resto de este
    router: una lista de nombres en `multipart/form-data` es frágil de armar y
    de leer, y el contrato de INF-01 ya usa `application/json` para todo lo que
    no lleva archivos.
    """
    server = _get_server_or_404(server_id, db)

    # CA3: hace falta MANAGE_ROLES. Reemplaza al chequeo de owner, que era el
    # TODO que este endpoint viene a cerrar.
    if not permissions.member_has(db, server, current_user, permissions.MANAGE_ROLES):
        raise HTTPException(
            status_code=403, detail="No tenés permiso para gestionar los roles de este servidor"
        )

    role = _get_role_or_404(role_id, server_id, db)

    try:
        new_permissions = permissions.from_names(payload.permissions)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # CA2: nadie se deja a sí mismo sin administración, que es lo que evita que
    # el servidor quede sin nadie que pueda administrarlo. Se mira el resultado
    # efectivo y no solo este rol: si otro rol suyo le sigue dando
    # ADMINISTRATOR, el cambio es inofensivo y se permite.
    if permissions.has(
        permissions.effective(db, server, current_user), permissions.ADMINISTRATOR
    ):
        resulting = permissions.effective_if_role_changes(
            db, server, current_user, role.id, new_permissions
        )
        if not permissions.has(resulting, permissions.ADMINISTRATOR):
            raise HTTPException(
                status_code=409,
                detail=(
                    "No podés quitarte a vos mismo la administración: el servidor "
                    "quedaría sin nadie que pueda administrarlo"
                ),
            )

    role.permissions = new_permissions
    db.commit()
    db.refresh(role)

    # CA1: los nuevos permisos valen de inmediato para todos los que tienen el
    # rol, así que se les recalcula y se publica el cambio en un solo evento.
    affected = _members_with_role(db, role.id)
    if affected:
        publish(
            permissions.CHANGED_EVENT,
            permissions.changed_event(db, server, affected),
            x_correlation_id,
        )

    return role


@router.get("/", response_model=list[RoleOut])
def list_roles(
    server_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
):
    _get_server_or_404(server_id, db)
    return (
        db.query(models.Role)
        .filter(models.Role.server_id == server_id)
        .order_by(models.Role.position)
        .all()
    )
