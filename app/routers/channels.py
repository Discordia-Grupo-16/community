import uuid

from fastapi import APIRouter, Depends, Form, Header, HTTPException, status
from sqlalchemy.orm import Session

from app import models
from app.database import get_db
from app.dependencies import get_current_user
from app.rabbitmq import publish
from app.schemas import ChannelOut

router = APIRouter(prefix="/servers/{server_id}/channels", tags=["channels"])

VALID_TYPES = {"text", "voice"}


def _get_server_or_404(server_id: uuid.UUID, db: Session):
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=404, detail="Servidor no encontrado")
    return server


def _require_owner(server, current_user: uuid.UUID):
    if server.owner_id != current_user:
        raise HTTPException(status_code=403, detail="Solo el owner puede gestionar los canales")


def _get_channel_or_404(channel_id: uuid.UUID, server_id: uuid.UUID, db: Session):
    channel = (
        db.query(models.Channel)
        .filter(
            models.Channel.id == channel_id,
            models.Channel.server_id == server_id,
        )
        .first()
    )
    if not channel:
        raise HTTPException(status_code=404, detail="Canal no encontrado")
    return channel


@router.get("/", response_model=list[ChannelOut])
def list_channels(
    server_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
):
    _get_server_or_404(server_id, db)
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
    return (
        db.query(models.Channel)
        .filter(models.Channel.server_id == server_id)
        .order_by(models.Channel.position)
        .all()
    )


@router.post("/", response_model=ChannelOut, status_code=status.HTTP_201_CREATED)
def create_channel(
    server_id: uuid.UUID,
    name: str = Form(...),
    type: str = Form("text"),
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
):
    name = name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="El nombre del canal no puede estar vacío")
    if len(name) > 100:
        raise HTTPException(
            status_code=422, detail="El nombre del canal no puede superar los 100 caracteres"
        )
    if type not in VALID_TYPES:
        raise HTTPException(status_code=422, detail="El tipo de canal debe ser 'text' o 'voice'")

    server = _get_server_or_404(server_id, db)
    _require_owner(server, current_user)

    duplicate = (
        db.query(models.Channel)
        .filter(
            models.Channel.server_id == server_id,
            models.Channel.name == name,
        )
        .first()
    )
    if duplicate:
        raise HTTPException(
            status_code=409,
            detail="Ya existe un canal con ese nombre en este servidor",
        )

    position = db.query(models.Channel).filter(models.Channel.server_id == server_id).count()

    channel = models.Channel(
        server_id=server_id,
        name=name,
        type=type,
        position=position,
    )
    db.add(channel)
    db.commit()
    db.refresh(channel)
    publish(
        "community.channel.created",
        {
            "channelId": str(channel.id),
            "serverId": str(server_id),
            "name": channel.name,
            "type": channel.type,
        },
        x_correlation_id,
    )
    return channel


@router.patch("/{channel_id}", response_model=ChannelOut)
def update_channel(
    channel_id: uuid.UUID,
    server_id: uuid.UUID,
    name: str | None = Form(None),
    topic: str | None = Form(None),
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
):
    server = _get_server_or_404(server_id, db)
    _require_owner(
        server, current_user
    )  # TODO Until a full permission system is in place, only the server owner can manage roles.
    channel = _get_channel_or_404(channel_id, server_id, db)

    if name is not None:
        name = name.strip()
        if not name:
            raise HTTPException(status_code=422, detail="El nombre del canal no puede estar vacío")
        if len(name) > 100:
            raise HTTPException(
                status_code=422, detail="El nombre del canal no puede superar los 100 caracteres"
            )
        duplicate = (
            db.query(models.Channel)
            .filter(
                models.Channel.server_id == server_id,
                models.Channel.name == name,
                models.Channel.id != channel_id,
            )
            .first()
        )
        if duplicate:
            raise HTTPException(
                status_code=409,
                detail="Ya existe un canal con ese nombre en este servidor",
            )
        channel.name = name

    if topic is not None:
        channel.topic = topic

    db.commit()
    db.refresh(channel)
    publish(
        "community.channel.updated",
        {
            "channelId": str(channel_id),
            "serverId": str(server_id),
            "name": channel.name,
            "type": channel.type,
        },
        x_correlation_id,
    )
    return channel


@router.delete("/{channel_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_channel(
    channel_id: uuid.UUID,
    server_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
):
    server = _get_server_or_404(server_id, db)
    _require_owner(server, current_user)
    channel = _get_channel_or_404(channel_id, server_id, db)
    db.delete(channel)
    db.commit()
    publish(
        "community.channel.deleted",
        {"channelId": str(channel_id), "serverId": str(server_id)},
        x_correlation_id,
    )
