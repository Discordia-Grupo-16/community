import uuid

from fastapi import APIRouter, Depends, Form, HTTPException, status
from sqlalchemy.orm import Session

from app import models
from app.database import get_db
from app.dependencies import get_current_user
from app.schemas import RoleOut

router = APIRouter(prefix="/servers/{server_id}/roles", tags=["roles"])


def _get_server_or_404(server_id: uuid.UUID, db: Session):
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=404, detail="Servidor no encontrado")
    return server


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
