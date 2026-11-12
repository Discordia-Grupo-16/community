"""MANAGE_MESSAGES (SCRUM-45): el permiso de borrar mensajes de otros.

`chat` es quien lo chequea, con el bitmask que le llega en
`community.member.permissions-changed`. Acá se prueba que `community` lo conoce,
lo concede y lo publica, y que no se lo da a nadie sin que lo pidan.
"""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import models, permissions


@pytest.fixture
def published(monkeypatch):
    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        "app.routers.roles.publish",
        lambda event_type, data, correlation_id="": events.append((event_type, data)),
    )
    monkeypatch.setattr("app.routers.servers.publish", lambda *a, **k: None)
    return events


def _create_server(client: TestClient, headers: dict) -> str:
    res = client.post("/servers/", data={"name": "Test Server"}, headers=headers)
    assert res.status_code == 201
    return res.json()["id"]


def _create_role(client: TestClient, headers: dict, server_id: str, name: str) -> str:
    res = client.post(f"/servers/{server_id}/roles/", data={"name": name}, headers=headers)
    assert res.status_code == 201
    return res.json()["id"]


def test_the_bit_is_the_one_chat_and_the_clients_use():
    # The number is stored in roles.permissions and copied in chat and in the
    # front end: if it moves, everyone's permissions change in silence.
    assert permissions.MANAGE_MESSAGES == 1 << 9 == 512
    assert permissions.BY_NAME["MANAGE_MESSAGES"] == 512


def test_the_owner_and_an_administrator_have_it():
    assert permissions.has(permissions.ALL, permissions.MANAGE_MESSAGES)


def test_a_new_member_does_not_get_it_by_default():
    # Deleting other people's messages is moderation: it is granted on purpose.
    assert not permissions.has(permissions.DEFAULT_ROLE_PERMISSIONS, permissions.MANAGE_MESSAGES)


def test_its_name_round_trips():
    assert permissions.to_names(permissions.from_names(["MANAGE_MESSAGES"])) == ["MANAGE_MESSAGES"]


def test_a_role_can_grant_it_and_the_api_shows_it_by_name(
    client: TestClient, auth_headers: dict, published: list
):
    server_id = _create_server(client, auth_headers)
    role_id = _create_role(client, auth_headers, server_id, "Moderador")

    res = client.patch(
        f"/servers/{server_id}/roles/{role_id}",
        json={"permissions": ["VIEW_CHANNEL", "MANAGE_MESSAGES"]},
        headers=auth_headers,
    )

    assert res.status_code == 200
    body = res.json()
    assert body["permissions"] == permissions.VIEW_CHANNEL | permissions.MANAGE_MESSAGES
    assert sorted(body["permission_names"]) == ["MANAGE_MESSAGES", "VIEW_CHANNEL"]


def test_granting_it_tells_chat_through_permissions_changed(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    # This event is what updates chat's projection, and what makes the open
    # screen of the moderator show "Eliminar" without reloading.
    server_id = _create_server(client, auth_headers)
    role_id = _create_role(client, auth_headers, server_id, "Moderador")
    moderator = uuid.uuid4()
    member = models.ServerMember(server_id=uuid.UUID(server_id), user_id=moderator)
    db.add(member)
    db.flush()
    db.add(models.MemberRole(member_id=member.id, role_id=uuid.UUID(role_id)))
    db.flush()

    published.clear()
    client.patch(
        f"/servers/{server_id}/roles/{role_id}",
        json={"permissions": ["VIEW_CHANNEL", "MANAGE_MESSAGES"]},
        headers=auth_headers,
    )

    changed = [data for name, data in published if name == "community.member.permissions-changed"]
    assert len(changed) == 1
    entry = next(m for m in changed[0]["members"] if m["userId"] == str(moderator))
    assert permissions.has(entry["permissions"], permissions.MANAGE_MESSAGES)
