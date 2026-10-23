import io
import uuid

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


def test_name_with_surrounding_spaces_is_normalized(client: TestClient, auth_headers: dict):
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


# ──────────────────────────────────────────────
# Servidores en común (SCRUM-26, CA 1)
# ──────────────────────────────────────────────


def _join(db, server_id: str, user_id: uuid.UUID):
    from app import models as m

    db.add(m.ServerMember(server_id=uuid.UUID(server_id), user_id=user_id))
    db.commit()


def test_list_servers_with_user_returns_only_shared(client: TestClient, auth_headers: dict, db):
    other_id = uuid.uuid4()
    shared = client.post("/servers/", data=_form("Shared"), headers=auth_headers).json()["id"]
    client.post("/servers/", data=_form("Only Mine"), headers=auth_headers)
    _join(db, shared, other_id)

    res = client.get("/servers/", params={"withUser": str(other_id)}, headers=auth_headers)

    assert res.status_code == 200
    assert [s["id"] for s in res.json()] == [shared]


def test_list_servers_with_user_ignores_servers_of_other_user_only(
    client: TestClient, auth_headers: dict, db
):
    other_id = uuid.uuid4()
    other_headers = {"X-User-Id": str(other_id)}
    client.post("/servers/", data=_form("Theirs"), headers=other_headers)
    client.post("/servers/", data=_form("Mine"), headers=auth_headers)

    res = client.get("/servers/", params={"withUser": str(other_id)}, headers=auth_headers)

    assert res.status_code == 200
    assert res.json() == []


def test_list_servers_with_unknown_user_returns_empty_list(client: TestClient, auth_headers: dict):
    client.post("/servers/", data=_form("Any"), headers=auth_headers)

    res = client.get("/servers/", params={"withUser": str(uuid.uuid4())}, headers=auth_headers)

    assert res.status_code == 200
    assert res.json() == []


def test_list_servers_with_self_returns_all_my_servers(client: TestClient, auth_headers: dict):
    me = auth_headers["X-User-Id"]
    created = client.post("/servers/", data=_form("Self"), headers=auth_headers).json()["id"]

    res = client.get("/servers/", params={"withUser": me}, headers=auth_headers)

    assert res.status_code == 200
    assert created in [s["id"] for s in res.json()]


def test_list_servers_with_invalid_user_id_is_422(client: TestClient, auth_headers: dict):
    res = client.get("/servers/", params={"withUser": "no-es-un-uuid"}, headers=auth_headers)
    assert res.status_code == 422


def test_list_servers_without_filter_is_unchanged(client: TestClient, auth_headers: dict, db):
    other_id = uuid.uuid4()
    shared = client.post("/servers/", data=_form("Shared 2"), headers=auth_headers).json()["id"]
    solo = client.post("/servers/", data=_form("Solo"), headers=auth_headers).json()["id"]
    _join(db, shared, other_id)

    res = client.get("/servers/", headers=auth_headers)

    ids = [s["id"] for s in res.json()]
    assert shared in ids and solo in ids


# ──────────────────────────────────────────────
# Abandonar servidor
# ──────────────────────────────────────────────

# --- CA 1: Abandono exitoso ---


def test_leave_server_removes_membership(client: TestClient, auth_headers: dict, db):
    import uuid as uuid_mod

    from app import models as m

    res = client.post("/servers/", data=_form("Leave Test"), headers=auth_headers)
    server_id = res.json()["id"]
    other_id = uuid_mod.uuid4()
    member = m.ServerMember(server_id=uuid_mod.UUID(server_id), user_id=other_id)
    db.add(member)
    db.commit()

    other = {"X-User-Id": str(other_id)}
    res = client.delete(f"/servers/{server_id}/members/me", headers=other)
    assert res.status_code == 204

    still_member = (
        db.query(m.ServerMember)
        .filter(
            m.ServerMember.server_id == uuid_mod.UUID(server_id),
            m.ServerMember.user_id == other_id,
        )
        .first()
    )
    assert still_member is None


