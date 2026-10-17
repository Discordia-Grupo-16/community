import uuid

from fastapi.testclient import TestClient

from app import permissions


def _create_server(client: TestClient, headers: dict, name: str = "Test Server") -> str:
    res = client.post("/servers/", data={"name": name}, headers=headers)
    assert res.status_code == 201
    return res.json()["id"]


# --- AC 1: Successful creation ---


def test_create_role_success(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(
        f"/servers/{server_id}/roles/", data={"name": "Moderator"}, headers=auth_headers
    )
    assert res.status_code == 201
    data = res.json()
    assert data["name"] == "Moderator"
    assert data["permissions"] == 0
    assert data["server_id"] == server_id


def test_create_role_position_is_last(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    client.post(f"/servers/{server_id}/roles/", data={"name": "First"}, headers=auth_headers)
    res = client.post(f"/servers/{server_id}/roles/", data={"name": "Second"}, headers=auth_headers)
    assert res.status_code == 201
    # El rol por defecto del servidor ocupa la posición 0 (SCRUM-63), así que
    # el primero que se crea a mano queda en 1 y este en 2.
    assert res.json()["position"] == 2


def test_create_role_empty_name(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(f"/servers/{server_id}/roles/", data={"name": ""}, headers=auth_headers)
    assert res.status_code == 422


def test_create_role_name_only_spaces(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(f"/servers/{server_id}/roles/", data={"name": "   "}, headers=auth_headers)
    assert res.status_code == 422


# --- AC 2: No permissions ---


def test_create_role_non_owner_forbidden(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    other_user_headers = {"X-User-Id": str(uuid.uuid4())}
    res = client.post(
        f"/servers/{server_id}/roles/",
        data={"name": "Moderator"},
        headers=other_user_headers,
    )
    assert res.status_code == 403


def test_create_role_server_not_found(client: TestClient, auth_headers: dict):
    fake_id = str(uuid.uuid4())
    res = client.post(
        f"/servers/{fake_id}/roles/", data={"name": "Moderator"}, headers=auth_headers
    )
    assert res.status_code == 404


# --- List roles ---


def test_list_roles(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    client.post(f"/servers/{server_id}/roles/", data={"name": "First"}, headers=auth_headers)
    client.post(f"/servers/{server_id}/roles/", data={"name": "Second"}, headers=auth_headers)
    res = client.get(f"/servers/{server_id}/roles/", headers=auth_headers)
    assert res.status_code == 200
    names = [r["name"] for r in res.json()]
    # `everyone` primero: es el rol por defecto del servidor y va en la
    # posición más baja (SCRUM-63).
    assert names == [permissions.DEFAULT_ROLE_NAME, "First", "Second"]


# --- Listar roles pide ser miembro (review de docs#31 / community#16) ---


def test_list_roles_requires_membership(client: TestClient, auth_headers: dict):
    # Los bitmasks dicen qué puede hacer cada rol: no son dato público para
    # cualquier autenticado que conozca el UUID de un servidor.
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _create_server(client, owner)

    res = client.get(f"/servers/{server_id}/roles/", headers=auth_headers)

    assert res.status_code == 403
    assert res.json()["detail"] == "No sos miembro de este servidor"


def test_list_roles_of_a_server_that_does_not_exist_is_404(client: TestClient, auth_headers: dict):
    # El 404 va antes que el 403: no existir no es un dato que haya que
    # proteger, y si no un servidor inexistente diría "no sos miembro".
    res = client.get(f"/servers/{uuid.uuid4()}/roles/", headers=auth_headers)

    assert res.status_code == 404
