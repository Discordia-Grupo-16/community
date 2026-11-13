import uuid

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models


def _server(db: Session) -> models.Server:
    server = models.Server(name="S", owner_id=uuid.uuid4())
    db.add(server)
    db.flush()
    return server


def _transfer(
    db: Session, server: models.Server, status: str = "pending"
) -> models.OwnershipTransfer:
    transfer = models.OwnershipTransfer(
        server_id=server.id,
        from_user_id=server.owner_id,
        to_user_id=uuid.uuid4(),
        status=status,
    )
    db.add(transfer)
    db.flush()
    return transfer


def test_a_server_cannot_have_two_pending_transfers(db: Session):
    server = _server(db)
    _transfer(db, server)

    with pytest.raises(IntegrityError):
        _transfer(db, server)


def test_a_pending_transfer_can_live_next_to_resolved_ones(db: Session):
    server = _server(db)
    _transfer(db, server, status="rejected")
    _transfer(db, server, status="cancelled")
    _transfer(db, server)

    assert len(server.ownership_transfers) == 3


def test_an_unknown_status_is_rejected(db: Session):
    server = _server(db)

    with pytest.raises(IntegrityError):
        _transfer(db, server, status="expired")


def test_deleting_the_server_deletes_its_transfers(db: Session):
    server = _server(db)
    transfer = _transfer(db, server)
    transfer_id = transfer.id

    db.delete(server)
    db.flush()
    db.expunge_all()

    assert db.get(models.OwnershipTransfer, transfer_id) is None


def test_the_transfer_reads_the_server_name(db: Session):
    server = _server(db)
    transfer = _transfer(db, server)

    assert transfer.server.name == "S"
