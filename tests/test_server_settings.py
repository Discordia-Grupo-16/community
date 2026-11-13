import io
import uuid
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import models, permissions


def _create_server(client: TestClient, headers: dict, name: str = "Test Server") -> str:
    return client.post("/servers/", data={"name": name}, headers=headers).json()["data"]["id"]


def _grant_manage_server(db, server_id: str, user_id: uuid.UUID) -> None:
    """Agrega al usuario como miembro con permiso MANAGE_SERVER."""
    server_uuid = uuid.UUID(server_id)
    member = models.ServerMember(server_id=server_uuid, user_id=user_id)
    db.add(member)
    db.flush()
    role = models.Role(
        server_id=server_uuid,
        name="admin",
        permissions=permissions.MANAGE_SERVER,
        position=1,
    )
    db.add(role)
    db.flush()
    db.add(models.MemberRole(member_id=member.id, role_id=role.id))
    db.commit()


# ──────────────────────────────────────────────
# CA 1: Edición exitosa
# ──────────────────────────────────────────────


def test_update_name_success(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.patch(f"/servers/{server_id}", data={"name": "Nuevo Nombre"}, headers=auth_headers)
    assert res.status_code == 200
    assert res.json()["data"]["name"] == "Nuevo Nombre"


def test_update_description_success(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.patch(
        f"/servers/{server_id}", data={"description": "Mi descripción"}, headers=auth_headers
    )
    assert res.status_code == 200
    assert res.json()["data"]["description"] == "Mi descripción"


def test_update_name_and_description_together(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.patch(
        f"/servers/{server_id}",
        data={"name": "Nuevo", "description": "Desc"},
        headers=auth_headers,
    )
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["name"] == "Nuevo"
    assert data["description"] == "Desc"


def test_update_with_valid_icon(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    icon = io.BytesIO(b"\x89PNG fake but small")
    with patch("app.routers.servers.cloudinary.uploader.upload") as mock_upload:
        mock_upload.return_value = {"secure_url": "https://res.cloudinary.com/fake/icon.png"}
        res = client.patch(
            f"/servers/{server_id}",
            files={"icon": ("icon.png", icon, "image/png")},
            headers=auth_headers,
        )
    assert res.status_code == 200
    assert res.json()["data"]["avatar_url"].startswith("https://res.cloudinary.com/fake/icon.png")


def test_update_with_valid_banner(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    banner = io.BytesIO(b"\x89PNG fake banner")
    with patch("app.routers.servers.cloudinary.uploader.upload") as mock_upload:
        mock_upload.return_value = {"secure_url": "https://res.cloudinary.com/fake/banner.png"}
        res = client.patch(
            f"/servers/{server_id}",
            files={"banner": ("banner.png", banner, "image/png")},
            headers=auth_headers,
        )
    assert res.status_code == 200
    assert res.json()["data"]["banner_url"].startswith("https://res.cloudinary.com/fake/banner.png")


def test_update_icon_cloudinary_error_returns_503(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    with patch(
        "app.routers.servers.cloudinary.uploader.upload",
        side_effect=RuntimeError("Cloudinary unavailable"),
    ):
        res = client.patch(
            f"/servers/{server_id}",
            files={"icon": ("icon.png", io.BytesIO(b"\x89PNG fake"), "image/png")},
            headers=auth_headers,
        )
    assert res.status_code == 503


def test_update_icon_cloudinary_timeout_returns_504(client: TestClient, auth_headers: dict):
    from collections.abc import Coroutine

    server_id = _create_server(client, auth_headers)

    async def raise_timeout(awaitable: Coroutine, timeout: float) -> None:
        awaitable.close()
        raise TimeoutError

    with patch("app.routers.servers.asyncio.wait_for", side_effect=raise_timeout):
        res = client.patch(
            f"/servers/{server_id}",
            files={"icon": ("icon.png", io.BytesIO(b"\x89PNG fake"), "image/png")},
            headers=auth_headers,
        )
    assert res.status_code == 504


def test_update_response_has_data_envelope(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.patch(f"/servers/{server_id}", data={"name": "X"}, headers=auth_headers)
    assert "data" in res.json()
    assert res.json()["data"]["id"] == server_id


def test_update_name_normalized(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.patch(f"/servers/{server_id}", data={"name": "  Espacios  "}, headers=auth_headers)
    assert res.status_code == 200
    assert res.json()["data"]["name"] == "Espacios"


def test_update_partial_does_not_reset_other_fields(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers, "Original")
    client.patch(f"/servers/{server_id}", data={"description": "desc"}, headers=auth_headers)
    res = client.patch(f"/servers/{server_id}", data={"name": "Renombrado"}, headers=auth_headers)
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["name"] == "Renombrado"
    assert data["description"] == "desc"


def test_update_publishes_server_updated_event(
    client: TestClient, auth_headers: dict, published: list
):
    server_id = _create_server(client, auth_headers)
    published.clear()
    client.patch(f"/servers/{server_id}", data={"name": "Evento"}, headers=auth_headers)
    event_types = [e[0] for e in published]
    assert "community.server.updated" in event_types
    payload = next(d for t, d in published if t == "community.server.updated")
    assert payload["serverId"] == server_id
    assert payload["name"] == "Evento"


def test_member_with_manage_server_can_update(client: TestClient, auth_headers: dict, db):
    server_id = _create_server(client, auth_headers)
    admin_id = uuid.uuid4()
    _grant_manage_server(db, server_id, admin_id)

    res = client.patch(
        f"/servers/{server_id}",
        data={"name": "Por Admin"},
        headers={"X-User-Id": str(admin_id)},
    )
    assert res.status_code == 200
    assert res.json()["data"]["name"] == "Por Admin"


# ──────────────────────────────────────────────
# CA 2: Sin permisos
# ──────────────────────────────────────────────


def test_non_member_cannot_update(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    other = {"X-User-Id": str(uuid.uuid4())}
    res = client.patch(f"/servers/{server_id}", data={"name": "Hack"}, headers=other)
    assert res.status_code == 403


def test_member_without_manage_server_cannot_update(client: TestClient, auth_headers: dict, db):
    server_id = _create_server(client, auth_headers)
    viewer_id = uuid.uuid4()
    db.add(models.ServerMember(server_id=uuid.UUID(server_id), user_id=viewer_id))
    db.commit()

    res = client.patch(
        f"/servers/{server_id}",
        data={"name": "Intento"},
        headers={"X-User-Id": str(viewer_id)},
    )
    assert res.status_code == 403


def test_update_server_not_found(client: TestClient, auth_headers: dict):
    res = client.patch(f"/servers/{uuid.uuid4()}", data={"name": "X"}, headers=auth_headers)
    assert res.status_code == 404


# ──────────────────────────────────────────────
# CA 3: Datos inválidos
# ──────────────────────────────────────────────


def test_update_empty_name_is_422(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers, "Antes")
    res = client.patch(f"/servers/{server_id}", data={"name": ""}, headers=auth_headers)
    assert res.status_code == 422


def test_update_name_only_spaces_is_422(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers, "Antes")
    res = client.patch(f"/servers/{server_id}", data={"name": "   "}, headers=auth_headers)
    assert res.status_code == 422


def test_update_name_too_long_is_422(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers, "Antes")
    res = client.patch(f"/servers/{server_id}", data={"name": "a" * 101}, headers=auth_headers)
    assert res.status_code == 422


def test_update_name_exactly_100_chars_ok(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    res = client.patch(f"/servers/{server_id}", data={"name": "a" * 100}, headers=auth_headers)
    assert res.status_code == 200


def test_invalid_name_does_not_persist(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers, "Original")
    client.patch(f"/servers/{server_id}", data={"name": ""}, headers=auth_headers)
    res = client.get(f"/servers/{server_id}", headers=auth_headers)
    assert res.json()["data"]["name"] == "Original"


def test_invalid_icon_format_is_422(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    fake_pdf = io.BytesIO(b"%PDF fake content")
    res = client.patch(
        f"/servers/{server_id}",
        files={"icon": ("file.pdf", fake_pdf, "application/pdf")},
        headers=auth_headers,
    )
    assert res.status_code == 422


def test_icon_too_large_is_422(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    big = io.BytesIO(b"x" * (8 * 1024 * 1024 + 1))
    res = client.patch(
        f"/servers/{server_id}",
        files={"icon": ("big.png", big, "image/png")},
        headers=auth_headers,
    )
    assert res.status_code == 422


def test_invalid_banner_format_is_422(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    fake_pdf = io.BytesIO(b"%PDF fake content")
    res = client.patch(
        f"/servers/{server_id}",
        files={"banner": ("file.pdf", fake_pdf, "application/pdf")},
        headers=auth_headers,
    )
    assert res.status_code == 422


def test_banner_too_large_is_422(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    big = io.BytesIO(b"x" * (8 * 1024 * 1024 + 1))
    res = client.patch(
        f"/servers/{server_id}",
        files={"banner": ("big.png", big, "image/png")},
        headers=auth_headers,
    )
    assert res.status_code == 422
