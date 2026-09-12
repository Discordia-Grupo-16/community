import io

from fastapi.testclient import TestClient


def _form(name: str, description: str | None = None):
    data = {"name": name}
    if description:
        data["description"] = description
    return data


# --- AC 1: Successful creation ---


def test_create_server_success(client: TestClient, auth_headers: dict):
    res = client.post("/servers/", data=_form("My Server"), headers=auth_headers)
    assert res.status_code == 201
    data = res.json()
    assert data["name"] == "My Server"
    assert len(data["channels"]) == 2
    types = {c["type"] for c in data["channels"]}
    assert types == {"text", "voice"}


def test_create_server_with_description(client: TestClient, auth_headers: dict):
    res = client.post(
        "/servers/", data=_form("With Desc", "test description"), headers=auth_headers
    )
    assert res.status_code == 201
    assert res.json()["description"] == "test description"


# --- AC 2: Invalid name ---


def test_empty_name(client: TestClient, auth_headers: dict):
    res = client.post("/servers/", data=_form(""), headers=auth_headers)
    assert res.status_code == 422


def test_name_only_spaces(client: TestClient, auth_headers: dict):
    res = client.post("/servers/", data=_form("     "), headers=auth_headers)
    assert res.status_code == 422


def test_name_only_tabs_and_newlines(client: TestClient, auth_headers: dict):
    res = client.post("/servers/", data=_form("\t\n"), headers=auth_headers)
    assert res.status_code == 422


def test_name_too_long(client: TestClient, auth_headers: dict):
    res = client.post("/servers/", data=_form("a" * 101), headers=auth_headers)
    assert res.status_code == 422


def test_name_exactly_100_chars(client: TestClient, auth_headers: dict):
    res = client.post("/servers/", data=_form("a" * 100), headers=auth_headers)
    assert res.status_code == 201


def test_name_with_surrounding_spaces_is_normalized(
    client: TestClient, auth_headers: dict
):
    res = client.post("/servers/", data=_form("  Server  "), headers=auth_headers)
    assert res.status_code == 201
    assert res.json()["name"] == "Server"


# --- AC 3: Invalid icon ---


def test_invalid_icon_format(client: TestClient, auth_headers: dict):
    fake_pdf = io.BytesIO(b"%PDF fake content")
    res = client.post(
        "/servers/",
        data=_form("Server with bad icon"),
        files={"icon": ("file.pdf", fake_pdf, "application/pdf")},
        headers=auth_headers,
    )
    assert res.status_code == 422


def test_icon_too_large(client: TestClient, auth_headers: dict):
    big_image = io.BytesIO(b"x" * (8 * 1024 * 1024 + 1))
    res = client.post(
        "/servers/",
        data=_form("Server with large icon"),
        files={"icon": ("photo.png", big_image, "image/png")},
        headers=auth_headers,
    )
    assert res.status_code == 422


def test_valid_icon_succeeds(client: TestClient, auth_headers: dict):
    small_png = io.BytesIO(b"\x89PNG fake but small")
    res = client.post(
        "/servers/",
        data=_form("Server with valid icon"),
        files={"icon": ("icon.png", small_png, "image/png")},
        headers=auth_headers,
    )
    assert res.status_code == 201


# --- Other ---


def test_list_my_servers(client: TestClient, auth_headers: dict):
    client.post("/servers/", data=_form("Server A"), headers=auth_headers)
    client.post("/servers/", data=_form("Server B"), headers=auth_headers)
    res = client.get("/servers/", headers=auth_headers)
    assert res.status_code == 200
    names = [s["name"] for s in res.json()]
    assert "Server A" in names
    assert "Server B" in names


def test_owner_cannot_leave_server(client: TestClient, auth_headers: dict):
    res = client.post("/servers/", data=_form("Owner Server"), headers=auth_headers)
    server_id = res.json()["id"]
    res = client.post(f"/servers/{server_id}/leave", headers=auth_headers)
    assert res.status_code == 400
