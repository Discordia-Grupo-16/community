import uuid

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models
from app.database import get_db
from app.dependencies import get_current_user
from app.rabbitmq import publish
from app.schemas import ServerOut

router = APIRouter(prefix="/servers", tags=["servers"])

ALLOWED_ICON_TYPES = {"image/jpeg", "image/png", "image/gif", "image/webp"}
MAX_ICON_SIZE_BYTES = 8 * 1024 * 1024  # 8 MB


def _validate_icon(icon: UploadFile) -> None:
    if icon.content_type not in ALLOWED_ICON_TYPES:
        raise HTTPException(
            status_code=422,
            detail="Formato de ícono no soportado. Formatos válidos: jpg, png, gif, webp",
        )
    contents = icon.file.read()
    if len(contents) > MAX_ICON_SIZE_BYTES:
        raise HTTPException(
            status_code=422,
            detail="El ícono no puede superar los 8 MB",
        )
    icon.file.seek(0)  # resetear para que pueda leerse de nuevo si se necesita


def _validate_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="El nombre no puede estar vacío")
    if len(name) > 100:
        raise HTTPException(status_code=422, detail="El nombre no puede superar los 100 caracteres")
    return name


@router.post("/", response_model=ServerOut, status_code=status.HTTP_201_CREATED)
def create_server(
    name: str = Form(...),
    description: str | None = Form(None),
    icon: UploadFile | None = File(None),
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
):
    # CA 2: validar nombre
    name = _validate_name(name)

    # CA 3: validar ícono si se envió
    if icon and icon.filename:
        _validate_icon(icon)

    server = models.Server(
        name=name,
        description=description,
        owner_id=current_user,
        # avatar_url: almacenamiento real pendiente (S3/Cloudinary - tarea de infra)
    )
    db.add(server)
    db.flush()

    # CA 1: canal de texto y voz por defecto
    general = models.Channel(server_id=server.id, name="general", type="text", position=0)
    voz = models.Channel(server_id=server.id, name="voz-general", type="voice", position=1)
    db.add_all([general, voz])

    # creador queda como miembro owner
    member = models.ServerMember(server_id=server.id, user_id=current_user)
    db.add(member)

    db.flush()  # genera IDs de canales antes del commit
    general_id, voz_id = general.id, voz.id

    db.commit()
    db.refresh(server)
    publish(
        "community.server.created",
        {"serverId": str(server.id), "name": name, "ownerId": str(current_user)},
        x_correlation_id,
    )
    publish(
        "community.member.joined",
        {"serverId": str(server.id), "userId": str(current_user)},
        x_correlation_id,
    )
    publish(
        "community.channel.created",
        {
            "channelId": str(general_id),
            "serverId": str(server.id),
            "name": "general",
            "type": "text",
        },
        x_correlation_id,
    )
    publish(
        "community.channel.created",
        {
            "channelId": str(voz_id),
            "serverId": str(server.id),
            "name": "voz-general",
            "type": "voice",
        },
        x_correlation_id,
    )
    return server


@router.get("/", response_model=list[ServerOut])
def list_my_servers(
    with_user: uuid.UUID | None = Query(None, alias="withUser"),
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
):
    my_server_ids = select(models.ServerMember.server_id).where(
        models.ServerMember.user_id == current_user
    )
    query = db.query(models.Server).filter(models.Server.id.in_(my_server_ids))

    # SCRUM-26 CA 1: "servidores en común". Una lista vacía y no un 404 si el usuario no
    # existe o no comparte servidores, para no revelar si la cuenta existe.
    if with_user is not None:
        their_server_ids = select(models.ServerMember.server_id).where(
            models.ServerMember.user_id == with_user
        )
        query = query.filter(models.Server.id.in_(their_server_ids))

    return query.all()


@router.get("/{server_id}", response_model=ServerOut)
def get_server(
    server_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
):
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=404, detail="Servidor no encontrado")

    is_member = (
        db.query(models.ServerMember)
        .filter(
            models.ServerMember.server_id == server_id,
            models.ServerMember.user_id == current_user,
        )
        .first()
    )
    if not is_member:
        raise HTTPException(status_code=403, detail="No sos miembro de este servidor")

    return server


@router.delete("/{server_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_server(
    server_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
):
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=404, detail="Servidor no encontrado")
    if server.owner_id != current_user:
        raise HTTPException(status_code=403, detail="Solo el owner puede eliminar el servidor")
    db.delete(server)
    db.commit()


@router.delete("/{server_id}/members/me", status_code=status.HTTP_204_NO_CONTENT)
def leave_server(
    server_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
):
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=404, detail="Servidor no encontrado")

    if server.owner_id == current_user:
        raise HTTPException(
            status_code=400,
            detail="El owner debe transferir la propiedad o eliminar el servidor antes de salir",
        )

    member = (
        db.query(models.ServerMember)
        .filter(
            models.ServerMember.server_id == server_id,
            models.ServerMember.user_id == current_user,
        )
        .first()
    )
    if not member:
        raise HTTPException(status_code=404, detail="No sos miembro de este servidor")

    db.delete(member)
    db.commit()
    publish(
        "community.member.left",
        {"serverId": str(server_id), "userId": str(current_user)},
        x_correlation_id,
    )
