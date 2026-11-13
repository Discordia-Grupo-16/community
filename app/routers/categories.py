import uuid

from fastapi import APIRouter, Body, Depends, Form, Header, HTTPException, status
from sqlalchemy.orm import Session

from app import models, permissions
from app.database import get_db
from app.dependencies import get_current_user, require_permission
from app.events import EventPublisher, get_event_publisher
from app.schemas import CategoryOut, DataResponse

router = APIRouter(prefix="/servers/{server_id}/categories", tags=["categories"])


def _get_server_or_404(server_id: uuid.UUID, db: Session):
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=404, detail="Servidor no encontrado")
    return server


def _require_manage(db: Session, server, current_user: uuid.UUID):
    require_permission(
        db,
        server,
        current_user,
        permissions.MANAGE_CHANNELS,
        "No tenés permiso para gestionar las categorías de este servidor",
    )


def _get_category_or_404(category_id: uuid.UUID, server_id: uuid.UUID, db: Session):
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
    return category


@router.post("/", response_model=DataResponse[CategoryOut], status_code=status.HTTP_201_CREATED)
def create_category(
    server_id: uuid.UUID,
    name: str = Form(...),
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
    publisher: EventPublisher = Depends(get_event_publisher),
):
    name = name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="El nombre no puede estar vacío")
    if len(name) > 100:
        raise HTTPException(status_code=422, detail="El nombre no puede superar los 100 caracteres")

    server = _get_server_or_404(server_id, db)
    _require_manage(db, server, current_user)

    duplicate = (
        db.query(models.Category)
        .filter(
            models.Category.server_id == server_id,
            models.Category.name == name,
        )
        .first()
    )
    if duplicate:
        raise HTTPException(
            status_code=409,
            detail="Ya existe una categoría con ese nombre en este servidor",
        )

    position = db.query(models.Category).filter(models.Category.server_id == server_id).count()
    category = models.Category(server_id=server_id, name=name, position=position)
    db.add(category)
    db.commit()
    db.refresh(category)
    publisher.publish(
        "community.channel.updated",
        {"serverId": str(server_id)},
        x_correlation_id,
    )
    return {"data": category}


@router.post("/reorder", status_code=status.HTTP_204_NO_CONTENT)
def reorder_categories(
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
        for row in db.query(models.Category.id).filter(models.Category.server_id == server_id).all()
    }
    if any(cat_id not in existing_ids for cat_id in order):
        raise HTTPException(status_code=400, detail="Alguna categoría no pertenece a este servidor")

    for position, category_id in enumerate(order):
        db.query(models.Category).filter(models.Category.id == category_id).update(
            {"position": position}
        )
    db.commit()
    publisher.publish(
        "community.channel.updated",
        {"serverId": str(server_id)},
        x_correlation_id,
    )


@router.patch("/{category_id}", response_model=DataResponse[CategoryOut])
def update_category(
    category_id: uuid.UUID,
    server_id: uuid.UUID,
    name: str = Form(...),
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
    publisher: EventPublisher = Depends(get_event_publisher),
):
    server = _get_server_or_404(server_id, db)
    _require_manage(db, server, current_user)
    category = _get_category_or_404(category_id, server_id, db)

    name = name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="El nombre no puede estar vacío")
    if len(name) > 100:
        raise HTTPException(status_code=422, detail="El nombre no puede superar los 100 caracteres")

    duplicate = (
        db.query(models.Category)
        .filter(
            models.Category.server_id == server_id,
            models.Category.name == name,
            models.Category.id != category_id,
        )
        .first()
    )
    if duplicate:
        raise HTTPException(
            status_code=409,
            detail="Ya existe una categoría con ese nombre en este servidor",
        )

    category.name = name
    db.commit()
    db.refresh(category)
    publisher.publish(
        "community.channel.updated",
        {"serverId": str(server_id)},
        x_correlation_id,
    )
    return {"data": category}


@router.delete("/{category_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_category(
    category_id: uuid.UUID,
    server_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
    publisher: EventPublisher = Depends(get_event_publisher),
):
    server = _get_server_or_404(server_id, db)
    _require_manage(db, server, current_user)
    category = _get_category_or_404(category_id, server_id, db)

    # Desvincular canales antes de borrar
    db.query(models.Channel).filter(models.Channel.category_id == category_id).update(
        {"category_id": None}
    )
    db.delete(category)
    db.commit()
    publisher.publish(
        "community.channel.updated",
        {"serverId": str(server_id)},
        x_correlation_id,
    )
