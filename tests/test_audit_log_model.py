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


def _entry(db: Session, server: models.Server, **fields) -> models.AuditLogEntry:
    entry = models.AuditLogEntry(server_id=server.id, actor_id=server.owner_id, **fields)
    db.add(entry)
    db.flush()
    return entry


def _kick(db: Session, server: models.Server, user_id: uuid.UUID) -> models.AuditLogEntry:
    return _entry(db, server, action="kick", target_user_id=user_id)


def test_deleting_the_server_deletes_its_entries(db: Session):
    server = _server(db)
    entry_id = _kick(db, server, uuid.uuid4()).id

    db.delete(server)
    db.flush()
    db.expunge_all()

    assert db.get(models.AuditLogEntry, entry_id) is None


def test_the_entry_survives_the_actor_and_the_target_leaving(db: Session):
    server = _server(db)
    target_id = uuid.uuid4()
    db.add_all(
        [
            models.ServerMember(server_id=server.id, user_id=server.owner_id),
            models.ServerMember(server_id=server.id, user_id=target_id),
        ]
    )
    db.flush()
    entry_id = _kick(db, server, target_id).id

    db.query(models.ServerMember).filter(models.ServerMember.server_id == server.id).delete()
    db.flush()
    db.expunge_all()

    assert db.get(models.AuditLogEntry, entry_id) is not None


def test_created_at_is_set_by_the_database_with_its_time_zone(db: Session):
    entry = _kick(db, _server(db), uuid.uuid4())
    db.expire(entry)

    assert entry.created_at.tzinfo is not None


def test_each_action_with_its_fields_is_accepted(db: Session):
    server = _server(db)
    user_id = uuid.uuid4()

    _entry(db, server, action="kick", target_user_id=user_id)
    _entry(db, server, action="ban", target_user_id=user_id, ban_reason="spam")
    _entry(db, server, action="ban", target_user_id=user_id)
    _entry(db, server, action="unban", target_user_id=user_id)
    _entry(
        db,
        server,
        action="mute",
        target_user_id=user_id,
        mute_duration_seconds=3600,
        muted_until=datetime.now(timezone.utc) + timedelta(hours=1),
    )
    _entry(db, server, action="unmute", target_user_id=user_id)
    _entry(db, server, action="role_delete", target_role_name="Moderadores")

    assert db.query(models.AuditLogEntry).filter_by(server_id=server.id).count() == 7


@pytest.mark.parametrize(
    "fields",
    [
        pytest.param(
            {"action": "kick", "target_user_id": uuid.uuid4(), "target_role_name": "Mods"},
            id="kick-with-role-name",
        ),
        pytest.param({"action": "role_delete"}, id="role-delete-without-name"),
        pytest.param(
            {"action": "role_delete", "target_role_name": "Mods", "target_user_id": uuid.uuid4()},
            id="role-delete-with-user",
        ),
        pytest.param(
            {"action": "mute", "target_user_id": uuid.uuid4()}, id="mute-without-duration"
        ),
        pytest.param(
            {"action": "ban", "target_user_id": uuid.uuid4(), "mute_duration_seconds": 60},
            id="ban-with-duration",
        ),
        pytest.param(
            {"action": "kick", "target_user_id": uuid.uuid4(), "ban_reason": "spam"},
            id="kick-with-reason",
        ),
        pytest.param({"action": "warn", "target_user_id": uuid.uuid4()}, id="unknown-action"),
    ],
)
def test_the_check_rejects_fields_that_do_not_belong_to_the_action(db: Session, fields):
    server = _server(db)

    with pytest.raises(IntegrityError):
        _entry(db, server, **fields)
