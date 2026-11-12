import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import models, permissions


def _create_server(client: TestClient, headers: dict, name: str = "Test Server") -> str:
    return client.post("/servers/", data={"name": name}, headers=headers).json()["data"]["id"]


def _grant_manage(db: Session, server_id: str, user_id: uuid.UUID) -> None:
    server_uuid = uuid.UUID(server_id)
    member = models.ServerMember(server_id=server_uuid, user_id=user_id)
    db.add(member)
    db.flush()
    role = models.Role(
        server_id=server_uuid,
        name="mgr",
        permissions=permissions.MANAGE_CHANNELS,
        position=1,
    )
    db.add(role)
    db.flush()
    db.add(models.MemberRole(member_id=member.id, role_id=role.id))
    db.commit()


# ──────────────────────────────────────────────
# Crear categoría
# ──────────────────────────────────────────────


def test_create_category_success(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(
        f"/servers/{server_id}/categories/", data={"name": "General"}, headers=auth_headers
    )
    assert res.status_code == 201
    data = res.json()["data"]
    assert data["name"] == "General"
    assert data["server_id"] == server_id


def test_create_category_name_normalized(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(
        f"/servers/{server_id}/categories/",
        data={"name": "  Espacios  "},
        headers=auth_headers,
    )
    assert res.status_code == 201
    assert res.json()["data"]["name"] == "Espacios"


def test_create_category_empty_name_is_422(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(f"/servers/{server_id}/categories/", data={"name": ""}, headers=auth_headers)
    assert res.status_code == 422


def test_create_category_name_too_long_is_422(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.post(
        f"/servers/{server_id}/categories/",
        data={"name": "a" * 101},
        headers=auth_headers,
    )
    assert res.status_code == 422


def test_create_category_duplicate_name_is_409(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    client.post(f"/servers/{server_id}/categories/", data={"name": "Dup"}, headers=auth_headers)
    res = client.post(
        f"/servers/{server_id}/categories/", data={"name": "Dup"}, headers=auth_headers
    )
    assert res.status_code == 409


def test_create_category_no_permission_is_403(client: TestClient, auth_headers: dict, db: Session):
    server_id = _create_server(client, auth_headers)
    viewer_id = uuid.uuid4()
    db.add(models.ServerMember(server_id=uuid.UUID(server_id), user_id=viewer_id))
    db.commit()

    res = client.post(
        f"/servers/{server_id}/categories/",
        data={"name": "Hack"},
        headers={"X-User-Id": str(viewer_id)},
    )
    assert res.status_code == 403


def test_create_category_server_not_found_is_404(client: TestClient, auth_headers: dict):
    res = client.post(
        f"/servers/{uuid.uuid4()}/categories/", data={"name": "X"}, headers=auth_headers
    )
    assert res.status_code == 404


def test_create_category_non_member_is_403(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    other = {"X-User-Id": str(uuid.uuid4())}
    res = client.post(f"/servers/{server_id}/categories/", data={"name": "X"}, headers=other)
    assert res.status_code == 403


def test_create_category_member_with_manage_can_create(
    client: TestClient, auth_headers: dict, db: Session
):
    server_id = _create_server(client, auth_headers)
    mgr_id = uuid.uuid4()
    _grant_manage(db, server_id, mgr_id)

    res = client.post(
        f"/servers/{server_id}/categories/",
        data={"name": "By Manager"},
        headers={"X-User-Id": str(mgr_id)},
    )
    assert res.status_code == 201
    assert res.json()["data"]["name"] == "By Manager"


# ──────────────────────────────────────────────
# Renombrar categoría
# ──────────────────────────────────────────────


def test_rename_category_success(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    cat_id = client.post(
        f"/servers/{server_id}/categories/", data={"name": "Old"}, headers=auth_headers
    ).json()["data"]["id"]

    res = client.patch(
        f"/servers/{server_id}/categories/{cat_id}",
        data={"name": "New"},
        headers=auth_headers,
    )
    assert res.status_code == 200
    assert res.json()["data"]["name"] == "New"


def test_rename_category_empty_name_is_422(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    cat_id = client.post(
        f"/servers/{server_id}/categories/", data={"name": "Cat"}, headers=auth_headers
    ).json()["data"]["id"]

    res = client.patch(
        f"/servers/{server_id}/categories/{cat_id}",
        data={"name": ""},
        headers=auth_headers,
    )
    assert res.status_code == 422


def test_rename_category_duplicate_is_409(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    client.post(f"/servers/{server_id}/categories/", data={"name": "Taken"}, headers=auth_headers)
    cat_id = client.post(
        f"/servers/{server_id}/categories/", data={"name": "Mine"}, headers=auth_headers
    ).json()["data"]["id"]

    res = client.patch(
        f"/servers/{server_id}/categories/{cat_id}",
        data={"name": "Taken"},
        headers=auth_headers,
    )
    assert res.status_code == 409


def test_rename_category_not_found_is_404(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.patch(
        f"/servers/{server_id}/categories/{uuid.uuid4()}",
        data={"name": "X"},
        headers=auth_headers,
    )
    assert res.status_code == 404


def test_rename_category_no_permission_is_403(client: TestClient, auth_headers: dict, db: Session):
    server_id = _create_server(client, auth_headers)
    cat_id = client.post(
        f"/servers/{server_id}/categories/", data={"name": "Cat"}, headers=auth_headers
    ).json()["data"]["id"]
    viewer_id = uuid.uuid4()
    db.add(models.ServerMember(server_id=uuid.UUID(server_id), user_id=viewer_id))
    db.commit()

    res = client.patch(
        f"/servers/{server_id}/categories/{cat_id}",
        data={"name": "Hack"},
        headers={"X-User-Id": str(viewer_id)},
    )
    assert res.status_code == 403


# ──────────────────────────────────────────────
# Borrar categoría
# ──────────────────────────────────────────────


def test_delete_category_success(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    cat_id = client.post(
        f"/servers/{server_id}/categories/", data={"name": "ToDelete"}, headers=auth_headers
    ).json()["data"]["id"]

    res = client.delete(f"/servers/{server_id}/categories/{cat_id}", headers=auth_headers)
    assert res.status_code == 204


def test_delete_category_uncategorizes_its_channels(
    client: TestClient, auth_headers: dict, db: Session
):
    server_id = _create_server(client, auth_headers)
    cat_id = client.post(
        f"/servers/{server_id}/categories/", data={"name": "Cat"}, headers=auth_headers
    ).json()["data"]["id"]

    # Mover un canal a la categoría
    channel_id = client.get(f"/servers/{server_id}", headers=auth_headers).json()["data"][
        "channels"
    ][0]["id"]
    client.patch(
        f"/servers/{server_id}/channels/{channel_id}",
        data={"category_id": cat_id},
        headers=auth_headers,
    )

    # Borrar la categoría
    client.delete(f"/servers/{server_id}/categories/{cat_id}", headers=auth_headers)

    channel = db.query(models.Channel).filter(models.Channel.id == uuid.UUID(channel_id)).first()
    assert channel.category_id is None


def test_delete_category_not_found_is_404(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.delete(f"/servers/{server_id}/categories/{uuid.uuid4()}", headers=auth_headers)
    assert res.status_code == 404


def test_delete_category_no_permission_is_403(client: TestClient, auth_headers: dict, db: Session):
    server_id = _create_server(client, auth_headers)
    cat_id = client.post(
        f"/servers/{server_id}/categories/", data={"name": "Cat"}, headers=auth_headers
    ).json()["data"]["id"]
    viewer_id = uuid.uuid4()
    db.add(models.ServerMember(server_id=uuid.UUID(server_id), user_id=viewer_id))
    db.commit()

    res = client.delete(
        f"/servers/{server_id}/categories/{cat_id}",
        headers={"X-User-Id": str(viewer_id)},
    )
    assert res.status_code == 403


# ──────────────────────────────────────────────
# Mover canal a categoría
# ──────────────────────────────────────────────


def test_move_channel_to_category(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    cat_id = client.post(
        f"/servers/{server_id}/categories/", data={"name": "Cat"}, headers=auth_headers
    ).json()["data"]["id"]
    channel_id = client.get(f"/servers/{server_id}", headers=auth_headers).json()["data"][
        "channels"
    ][0]["id"]

    res = client.patch(
        f"/servers/{server_id}/channels/{channel_id}",
        data={"category_id": cat_id},
        headers=auth_headers,
    )
    assert res.status_code == 200
    assert res.json()["data"]["category_id"] == cat_id


def test_move_channel_to_nonexistent_category_is_404(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    channel_id = client.get(f"/servers/{server_id}", headers=auth_headers).json()["data"][
        "channels"
    ][0]["id"]

    res = client.patch(
        f"/servers/{server_id}/channels/{channel_id}",
        data={"category_id": str(uuid.uuid4())},
        headers=auth_headers,
    )
    assert res.status_code == 404


def test_remove_channel_from_category(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    cat_id = client.post(
        f"/servers/{server_id}/categories/", data={"name": "Cat"}, headers=auth_headers
    ).json()["data"]["id"]
    channel_id = client.get(f"/servers/{server_id}", headers=auth_headers).json()["data"][
        "channels"
    ][0]["id"]

    client.patch(
        f"/servers/{server_id}/channels/{channel_id}",
        data={"category_id": cat_id},
        headers=auth_headers,
    )

    res = client.patch(
        f"/servers/{server_id}/channels/{channel_id}",
        data={"category_id": ""},
        headers=auth_headers,
    )
    assert res.status_code == 200
    assert res.json()["data"]["category_id"] is None


def test_move_channel_invalid_category_id_is_422(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    channel_id = client.get(f"/servers/{server_id}", headers=auth_headers).json()["data"][
        "channels"
    ][0]["id"]

    res = client.patch(
        f"/servers/{server_id}/channels/{channel_id}",
        data={"category_id": "not-a-uuid"},
        headers=auth_headers,
    )
    assert res.status_code == 422


# ──────────────────────────────────────────────
# ServerOut incluye categorías
# ──────────────────────────────────────────────


def test_server_out_includes_categories(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    client.post(f"/servers/{server_id}/categories/", data={"name": "Alpha"}, headers=auth_headers)
    client.post(f"/servers/{server_id}/categories/", data={"name": "Beta"}, headers=auth_headers)

    body = client.get(f"/servers/{server_id}", headers=auth_headers).json()["data"]

    assert len(body["categories"]) == 2
    names = {c["name"] for c in body["categories"]}
    assert names == {"Alpha", "Beta"}


def test_server_list_includes_categories(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    client.post(f"/servers/{server_id}/categories/", data={"name": "Cat"}, headers=auth_headers)

    listed = client.get("/servers/", headers=auth_headers).json()["data"]
    mine = next(s for s in listed if s["id"] == server_id)

    assert any(c["name"] == "Cat" for c in mine["categories"])
