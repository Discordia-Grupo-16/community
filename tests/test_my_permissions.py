import uuid
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import models, permissions
from app.schemas import ServerOut


@pytest.fixture
def owner() -> dict:
    return {"X-User-Id": str(uuid.uuid4())}


def _server(client: TestClient, headers: dict) -> str:
    res = client.post("/servers/", data={"name": "Test Server"}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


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

    body = client.get(f"/servers/{server_id}", headers=owner).json()["data"]

    assert body["my_permissions"] == permissions.ALL
    assert "ADMINISTRATOR" in body["my_permission_names"]


def test_creating_a_server_already_answers_with_the_permissions(client: TestClient, owner: dict):
    # So the client does not have to deduce it by comparing owner_id with its
    # own id, which is the check this field exists to replace.
    res = client.post("/servers/", data={"name": "Test Server"}, headers=owner)

    assert res.json()["data"]["my_permissions"] == permissions.ALL


def test_a_member_gets_what_their_roles_grant(
    client: TestClient, auth_headers: dict, owner: dict, db: Session
):
    server_id = _server(client, owner)
    granted = permissions.VIEW_CHANNEL | permissions.SEND_MESSAGES
    _member_with(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), granted)

    body = client.get(f"/servers/{server_id}", headers=auth_headers).json()["data"]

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

    body = client.get(f"/servers/{server_id}", headers=auth_headers).json()["data"]

    assert body["my_permissions"] == permissions.NONE
    assert body["my_permission_names"] == []


def test_administrator_arrives_expanded(
    client: TestClient, auth_headers: dict, owner: dict, db: Session
):
    # The client checks bits, so it must not have to know that ADMINISTRATOR
    # implies the rest.
    server_id = _server(client, owner)
    _member_with(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), permissions.ADMINISTRATOR)

    body = client.get(f"/servers/{server_id}", headers=auth_headers).json()["data"]

    assert body["my_permissions"] == permissions.ALL


def test_each_caller_sees_their_own_permissions(
    client: TestClient, auth_headers: dict, owner: dict, db: Session
):
    server_id = _server(client, owner)
    _member_with(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), permissions.VIEW_CHANNEL)

    mine = client.get(f"/servers/{server_id}", headers=auth_headers).json()["data"]
    theirs = client.get(f"/servers/{server_id}", headers=owner).json()["data"]

    assert mine["my_permissions"] == permissions.VIEW_CHANNEL
    assert theirs["my_permissions"] == permissions.ALL


def test_the_server_list_also_carries_them(
    client: TestClient, auth_headers: dict, owner: dict, db: Session
):
    server_id = _server(client, owner)
    _member_with(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), permissions.VIEW_CHANNEL)

    listed = client.get("/servers/", headers=auth_headers).json()["data"]

    mine = [s for s in listed if s["id"] == server_id]
    assert mine and mine[0]["my_permissions"] == permissions.VIEW_CHANNEL


def test_the_permissions_travel_with_the_hidden_channels(
    client: TestClient, auth_headers: dict, owner: dict, db: Session
):
    # Both decisions come from the same calculation: a member without
    # VIEW_CHANNEL gets no channels and a mask saying why.
    server_id = _server(client, owner)
    _member_with(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), permissions.SEND_MESSAGES)

    body = client.get(f"/servers/{server_id}", headers=auth_headers).json()["data"]

    assert body["channels"] == []
    assert body["my_permissions"] == permissions.SEND_MESSAGES


# --- Ningún endpoint que devuelva ServerOut se saltea _visible ---
#
# `ServerOut.my_permissions` tiene default NONE, así que un camino que
# construya el modelo directo desde el ORM no falla: devuelve cero permisos y
# el cliente cree que no puede nada. Estos dos tests son lo que hace que ese
# olvido falle en vez de mentir.


def _server_out_routes() -> list[tuple[str, str]]:
    """Las rutas declaradas con ServerOut como respuesta, leídas del router."""
    from fastapi.routing import APIRoute

    from app.main import app

    def _get_args(model) -> tuple:
        # Python built-in generics: list[X]
        args = getattr(model, "__args__", None)
        if args:
            return args
        # Pydantic v2 generic models: DataResponse[X]
        meta = getattr(model, "__pydantic_generic_metadata__", None)
        if meta:
            return meta.get("args", ())
        return ()

    def _has_server_out(model) -> bool:
        if model is ServerOut:
            return True
        return any(_has_server_out(arg) for arg in _get_args(model))

    found = []
    for route in app.routes:
        if not isinstance(route, APIRoute) or route.response_model is None:
            continue
        if _has_server_out(route.response_model):
            for method in route.methods - {"HEAD", "OPTIONS"}:
                found.append((method, route.path))
    return sorted(found)


def test_every_server_out_route_is_covered_by_this_file():
    # Si alguien agrega un endpoint que devuelve ServerOut, este test falla y
    # lo obliga a sumarlo al de abajo, que es el que chequea los permisos.
    assert _server_out_routes() == [
        ("GET", "/servers/"),
        ("GET", "/servers/{server_id}"),
        ("PATCH", "/servers/{server_id}"),
        ("POST", "/servers/"),
    ]


def test_every_server_out_route_resolves_the_permissions(client: TestClient, auth_headers: dict):
    # El owner tiene todos los bits. Un camino que no pase por `_visible`
    # devolvería NONE, que es el default del schema.
    created = client.post("/servers/", data={"name": "Test Server"}, headers=auth_headers)
    assert created.status_code == 201
    server_id = created.json()["data"]["id"]

    assert created.json()["data"]["my_permissions"] == permissions.ALL

    listed = client.get("/servers/", headers=auth_headers)
    assert listed.status_code == 200
    mine = [s for s in listed.json()["data"] if s["id"] == server_id]
    assert len(mine) == 1
    assert mine[0]["my_permissions"] == permissions.ALL

    one = client.get(f"/servers/{server_id}", headers=auth_headers)
    assert one.status_code == 200
    assert one.json()["data"]["my_permissions"] == permissions.ALL

    with patch("app.routers.servers.cloudinary.uploader.upload") as mock_upload:
        mock_upload.return_value = {"secure_url": "https://res.cloudinary.com/fake/icon.png"}
        patched = client.patch(
            f"/servers/{server_id}",
            data={"name": "Renamed"},
            headers=auth_headers,
        )
    assert patched.status_code == 200
    assert patched.json()["data"]["my_permissions"] == permissions.ALL
