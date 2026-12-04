"""GET /servers/{serverId}/audit-log: who sees it, in what order, and what it says."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import audit_log, models, permissions

FORBIDDEN = "No tenés permiso para ver el registro de auditoría"
SUSPENDED = "El servidor está suspendido"


def _server(client: TestClient, headers: dict) -> str:
    res = client.post("/servers/", data={"name": "Test Server"}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


def _member_with(db: Session, client: TestClient, owner: dict, server_id: str, perms: int):
    """A new member with a role that grants `perms`. Returns its headers."""
    res = client.post(f"/servers/{server_id}/roles/", data={"name": "Rol"}, headers=owner)
    assert res.status_code == 201
    role = db.get(models.Role, uuid.UUID(res.json()["data"]["id"]))
    role.permissions = perms
    user_id = uuid.uuid4()
    member = models.ServerMember(server_id=uuid.UUID(server_id), user_id=user_id)
    db.add(member)
    db.flush()
    db.add(models.MemberRole(member_id=member.id, role_id=role.id))
    db.flush()
    return {"X-User-Id": str(user_id)}


def _entries(db: Session, server_id: str, count: int) -> list[models.AuditLogEntry]:
    """`count` kicks, oldest first."""
    server = db.get(models.Server, uuid.UUID(server_id))
    return [
        audit_log.record_kick(db, server.id, server.owner_id, uuid.uuid4()) for _ in range(count)
    ]


def _get(client: TestClient, headers: dict, server_id: str, **params):
    return client.get(f"/servers/{server_id}/audit-log", headers=headers, params=params)


@pytest.fixture
def owner() -> dict:
    return {"X-User-Id": str(uuid.uuid4())}


# --- who can see it ---


def test_moderation_bits_without_view_audit_log_are_forbidden(
    client: TestClient, db: Session, owner: dict
):
    server_id = _server(client, owner)
    _entries(db, server_id, 1)
    moderator = _member_with(
        db,
        client,
        owner,
        server_id,
        permissions.KICK_MEMBERS | permissions.BAN_MEMBERS | permissions.MODERATE_MEMBERS,
    )

    res = _get(client, moderator, server_id)

    assert res.status_code == 403
    assert res.json()["detail"] == FORBIDDEN
    assert "data" not in res.json()


@pytest.mark.parametrize(
    "perms", [permissions.VIEW_AUDIT_LOG, permissions.ADMINISTRATOR], ids=["bit", "admin"]
)
def test_the_bit_or_administrator_sees_the_log(
    client: TestClient, db: Session, owner: dict, perms: int
):
    server_id = _server(client, owner)
    entries = _entries(db, server_id, 1)

    res = _get(client, _member_with(db, client, owner, server_id, perms), server_id)

    assert res.status_code == 200
    assert [e["id"] for e in res.json()["data"]] == [str(entries[0].id)]


def test_the_owner_sees_the_log(client: TestClient, db: Session, owner: dict):
    server_id = _server(client, owner)
    _entries(db, server_id, 2)

    res = _get(client, owner, server_id)

    assert res.status_code == 200
    assert len(res.json()["data"]) == 2


def test_the_ban_reason_shows_without_ban_members(client: TestClient, db: Session, owner: dict):
    server_id = _server(client, owner)
    server = db.get(models.Server, uuid.UUID(server_id))
    audit_log.record_ban(db, server.id, server.owner_id, uuid.uuid4(), "spam")
    viewer = _member_with(db, client, owner, server_id, permissions.VIEW_AUDIT_LOG)

    res = _get(client, viewer, server_id)

    assert res.status_code == 200
    assert res.json()["data"][0]["ban_reason"] == "spam"


def test_a_non_member_is_forbidden(client: TestClient, db: Session, owner: dict):
    server_id = _server(client, owner)
    _entries(db, server_id, 1)

    res = _get(client, {"X-User-Id": str(uuid.uuid4())}, server_id)

    assert res.status_code == 403
    assert res.json()["detail"] == FORBIDDEN


def test_a_viewer_who_left_is_forbidden(client: TestClient, db: Session, owner: dict):
    server_id = _server(client, owner)
    viewer = _member_with(db, client, owner, server_id, permissions.VIEW_AUDIT_LOG)
    db.query(models.ServerMember).filter_by(
        server_id=uuid.UUID(server_id), user_id=uuid.UUID(viewer["X-User-Id"])
    ).delete()
    db.flush()

    assert _get(client, viewer, server_id).status_code == 403


def test_a_muted_viewer_sees_the_same(client: TestClient, db: Session, owner: dict):
    server_id = _server(client, owner)
    _entries(db, server_id, 1)
    viewer = _member_with(db, client, owner, server_id, permissions.VIEW_AUDIT_LOG)
    client.put(
        f"/servers/{server_id}/mutes/{viewer['X-User-Id']}",
        json={"duration_seconds": 3600},
        headers=owner,
    )

    res = _get(client, viewer, server_id)

    assert res.status_code == 200
    assert [e["action"] for e in res.json()["data"]] == ["mute", "kick"]


def test_the_new_owner_sees_every_entry(client: TestClient, db: Session, owner: dict):
    server_id = _server(client, owner)
    _entries(db, server_id, 3)
    new_owner = uuid.uuid4()
    db.add(models.ServerMember(server_id=uuid.UUID(server_id), user_id=new_owner))
    server = db.get(models.Server, uuid.UUID(server_id))
    server.owner_id = new_owner
    db.flush()

    res = _get(client, {"X-User-Id": str(new_owner)}, server_id)

    assert res.status_code == 200
    assert len(res.json()["data"]) == 3


# --- server state ---


def test_a_missing_server_is_404(client: TestClient, owner: dict):
    res = _get(client, owner, str(uuid.uuid4()))

    assert res.status_code == 404


def test_a_suspended_server_is_forbidden(client: TestClient, db: Session, owner: dict):
    server_id = _server(client, owner)
    db.get(models.Server, uuid.UUID(server_id)).is_suspended = True
    db.flush()

    res = _get(client, owner, server_id)

    assert res.status_code == 403
    assert res.json()["detail"] == SUSPENDED


def test_a_suspended_server_still_hides_it_from_who_cannot_see(
    client: TestClient, db: Session, owner: dict
):
    server_id = _server(client, owner)
    db.get(models.Server, uuid.UUID(server_id)).is_suspended = True
    db.flush()

    res = _get(client, {"X-User-Id": str(uuid.uuid4())}, server_id)

    assert res.json()["detail"] == FORBIDDEN


# --- parameters ---


@pytest.mark.parametrize("limit", [0, 51])
def test_a_limit_out_of_range_is_422(client: TestClient, owner: dict, limit: int):
    server_id = _server(client, owner)

    assert _get(client, owner, server_id, limit=limit).status_code == 422


def test_a_cursor_of_another_server_is_422(client: TestClient, db: Session, owner: dict):
    server_id, other = _server(client, owner), _server(client, owner)
    foreign = _entries(db, other, 1)[0]

    assert _get(client, owner, server_id, before=str(foreign.id)).status_code == 422


def test_a_cursor_that_is_not_an_id_is_422(client: TestClient, owner: dict):
    server_id = _server(client, owner)

    assert _get(client, owner, server_id, before="nope").status_code == 422


def test_bad_parameters_without_the_bit_are_403_not_422(
    client: TestClient, db: Session, owner: dict
):
    server_id = _server(client, owner)
    outsider = {"X-User-Id": str(uuid.uuid4())}

    assert _get(client, outsider, server_id, limit=0).status_code == 403
    assert _get(client, outsider, server_id, before="nope").status_code == 403


# --- what it returns ---


def test_entries_outlive_the_actor_and_the_target_leaving(
    client: TestClient, db: Session, owner: dict
):
    server_id = _server(client, owner)
    target = uuid.uuid4()
    db.add(models.ServerMember(server_id=uuid.UUID(server_id), user_id=target))
    db.flush()
    client.delete(f"/servers/{server_id}/members/{target}", headers=owner)

    res = _get(client, owner, server_id)

    assert res.status_code == 200
    assert [(e["action"], e["target_user_id"]) for e in res.json()["data"]] == [
        ("kick", str(target))
    ]


def test_each_entry_carries_ids_and_utc_dates_only(client: TestClient, db: Session, owner: dict):
    server_id = _server(client, owner)
    target = uuid.uuid4()
    db.add(models.ServerMember(server_id=uuid.UUID(server_id), user_id=target))
    db.flush()
    client.put(
        f"/servers/{server_id}/mutes/{target}", json={"duration_seconds": 3600}, headers=owner
    )

    res = _get(client, owner, server_id)

    assert res.status_code == 200
    entry = res.json()["data"][0]

    assert set(entry) == {
        "id",
        "action",
        "actor_id",
        "target_user_id",
        "target_role_name",
        "ban_reason",
        "mute_duration_seconds",
        "muted_until",
        "created_at",
    }
    assert entry["actor_id"] == owner["X-User-Id"]
    assert entry["mute_duration_seconds"] == 3600
    assert entry["created_at"].endswith("Z")
    assert entry["muted_until"].endswith("Z")
    assert entry["target_role_name"] is None
    assert entry["ban_reason"] is None


def test_two_pages_of_twenty_over_twenty_five(client: TestClient, db: Session, owner: dict):
    server_id = _server(client, owner)
    oldest_first = _entries(db, server_id, 25)
    newest_first = [str(e.id) for e in reversed(oldest_first)]

    res = _get(client, owner, server_id)
    assert res.status_code == 200
    first = res.json()
    second = _get(client, owner, server_id, before=first["data"][-1]["id"]).json()

    assert [e["id"] for e in first["data"]] == newest_first[:20]
    assert first["meta"] == {"has_more": True}
    assert [e["id"] for e in second["data"]] == newest_first[20:]
    assert second["meta"] == {"has_more": False}
