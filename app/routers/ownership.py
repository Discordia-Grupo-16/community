"""Endpoints de la transferencia de propiedad (SCRUM-35, Transferir propiedad del servidor).

Cada escritura toma primero el lock del servidor, hace la operación del dominio,
commitea y recién después publica: un evento de algo que todavía podría fallar
es peor que uno que llega tarde.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from app import models, ownership
from app.database import get_db
from app.dependencies import get_current_user
from app.events import EventPublisher, get_event_publisher
from app.schemas import DataResponse, OwnershipTransferCreate, OwnershipTransferOut

router = APIRouter(prefix="/servers/{server_id}/ownership-transfer", tags=["ownership"])
me_router = APIRouter(prefix="/users/me/ownership-transfers", tags=["ownership"])

DbDep = Annotated[Session, Depends(get_db)]
CurrentUserDep = Annotated[uuid.UUID, Depends(get_current_user)]
CorrelationIdDep = Annotated[str, Header()]
PublisherDep = Annotated[EventPublisher, Depends(get_event_publisher)]


def _locked_server(db: Session, server_id: uuid.UUID) -> models.Server:
    server = ownership.lock_server(db, server_id)
    if server is None:
        raise HTTPException(status_code=404, detail="Servidor no encontrado")
    return server


def _out(transfer: models.OwnershipTransfer) -> OwnershipTransferOut:
    return OwnershipTransferOut(
        server_id=transfer.server_id,
        server_name=transfer.server.name,
        from_user_id=transfer.from_user_id,
        to_user_id=transfer.to_user_id,
        status=transfer.status,
        created_at=transfer.created_at,
        resolved_at=transfer.resolved_at,
    )


@router.get("")
def get_ownership_transfer(
    server_id: uuid.UUID, db: DbDep, current_user: CurrentUserDep
) -> DataResponse[OwnershipTransferOut]:
    server = db.get(models.Server, server_id)
    if server is None:
        raise HTTPException(status_code=404, detail="Servidor no encontrado")
    return DataResponse(data=_out(ownership.latest(db, server, current_user)))


@router.post("", status_code=status.HTTP_201_CREATED)
def propose_ownership_transfer(
    server_id: uuid.UUID,
    payload: OwnershipTransferCreate,
    db: DbDep,
    current_user: CurrentUserDep,
    publisher: PublisherDep,
    x_correlation_id: CorrelationIdDep = "",
) -> DataResponse[OwnershipTransferOut]:
    server = _locked_server(db, server_id)
    transfer = ownership.propose(db, server, current_user, payload.to_user_id)
    db.commit()
    ownership.announce_changed(transfer, x_correlation_id, publisher)
    return DataResponse(data=_out(transfer))


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def cancel_ownership_transfer(
    server_id: uuid.UUID,
    db: DbDep,
    current_user: CurrentUserDep,
    publisher: PublisherDep,
    x_correlation_id: CorrelationIdDep = "",
) -> None:
    server = _locked_server(db, server_id)
    transfer = ownership.cancel(db, server, current_user)
    db.commit()
    if transfer is not None:
        ownership.announce_changed(transfer, x_correlation_id, publisher)


@router.post("/acceptance", status_code=status.HTTP_204_NO_CONTENT)
def accept_ownership_transfer(
    server_id: uuid.UUID,
    db: DbDep,
    current_user: CurrentUserDep,
    publisher: PublisherDep,
    x_correlation_id: CorrelationIdDep = "",
) -> None:
    server = _locked_server(db, server_id)
    transfer = ownership.accept(db, server, current_user)
    db.commit()
    if transfer is not None:
        ownership.announce_accepted(db, server, transfer, x_correlation_id, publisher)


@router.post("/rejection", status_code=status.HTTP_204_NO_CONTENT)
def reject_ownership_transfer(
    server_id: uuid.UUID,
    db: DbDep,
    current_user: CurrentUserDep,
    publisher: PublisherDep,
    x_correlation_id: CorrelationIdDep = "",
) -> None:
    server = _locked_server(db, server_id)
    transfer = ownership.reject(db, server, current_user)
    db.commit()
    if transfer is not None:
        ownership.announce_changed(transfer, x_correlation_id, publisher)


@me_router.get("")
def list_my_ownership_transfers(
    db: DbDep, current_user: CurrentUserDep
) -> DataResponse[list[OwnershipTransferOut]]:
    return DataResponse(data=[_out(t) for t in ownership.pending_for(db, current_user)])
