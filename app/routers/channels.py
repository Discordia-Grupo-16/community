import uuid

from fastapi import APIRouter, Depends, Form, HTTPException, status
from sqlalchemy.orm import Session

from app import models
from app import models
from app.database import get_db
from app.dependencies import get_current_user
from app.schemas import ChannelOut

router = APIRouter(prefix="/servers/{server_id}/channels", tags=["channels"])
channel_router = APIRouter(prefix="/channels", tags=["channels"])

VALID_TYPES = {"text", "voice"}


def _get_server_or_404(server_id: uuid.UUID, db: Session):
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=404, detail="Server not found")
    return server


def _require_owner(server, current_user: uuid.UUID):
    if server.owner_id != current_user:
        raise HTTPException(status_code=403, detail="Only the server owner can manage channels")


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
        raise HTTPException(status_code=404, detail="Channel not found")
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
        raise HTTPException(status_code=403, detail="You are not a member of this server")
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
):
    name = name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="Channel name cannot be empty")
    if len(name) > 100:
        raise HTTPException(status_code=422, detail="Channel name cannot exceed 100 characters")
    if type not in VALID_TYPES:
        raise HTTPException(status_code=422, detail="Channel type must be 'text' or 'voice'")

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
            detail="A channel with that name already exists in this server",
        )
        raise HTTPException(
            status_code=409,
            detail="A channel with that name already exists in this server",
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
    return channel


@channel_router.patch("/{channel_id}", response_model=ChannelOut)
def update_channel(
    channel_id: uuid.UUID,
    name: str | None = Form(None),
    topic: str | None = Form(None),
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
):
    server = _get_server_or_404(server_id, db)
    _require_owner(
        server, current_user
    )  # TODO Until a full permission system is in place, only the server owner can manage roles.
    channel = _get_channel_or_404(channel_id, server_id, db)

    if name is not None:
        name = name.strip()
        if not name:
            raise HTTPException(status_code=422, detail="Channel name cannot be empty")
        if len(name) > 100:
            raise HTTPException(status_code=422, detail="Channel name cannot exceed 100 characters")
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
                detail="A channel with that name already exists in this server",
            )
            raise HTTPException(
                status_code=409,
                detail="A channel with that name already exists in this server",
            )
        channel.name = name

    if topic is not None:
        channel.topic = topic

    db.commit()
    db.refresh(channel)
    return channel


@channel_router.delete("/{channel_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_channel(
    channel_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
):
    channel = _get_channel_or_404(channel_id, db)
    server = _get_server_or_404(channel.server_id, db)
    _require_owner(server, current_user)
    db.delete(channel)
    db.commit()
