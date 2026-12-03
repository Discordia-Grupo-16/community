"""DELETE /servers/{server_id}/roles/{role_id} (SCRUM-64, Eliminar rol)."""

import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import models, permissions, role_deletion

GONE = "Ese rol ya no existe"


def _server(client: TestClient, headers: dict) -> str:
    res = client.post("/servers/", data={"name": "Grupo 16"}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


def _role(client: TestClient, headers: dict, server_id: str, name: str) -> str:
    res = client.post(f"/servers/{server_id}/roles/", data={"name": name}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


def _give(db: Session, server_id: str, user_id: uuid.UUID, role_id: str) -> None:
    member = (
        db.query(models.ServerMember)
        .filter_by(server_id=uuid.UUID(server_id), user_id=user_id)
        .first()
    )
    if member is None:
        member = models.ServerMember(server_id=uuid.UUID(server_id), user_id=user_id)
        db.add(member)
        db.flush()
    db.add(models.MemberRole(member_id=member.id, role_id=uuid.UUID(role_id)))
    db.flush()


def _grant(db: Session, role_id: str, perms: int) -> None:
    db.get(models.Role, uuid.UUID(role_id)).permissions = perms
    db.flush()


def _as(user_id: uuid.UUID) -> dict:
    return {"X-User-Id": str(user_id)}


def _url(server_id: str, role_id: str) -> str:
    return f"/servers/{server_id}/roles/{role_id}"


def _role_names(client: TestClient, headers: dict, server_id: str) -> list[str]:
    return [
        r["name"]
        for r in client.get(f"/servers/{server_id}/roles/", headers=headers).json()["data"]
    ]


def _assert_problem(response, status_code: int, detail: str) -> None:
    assert response.status_code == status_code
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["detail"] == detail


# --- CA1: el owner elimina un rol ---


def test_the_owner_deletes_a_role(client: TestClient, auth_headers: dict, db: Session):
    server_id = _server(client, auth_headers)
    role_id = _role(client, auth_headers, server_id, "Moderador")
    m = uuid.uuid4()
    _give(db, server_id, m, role_id)

    res = client.delete(_url(server_id, role_id), headers=auth_headers)

    assert res.status_code == 204
    assert "Moderador" not in _role_names(client, auth_headers, server_id)
    members = client.get(f"/servers/{server_id}/members/", headers=auth_headers).json()["data"]
    roles_of_m = next(x["roles"] for x in members if x["user_id"] == str(m))
    assert roles_of_m == []


# --- CA2: sin MANAGE_ROLES no se elimina ---


def test_without_manage_roles_it_is_rejected(client: TestClient, auth_headers: dict, db: Session):
    server_id = _server(client, auth_headers)
    role_id = _role(client, auth_headers, server_id, "Moderador")
    mine = _role(client, auth_headers, server_id, "Mío")
    _grant(db, mine, permissions.KICK_MEMBERS)
    a = uuid.uuid4()
    _give(db, server_id, a, mine)

    res = client.delete(_url(server_id, role_id), headers=_as(a))

    _assert_problem(res, 403, "No tenés permiso para eliminar roles")
    assert "Moderador" in _role_names(client, auth_headers, server_id)


# --- El rol ya no existe ---


def test_deleting_twice_is_not_found_and_publishes_once(
    client: TestClient, auth_headers: dict, published: list
):
    server_id = _server(client, auth_headers)
    role_id = _role(client, auth_headers, server_id, "Moderador")
    assert client.delete(_url(server_id, role_id), headers=auth_headers).status_code == 204
    published.clear()

    res = client.delete(_url(server_id, role_id), headers=auth_headers)

    _assert_problem(res, 404, GONE)
    assert published == []


def test_an_unknown_server_is_not_found(client: TestClient, auth_headers: dict):
    res = client.delete(_url(str(uuid.uuid4()), str(uuid.uuid4())), headers=auth_headers)

    _assert_problem(res, 404, "Servidor no encontrado")


def test_editing_a_deleted_role_says_it_no_longer_exists(client: TestClient, auth_headers: dict):
    server_id = _server(client, auth_headers)
    role_id = _role(client, auth_headers, server_id, "Moderador")
    client.delete(_url(server_id, role_id), headers=auth_headers)

    res = client.patch(_url(server_id, role_id), json={"permissions": []}, headers=auth_headers)

    _assert_problem(res, 404, GONE)


def test_assigning_a_deleted_role_says_it_no_longer_exists(
    client: TestClient, auth_headers: dict, db: Session
):
    server_id = _server(client, auth_headers)
    role_id = _role(client, auth_headers, server_id, "Moderador")
    m = uuid.uuid4()
    db.add(models.ServerMember(server_id=uuid.UUID(server_id), user_id=m))
    db.flush()
    client.delete(_url(server_id, role_id), headers=auth_headers)

    res = client.put(f"{_url(server_id, role_id)}/members/{m}", headers=auth_headers)

    _assert_problem(res, 404, GONE)


# --- Eventos ---


def test_deleting_publishes_the_permissions_and_the_deletion(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    role_id = _role(client, auth_headers, server_id, "Moderador")
    _grant(db, role_id, permissions.KICK_MEMBERS)
    m = uuid.uuid4()
    _give(db, server_id, m, role_id)
    published.clear()

    client.delete(_url(server_id, role_id), headers=auth_headers)

    # The audit log entry goes with its own event, which is not one of these.
    assert [e for e in published if e[0] != "community.audit-entry.recorded"] == [
        (
            permissions.CHANGED_EVENT,
            {
                "serverId": server_id,
                # The role is gone: the member is announced without it.
                "members": [{"userId": str(m), "permissions": 0, "roleIds": []}],
            },
        ),
        (role_deletion.ROLE_DELETED_EVENT, {"serverId": server_id, "roleId": role_id}),
    ]


def test_deleting_a_role_nobody_has_only_publishes_the_deletion(
    client: TestClient, auth_headers: dict, published: list
):
    server_id = _server(client, auth_headers)
    role_id = _role(client, auth_headers, server_id, "Moderador")
    published.clear()

    client.delete(_url(server_id, role_id), headers=auth_headers)

    # The audit log entry goes with its own event, which is not one of these.
    assert [e for e in published if e[0] != "community.audit-entry.recorded"] == [
        (role_deletion.ROLE_DELETED_EVENT, {"serverId": server_id, "roleId": role_id})
    ]
