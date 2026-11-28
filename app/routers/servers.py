import asyncio
import logging
import time
import uuid

import cloudinary.uploader
from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models, moderation, mutes, ownership, permissions
from app.database import get_db
from app.dependencies import get_current_user, require_permission
from app.events import EventPublisher, get_event_publisher
from app.schemas import DataResponse, ServerOut

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/servers", tags=["servers"])

ALLOWED_ICON_TYPES = {"image/jpeg", "image/png", "image/gif", "image/webp"}
MAX_ICON_SIZE_BYTES = 8 * 1024 * 1024  # 8 MB


def _validate_icon(icon: UploadFile) -> bytes:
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
    return contents


async def _upload_image(content: bytes, public_id: str) -> str:
    try:
        result = await asyncio.wait_for(
            asyncio.to_thread(
                cloudinary.uploader.upload,
                content,
                public_id=public_id,
                overwrite=True,
                invalidate=True,
                allowed_formats=["jpg", "jpeg", "png", "gif", "webp"],
            ),
            timeout=15.0,
        )
        return f"{result.get('secure_url')}?t={int(time.time())}"
    except TimeoutError:
        raise HTTPException(status_code=504, detail="La subida de la imagen tardó demasiado.")
    except Exception:
        logger.exception("Error uploading image to Cloudinary (public_id=%s)", public_id)
        raise HTTPException(status_code=503, detail="Error al subir la imagen a la nube.")


def _visible(db: Session, server, current_user: uuid.UUID) -> ServerOut:
    """Arma la respuesta para quien la pide: sus permisos y lo que puede ver.

    Se construye el modelo de salida antes de vaciar la lista: `channels` es
    una relación con `delete-orphan`, así que asignarle [] al objeto del ORM
    borraría los canales de la base en el próximo flush.

    Los permisos del CP2 son por servidor y no por canal (los por canal son
    SCRUM-66, optativa del CP3): o se ven todos o no se ve ninguno.

    Se calculan una sola vez y se usan para las dos cosas: decirle al cliente
    qué puede hacer y decidir si los canales viajan.
    """
    effective = permissions.effective(db, server, current_user)

    out = ServerOut.model_validate(server)
    out.my_permissions = effective
    if not permissions.has(effective, permissions.VIEW_CHANNEL):
        out.channels = []
    return out


def _validate_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="El nombre no puede estar vacío")
    if len(name) > 100:
        raise HTTPException(status_code=422, detail="El nombre no puede superar los 100 caracteres")
    return name


