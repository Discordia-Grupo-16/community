import uuid
from fastapi.testclient import TestClient


def _create_server(client: TestClient, headers: dict, name: str = "Test Server") -> str:
    res = client.post("/servers/", data={"name": name}, headers=headers)
    assert res.status_code == 201
    return res.json()["id"]


# --- CA 1: Successful creation ---

def test_create_text_channel_success(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(f"/servers/{server_id}/channels/", data={"name": "announcements", "type": "text"}, headers=auth_headers)
    assert res.status_code == 201
    data = res.json()
    assert data["name"] == "announcements"
    assert data["type"] == "text"
    assert data["server_id"] == server_id


def test_create_voice_channel_success(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(f"/servers/{server_id}/channels/", data={"name": "gaming", "type": "voice"}, headers=auth_headers)
    assert res.status_code == 201
    assert res.json()["type"] == "voice"


def test_create_channel_default_type_is_text(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(f"/servers/{server_id}/channels/", data={"name": "chat"}, headers=auth_headers)
    assert res.status_code == 201
    assert res.json()["type"] == "text"


def test_create_channel_position_is_last(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    # server already has 2 default channels (position 0 and 1)
    res = client.post(f"/servers/{server_id}/channels/", data={"name": "third"}, headers=auth_headers)
    assert res.status_code == 201
    assert res.json()["position"] == 2


# --- CA 2: Invalid or duplicate name ---

def test_create_channel_empty_name(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(f"/servers/{server_id}/channels/", data={"name": ""}, headers=auth_headers)
    assert res.status_code == 422


def test_create_channel_name_only_spaces(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(f"/servers/{server_id}/channels/", data={"name": "   "}, headers=auth_headers)
    assert res.status_code == 422


def test_create_channel_duplicate_name(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    client.post(f"/servers/{server_id}/channels/", data={"name": "rules"}, headers=auth_headers)
    res = client.post(f"/servers/{server_id}/channels/", data={"name": "rules"}, headers=auth_headers)
    assert res.status_code == 409


def test_create_channel_invalid_type(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(f"/servers/{server_id}/channels/", data={"name": "chat", "type": "video"}, headers=auth_headers)
    assert res.status_code == 422


# --- CA 3: No permissions ---

def test_create_channel_non_owner_forbidden(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    other = {"X-User-Id": str(uuid.uuid4())}
    res = client.post(f"/servers/{server_id}/channels/", data={"name": "chat"}, headers=other)
    assert res.status_code == 403


def test_create_channel_server_not_found(client: TestClient, auth_headers: dict):
    fake_id = str(uuid.uuid4())
    res = client.post(f"/servers/{fake_id}/channels/", data={"name": "chat"}, headers=auth_headers)
    assert res.status_code == 404
