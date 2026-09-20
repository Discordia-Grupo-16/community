import uuid


from fastapi.testclient import TestClient


def _create_server(client: TestClient, headers: dict, name: str = "Test Server") -> str:
    res = client.post("/servers/", data={"name": name}, headers=headers)
    assert res.status_code == 201
    return res.json()["id"]


# --- CA 1: Successful creation ---



def test_create_text_channel_success(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(
        f"/servers/{server_id}/channels/",
        data={"name": "announcements", "type": "text"},
        headers=auth_headers,
    )
    res = client.post(
        f"/servers/{server_id}/channels/",
        data={"name": "announcements", "type": "text"},
        headers=auth_headers,
    )
    assert res.status_code == 201
    data = res.json()
    assert data["name"] == "announcements"
    assert data["type"] == "text"
    assert data["server_id"] == server_id


def test_create_voice_channel_success(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(
        f"/servers/{server_id}/channels/",
        data={"name": "gaming", "type": "voice"},
        headers=auth_headers,
    )
    res = client.post(
        f"/servers/{server_id}/channels/",
        data={"name": "gaming", "type": "voice"},
        headers=auth_headers,
    )
    assert res.status_code == 201
    assert res.json()["type"] == "voice"


def test_create_channel_default_type_is_text(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(
        f"/servers/{server_id}/channels/", data={"name": "chat"}, headers=auth_headers
    )
    res = client.post(
        f"/servers/{server_id}/channels/", data={"name": "chat"}, headers=auth_headers
    )
    assert res.status_code == 201
    assert res.json()["type"] == "text"


def test_create_channel_position_is_last(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    # server already has 2 default channels (position 0 and 1)
    res = client.post(
        f"/servers/{server_id}/channels/", data={"name": "third"}, headers=auth_headers
    )
    res = client.post(
        f"/servers/{server_id}/channels/", data={"name": "third"}, headers=auth_headers
    )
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
    res = client.post(
        f"/servers/{server_id}/channels/", data={"name": "rules"}, headers=auth_headers
    )
    res = client.post(
        f"/servers/{server_id}/channels/", data={"name": "rules"}, headers=auth_headers
    )
    assert res.status_code == 409


def test_create_channel_invalid_type(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(
        f"/servers/{server_id}/channels/",
        data={"name": "chat", "type": "video"},
        headers=auth_headers,
    )
    res = client.post(
        f"/servers/{server_id}/channels/",
        data={"name": "chat", "type": "video"},
        headers=auth_headers,
    )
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


# ──────────────────────────────────────────────
# Listar canales
# ──────────────────────────────────────────────


def test_list_channels_member(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.get(f"/servers/{server_id}/channels/", headers=auth_headers)
    assert res.status_code == 200
    assert len(res.json()) == 2  # default text + voice channels


def test_list_channels_non_member_forbidden(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    other = {"X-User-Id": str(uuid.uuid4())}
    res = client.get(f"/servers/{server_id}/channels/", headers=other)
    assert res.status_code == 403


def test_list_channels_server_not_found(client: TestClient, auth_headers: dict):
    res = client.get(f"/servers/{uuid.uuid4()}/channels/", headers=auth_headers)
    assert res.status_code == 404


# ──────────────────────────────────────────────
# Editar canal
# ──────────────────────────────────────────────


def _create_channel(
    client: TestClient,
    headers: dict,
    server_id: str,
    name: str = "general",
    type: str = "text",
) -> str:
    res = client.post(
        f"/servers/{server_id}/channels/",
        data={"name": name, "type": type},
        headers=headers,
    )

def _create_channel(
    client: TestClient,
    headers: dict,
    server_id: str,
    name: str = "general",
    type: str = "text",
) -> str:
    res = client.post(
        f"/servers/{server_id}/channels/",
        data={"name": name, "type": type},
        headers=headers,
    )
    assert res.status_code == 201
    return res.json()["id"]


# --- CA 1: Successful edit ---



def test_update_channel_name(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    channel_id = _create_channel(client, auth_headers, server_id, name="old-name")
    res = client.patch(
        f"/servers/{server_id}/channels/{channel_id}",
        data={"name": "new-name"},
        headers=auth_headers,
    )
    assert res.status_code == 200
    assert res.json()["name"] == "new-name"


def test_update_channel_topic(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    channel_id = _create_channel(client, auth_headers, server_id, name="chat")
    res = client.patch(
        f"/servers/{server_id}/channels/{channel_id}",
        data={"topic": "Talk about anything"},
        headers=auth_headers,
    )
    assert res.status_code == 200
    assert res.json()["topic"] == "Talk about anything"


def test_update_channel_name_and_topic(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    channel_id = _create_channel(client, auth_headers, server_id, name="old")
    res = client.patch(
        f"/servers/{server_id}/channels/{channel_id}",
        data={"name": "new", "topic": "A topic"},
        headers=auth_headers,
    )
    assert res.status_code == 200
    data = res.json()
    assert data["name"] == "new"
    assert data["topic"] == "A topic"


def test_update_channel_duplicate_name(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    _create_channel(client, auth_headers, server_id, name="taken")
    channel_id = _create_channel(client, auth_headers, server_id, name="other")
    res = client.patch(
        f"/servers/{server_id}/channels/{channel_id}",
        data={"name": "taken"},
        headers=auth_headers,
    )
    assert res.status_code == 409


def test_update_channel_empty_name(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    channel_id = _create_channel(client, auth_headers, server_id, name="chat")
    res = client.patch(
        f"/servers/{server_id}/channels/{channel_id}",
        data={"name": ""},
        headers=auth_headers,
    )
    assert res.status_code == 422


# --- CA 2: No permissions ---



def test_update_channel_non_owner_forbidden(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    channel_id = _create_channel(client, auth_headers, server_id, name="chat")
    other = {"X-User-Id": str(uuid.uuid4())}
    res = client.patch(
        f"/servers/{server_id}/channels/{channel_id}",
        data={"name": "hacked"},
        headers=other,
    )
    assert res.status_code == 403


def test_update_channel_not_found(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    fake_id = str(uuid.uuid4())
    res = client.patch(
        f"/servers/{server_id}/channels/{fake_id}",
        data={"name": "x"},
        headers=auth_headers,
    )
    assert res.status_code == 404


# ──────────────────────────────────────────────
# Eliminar canal
# ──────────────────────────────────────────────

# --- CA 1: Successful deletion ---



def test_delete_channel_success(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    channel_id = _create_channel(client, auth_headers, server_id, name="to-delete")
    res = client.delete(f"/channels/{channel_id}", headers=auth_headers)
    assert res.status_code == 204


def test_delete_channel_no_longer_exists(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    channel_id = _create_channel(client, auth_headers, server_id, name="bye")
    client.delete(f"/channels/{channel_id}", headers=auth_headers)
    res = client.delete(f"/channels/{channel_id}", headers=auth_headers)
    assert res.status_code == 404


# --- CA 3: No permissions ---


def test_delete_channel_non_owner_forbidden(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    channel_id = _create_channel(client, auth_headers, server_id, name="protected")
    other = {"X-User-Id": str(uuid.uuid4())}
    res = client.delete(f"/channels/{channel_id}", headers=other)
    assert res.status_code == 403


def test_delete_channel_not_found(client: TestClient, auth_headers: dict):
    res = client.delete(f"/channels/{uuid.uuid4()}", headers=auth_headers)
    assert res.status_code == 404
