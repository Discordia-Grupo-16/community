import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import models, permissions


@pytest.fixture(autouse=True)
def _silence_bus(monkeypatch):
    for router in ("servers", "channels", "roles", "invitations"):
        monkeypatch.setattr(f"app.routers.{router}.publish", lambda *a, **k: None)


@pytest.fixture
def owner() -> dict:
    return {"X-User-Id": str(uuid.uuid4())}


def _server(client: TestClient, headers: dict) -> str:
    res = client.post("/servers/", data={"name": "Test Server"}, headers=headers)
    assert res.status_code == 201
    return res.json()["id"]


def _member_with(db: Session, server_id: str, user_id: uuid.UUID, perms: int):
    member = models.ServerMember(server_id=uuid.UUID(server_id), user_id=user_id)
    db.add(member)
    db.flush()
    role = models.Role(server_id=uuid.UUID(server_id), name="R", permissions=perms, position=1)
    db.add(role)
    db.flush()
    db.add(models.MemberRole(member_id=member.id, role_id=role.id))
    db.flush()


# --- The caller's own permissions ---


def test_the_owner_gets_every_permission(client: TestClient, owner: dict):
    server_id = _server(client, owner)

    body = client.get(f"/servers/{server_id}", headers=owner).json()

    assert body["my_permissions"] == permissions.ALL
    assert "ADMINISTRATOR" in body["my_permission_names"]


def test_creating_a_server_already_answers_with_the_permissions(
    client: TestClient, owner: dict
):
    # So the client does not have to deduce it by comparing owner_id with its
    # own id, which is the check this field exists to replace.
    res = client.post("/servers/", data={"name": "Test Server"}, headers=owner)

    assert res.json()["my_permissions"] == permissions.ALL


def test_a_member_gets_what_their_roles_grant(
    client: TestClient, auth_headers: dict, owner: dict, db: Session
):
    server_id = _server(client, owner)
    granted = permissions.VIEW_CHANNEL | permissions.SEND_MESSAGES
    _member_with(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), granted)

    body = client.get(f"/servers/{server_id}", headers=auth_headers).json()

    assert body["my_permissions"] == granted
    assert sorted(body["my_permission_names"]) == ["SEND_MESSAGES", "VIEW_CHANNEL"]


def test_a_member_without_roles_gets_nothing(
    client: TestClient, auth_headers: dict, owner: dict, db: Session
):
    server_id = _server(client, owner)
    db.add(
        models.ServerMember(
            server_id=uuid.UUID(server_id), user_id=uuid.UUID(auth_headers["X-User-Id"])
        )
    )
    db.flush()

    body = client.get(f"/servers/{server_id}", headers=auth_headers).json()

    assert body["my_permissions"] == permissions.NONE
    assert body["my_permission_names"] == []


def test_administrator_arrives_expanded(
    client: TestClient, auth_headers: dict, owner: dict, db: Session
):
    # The client checks bits, so it must not have to know that ADMINISTRATOR
    # implies the rest.
    server_id = _server(client, owner)
    _member_with(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), permissions.ADMINISTRATOR)

    body = client.get(f"/servers/{server_id}", headers=auth_headers).json()

    assert body["my_permissions"] == permissions.ALL


def test_each_caller_sees_their_own_permissions(
    client: TestClient, auth_headers: dict, owner: dict, db: Session
):
    server_id = _server(client, owner)
    _member_with(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), permissions.VIEW_CHANNEL)

    mine = client.get(f"/servers/{server_id}", headers=auth_headers).json()
    theirs = client.get(f"/servers/{server_id}", headers=owner).json()

    assert mine["my_permissions"] == permissions.VIEW_CHANNEL
    assert theirs["my_permissions"] == permissions.ALL


def test_the_server_list_also_carries_them(
    client: TestClient, auth_headers: dict, owner: dict, db: Session
):
    server_id = _server(client, owner)
    _member_with(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), permissions.VIEW_CHANNEL)

    listed = client.get("/servers/", headers=auth_headers).json()

    mine = [s for s in listed if s["id"] == server_id]
    assert mine and mine[0]["my_permissions"] == permissions.VIEW_CHANNEL


def test_the_permissions_travel_with_the_hidden_channels(
    client: TestClient, auth_headers: dict, owner: dict, db: Session
):
    # Both decisions come from the same calculation: a member without
    # VIEW_CHANNEL gets no channels and a mask saying why.
    server_id = _server(client, owner)
    _member_with(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), permissions.SEND_MESSAGES)

    body = client.get(f"/servers/{server_id}", headers=auth_headers).json()

    assert body["channels"] == []
    assert body["my_permissions"] == permissions.SEND_MESSAGES
