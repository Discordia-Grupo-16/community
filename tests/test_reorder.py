import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import models, permissions


def _create_server(client: TestClient, headers: dict) -> str:
    return client.post("/servers/", data={"name": "Test"}, headers=headers).json()["data"]["id"]


def _add_channel(client: TestClient, headers: dict, server_id: str, name: str) -> str:
    return client.post(
        f"/servers/{server_id}/channels/", data={"name": name}, headers=headers
    ).json()["data"]["id"]


def _add_category(client: TestClient, headers: dict, server_id: str, name: str) -> str:
    return client.post(
        f"/servers/{server_id}/categories/", data={"name": name}, headers=headers
    ).json()["data"]["id"]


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
# Reorder canales
# ──────────────────────────────────────────────


def test_reorder_channels_success(client: TestClient, auth_headers: dict, db: Session):
    server_id = _create_server(client, auth_headers)
    ch_a = _add_channel(client, auth_headers, server_id, "alpha")
    ch_b = _add_channel(client, auth_headers, server_id, "beta")
    ch_c = _add_channel(client, auth_headers, server_id, "gamma")

    res = client.post(
        f"/servers/{server_id}/channels/reorder",
        json=[ch_c, ch_a, ch_b],
        headers=auth_headers,
    )
    assert res.status_code == 204

    positions = {
        str(row[0]): row[1]
        for row in db.query(models.Channel.id, models.Channel.position)
        .filter(models.Channel.server_id == uuid.UUID(server_id))
        .all()
    }
    assert positions[ch_c] == 0
    assert positions[ch_a] == 1
    assert positions[ch_b] == 2


def test_reorder_channels_no_permission_is_403(
    client: TestClient, auth_headers: dict, db: Session
):
    server_id = _create_server(client, auth_headers)
    ch_a = _add_channel(client, auth_headers, server_id, "alpha")
    ch_b = _add_channel(client, auth_headers, server_id, "beta")
    viewer_id = uuid.uuid4()
    db.add(models.ServerMember(server_id=uuid.UUID(server_id), user_id=viewer_id))
    db.commit()

    res = client.post(
        f"/servers/{server_id}/channels/reorder",
        json=[ch_b, ch_a],
        headers={"X-User-Id": str(viewer_id)},
    )
    assert res.status_code == 403


def test_reorder_channels_foreign_channel_is_400(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    _add_channel(client, auth_headers, server_id, "alpha")

    res = client.post(
        f"/servers/{server_id}/channels/reorder",
        json=[str(uuid.uuid4())],
        headers=auth_headers,
    )
    assert res.status_code == 400


def test_reorder_channels_server_not_found_is_404(client: TestClient, auth_headers: dict):
    res = client.post(
        f"/servers/{uuid.uuid4()}/channels/reorder",
        json=[str(uuid.uuid4())],
        headers=auth_headers,
    )
    assert res.status_code == 404


def test_reorder_channels_member_with_manage_can_reorder(
    client: TestClient, auth_headers: dict, db: Session
):
    server_id = _create_server(client, auth_headers)
    ch_a = _add_channel(client, auth_headers, server_id, "alpha")
    ch_b = _add_channel(client, auth_headers, server_id, "beta")
    mgr_id = uuid.uuid4()
    _grant_manage(db, server_id, mgr_id)

    res = client.post(
        f"/servers/{server_id}/channels/reorder",
        json=[ch_b, ch_a],
        headers={"X-User-Id": str(mgr_id)},
    )
    assert res.status_code == 204


# ──────────────────────────────────────────────
# Reorder categorías
# ──────────────────────────────────────────────


def test_reorder_categories_success(client: TestClient, auth_headers: dict, db: Session):
    server_id = _create_server(client, auth_headers)
    cat_a = _add_category(client, auth_headers, server_id, "Alpha")
    cat_b = _add_category(client, auth_headers, server_id, "Beta")
    cat_c = _add_category(client, auth_headers, server_id, "Gamma")

    res = client.post(
        f"/servers/{server_id}/categories/reorder",
        json=[cat_c, cat_a, cat_b],
        headers=auth_headers,
    )
    assert res.status_code == 204

    positions = {
        str(row[0]): row[1]
        for row in db.query(models.Category.id, models.Category.position)
        .filter(models.Category.server_id == uuid.UUID(server_id))
        .all()
    }
    assert positions[cat_c] == 0
    assert positions[cat_a] == 1
    assert positions[cat_b] == 2


def test_reorder_categories_no_permission_is_403(
    client: TestClient, auth_headers: dict, db: Session
):
    server_id = _create_server(client, auth_headers)
    cat_a = _add_category(client, auth_headers, server_id, "Alpha")
    cat_b = _add_category(client, auth_headers, server_id, "Beta")
    viewer_id = uuid.uuid4()
    db.add(models.ServerMember(server_id=uuid.UUID(server_id), user_id=viewer_id))
    db.commit()

    res = client.post(
        f"/servers/{server_id}/categories/reorder",
        json=[cat_b, cat_a],
        headers={"X-User-Id": str(viewer_id)},
    )
    assert res.status_code == 403


def test_reorder_categories_foreign_category_is_400(client: TestClient, auth_headers: dict):
    server_id = _create_server(client, auth_headers)
    _add_category(client, auth_headers, server_id, "Alpha")

    res = client.post(
        f"/servers/{server_id}/categories/reorder",
        json=[str(uuid.uuid4())],
        headers=auth_headers,
    )
    assert res.status_code == 400


def test_reorder_categories_server_not_found_is_404(client: TestClient, auth_headers: dict):
    res = client.post(
        f"/servers/{uuid.uuid4()}/categories/reorder",
        json=[str(uuid.uuid4())],
        headers=auth_headers,
    )
    assert res.status_code == 404
