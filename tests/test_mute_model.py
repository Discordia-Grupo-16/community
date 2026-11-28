import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models


def _server(db: Session) -> models.Server:
    server = models.Server(name="S", owner_id=uuid.uuid4())
    db.add(server)
    db.flush()
    return server


def _mute(db: Session, server: models.Server, user_id: uuid.UUID) -> models.ServerMute:
    mute = models.ServerMute(
        server_id=server.id,
        user_id=user_id,
        muted_until=datetime.now(timezone.utc) + timedelta(minutes=10),
        muted_by=server.owner_id,
    )
    db.add(mute)
    db.flush()
    return mute


def test_a_member_cannot_have_two_mutes_in_the_same_server(db: Session):
    server = _server(db)
    user_id = uuid.uuid4()
    _mute(db, server, user_id)

    with pytest.raises(IntegrityError):
        _mute(db, server, user_id)


def test_the_same_user_can_be_muted_in_two_servers(db: Session):
    user_id = uuid.uuid4()
    _mute(db, _server(db), user_id)
    _mute(db, _server(db), user_id)

    assert db.query(models.ServerMute).filter(models.ServerMute.user_id == user_id).count() == 2


def test_muted_until_keeps_its_time_zone(db: Session):
    server = _server(db)
    mute = _mute(db, server, uuid.uuid4())
    db.expire(mute)

    assert mute.muted_until.tzinfo is not None


def test_deleting_the_server_deletes_its_mutes(db: Session):
    server = _server(db)
    mute = _mute(db, server, uuid.uuid4())
    mute_id = mute.id

    db.delete(server)
    db.flush()
    db.expire_all()

    assert db.query(models.ServerMute).filter(models.ServerMute.id == mute_id).first() is None