@router.post("/", response_model=DataResponse[ServerOut], status_code=status.HTTP_201_CREATED)
async def create_server(
    name: str = Form(...),
    description: str | None = Form(None),
    icon: UploadFile | None = File(None),
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
    publisher: EventPublisher = Depends(get_event_publisher),
):
    # CA 2: validar nombre
    name = _validate_name(name)

    # CA 3: validar ícono si se envió
    avatar_url = None
    if icon and icon.filename:
        content = _validate_icon(icon)
        avatar_url = await _upload_image(content, f"discordia/servers/{str(uuid.uuid4())}/icon")

    server = models.Server(
        name=name,
        description=description,
        owner_id=current_user,
        avatar_url=avatar_url,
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

    # CA1 de SCRUM-63: el servidor nace con un rol por defecto, así que
    # cualquiera que entre tiene acceso base sin que nadie le asigne nada. Sin
    # esto, un miembro nuevo no ve ningún canal ni puede escribir hasta que el
    # dueño cree un rol, le dé permisos y lo marque.
    #
    # Va en la posición 0, la más baja: los roles que se creen después quedan
    # por encima, que es lo que la jerarquía espera del rol de todos.
    everyone = models.Role(
        server_id=server.id,
        name=permissions.DEFAULT_ROLE_NAME,
        permissions=permissions.DEFAULT_ROLE_PERMISSIONS,
        position=0,
        is_default=True,
    )
    db.add(everyone)
    db.flush()
    # También al creador: el owner tiene todos los permisos sin depender de
    # ningún rol, pero si no lo tuviera el nombre del rol sería mentira.
    db.add(models.MemberRole(member_id=member.id, role_id=everyone.id))

    db.commit()
    db.refresh(server)
    publisher.publish(
        "community.server.created",
        {"serverId": str(server.id), "name": name, "ownerId": str(current_user)},
        x_correlation_id,
    )
    publisher.publish(
        "community.member.joined",
        {"serverId": str(server.id), "userId": str(current_user)},
        x_correlation_id,
    )
    publisher.publish(
        "community.channel.created",
        {
            "channelId": str(general_id),
            "serverId": str(server.id),
            "name": "general",
            "type": "text",
        },
        x_correlation_id,
    )
    publisher.publish(
        "community.channel.created",
        {
            "channelId": str(voz_id),
            "serverId": str(server.id),
            "name": "voz-general",
            "type": "voice",
        },
        x_correlation_id,
    )
    # Después de member.joined: primero existe la membresía y después se le
    # fijan los permisos. El owner los tiene todos sin depender de ningún rol,
    # así que `chat` ya lo sabe sin tener que conocer esa regla.
    publisher.publish(
        permissions.CHANGED_EVENT,
        permissions.changed_event(db, server, [current_user]),
        x_correlation_id,
    )
    # Por el mismo camino que el resto: el creador es el owner, así que la
    # respuesta ya le dice que puede todo y el cliente no tiene que deducirlo
    # comparando `owner_id` con su propio id.
    return {"data": _visible(db, server, current_user)}


@router.patch("/{server_id}", response_model=DataResponse[ServerOut])
async def update_server(
    server_id: uuid.UUID,
    name: str | None = Form(None),
    description: str | None = Form(None),
    icon: UploadFile | None = File(None),
    banner: UploadFile | None = File(None),
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
    publisher: EventPublisher = Depends(get_event_publisher),
):
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=404, detail="Servidor no encontrado")

    require_permission(
        db,
        server,
        current_user,
        permissions.MANAGE_SERVER,
        "No tenés permiso para editar este servidor",
    )

    if name is not None:
        server.name = _validate_name(name)

    if description is not None:
        server.description = description

    icon_content = _validate_icon(icon) if icon and icon.filename else None
    banner_content = _validate_icon(banner) if banner and banner.filename else None

    if icon_content is not None:
        server.avatar_url = await _upload_image(icon_content, f"discordia/servers/{server_id}/icon")

    if banner_content is not None:
        server.banner_url = await _upload_image(
            banner_content, f"discordia/servers/{server_id}/banner"
        )

    db.commit()
    db.refresh(server)
    publisher.publish(
        "community.server.updated",
        {"serverId": str(server.id), "name": server.name},
        x_correlation_id,
    )
    return {"data": _visible(db, server, current_user)}


@router.get("/", response_model=DataResponse[list[ServerOut]])
def list_my_servers(
    with_user: uuid.UUID | None = Query(None, alias="withUser"),
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
):
    my_server_ids = select(models.ServerMember.server_id).where(
        models.ServerMember.user_id == current_user
    )
    query = db.query(models.Server).filter(
        models.Server.id.in_(my_server_ids),
        models.Server.is_suspended.isnot(True),
    )

    # SCRUM-26 CA 1: "servidores en común". Una lista vacía y no un 404 si el usuario no
    # existe o no comparte servidores, para no revelar si la cuenta existe.
    if with_user is not None:
        their_server_ids = select(models.ServerMember.server_id).where(
            models.ServerMember.user_id == with_user
        )
        query = query.filter(models.Server.id.in_(their_server_ids))

    # Un chequeo por servidor: son los del usuario, no todos los del sistema. Sin
    # pasar por `_visible` la respuesta saldría con los objetos del ORM crudos y
    # `my_permissions` quedaría en cero para todos (SCRUM-61).
    return {"data": [_visible(db, server, current_user) for server in query.all()]}


@router.get("/{server_id}", response_model=DataResponse[ServerOut])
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

    # Solo acá y no en `_visible`: el listado de servidores haría una consulta por
    # servidor (SCRUM-71).
    out = _visible(db, server, current_user)
    out.my_muted_until = mutes.active_until(db, server.id, [current_user]).get(current_user)
    return {"data": out}


@router.delete("/{server_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_server(
    server_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
):
    server = ownership.lock_server(db, server_id)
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
    publisher: EventPublisher = Depends(get_event_publisher),
):
    server = ownership.lock_server(db, server_id)
    if not server:
        raise HTTPException(status_code=404, detail="Servidor no encontrado")

    if server.owner_id == current_user:
        raise HTTPException(
            status_code=409,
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
    transfer = ownership.cancel_on_departure(db, server_id, current_user)
    db.commit()
    # Con `reason`, que el contrato del evento declara desde el CP1 y el código
    # no mandaba. Los tres valores posibles son `left`, `kicked` y `banned`
    # (D3): el baneo y la expulsión reutilizan este evento en vez de publicar
    # uno nuevo.
    moderation.announce_member_left(
        server_id, current_user, moderation.REASON_LEFT, x_correlation_id, publisher
    )
    if transfer is not None:
        ownership.announce_changed(transfer, x_correlation_id, publisher)
