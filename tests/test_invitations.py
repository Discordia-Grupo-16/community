import uuid

from fastapi.testclient import TestClient


def _create_server(client: TestClient, headers: dict, name: str = "Test Server") -> str:
    res = client.post("/servers/", data={"name": name}, headers=headers)
    assert res.status_code == 201
    return res.json()["id"]


# ──────────────────────────────────────────────
# Generar invitación
# ──────────────────────────────────────────────

# --- CA 1: Invitation generated ---


def test_create_invitation_no_limits(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(f"/servers/{server_id}/invites/", headers=auth_headers)
    assert res.status_code == 201
    data = res.json()
    assert data["code"]
    assert data["expires_at"] is None
    assert data["max_uses"] is None
    assert data["uses"] == 0


def test_create_invitation_with_expiration(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(
        f"/servers/{server_id}/invites/",
        data={"expires_in_hours": 24},
        headers=auth_headers,
    )
    assert res.status_code == 201
    assert res.json()["expires_at"] is not None


def test_create_invitation_with_max_uses(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(
        f"/servers/{server_id}/invites/", data={"max_uses": 10}, headers=auth_headers
    )
    assert res.status_code == 201
    assert res.json()["max_uses"] == 10


def test_create_invitation_with_all_options(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(
        f"/servers/{server_id}/invites/",
        data={"expires_in_hours": 48, "max_uses": 5},
        headers=auth_headers,
    )
    assert res.status_code == 201
    data = res.json()
    assert data["expires_at"] is not None
    assert data["max_uses"] == 5


def test_create_invitation_invalid_expires(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(
        f"/servers/{server_id}/invites/",
        data={"expires_in_hours": 0},
        headers=auth_headers,
    )
    assert res.status_code == 422


def test_create_invitation_invalid_max_uses(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(
        f"/servers/{server_id}/invites/", data={"max_uses": 0}, headers=auth_headers
    )
    assert res.status_code == 422


def test_create_invitation_codes_are_unique(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    codes = set()
    for _ in range(5):
        res = client.post(f"/servers/{server_id}/invites/", headers=auth_headers)
        assert res.status_code == 201
        codes.add(res.json()["code"])
    assert len(codes) == 5


def test_create_invitation_non_owner_forbidden(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    other = {"X-User-Id": str(uuid.uuid4())}
    res = client.post(f"/servers/{server_id}/invites/", headers=other)
    assert res.status_code == 403


def test_create_invitation_server_not_found(client: TestClient, auth_headers: dict):
    res = client.post(f"/servers/{uuid.uuid4()}/invites/", headers=auth_headers)
    assert res.status_code == 404


# --- CA 4: Revoke invitation ---


def test_revoke_invitation_success(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(f"/servers/{server_id}/invites/", headers=auth_headers)
    code = res.json()["code"]
    res = client.delete(f"/servers/{server_id}/invites/{code}", headers=auth_headers)
    assert res.status_code == 204


def test_revoke_invitation_no_longer_valid(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(f"/servers/{server_id}/invites/", headers=auth_headers)
    code = res.json()["code"]
    client.delete(f"/servers/{server_id}/invites/{code}", headers=auth_headers)
    res = client.delete(f"/servers/{server_id}/invites/{code}", headers=auth_headers)
    assert res.status_code == 404


def test_revoke_invitation_non_owner_forbidden(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(f"/servers/{server_id}/invites/", headers=auth_headers)
    code = res.json()["code"]
    other = {"X-User-Id": str(uuid.uuid4())}
    res = client.delete(f"/servers/{server_id}/invites/{code}", headers=other)
    assert res.status_code == 403


# --- List invitations ---


def test_list_invitations(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    client.post(f"/servers/{server_id}/invites/", headers=auth_headers)
    client.post(f"/servers/{server_id}/invites/", headers=auth_headers)
    res = client.get(f"/servers/{server_id}/invites/", headers=auth_headers)
    assert res.status_code == 200
    assert len(res.json()) == 2
