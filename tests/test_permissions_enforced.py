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
    return res.json()["data"]["id"]


def _member_with(db: Session, server_id: str, user_id: uuid.UUID, perms: int, position: int = 1):
    """Deja al usuario como miembro con un rol que otorga `perms`."""
    member = models.ServerMember(server_id=uuid.UUID(server_id), user_id=user_id)
    db.add(member)
    db.flush()
    role = models.Role(
        server_id=uuid.UUID(server_id), name=f"R{perms}", permissions=perms, position=position
    )
    db.add(role)
    db.flush()
    db.add(models.MemberRole(member_id=member.id, role_id=role.id))
    db.flush()
    return member


def _plain_member(db: Session, server_id: str, user_id: uuid.UUID):
    member = models.ServerMember(server_id=uuid.UUID(server_id), user_id=user_id)
    db.add(member)
    db.flush()
    return member


def _channel_id(client: TestClient, headers: dict, server_id: str) -> str:
    res = client.get(f"/servers/{server_id}/channels/", headers=headers)
    assert res.status_code == 200
    return res.json()["data"][0]["id"]


# --- MANAGE_CHANNELS replaces the owner check ---


def test_managing_channels_no_longer_needs_to_be_the_owner(
    client: TestClient, auth_headers: dict, owner: dict, db: Session
):
    server_id = _server(client, owner)
    _member_with(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), permissions.MANAGE_CHANNELS)

    res = client.post(
        f"/servers/{server_id}/channels/", data={"name": "nuevo"}, headers=auth_headers
    )

    assert res.status_code == 201


def test_a_member_without_manage_channels_cannot_create_one(
    client: TestClient, auth_headers: dict, owner: dict, db: Session
):
    server_id = _server(client, owner)
    _member_with(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), permissions.VIEW_CHANNEL)

    res = client.post(
        f"/servers/{server_id}/channels/", data={"name": "nuevo"}, headers=auth_headers
    )

    assert res.status_code == 403


def test_editing_a_channel_needs_manage_channels(
    client: TestClient, auth_headers: dict, owner: dict, db: Session
):
    server_id = _server(client, owner)
    channel_id = _channel_id(client, owner, server_id)
    _member_with(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), permissions.VIEW_CHANNEL)

    res = client.patch(
        f"/servers/{server_id}/channels/{channel_id}",
        data={"name": "otro"},
        headers=auth_headers,
    )

    assert res.status_code == 403


def test_deleting_a_channel_needs_manage_channels(
    client: TestClient, auth_headers: dict, owner: dict, db: Session
):
    server_id = _server(client, owner)
    channel_id = _channel_id(client, owner, server_id)
    _member_with(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), permissions.VIEW_CHANNEL)

    res = client.delete(f"/servers/{server_id}/channels/{channel_id}", headers=auth_headers)

    assert res.status_code == 403


def test_administrator_can_manage_channels_without_the_specific_bit(
    client: TestClient, auth_headers: dict, owner: dict, db: Session
):
    server_id = _server(client, owner)
    _member_with(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), permissions.ADMINISTRATOR)

    res = client.post(
        f"/servers/{server_id}/channels/", data={"name": "nuevo"}, headers=auth_headers
    )

    assert res.status_code == 201


# --- MANAGE_ROLES to create a role ---


def test_creating_a_role_needs_manage_roles(
    client: TestClient, auth_headers: dict, owner: dict, db: Session
):
    server_id = _server(client, owner)
    _member_with(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), permissions.VIEW_CHANNEL)

    res = client.post(f"/servers/{server_id}/roles/", data={"name": "Nuevo"}, headers=auth_headers)

    assert res.status_code == 403


def test_manage_roles_is_enough_to_create_a_role(
    client: TestClient, auth_headers: dict, owner: dict, db: Session
):
    server_id = _server(client, owner)
    _member_with(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), permissions.MANAGE_ROLES)

    res = client.post(f"/servers/{server_id}/roles/", data={"name": "Nuevo"}, headers=auth_headers)

    assert res.status_code == 201


# --- VIEW_CHANNEL: the professor's correction 6 ---


def test_a_member_without_view_channel_cannot_list_them(
    client: TestClient, auth_headers: dict, owner: dict, db: Session
):
    server_id = _server(client, owner)
    _plain_member(db, server_id, uuid.UUID(auth_headers["X-User-Id"]))

    res = client.get(f"/servers/{server_id}/channels/", headers=auth_headers)

    # 403 and not an empty list: the user is a member, and "this server has no
    # channels" is a different thing from "you cannot see them".
    assert res.status_code == 403


def test_view_channel_is_enough_to_list_them(
    client: TestClient, auth_headers: dict, owner: dict, db: Session
):
    server_id = _server(client, owner)
    _member_with(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), permissions.VIEW_CHANNEL)

    res = client.get(f"/servers/{server_id}/channels/", headers=auth_headers)

    assert res.status_code == 200
    assert len(res.json()["data"]) == 2, "the two default channels of the server"


def test_the_server_detail_hides_the_channels_without_view(
    client: TestClient, auth_headers: dict, owner: dict, db: Session
):
    # Hiding them only in the channel list would leak them here, which is the
    # same hole the correction asks to close.
    server_id = _server(client, owner)
    _plain_member(db, server_id, uuid.UUID(auth_headers["X-User-Id"]))

    res = client.get(f"/servers/{server_id}", headers=auth_headers)

    assert res.status_code == 200
    assert res.json()["data"]["channels"] == []


def test_the_server_detail_shows_the_channels_with_view(
    client: TestClient, auth_headers: dict, owner: dict, db: Session
):
    server_id = _server(client, owner)
    _member_with(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), permissions.VIEW_CHANNEL)

    res = client.get(f"/servers/{server_id}", headers=auth_headers)

    assert len(res.json()["data"]["channels"]) == 2


def test_the_server_list_hides_the_channels_too(
    client: TestClient, auth_headers: dict, owner: dict, db: Session
):
    server_id = _server(client, owner)
    _plain_member(db, server_id, uuid.UUID(auth_headers["X-User-Id"]))

    res = client.get("/servers/", headers=auth_headers)

    assert res.status_code == 200
    mine = [s for s in res.json()["data"] if s["id"] == server_id]
    assert mine and mine[0]["channels"] == []


def test_the_owner_always_sees_the_channels(client: TestClient, owner: dict, db: Session):
    # The owner holds every bit without any role, so nothing has to be granted.
    server_id = _server(client, owner)

    listed = client.get(f"/servers/{server_id}/channels/", headers=owner)
    detail = client.get(f"/servers/{server_id}", headers=owner)

    assert listed.status_code == 200
    assert len(listed.json()["data"]) == 2
    assert len(detail.json()["data"]["channels"]) == 2


def test_hiding_the_channels_does_not_delete_them(
    client: TestClient, auth_headers: dict, owner: dict, db: Session
):
    # `channels` is a delete-orphan relationship: emptying it on the ORM object
    # would wipe the rows on the next flush. The response is built first.
    server_id = _server(client, owner)
    _plain_member(db, server_id, uuid.UUID(auth_headers["X-User-Id"]))

    client.get(f"/servers/{server_id}", headers=auth_headers)

    surviving = (
        db.query(models.Channel).filter(models.Channel.server_id == uuid.UUID(server_id)).count()
    )
    assert surviving == 2, "the channels are hidden from the response, not removed"
