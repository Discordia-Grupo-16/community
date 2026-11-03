import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import models

OWNER = uuid.UUID("550e8400-e29b-41d4-a716-446655440000")


@pytest.fixture(autouse=True)
def silence_bus(monkeypatch):
    monkeypatch.setattr("app.routers.servers.publish", lambda *a, **k: None)
    monkeypatch.setattr("app.routers.roles.publish", lambda *a, **k: None)


def _server(client: TestClient, headers: dict) -> str:
    res = client.post("/servers/", data={"name": "Test Server"}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


def _role(client: TestClient, headers: dict, server_id: str, name: str) -> str:
    res = client.post(f"/servers/{server_id}/roles/", data={"name": name}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


def _join(db: Session, server_id: str, user_id: uuid.UUID):
    """Mete al usuario en el servidor. Idempotente: el owner ya es miembro."""
    existing = (
        db.query(models.ServerMember)
        .filter(
            models.ServerMember.server_id == uuid.UUID(server_id),
            models.ServerMember.user_id == user_id,
        )
        .first()
    )
    if existing:
        return existing
    member = models.ServerMember(server_id=uuid.UUID(server_id), user_id=user_id)
    db.add(member)
    db.flush()
    return member


def _give(db: Session, server_id: str, user_id: uuid.UUID, role_id: str):
    member = _join(db, server_id, user_id)
    db.add(models.MemberRole(member_id=member.id, role_id=uuid.UUID(role_id)))
    db.flush()


def _position(db: Session, role_id: str, position: int):
    role = db.query(models.Role).filter(models.Role.id == uuid.UUID(role_id)).first()
    role.position = position
    db.flush()


def _get(client: TestClient, headers: dict, server_id: str):
    return client.get(f"/servers/{server_id}/members/", headers=headers)


def test_lists_the_owner_as_a_member(client: TestClient, auth_headers: dict):
    server_id = _server(client, auth_headers)

    res = _get(client, auth_headers, server_id)

    assert res.status_code == 200
    assert [m["user_id"] for m in res.json()["data"]] == [str(OWNER)]


def test_lists_every_member_with_the_roles_they_have(
    client: TestClient, auth_headers: dict, db: Session
):
    server_id = _server(client, auth_headers)
    role_id = _role(client, auth_headers, server_id, "Moderador")
    other = uuid.uuid4()
    _give(db, server_id, other, role_id)

    body = _get(client, auth_headers, server_id).json()["data"]

    by_user = {m["user_id"]: m for m in body}
    assert [r["name"] for r in by_user[str(other)]["roles"]] == ["Moderador"]


def test_a_member_without_roles_comes_back_with_an_empty_list(
    client: TestClient, auth_headers: dict, db: Session
):
    # Nada de roles no es un caso raro: es el estado de cualquiera que recién
    # entró, y es desde donde la pantalla le asigna el primero.
    server_id = _server(client, auth_headers)
    other = uuid.uuid4()
    _join(db, server_id, other)

    body = _get(client, auth_headers, server_id).json()["data"]

    by_user = {m["user_id"]: m for m in body}
    assert by_user[str(other)]["roles"] == []


def test_the_roles_of_a_member_come_ordered_by_position(
    client: TestClient, auth_headers: dict, db: Session
):
    # La jerarquía es el orden, y es lo que la pantalla tiene que mostrar: si
    # llegaran en el orden en que se asignaron, la lista no diría nada.
    server_id = _server(client, auth_headers)
    high = _role(client, auth_headers, server_id, "Admin")
    low = _role(client, auth_headers, server_id, "Novato")
    _position(db, high, 10)
    _position(db, low, 1)
    other = uuid.uuid4()
    _give(db, server_id, other, high)
    _give(db, server_id, other, low)

    body = _get(client, auth_headers, server_id).json()["data"]

    by_user = {m["user_id"]: m for m in body}
    assert [r["name"] for r in by_user[str(other)]["roles"]] == ["Novato", "Admin"]


def test_a_member_without_manage_roles_can_see_the_list(client: TestClient, db: Session):
    # Ver quién está en el servidor no es gestionarlo. Si esto pidiera
    # MANAGE_ROLES, la lista de miembros sería invisible para casi todos.
    owner_headers = {"X-User-Id": str(OWNER)}
    server_id = _server(client, owner_headers)
    plain = uuid.uuid4()
    _join(db, server_id, plain)

    res = _get(client, {"X-User-Id": str(plain)}, server_id)

    assert res.status_code == 200


def test_a_stranger_cannot_see_the_list(client: TestClient, auth_headers: dict):
    server_id = _server(client, auth_headers)

    res = _get(client, {"X-User-Id": str(uuid.uuid4())}, server_id)

    assert res.status_code == 403


def test_a_server_that_does_not_exist_is_a_404(client: TestClient, auth_headers: dict):
    res = _get(client, auth_headers, str(uuid.uuid4()))

    assert res.status_code == 404


def test_does_not_leak_the_members_of_another_server(
    client: TestClient, auth_headers: dict, db: Session
):
    mine = _server(client, auth_headers)
    theirs = _server(client, {"X-User-Id": str(uuid.uuid4())})
    intruder = uuid.uuid4()
    _join(db, theirs, intruder)

    body = _get(client, auth_headers, mine).json()["data"]

    assert str(intruder) not in [m["user_id"] for m in body]


def test_does_not_expose_the_membership_row_id_nor_identity_data(
    client: TestClient, auth_headers: dict
):
    # El id de `server_members` no le sirve a nadie de afuera: los endpoints de
    # asignación se dirigen por `user_id`. Y el nombre es de `identity`.
    server_id = _server(client, auth_headers)

    member = _get(client, auth_headers, server_id).json()["data"][0]

    assert set(member) == {"user_id", "joined_at", "roles"}
