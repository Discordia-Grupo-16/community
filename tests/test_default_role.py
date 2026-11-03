import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import models, permissions

OWNER = uuid.UUID("550e8400-e29b-41d4-a716-446655440000")


@pytest.fixture(autouse=True)
def silence_bus(monkeypatch):
    monkeypatch.setattr("app.routers.servers.publish", lambda *a, **k: None)
    monkeypatch.setattr("app.routers.roles.publish", lambda *a, **k: None)
    monkeypatch.setattr("app.routers.invitations.publish", lambda *a, **k: None)


def _server(client: TestClient, headers: dict) -> str:
    res = client.post("/servers/", data={"name": "Test Server"}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


def _role(client: TestClient, headers: dict, server_id: str, name: str) -> str:
    res = client.post(f"/servers/{server_id}/roles/", data={"name": name}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


def _roles(client: TestClient, headers: dict, server_id: str) -> list[dict]:
    res = client.get(f"/servers/{server_id}/roles/", headers=headers)
    assert res.status_code == 200
    return res.json()["data"]


def _join_by_invite(client: TestClient, server_id: str, owner: dict, newcomer: dict) -> str:
    invite = client.post(f"/servers/{server_id}/invitations/", headers=owner)
    code = invite.json()["data"]["code"]
    res = client.post(f"/invites/{code}/accept", headers=newcomer)
    assert res.status_code == 200
    return code


def _grant(db: Session, role_id: str, perms: int):
    role = db.query(models.Role).filter(models.Role.id == uuid.UUID(role_id)).first()
    role.permissions = perms
    db.flush()


def _give(db: Session, server_id: str, user_id: uuid.UUID, role_id: str):
    member = (
        db.query(models.ServerMember)
        .filter(
            models.ServerMember.server_id == uuid.UUID(server_id),
            models.ServerMember.user_id == user_id,
        )
        .first()
    )
    if member is None:
        member = models.ServerMember(server_id=uuid.UUID(server_id), user_id=user_id)
        db.add(member)
        db.flush()
    db.add(models.MemberRole(member_id=member.id, role_id=uuid.UUID(role_id)))
    db.flush()


# --- El servidor nace con un rol por defecto ---


def test_a_new_server_has_a_default_role(client: TestClient, auth_headers: dict):
    server_id = _server(client, auth_headers)

    roles = _roles(client, auth_headers, server_id)

    assert len(roles) == 1
    assert roles[0]["name"] == permissions.DEFAULT_ROLE_NAME
    assert roles[0]["is_default"] is True
    assert roles[0]["position"] == 0


def test_the_default_role_can_see_write_and_connect(client: TestClient, auth_headers: dict):
    # Ver, escribir y entrar a la voz, no solo ver: la historia pide un acceso
    # base "sin intervención manual", y un miembro que lee pero no habla obliga
    # al dueño a asignarle un rol a cada uno igual.
    server_id = _server(client, auth_headers)

    roles = _roles(client, auth_headers, server_id)

    assert sorted(roles[0]["permission_names"]) == ["CONNECT", "SEND_MESSAGES", "VIEW_CHANNEL"]


def test_the_creator_also_has_the_default_role(client: TestClient, auth_headers: dict, db: Session):
    # Si el owner no lo tuviera, el nombre del rol sería mentira. No le cambia
    # nada: tiene todos los permisos sin depender de ningún rol.
    server_id = _server(client, auth_headers)

    res = client.get(f"/servers/{server_id}/members/", headers=auth_headers)

    member = res.json()["data"][0]
    assert [r["name"] for r in member["roles"]] == [permissions.DEFAULT_ROLE_NAME]


# --- CA1: asignación automática al unirse ---


def test_joining_by_invitation_assigns_the_default_role(
    client: TestClient, auth_headers: dict, db: Session
):
    server_id = _server(client, auth_headers)
    newcomer = {"X-User-Id": str(uuid.uuid4())}

    _join_by_invite(client, server_id, auth_headers, newcomer)

    res = client.get(f"/servers/{server_id}/members/", headers=auth_headers)
    by_user = {m["user_id"]: m for m in res.json()["data"]}
    assert [r["name"] for r in by_user[newcomer["X-User-Id"]]["roles"]] == [
        permissions.DEFAULT_ROLE_NAME
    ]


def test_a_newcomer_can_see_the_channels_right_away(client: TestClient, auth_headers: dict):
    # Es el agujero que esta historia cierra: sin rol por defecto, quien entra
    # no tiene VIEW_CHANNEL y la respuesta le llega sin canales.
    server_id = _server(client, auth_headers)
    newcomer = {"X-User-Id": str(uuid.uuid4())}
    _join_by_invite(client, server_id, auth_headers, newcomer)

    res = client.get(f"/servers/{server_id}", headers=newcomer)

    assert res.status_code == 200
    assert len(res.json()["data"]["channels"]) == 2
    assert res.json()["data"]["my_permissions"] == permissions.DEFAULT_ROLE_PERMISSIONS


def test_a_server_without_a_default_role_assigns_nothing(
    client: TestClient, auth_headers: dict, db: Session
):
    # Estado válido: el CA1 dice "dado que un servidor tiene configurado un rol
    # por defecto". Sin ninguno, entrar no asigna nada y no falla.
    server_id = _server(client, auth_headers)
    everyone = permissions.default_role(db, uuid.UUID(server_id))
    everyone.is_default = False
    db.flush()
    newcomer = {"X-User-Id": str(uuid.uuid4())}

    _join_by_invite(client, server_id, auth_headers, newcomer)

    res = client.get(f"/servers/{server_id}/members/", headers=auth_headers)
    by_user = {m["user_id"]: m for m in res.json()["data"]}
    assert by_user[newcomer["X-User-Id"]]["roles"] == []


# --- Cambiar cuál es el rol por defecto ---


def test_marking_another_role_unmarks_the_previous_one(
    client: TestClient, auth_headers: dict, db: Session
):
    # La exclusividad es lo que cubre el CA2 por construcción: no hay forma de
    # desmarcar, solo de reemplazar, así que el servidor nunca queda sin uno.
    server_id = _server(client, auth_headers)
    nuevo = _role(client, auth_headers, server_id, "Miembro")

    res = client.put(f"/servers/{server_id}/roles/{nuevo}/default", headers=auth_headers)

    assert res.status_code == 204
    defaults = [r["name"] for r in _roles(client, auth_headers, server_id) if r["is_default"]]
    assert defaults == ["Miembro"]


def test_marking_the_role_that_is_already_default_is_idempotent(
    client: TestClient, auth_headers: dict, db: Session
):
    server_id = _server(client, auth_headers)
    everyone = permissions.default_role(db, uuid.UUID(server_id))

    res = client.put(f"/servers/{server_id}/roles/{everyone.id}/default", headers=auth_headers)

    assert res.status_code == 204
    defaults = [r["name"] for r in _roles(client, auth_headers, server_id) if r["is_default"]]
    assert defaults == [permissions.DEFAULT_ROLE_NAME]


def test_the_new_default_is_the_one_that_a_newcomer_receives(
    client: TestClient, auth_headers: dict
):
    server_id = _server(client, auth_headers)
    nuevo = _role(client, auth_headers, server_id, "Miembro")
    client.put(f"/servers/{server_id}/roles/{nuevo}/default", headers=auth_headers)
    newcomer = {"X-User-Id": str(uuid.uuid4())}

    _join_by_invite(client, server_id, auth_headers, newcomer)

    res = client.get(f"/servers/{server_id}/members/", headers=auth_headers)
    by_user = {m["user_id"]: m for m in res.json()["data"]}
    assert [r["name"] for r in by_user[newcomer["X-User-Id"]]["roles"]] == ["Miembro"]


def test_a_member_without_manage_roles_cannot_change_the_default(client: TestClient, db: Session):
    owner = {"X-User-Id": str(OWNER)}
    server_id = _server(client, owner)
    nuevo = _role(client, owner, server_id, "Miembro")
    plain = uuid.uuid4()
    _give(db, server_id, plain, nuevo)

    res = client.put(
        f"/servers/{server_id}/roles/{nuevo}/default", headers={"X-User-Id": str(plain)}
    )

    assert res.status_code == 403


def test_cannot_mark_as_default_a_role_above_your_own(client: TestClient, db: Session):
    # Marcar como defecto un rol más alto sería dárselo a todo el que entre:
    # la misma escalada que la jerarquía impide al asignarlo a mano.
    owner = {"X-User-Id": str(OWNER)}
    server_id = _server(client, owner)
    higher = _role(client, owner, server_id, "Admin")
    manager = _role(client, owner, server_id, "Manager")
    _grant(db, manager, permissions.MANAGE_ROLES)
    actor = uuid.uuid4()
    _give(db, server_id, actor, manager)

    res = client.put(
        f"/servers/{server_id}/roles/{higher}/default", headers={"X-User-Id": str(actor)}
    )

    assert res.status_code == 403


def test_an_unknown_role_is_not_found(client: TestClient, auth_headers: dict):
    server_id = _server(client, auth_headers)

    res = client.put(f"/servers/{server_id}/roles/{uuid.uuid4()}/default", headers=auth_headers)

    assert res.status_code == 404


# --- El rol por defecto se puede editar como cualquier otro ---


def test_the_default_role_can_be_edited(client: TestClient, auth_headers: dict, db: Session):
    # El CA2 habla de no poder *eliminarlo*. Editarlo es otra operación y pasa
    # por el PATCH de SCRUM-61 como cualquier rol.
    server_id = _server(client, auth_headers)
    everyone = permissions.default_role(db, uuid.UUID(server_id))

    res = client.patch(
        f"/servers/{server_id}/roles/{everyone.id}",
        json={"permissions": ["VIEW_CHANNEL"]},
        headers=auth_headers,
    )

    assert res.status_code == 200
    assert res.json()["data"]["permission_names"] == ["VIEW_CHANNEL"]
    assert res.json()["data"]["is_default"] is True


def test_editing_the_default_role_changes_what_newcomers_get(
    client: TestClient, auth_headers: dict, db: Session
):
    server_id = _server(client, auth_headers)
    everyone = permissions.default_role(db, uuid.UUID(server_id))
    client.patch(
        f"/servers/{server_id}/roles/{everyone.id}",
        json={"permissions": ["VIEW_CHANNEL"]},
        headers=auth_headers,
    )
    newcomer = {"X-User-Id": str(uuid.uuid4())}

    _join_by_invite(client, server_id, auth_headers, newcomer)

    res = client.get(f"/servers/{server_id}", headers=newcomer)
    assert res.json()["data"]["my_permissions"] == permissions.VIEW_CHANNEL
