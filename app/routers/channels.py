import uuid

from fastapi import APIRouter, Depends, Form, HTTPException, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_current_user
from app import models
from app.schemas import ChannelOut

router = APIRouter(prefix="/servers/{server_id}/channels", tags=["channels"])

VALID_TYPES = {"text", "voice"}


def _get_server_or_404(server_id: uuid.UUID, db: Session):
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=404, detail="Server not found")
    return server


def _require_owner(server, current_user: uuid.UUID):
    if server.owner_id != current_user:
        raise HTTPException(status_code=403, detail="Only the server owner can manage channels")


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

    duplicate = db.query(models.Channel).filter(
        models.Channel.server_id == server_id,
        models.Channel.name == name,
    ).first()
    if duplicate:
        raise HTTPException(status_code=409, detail="A channel with that name already exists in this server")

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
