"""Dónde nace un rol nuevo una vez que se puede reordenar (SCRUM-65, Reordenar jerarquía de roles).

Ver `docs/adr/0002-reordenar-la-jerarquia-de-roles.md`.
"""

import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import models, ownership


def _server(client: TestClient, headers: dict) -> str:
    res = client.post("/servers/", data={"name": "Grupo 16"}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


def _role(client: TestClient, headers: dict, server_id: str, name: str) -> str:
    res = client.post(f"/servers/{server_id}/roles/", data={"name": name}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


def _roles(client: TestClient, headers: dict, server_id: str):
    res = client.get(f"/servers/{server_id}/roles/", headers=headers)
    return res.json()["data"], res.headers.get("etag")


def _names(client: TestClient, headers: dict, server_id: str) -> list[str]:
    return [role["name"] for role in _roles(client, headers, server_id)[0]]


def _positions(client: TestClient, headers: dict, server_id: str) -> list[int]:
    return [role["position"] for role in _roles(client, headers, server_id)[0]]


def test_a_new_role_is_born_right_above_the_default_role_even_with_roles_below_it(
    client: TestClient, auth_headers: dict
):
    server_id = _server(client, auth_headers)
    _role(client, auth_headers, server_id, "Viejo")
    roles, etag = _roles(client, auth_headers, server_id)
    by_name = {role["name"]: role["id"] for role in roles}
    res = client.put(
        f"/servers/{server_id}/roles/order",
        json={"role_ids": [by_name["Viejo"], by_name["everyone"]]},
        headers={**auth_headers, "If-Match": etag},
    )
    assert res.status_code == 200

    _role(client, auth_headers, server_id, "Nuevo")

    assert _names(client, auth_headers, server_id) == ["Viejo", "everyone", "Nuevo"]
    positions = _positions(client, auth_headers, server_id)
    assert len(set(positions)) == len(positions)


def test_without_roles_below_the_default_role_nothing_changes(
    client: TestClient, auth_headers: dict
):
    server_id = _server(client, auth_headers)
    _role(client, auth_headers, server_id, "Primero")

    _role(client, auth_headers, server_id, "Segundo")

    assert _names(client, auth_headers, server_id) == ["everyone", "Segundo", "Primero"]


def test_without_a_default_role_it_is_born_above_the_lowest(
    client: TestClient, auth_headers: dict, db: Session
):
    server_id = _server(client, auth_headers)
    _role(client, auth_headers, server_id, "Primero")
    db.query(models.Role).filter_by(server_id=uuid.UUID(server_id)).update({"is_default": False})
    db.flush()

    _role(client, auth_headers, server_id, "Segundo")

    assert _names(client, auth_headers, server_id) == ["everyone", "Segundo", "Primero"]


def test_creating_a_role_locks_the_server(client: TestClient, auth_headers: dict, monkeypatch):
    server_id = _server(client, auth_headers)
    calls: list[uuid.UUID] = []
    original = ownership.lock_server

    def spy(session, locked_id):
        calls.append(locked_id)
        return original(session, locked_id)

    monkeypatch.setattr(ownership, "lock_server", spy)

    _role(client, auth_headers, server_id, "Nuevo")

    assert calls == [uuid.UUID(server_id)]
