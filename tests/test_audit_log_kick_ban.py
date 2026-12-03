"""Kicking and banning leave their entry in the audit log, and only when applied."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models, permissions

RECORDED = "community.audit-entry.recorded"


def _server(client: TestClient, headers: dict) -> str:
    res = client.post("/servers/", data={"name": "Test Server"}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


def _role(client: TestClient, headers: dict, server_id: str, name: str, perms: int, db: Session):
    res = client.post(f"/servers/{server_id}/roles/", data={"name": name}, headers=headers)
    assert res.status_code == 201
    role = db.get(models.Role, uuid.UUID(res.json()["data"]["id"]))
    role.permissions = perms
    db.flush()
    return role


def _join(db: Session, server_id: str, user_id: uuid.UUID, role: models.Role | None = None):
    member = models.ServerMember(server_id=uuid.UUID(server_id), user_id=user_id)
    db.add(member)
    db.flush()
    if role is not None:
        db.add(models.MemberRole(member_id=member.id, role_id=role.id))
        db.flush()
    return member


def _entries(db: Session, server_id: str) -> list[models.AuditLogEntry]:
    return (
        db.query(models.AuditLogEntry)
        .filter(models.AuditLogEntry.server_id == uuid.UUID(server_id))
        .order_by(models.AuditLogEntry.created_at)
        .all()
    )


def _recorded(published: list) -> list[dict]:
    return [data for event_type, data in published if event_type == RECORDED]


def _kick(client: TestClient, headers: dict, server_id: str, user_id) -> int:
    return client.delete(f"/servers/{server_id}/members/{user_id}", headers=headers).status_code


def _ban(client: TestClient, headers: dict, server_id: str, user_id, reason=None) -> int:
    data = {"reason": reason} if reason is not None else None
    return client.put(
        f"/servers/{server_id}/bans/{user_id}", data=data, headers=headers
    ).status_code


# --- the action applied leaves its entry ---


def test_kick_records_an_entry(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)

    assert _kick(client, auth_headers, server_id, target) == 204

    entries = _entries(db, server_id)
    assert len(entries) == 1
    assert (entries[0].action, entries[0].target_user_id) == ("kick", target)
    assert str(entries[0].actor_id) == auth_headers["X-User-Id"]


def test_ban_records_the_reason(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)

    assert _ban(client, auth_headers, server_id, target, "  spam  ") == 204

    entries = _entries(db, server_id)
    assert len(entries) == 1
    assert (entries[0].action, entries[0].target_user_id) == ("ban", target)
    assert entries[0].ban_reason == "spam"


def test_ban_without_reason_records_null(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)

    assert _ban(client, auth_headers, server_id, target, "   ") == 204

    entries = _entries(db, server_id)
    assert len(entries) == 1
    assert entries[0].ban_reason is None


def test_kick_and_ban_publish_one_event_each(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    kicked, banned = uuid.uuid4(), uuid.uuid4()
    _join(db, server_id, kicked)
    _join(db, server_id, banned)
    published.clear()

    _kick(client, auth_headers, server_id, kicked)
    _ban(client, auth_headers, server_id, banned, "spam")

    entries = _entries(db, server_id)
    assert _recorded(published) == [
        {"serverId": server_id, "entryId": str(entry.id), "action": entry.action}
        for entry in entries
    ]
    assert [data["action"] for data in _recorded(published)] == ["kick", "ban"]


# --- rejected or with nothing to change: no entry ---


def test_kick_without_permission_records_nothing(client: TestClient, db: Session, published: list):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    actor, target = uuid.uuid4(), uuid.uuid4()
    _join(db, server_id, actor)
    _join(db, server_id, target)

    assert _kick(client, {"X-User-Id": str(actor)}, server_id, target) == 403
    assert _ban(client, {"X-User-Id": str(actor)}, server_id, target) == 403

    assert _entries(db, server_id) == []
    assert _recorded(published) == []


def test_kick_and_ban_against_the_hierarchy_record_nothing(
    client: TestClient, db: Session, published: list
):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    high = _role(client, owner, server_id, "Alto", permissions.KICK_MEMBERS, db)
    low = _role(
        client, owner, server_id, "Bajo", permissions.KICK_MEMBERS | permissions.BAN_MEMBERS, db
    )
    actor, target = uuid.uuid4(), uuid.uuid4()
    _join(db, server_id, actor, low)
    _join(db, server_id, target, high)

    assert _kick(client, {"X-User-Id": str(actor)}, server_id, target) == 403
    assert _ban(client, {"X-User-Id": str(actor)}, server_id, target) == 403

    assert _entries(db, server_id) == []


def test_kick_and_ban_of_a_non_member_record_nothing(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)

    assert _kick(client, auth_headers, server_id, uuid.uuid4()) == 404
    assert _ban(client, auth_headers, server_id, uuid.uuid4()) == 404

    assert _entries(db, server_id) == []
    assert _recorded(published) == []


def test_banning_someone_already_banned_records_nothing_new(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)
    _ban(client, auth_headers, server_id, target, "spam")
    published.clear()

    assert _ban(client, auth_headers, server_id, target, "otra vez") == 204

    assert len(_entries(db, server_id)) == 1
    assert _recorded(published) == []


def test_the_losing_concurrent_ban_leaves_no_entry(
    client: TestClient, auth_headers: dict, db: Session, published: list, monkeypatch
):
    # The second of two simultaneous bans hits the (server_id, user_id) constraint
    # on commit; the rollback takes its entry with it. The winner already recorded.
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)

    def failing_commit(self):
        raise IntegrityError("duplicate key", None, Exception("ya existe"))

    monkeypatch.setattr(Session, "commit", failing_commit)
    published.clear()

    assert _ban(client, auth_headers, server_id, target) == 204

    monkeypatch.undo()
    assert _entries(db, server_id) == []
    assert _recorded(published) == []


def test_a_failed_commit_leaves_neither_the_kick_nor_its_entry(
    client: TestClient, auth_headers: dict, db: Session, published: list, monkeypatch
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)
    db.commit()

    def failing_commit(self):
        raise RuntimeError("the database went away")

    monkeypatch.setattr(Session, "commit", failing_commit)
    published.clear()

    with pytest.raises(RuntimeError):
        _kick(client, auth_headers, server_id, target)

    monkeypatch.undo()
    db.rollback()
    assert _entries(db, server_id) == []
    assert (
        db.query(models.ServerMember)
        .filter_by(server_id=uuid.UUID(server_id), user_id=target)
        .count()
        == 1
    )
    assert _recorded(published) == []
