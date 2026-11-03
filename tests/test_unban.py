import uuid
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import models, permissions

OWNER = uuid.UUID("550e8400-e29b-41d4-a716-446655440000")

# Comparing `detail` is what tells our 403 apart from any other one on the way.
NO_PERMISSION_TO_LIST = "No tenés permiso para ver los baneos de este servidor"
NO_PERMISSION_TO_REVOKE = "No tenés permiso para revocar baneos en este servidor"


@pytest.fixture
def published(monkeypatch):
    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        "app.moderation.publish",
        lambda event_type, data, correlation_id="": events.append((event_type, data)),
    )
    for router in ("servers", "roles", "invitations"):
        monkeypatch.setattr(f"app.routers.{router}.publish", lambda *a, **k: None)
    return events


def _server(client: TestClient, headers: dict) -> str:
    res = client.post("/servers/", data={"name": "Test Server"}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


def _role(client: TestClient, headers: dict, server_id: str, name: str) -> str:
    res = client.post(f"/servers/{server_id}/roles/", data={"name": name}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


def _grant(db: Session, role_id: str, perms: int):
    role = db.query(models.Role).filter(models.Role.id == uuid.UUID(role_id)).first()
    role.permissions = perms
    db.flush()


def _join(db: Session, server_id: str, user_id: uuid.UUID, role_id: str | None = None):
    member = (
        db.query(models.ServerMember)
        .filter(
            models.ServerMember.server_id == uuid.UUID(server_id),
            models.ServerMember.user_id == user_id,
        )
        .first()
    )
    if member is None:
        member = models.ServerMember(server_id=uuid.UUID(server_id), user_id=user_id)
        db.add(member)
        db.flush()
    if role_id:
        db.add(models.MemberRole(member_id=member.id, role_id=uuid.UUID(role_id)))
        db.flush()
    return member


def _is_member(db: Session, server_id: str, user_id: uuid.UUID) -> bool:
    return (
        db.query(models.ServerMember)
        .filter(
            models.ServerMember.server_id == uuid.UUID(server_id),
            models.ServerMember.user_id == user_id,
        )
        .first()
        is not None
    )


def _banned(
    db: Session, server_id: str, user_id: uuid.UUID, by: uuid.UUID, reason: str | None = None
):
    # Written by hand, not through the PUT of SCRUM-69, so these tests do not
    # depend on how banning behaves.
    ban = models.BannedMember(
        server_id=uuid.UUID(server_id), user_id=user_id, banned_by=by, reason=reason
    )
    db.add(ban)
    db.flush()
    return ban


def _is_banned(db: Session, server_id: str, user_id: uuid.UUID) -> bool:
    return (
        db.query(models.BannedMember)
        .filter(
            models.BannedMember.server_id == uuid.UUID(server_id),
            models.BannedMember.user_id == user_id,
        )
        .first()
        is not None
    )


def _list(client: TestClient, headers: dict, server_id: str):
    return client.get(f"/servers/{server_id}/bans/", headers=headers)


def _revoke(client: TestClient, headers: dict, server_id: str, user_id):
    return client.delete(f"/servers/{server_id}/bans/{user_id}", headers=headers)


# --- CA1: successful revocation ---


def test_revoking_removes_the_ban(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _banned(db, server_id, target, OWNER)

    res = _revoke(client, auth_headers, server_id, target)

    assert res.status_code == 204
    assert not _is_banned(db, server_id, target)


def test_the_unbanned_user_can_join_with_a_valid_invitation(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    # CA1 end to end: the check in `accept` reads the same row the DELETE removes.
    server_id = _server(client, auth_headers)
    invite = client.post(f"/servers/{server_id}/invitations/", headers=auth_headers)
    assert invite.status_code == 201
    code = invite.json()["data"]["code"]
    target = uuid.uuid4()
    _banned(db, server_id, target, OWNER)
    target_headers = {"X-User-Id": str(target)}
    # Without this it would pass anyway if the ban were never written.
    assert client.post(f"/invites/{code}/accept", headers=target_headers).status_code == 403

    assert _revoke(client, auth_headers, server_id, target).status_code == 204
    res = client.post(f"/invites/{code}/accept", headers=target_headers)

    assert res.status_code == 200
    assert _is_member(db, server_id, target)


def test_revoking_does_not_make_them_a_member(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    # CA1 says they can join again, not that they are back: they have to accept
    # an invitation themselves.
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _banned(db, server_id, target, OWNER)

    res = _revoke(client, auth_headers, server_id, target)

    # Without the 204 it would pass anyway: a missing route revokes nothing either.
    assert res.status_code == 204
    assert not _is_member(db, server_id, target)


def test_revoking_twice_answers_the_same(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    # Two moderators at once, or a double click, end in the same state without an error.
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _banned(db, server_id, target, OWNER)

    first = _revoke(client, auth_headers, server_id, target)
    second = _revoke(client, auth_headers, server_id, target)

    assert first.status_code == 204
    assert second.status_code == 204
    assert not _is_banned(db, server_id, target)


def test_revoking_someone_who_was_never_banned_is_204(
    client: TestClient, auth_headers: dict, published: list
):
    server_id = _server(client, auth_headers)

    res = _revoke(client, auth_headers, server_id, uuid.uuid4())

    assert res.status_code == 204


def test_revoking_publishes_nothing(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    # Nobody consumes an "unbanned" event: coming back publishes
    # `community.member.joined` like any other join.
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _banned(db, server_id, target, OWNER)

    res = _revoke(client, auth_headers, server_id, target)

    assert res.status_code == 204
    assert published == []


def test_revoking_only_touches_that_server(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    one = _server(client, auth_headers)
    other = _server(client, auth_headers)
    target = uuid.uuid4()
    _banned(db, one, target, OWNER)
    _banned(db, other, target, OWNER)

    _revoke(client, auth_headers, one, target)

    assert not _is_banned(db, one, target)
    assert _is_banned(db, other, target)


def test_a_member_with_ban_members_can_revoke(client: TestClient, db: Session, published: list):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    role_id = _role(client, owner, server_id, "Mod")
    _grant(db, role_id, permissions.BAN_MEMBERS)
    actor, target = uuid.uuid4(), uuid.uuid4()
    _join(db, server_id, actor, role_id)
    _banned(db, server_id, target, actor)

    res = _revoke(client, {"X-User-Id": str(actor)}, server_id, target)

    assert res.status_code == 204
    assert not _is_banned(db, server_id, target)


# --- CA2: no permission ---


def test_a_member_without_ban_members_cannot_revoke(
    client: TestClient, db: Session, published: list
):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    actor, target = uuid.uuid4(), uuid.uuid4()
    _join(db, server_id, actor)
    _banned(db, server_id, target, uuid.uuid4())

    res = _revoke(client, {"X-User-Id": str(actor)}, server_id, target)

    assert res.status_code == 403
    assert res.json()["detail"] == NO_PERMISSION_TO_REVOKE
    assert _is_banned(db, server_id, target)


def test_kick_members_does_not_allow_revoking(client: TestClient, db: Session, published: list):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    role_id = _role(client, owner, server_id, "Mod")
    _grant(db, role_id, permissions.KICK_MEMBERS)
    actor, target = uuid.uuid4(), uuid.uuid4()
    _join(db, server_id, actor, role_id)
    _banned(db, server_id, target, uuid.uuid4())

    res = _revoke(client, {"X-User-Id": str(actor)}, server_id, target)

    assert res.status_code == 403
    assert _is_banned(db, server_id, target)


def test_a_non_member_cannot_revoke(client: TestClient, db: Session, published: list):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    target = uuid.uuid4()
    _banned(db, server_id, target, uuid.uuid4())

    res = _revoke(client, {"X-User-Id": str(uuid.uuid4())}, server_id, target)

    assert res.status_code == 403
    assert res.json()["detail"] == NO_PERMISSION_TO_REVOKE
    assert _is_banned(db, server_id, target)


def test_the_permission_is_checked_before_looking_for_the_ban(
    client: TestClient, db: Session, published: list
):
    # Whoever lacks the permission gets 403 whether or not the user is banned,
    # so the status code cannot be used to find out who is.
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    actor = uuid.uuid4()
    _join(db, server_id, actor)

    res = _revoke(client, {"X-User-Id": str(actor)}, server_id, uuid.uuid4())

    assert res.status_code == 403
    assert res.json()["detail"] == NO_PERMISSION_TO_REVOKE


def test_revoking_in_a_server_that_does_not_exist_is_404(
    client: TestClient, auth_headers: dict, published: list
):
    res = _revoke(client, auth_headers, str(uuid.uuid4()), uuid.uuid4())

    # The `detail` too: without it, the generic 404 of a missing route would pass.
    assert res.status_code == 404
    assert res.json()["detail"] == "Servidor no encontrado"


# --- The list of bans ---


def test_lists_the_bans_of_the_server(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    spammer, troll = uuid.uuid4(), uuid.uuid4()
    _banned(db, server_id, spammer, OWNER, reason="spam")
    _banned(db, server_id, troll, OWNER)

    res = _list(client, auth_headers, server_id)

    assert res.status_code == 200
    bans = {ban["user_id"]: ban for ban in res.json()["data"]}
    assert set(bans) == {str(spammer), str(troll)}
    # No row id: the endpoints are addressed by `user_id`.
    assert set(bans[str(spammer)]) == {"user_id", "banned_by", "reason", "created_at"}
    assert bans[str(spammer)]["banned_by"] == str(OWNER)
    assert bans[str(spammer)]["reason"] == "spam"
    assert bans[str(troll)]["reason"] is None


def test_the_list_is_newest_first(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    older, newer = uuid.uuid4(), uuid.uuid4()
    # Set by hand: two rows written in the same test can share the timestamp.
    _banned(db, server_id, older, OWNER).created_at = datetime(2026, 1, 1)
    _banned(db, server_id, newer, OWNER).created_at = datetime(2026, 2, 1)
    db.flush()

    res = _list(client, auth_headers, server_id)

    assert [ban["user_id"] for ban in res.json()["data"]] == [str(newer), str(older)]


def test_the_list_only_has_this_server(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    one = _server(client, auth_headers)
    other = _server(client, auth_headers)
    here, elsewhere = uuid.uuid4(), uuid.uuid4()
    _banned(db, one, here, OWNER)
    _banned(db, other, elsewhere, OWNER)

    res = _list(client, auth_headers, one)

    assert [ban["user_id"] for ban in res.json()["data"]] == [str(here)]


def test_an_empty_list_is_200(client: TestClient, auth_headers: dict, published: list):
    server_id = _server(client, auth_headers)

    res = _list(client, auth_headers, server_id)

    assert res.status_code == 200
    assert res.json()["data"] == []


def test_listing_requires_ban_members(client: TestClient, db: Session, published: list):
    # Being a member is not enough: who is banned and why is moderation data.
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    member = uuid.uuid4()
    _join(db, server_id, member)

    a_member = _list(client, {"X-User-Id": str(member)}, server_id)
    a_stranger = _list(client, {"X-User-Id": str(uuid.uuid4())}, server_id)

    assert a_member.status_code == 403
    assert a_member.json()["detail"] == NO_PERMISSION_TO_LIST
    assert a_stranger.status_code == 403
    assert a_stranger.json()["detail"] == NO_PERMISSION_TO_LIST


def test_administrator_can_list_and_revoke(client: TestClient, db: Session, published: list):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    role_id = _role(client, owner, server_id, "Admin")
    _grant(db, role_id, permissions.ADMINISTRATOR)
    actor, target = uuid.uuid4(), uuid.uuid4()
    _join(db, server_id, actor, role_id)
    _banned(db, server_id, target, uuid.uuid4())
    headers = {"X-User-Id": str(actor)}

    listed = _list(client, headers, server_id)
    revoked = _revoke(client, headers, server_id, target)

    assert listed.status_code == 200
    assert [ban["user_id"] for ban in listed.json()["data"]] == [str(target)]
    assert revoked.status_code == 204


def test_listing_in_a_server_that_does_not_exist_is_404(
    client: TestClient, auth_headers: dict, published: list
):
    res = _list(client, auth_headers, str(uuid.uuid4()))

    assert res.status_code == 404
    assert res.json()["detail"] == "Servidor no encontrado"


# --- Everything else ---


def test_banning_still_works(client: TestClient, auth_headers: dict, db: Session, published: list):
    # The PUT of SCRUM-69 now shares its path with the DELETE.
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)

    res = client.put(f"/servers/{server_id}/bans/{target}", headers=auth_headers)

    assert res.status_code == 204
    assert _is_banned(db, server_id, target)
