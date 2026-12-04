"""Revoking a ban and deleting a role leave their entry in the audit log."""

import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import models

RECORDED = "community.audit-entry.recorded"


def _server(client: TestClient, headers: dict) -> str:
    res = client.post("/servers/", data={"name": "Test Server"}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


def _role(client: TestClient, headers: dict, server_id: str, name: str) -> str:
    res = client.post(f"/servers/{server_id}/roles/", data={"name": name}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


def _join(db: Session, server_id: str, user_id: uuid.UUID) -> None:
    db.add(models.ServerMember(server_id=uuid.UUID(server_id), user_id=user_id))
    db.flush()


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


def _ban(client: TestClient, headers: dict, server_id: str, user_id, reason=None) -> int:
    data = {"reason": reason} if reason is not None else None
    return client.put(
        f"/servers/{server_id}/bans/{user_id}", data=data, headers=headers
    ).status_code


def _unban(client: TestClient, headers: dict, server_id: str, user_id) -> int:
    return client.delete(f"/servers/{server_id}/bans/{user_id}", headers=headers).status_code


def _delete_role(client: TestClient, headers: dict, server_id: str, role_id: str) -> int:
    return client.delete(f"/servers/{server_id}/roles/{role_id}", headers=headers).status_code


# --- revoking a ban ---


def test_unban_records_an_entry(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)
    _ban(client, auth_headers, server_id, target)
    published.clear()

    assert _unban(client, auth_headers, server_id, target) == 204

    entries = _entries(db, server_id, "unban")
    assert len(entries) == 1
    assert entries[0].target_user_id == target
    assert str(entries[0].actor_id) == auth_headers["X-User-Id"]
    assert _recorded(published) == [
        {"serverId": server_id, "entryId": str(entries[0].id), "action": "unban"}
    ]


def test_ban_reason_survives_the_unban(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)
    _ban(client, auth_headers, server_id, target, "spam")

    _unban(client, auth_headers, server_id, target)

    bans = _entries(db, server_id, "ban")
    assert [e.ban_reason for e in bans] == ["spam"]
    assert len(_entries(db, server_id, "unban")) == 1


def test_revoking_a_missing_ban_records_nothing(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)

    assert _unban(client, auth_headers, server_id, uuid.uuid4()) == 204

    assert _entries(db, server_id, "unban") == []
    assert _recorded(published) == []


def test_revoking_twice_records_once(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)
    _ban(client, auth_headers, server_id, target)

    _unban(client, auth_headers, server_id, target)
    _unban(client, auth_headers, server_id, target)

    assert len(_entries(db, server_id, "unban")) == 1


def test_revoking_without_permission_records_nothing(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target, actor = uuid.uuid4(), uuid.uuid4()
    _join(db, server_id, target)
    _join(db, server_id, actor)
    _ban(client, auth_headers, server_id, target)

    assert _unban(client, {"X-User-Id": str(actor)}, server_id, target) == 403

    assert _entries(db, server_id, "unban") == []


# --- deleting a role ---


def test_role_delete_records_the_old_name(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    role_id = _role(client, auth_headers, server_id, "Moderadores")
    published.clear()

    assert _delete_role(client, auth_headers, server_id, role_id) == 204

    entries = _entries(db, server_id, "role_delete")
    assert [e.target_role_name for e in entries] == ["Moderadores"]
    assert entries[0].target_user_id is None
    assert str(entries[0].actor_id) == auth_headers["X-User-Id"]
    assert _recorded(published) == [
        {"serverId": server_id, "entryId": str(entries[0].id), "action": "role_delete"}
    ]


def test_new_role_with_same_name_is_not_linked(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    old = _role(client, auth_headers, server_id, "Moderadores")
    _delete_role(client, auth_headers, server_id, old)

    new = _role(client, auth_headers, server_id, "Moderadores")
    client.patch(f"/servers/{server_id}/roles/{new}", data={"name": "Mods"}, headers=auth_headers)

    entries = _entries(db, server_id, "role_delete")
    assert [e.target_role_name for e in entries] == ["Moderadores"]
    assert not hasattr(entries[0], "role_id")


def test_deleting_a_missing_role_records_nothing(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    role_id = _role(client, auth_headers, server_id, "Moderadores")
    _delete_role(client, auth_headers, server_id, role_id)
    before = len(_entries(db, server_id, "role_delete"))

    assert _delete_role(client, auth_headers, server_id, role_id) == 404

    assert len(_entries(db, server_id, "role_delete")) == before


def test_deleting_a_role_without_permission_records_nothing(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    role_id = _role(client, auth_headers, server_id, "Moderadores")
    actor = uuid.uuid4()
    _join(db, server_id, actor)

    assert _delete_role(client, {"X-User-Id": str(actor)}, server_id, role_id) == 403

    assert _entries(db, server_id, "role_delete") == []
