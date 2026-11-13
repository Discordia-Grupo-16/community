import uuid

from fastapi import APIRouter, Body, Depends, Form, Header, HTTPException, status
from sqlalchemy.orm import Session

from app import models, permissions
from app.database import get_db
from app.dependencies import get_current_user, require_permission
from app.events import EventPublisher, get_event_publisher
from app.schemas import ChannelOut, DataResponse

router = APIRouter(prefix="/servers/{server_id}/channels", tags=["channels"])

VALID_TYPES = {"text", "voice"}


def _get_server_or_404(server_id: uuid.UUID, db: Session):
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=404, detail="Servidor no encontrado")
    return server


def _require_manage(db: Session, server, current_user: uuid.UUID):
    """Gestionar canales pide MANAGE_CHANNELS (ADR-0011).

    Reemplaza al chequeo de owner que traía este router: un servidor puede
    delegar la gestión de canales sin entregar el servidor entero.
    """
    require_permission(
        db,
        server,
        current_user,
        permissions.MANAGE_CHANNELS,
        "No tenés permiso para gestionar los canales de este servidor",
    )


def _require_view(db: Session, server, current_user: uuid.UUID):
    require_permission(
        db,
        server,
        current_user,
        permissions.VIEW_CHANNEL,
        "No tenés permiso para ver los canales de este servidor",
    )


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


@router.get("/", response_model=DataResponse[list[ChannelOut]])
def list_channels(
    server_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
):
    server = _get_server_or_404(server_id, db)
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
    # Paso 5 de SCRUM-61 y corrección 6 del profesor: sin VIEW_CHANNEL los
    # canales no se listan. Es 403 y no una lista vacía porque el usuario sí es
    # miembro: la diferencia entre "este servidor no tiene canales" y "no podés
    # verlos" importa para la pantalla.
    _require_view(db, server, current_user)
    channels = (
        db.query(models.Channel)
        .filter(models.Channel.server_id == server_id)
        .order_by(models.Channel.position)
        .all()
    )
    return {"data": channels}


@router.post("/", response_model=DataResponse[ChannelOut], status_code=status.HTTP_201_CREATED)
def create_channel(
    server_id: uuid.UUID,
    name: str = Form(...),
    type: str = Form("text"),
    category_id: uuid.UUID | None = Form(None),
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
    publisher: EventPublisher = Depends(get_event_publisher),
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
    _require_manage(db, server, current_user)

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

    if category_id is not None:
        category = (
            db.query(models.Category)
            .filter(
                models.Category.id == category_id,
                models.Category.server_id == server_id,
            )
            .first()
        )
        if not category:
            raise HTTPException(status_code=404, detail="Categoría no encontrada")

    channel = models.Channel(
        server_id=server_id,
        name=name,
        type=type,
        position=position,
        category_id=category_id,
    )
    db.add(channel)
    db.commit()
    db.refresh(channel)
    publisher.publish(
        "community.channel.created",
        {
            "channelId": str(channel.id),
            "serverId": str(server_id),
            "name": channel.name,
            "type": channel.type,
        },
        x_correlation_id,
    )
    return {"data": channel}


@router.post("/reorder", status_code=status.HTTP_204_NO_CONTENT)
def reorder_channels(
    server_id: uuid.UUID,
    order: list[uuid.UUID] = Body(...),
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
    publisher: EventPublisher = Depends(get_event_publisher),
):
    server = _get_server_or_404(server_id, db)
    _require_manage(db, server, current_user)

    existing_ids = {
        row[0]
        for row in db.query(models.Channel.id).filter(models.Channel.server_id == server_id).all()
    }
    if any(ch_id not in existing_ids for ch_id in order):
        raise HTTPException(status_code=400, detail="Algún canal no pertenece a este servidor")

    for position, channel_id in enumerate(order):
        db.query(models.Channel).filter(models.Channel.id == channel_id).update(
            {"position": position}
        )
    db.commit()
    publisher.publish(
        "community.channel.updated",
        {"serverId": str(server_id)},
        x_correlation_id,
    )


@router.patch("/{channel_id}", response_model=DataResponse[ChannelOut])
def update_channel(
    channel_id: uuid.UUID,
    server_id: uuid.UUID,
    name: str | None = Form(None),
    topic: str | None = Form(None),
    category_id: str | None = Form(None),
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
    publisher: EventPublisher = Depends(get_event_publisher),
):
    server = _get_server_or_404(server_id, db)
    _require_manage(db, server, current_user)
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

    if category_id is not None:
        if category_id == "":
            channel.category_id = None
        else:
            try:
                cat_uuid = uuid.UUID(category_id)
            except ValueError:
                raise HTTPException(status_code=422, detail="El category_id no es válido")
            category = (
                db.query(models.Category)
                .filter(
                    models.Category.id == cat_uuid,
                    models.Category.server_id == server_id,
                )
                .first()
            )
            if not category:
                raise HTTPException(status_code=404, detail="Categoría no encontrada")
            channel.category_id = cat_uuid

    db.commit()
    db.refresh(channel)
    publisher.publish(
        "community.channel.updated",
        {
            "channelId": str(channel_id),
            "serverId": str(server_id),
            "name": channel.name,
            "type": channel.type,
        },
        x_correlation_id,
    )
    return {"data": channel}


@router.delete("/{channel_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_channel(
    channel_id: uuid.UUID,
    server_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
    publisher: EventPublisher = Depends(get_event_publisher),
):
    server = _get_server_or_404(server_id, db)
    _require_manage(db, server, current_user)
    channel = _get_channel_or_404(channel_id, server_id, db)
    db.delete(channel)
    db.commit()
    publisher.publish(
        "community.channel.deleted",
        {"channelId": str(channel_id), "serverId": str(server_id)},
        x_correlation_id,
    )
