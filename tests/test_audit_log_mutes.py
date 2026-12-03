"""Muting and lifting a mute leave their entry in the audit log."""

import uuid
from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import models
from app.database import utcnow

RECORDED = "community.audit-entry.recorded"


def _server(client: TestClient, headers: dict) -> str:
    res = client.post("/servers/", data={"name": "Test Server"}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


def _join(db: Session, server_id: str, user_id: uuid.UUID) -> models.ServerMember:
    member = models.ServerMember(server_id=uuid.UUID(server_id), user_id=user_id)
    db.add(member)
    db.flush()
    return member


def _entries(db: Session, server_id: str, action: str) -> list[models.AuditLogEntry]:
    return (
        db.query(models.AuditLogEntry)
        .filter(
            models.AuditLogEntry.server_id == uuid.UUID(server_id),
            models.AuditLogEntry.action == action,
        )
        .order_by(models.AuditLogEntry.created_at)
        .all()
    )


def _recorded(published: list) -> list[dict]:
    return [data for event_type, data in published if event_type == RECORDED]


def _mute(client: TestClient, headers: dict, server_id: str, user_id, seconds: int):
    return client.put(
        f"/servers/{server_id}/mutes/{user_id}",
        json={"duration_seconds": seconds},
        headers=headers,
    )


def _unmute(client: TestClient, headers: dict, server_id: str, user_id) -> int:
    return client.delete(f"/servers/{server_id}/mutes/{user_id}", headers=headers).status_code


def _expired_mute(db: Session, server_id: str, user_id: uuid.UUID) -> None:
    db.add(
        models.ServerMute(
            server_id=uuid.UUID(server_id),
            user_id=user_id,
            muted_until=utcnow() - timedelta(minutes=1),
            muted_by=uuid.uuid4(),
        )
    )
    db.flush()


# --- the action applied leaves its entry ---


def test_mute_records_duration_and_until(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)
    published.clear()

    res = _mute(client, auth_headers, server_id, target, 3600)

    assert res.status_code == 200
    entries = _entries(db, server_id, "mute")
    assert len(entries) == 1
    assert entries[0].target_user_id == target
    assert entries[0].mute_duration_seconds == 3600
    returned = res.json()["data"]["muted_until"].replace("Z", "+00:00")
    assert entries[0].muted_until == datetime.fromisoformat(returned)
    assert _recorded(published) == [
        {"serverId": server_id, "entryId": str(entries[0].id), "action": "mute"}
    ]


def test_mute_twice_records_two_entries(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)

    _mute(client, auth_headers, server_id, target, 3600)
    _mute(client, auth_headers, server_id, target, 600)

    entries = _entries(db, server_id, "mute")
    assert len(entries) == 2
    assert [e.mute_duration_seconds for e in entries] == [3600, 600]


def test_unmute_records_an_entry_even_for_a_former_member(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    member = _join(db, server_id, target)
    _mute(client, auth_headers, server_id, target, 3600)
    db.delete(member)
    db.flush()
    published.clear()

    assert _unmute(client, auth_headers, server_id, target) == 204

    entries = _entries(db, server_id, "unmute")
    assert len(entries) == 1
    assert entries[0].target_user_id == target
    assert [data["action"] for data in _recorded(published)] == ["unmute"]


# --- nothing to change, or rejected: no entry ---


def test_lifting_a_missing_mute_records_nothing(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)

    assert _unmute(client, auth_headers, server_id, uuid.uuid4()) == 204

    assert _entries(db, server_id, "unmute") == []
    assert _recorded(published) == []


def test_lifting_an_expired_mute_records_nothing(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)
    _expired_mute(db, server_id, target)

    assert _unmute(client, auth_headers, server_id, target) == 204

    assert _entries(db, server_id, "unmute") == []
    assert _recorded(published) == []


def test_mute_and_unmute_without_permission_record_nothing(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target, actor = uuid.uuid4(), uuid.uuid4()
    _join(db, server_id, target)
    _join(db, server_id, actor)
    other = {"X-User-Id": str(actor)}

    assert _mute(client, other, server_id, target, 3600).status_code == 403
    assert _unmute(client, other, server_id, target) == 403

    assert _entries(db, server_id, "mute") == []
    assert _entries(db, server_id, "unmute") == []


def test_muting_the_owner_records_nothing(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    admin = uuid.UUID(auth_headers["X-User-Id"])
    _join(db, server_id, admin)

    assert _mute(client, auth_headers, server_id, owner["X-User-Id"], 3600).status_code == 403

    assert _entries(db, server_id, "mute") == []


def test_an_expired_mute_adds_nothing_to_the_log(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    # A mute that runs out goes through no endpoint: nobody did anything.
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)
    _expired_mute(db, server_id, target)

    res = client.get(f"/servers/{server_id}/audit-log", headers=auth_headers)

    assert db.query(models.AuditLogEntry).filter_by(server_id=uuid.UUID(server_id)).count() == 0
    assert res.status_code in (200, 404)
