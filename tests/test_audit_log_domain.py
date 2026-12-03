import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.orm import Session

from app import audit_log, models
from tests.conftest import RecordingEventPublisher


def _server(db: Session) -> models.Server:
    server = models.Server(name="S", owner_id=uuid.uuid4())
    db.add(server)
    db.flush()
    return server


def _entries(db: Session, server: models.Server) -> list[models.AuditLogEntry]:
    return (
        db.query(models.AuditLogEntry)
        .filter(models.AuditLogEntry.server_id == server.id)
        .order_by(models.AuditLogEntry.created_at)
        .all()
    )


def _kick_entry(db: Session, server: models.Server) -> models.AuditLogEntry:
    """An entry written straight to the table, so the paging tests do not depend on `record_*`."""
    entry = models.AuditLogEntry(
        server_id=server.id, actor_id=server.owner_id, action="kick", target_user_id=uuid.uuid4()
    )
    db.add(entry)
    db.flush()
    return entry


def _kicks(db: Session, server: models.Server, count: int) -> list[models.AuditLogEntry]:
    """`count` entries, oldest first."""
    return [_kick_entry(db, server) for _ in range(count)]


def test_each_action_records_its_fields(db: Session):
    server = _server(db)
    actor, user = server.owner_id, uuid.uuid4()
    until = datetime.now(timezone.utc) + timedelta(hours=1)

    audit_log.record_kick(db, server.id, actor, user)
    audit_log.record_ban(db, server.id, actor, user, "spam en #general")
    audit_log.record_unban(db, server.id, actor, user)
    audit_log.record_mute(db, server.id, actor, user, 3600, until)
    audit_log.record_unmute(db, server.id, actor, user)
    audit_log.record_role_delete(db, server.id, actor, "Moderadores")

    entries = _entries(db, server)
    assert len(entries) == 6
    assert [e.action for e in entries] == ["kick", "ban", "unban", "mute", "unmute", "role_delete"]
    assert all(e.actor_id == actor for e in entries)
    assert [e.target_user_id for e in entries] == [user] * 5 + [None]
    assert entries[1].ban_reason == "spam en #general"
    assert (entries[3].mute_duration_seconds, entries[3].muted_until) == (3600, until)
    assert entries[5].target_role_name == "Moderadores"


def test_record_does_not_commit(db: Session):
    server = _server(db)
    audit_log.record_kick(db, server.id, server.owner_id, uuid.uuid4())

    db.rollback()

    assert db.query(models.AuditLogEntry).count() == 0


def test_ban_without_reason_records_null(db: Session):
    server = _server(db)

    audit_log.record_ban(db, server.id, server.owner_id, uuid.uuid4(), None)

    entries = _entries(db, server)
    assert len(entries) == 1
    assert entries[0].ban_reason is None


def test_page_is_newest_first_and_has_more(db: Session):
    server = _server(db)
    oldest_first = _kicks(db, server, 3)

    first, more = audit_log.page(db, server.id, None, 2)
    rest, more_after = audit_log.page(db, server.id, first[-1].id if first else None, 2)

    assert [e.id for e in first] == [oldest_first[2].id, oldest_first[1].id]
    assert more is True
    assert [e.id for e in rest] == [oldest_first[0].id]
    assert more_after is False


def test_page_only_has_entries_of_its_server(db: Session):
    server, other = _server(db), _server(db)
    mine = _kicks(db, server, 1)
    _kicks(db, other, 2)

    entries, more = audit_log.page(db, server.id, None, 20)

    assert [e.id for e in entries] == [mine[0].id]
    assert more is False


def test_entry_between_pages_is_not_repeated_nor_skipped(db: Session):
    server = _server(db)
    oldest_first = _kicks(db, server, 3)
    first, _ = audit_log.page(db, server.id, None, 2)

    _kicks(db, server, 1)
    rest, more = audit_log.page(db, server.id, first[-1].id if first else None, 2)

    seen = [e.id for e in first] + [e.id for e in rest]
    assert seen == [e.id for e in reversed(oldest_first)]
    assert more is False


def test_unknown_cursor_raises(db: Session):
    server = _server(db)
    _kicks(db, server, 1)

    with pytest.raises(audit_log.UnknownCursor):
        audit_log.page(db, server.id, uuid.uuid4(), 20)


def test_cursor_of_another_server_raises(db: Session):
    server, other = _server(db), _server(db)
    foreign = _kicks(db, other, 1)[0]

    with pytest.raises(audit_log.UnknownCursor):
        audit_log.page(db, server.id, foreign.id, 20)


def test_announce_publishes_one_event_without_reason(db: Session):
    server = _server(db)
    entry = models.AuditLogEntry(
        server_id=server.id,
        actor_id=server.owner_id,
        action="ban",
        target_user_id=uuid.uuid4(),
        ban_reason="spam",
    )
    db.add(entry)
    db.flush()
    recorder = RecordingEventPublisher()

    audit_log.announce_recorded(entry, "corr-1", recorder)

    assert recorder.events == [
        (
            "community.audit-entry.recorded",
            {"serverId": str(server.id), "entryId": str(entry.id), "action": "ban"},
        )
    ]