def test_leave_server_announces_the_reason(client: TestClient, auth_headers: dict, db, monkeypatch):
    # El `reason` distingue irse por voluntad propia de que te saquen, y es lo
    # que `chat` necesita para no tener que preguntar por qué perdió el acceso.
    import uuid as uuid_mod

    from app import models as m

    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        "app.moderation.publish",
        lambda event_type, data, correlation_id="": events.append((event_type, data)),
    )
    res = client.post("/servers/", data=_form("Reason Test"), headers=auth_headers)
    server_id = res.json()["id"]
    other_id = uuid_mod.uuid4()
    db.add(m.ServerMember(server_id=uuid_mod.UUID(server_id), user_id=other_id))
    db.commit()

    client.delete(f"/servers/{server_id}/members/me", headers={"X-User-Id": str(other_id)})

    assert events == [
        (
            "community.member.left",
            {"serverId": server_id, "userId": str(other_id), "reason": "left"},
        )
    ]


# --- CA 2: Owner no puede abandonar ---


def test_owner_cannot_leave_server(client: TestClient, auth_headers: dict):
    res = client.post("/servers/", data=_form("Owner Server"), headers=auth_headers)
    server_id = res.json()["id"]
    res = client.delete(f"/servers/{server_id}/members/me", headers=auth_headers)
    assert res.status_code == 400


def test_leave_server_not_found(client: TestClient, auth_headers: dict):
    res = client.delete(f"/servers/{uuid.uuid4()}/members/me", headers=auth_headers)
    assert res.status_code == 404


def test_leave_server_not_a_member(client: TestClient, auth_headers: dict):
    res = client.post("/servers/", data=_form("Some Server"), headers=auth_headers)
    server_id = res.json()["id"]
    other = {"X-User-Id": str(uuid.uuid4())}
    res = client.delete(f"/servers/{server_id}/members/me", headers=other)
    assert res.status_code == 404


# ──────────────────────────────────────────────
# Obtener servidor
# ──────────────────────────────────────────────


def test_get_server_success(client: TestClient, auth_headers: dict):
    res = client.post("/servers/", data=_form("Get Test"), headers=auth_headers)
    server_id = res.json()["id"]
    res = client.get(f"/servers/{server_id}", headers=auth_headers)
    assert res.status_code == 200
    assert res.json()["id"] == server_id


def test_get_server_non_member_forbidden(client: TestClient, auth_headers: dict):
    res = client.post("/servers/", data=_form("Private Server"), headers=auth_headers)
    server_id = res.json()["id"]
    other = {"X-User-Id": str(uuid.uuid4())}
    res = client.get(f"/servers/{server_id}", headers=other)
    assert res.status_code == 403


def test_get_server_not_found(client: TestClient, auth_headers: dict):
    res = client.get(f"/servers/{uuid.uuid4()}", headers=auth_headers)
    assert res.status_code == 404


# ──────────────────────────────────────────────
# Eliminar servidor
# ──────────────────────────────────────────────


def test_delete_server_success(client: TestClient, auth_headers: dict):
    res = client.post("/servers/", data=_form("To Delete"), headers=auth_headers)
    server_id = res.json()["id"]
    res = client.delete(f"/servers/{server_id}", headers=auth_headers)
    assert res.status_code == 204


def test_delete_server_non_owner_forbidden(client: TestClient, auth_headers: dict):
    res = client.post("/servers/", data=_form("Protected"), headers=auth_headers)
    server_id = res.json()["id"]
    other = {"X-User-Id": str(uuid.uuid4())}
    res = client.delete(f"/servers/{server_id}", headers=other)
    assert res.status_code == 403


def test_delete_server_not_found(client: TestClient, auth_headers: dict):
    res = client.delete(f"/servers/{uuid.uuid4()}", headers=auth_headers)
    assert res.status_code == 404
