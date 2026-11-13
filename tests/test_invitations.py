import uuid

from fastapi.testclient import TestClient


def _create_server(client: TestClient, headers: dict, name: str = "Test Server") -> str:
    res = client.post("/servers/", data={"name": name}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


# ──────────────────────────────────────────────
# Generar invitación
# ──────────────────────────────────────────────

# --- CA 1: Invitation generated ---


def test_create_invitation_no_limits(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(f"/servers/{server_id}/invitations/", headers=auth_headers)
    assert res.status_code == 201
    data = res.json()["data"]
    assert data["code"]
    assert data["expires_at"] is None
    assert data["max_uses"] is None
    assert data["uses"] == 0


def test_create_invitation_with_expiration(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(
        f"/servers/{server_id}/invitations/",
        data={"expires_in_hours": 24},
        headers=auth_headers,
    )
    assert res.status_code == 201
    assert res.json()["data"]["expires_at"] is not None


def test_create_invitation_with_max_uses(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(
        f"/servers/{server_id}/invitations/",
        data={"max_uses": 10},
        headers=auth_headers,
    )
    assert res.status_code == 201
    assert res.json()["data"]["max_uses"] == 10


def test_create_invitation_with_all_options(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(
        f"/servers/{server_id}/invitations/",
        data={"expires_in_hours": 48, "max_uses": 5},
        headers=auth_headers,
    )
    assert res.status_code == 201
    data = res.json()["data"]
    assert data["expires_at"] is not None
    assert data["max_uses"] == 5


def test_create_invitation_invalid_expires(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(
        f"/servers/{server_id}/invitations/",
        data={"expires_in_hours": 0},
        headers=auth_headers,
    )
    assert res.status_code == 422


def test_create_invitation_invalid_max_uses(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(
        f"/servers/{server_id}/invitations/", data={"max_uses": 0}, headers=auth_headers
    )
    assert res.status_code == 422


def test_create_invitation_codes_are_unique(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    codes = set()
    for _ in range(5):
        res = client.post(f"/servers/{server_id}/invitations/", headers=auth_headers)
        assert res.status_code == 201
        codes.add(res.json()["data"]["code"])
    assert len(codes) == 5


def test_create_invitation_non_owner_forbidden(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    other = {"X-User-Id": str(uuid.uuid4())}
    res = client.post(f"/servers/{server_id}/invitations/", headers=other)
    assert res.status_code == 403


def test_create_invitation_server_not_found(client: TestClient, auth_headers: dict):
    res = client.post(f"/servers/{uuid.uuid4()}/invitations/", headers=auth_headers)
    assert res.status_code == 404


# --- CA 4: Revoke invitation ---


def test_revoke_invitation_success(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(f"/servers/{server_id}/invitations/", headers=auth_headers)
    code = res.json()["data"]["code"]
    res = client.delete(f"/servers/{server_id}/invitations/{code}", headers=auth_headers)
    assert res.status_code == 204


def test_revoke_invitation_no_longer_valid(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(f"/servers/{server_id}/invitations/", headers=auth_headers)
    code = res.json()["data"]["code"]
    client.delete(f"/servers/{server_id}/invitations/{code}", headers=auth_headers)
    res = client.delete(f"/servers/{server_id}/invitations/{code}", headers=auth_headers)
    assert res.status_code == 404


def test_revoke_invitation_non_owner_forbidden(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(f"/servers/{server_id}/invitations/", headers=auth_headers)
    code = res.json()["data"]["code"]
    other = {"X-User-Id": str(uuid.uuid4())}
    res = client.delete(f"/servers/{server_id}/invitations/{code}", headers=other)
    assert res.status_code == 403


# --- List invitations ---


def test_list_invitations(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    client.post(f"/servers/{server_id}/invitations/", headers=auth_headers)
    client.post(f"/servers/{server_id}/invitations/", headers=auth_headers)
    res = client.get(f"/servers/{server_id}/invitations/", headers=auth_headers)
    assert res.status_code == 200
    assert len(res.json()["data"]) == 2


# ──────────────────────────────────────────────
# Unirse a servidor vía invitación
# ──────────────────────────────────────────────


def _create_invitation(client: TestClient, headers: dict, server_id: str, **kwargs) -> str:
    res = client.post(f"/servers/{server_id}/invitations/", data=kwargs, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["code"]


# --- CA 1: Successful join ---


def test_join_server_success(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    code = _create_invitation(client, auth_headers, server_id)
    other = {"X-User-Id": str(uuid.uuid4())}
    res = client.post(f"/invites/{code}/accept", headers=other)
    assert res.status_code == 200
    assert res.json()["data"]["user_id"] == other["X-User-Id"]


def test_join_increments_uses(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    code = _create_invitation(client, auth_headers, server_id)
    client.post(f"/invites/{code}/accept", headers={"X-User-Id": str(uuid.uuid4())})
    res = client.get(f"/servers/{server_id}/invitations/", headers=auth_headers)
    assert res.json()["data"][0]["uses"] == 1


# --- CA 2: Invalid invitation ---


def test_join_code_not_found(client: TestClient, auth_headers: dict):
    res = client.post("/invites/invalid-code/accept", headers=auth_headers)
    assert res.status_code == 404


def test_join_expired_invitation(client: TestClient, auth_headers: dict, db):
    from datetime import datetime, timedelta, timezone

    from app import models as m

    server_id = _create_server(client, auth_headers)
    expired_inv = m.Invitation(
        server_id=uuid.UUID(server_id),
        code="expiredcode123",
        created_by=uuid.UUID(auth_headers["X-User-Id"]),
        expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
    )
    db.add(expired_inv)
    db.commit()
    other = {"X-User-Id": str(uuid.uuid4())}
    res = client.post("/invites/expiredcode123/accept", headers=other)
    assert res.status_code == 410


def test_join_max_uses_reached(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    code = _create_invitation(client, auth_headers, server_id, max_uses=1)
    client.post(f"/invites/{code}/accept", headers={"X-User-Id": str(uuid.uuid4())})
    res = client.post(f"/invites/{code}/accept", headers={"X-User-Id": str(uuid.uuid4())})
    assert res.status_code == 410


def test_join_revoked_invitation(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    code = _create_invitation(client, auth_headers, server_id)
    client.delete(f"/servers/{server_id}/invitations/{code}", headers=auth_headers)
    res = client.post(f"/invites/{code}/accept", headers={"X-User-Id": str(uuid.uuid4())})
    assert res.status_code == 404


# --- CA 3: Already a member ---


def test_join_already_member_returns_ok(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    code = _create_invitation(client, auth_headers, server_id)
    other = {"X-User-Id": str(uuid.uuid4())}
    client.post(f"/invites/{code}/accept", headers=other)
    res = client.post(f"/invites/{code}/accept", headers=other)
    assert res.status_code == 200


def test_join_already_member_does_not_duplicate(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    code = _create_invitation(client, auth_headers, server_id)
    other = {"X-User-Id": str(uuid.uuid4())}
    client.post(f"/invites/{code}/accept", headers=other)
    client.post(f"/invites/{code}/accept", headers=other)
    res = client.get(f"/servers/{server_id}/invitations/", headers=auth_headers)
    assert res.json()["data"][0]["uses"] == 1  # uses only incremented once


# --- CA 4: Banned user ---


def test_join_banned_user_rejected(client: TestClient, auth_headers: dict, db):
    server_id = _create_server(client, auth_headers)
    code = _create_invitation(client, auth_headers, server_id)
    banned_user_id = uuid.uuid4()
    from app import models as m

    ban = m.BannedMember(
        server_id=uuid.UUID(server_id),
        user_id=banned_user_id,
        banned_by=uuid.UUID(auth_headers["X-User-Id"]),
    )
    db.add(ban)
    db.commit()
    res = client.post(f"/invites/{code}/accept", headers={"X-User-Id": str(banned_user_id)})
    assert res.status_code == 403
