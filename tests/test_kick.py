import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import models, moderation, permissions

# Two different refusals with two different messages: comparing `detail` is what tells
# "you lack the permission" apart from "you cannot act on that member".
NO_PERMISSION = "No tenés permiso para expulsar miembros de este servidor"
HIERARCHY = "No podés moderar a un miembro con jerarquía igual o superior a la tuya"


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


def _kick(client: TestClient, headers: dict, server_id: str, user_id):
    return client.delete(f"/servers/{server_id}/members/{user_id}", headers=headers)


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


# --- CA1: successful kick ---


def test_the_kicked_member_loses_access(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)

    res = _kick(client, auth_headers, server_id, target)

    assert res.status_code == 204
    assert not _is_member(db, server_id, target)


def test_kicking_publishes_member_left_with_reason_kicked(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    # Same event as leaving and banning (D3): `chat` already cuts access with it,
    # so kicking needs no new event.
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)

    _kick(client, auth_headers, server_id, target)

    assert published == [
        (
            moderation.MEMBER_LEFT_EVENT,
            {
                "serverId": server_id,
                "userId": str(target),
                "reason": moderation.REASON_KICKED,
            },
        )
    ]


def test_the_kicked_member_can_come_back_with_a_new_invitation(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    # The second half of CA1, and what sets a kick apart from a ban.
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)
    # Without this it would pass anyway: someone who is already a member gets 200 on accept.
    assert _kick(client, auth_headers, server_id, target).status_code == 204
    assert not _is_member(db, server_id, target)

    invite = client.post(f"/servers/{server_id}/invitations/", headers=auth_headers)
    assert invite.status_code == 201
    code = invite.json()["data"]["code"]
    res = client.post(f"/invites/{code}/accept", headers={"X-User-Id": str(target)})

    assert res.status_code == 200
    assert _is_member(db, server_id, target)


def test_kicking_does_not_ban(client: TestClient, auth_headers: dict, db: Session, published: list):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)

    # Without the 204, a 404 from a missing route would also leave the table empty.
    assert _kick(client, auth_headers, server_id, target).status_code == 204

    assert (
        db.query(models.BannedMember)
        .filter(
            models.BannedMember.server_id == uuid.UUID(server_id),
            models.BannedMember.user_id == target,
        )
        .count()
        == 0
    )


def test_kicking_takes_the_roles_away_too(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    # Role assignments hang off the membership, so they go with it. If they stayed,
    # coming back would bring the old roles along.
    server_id = _server(client, auth_headers)
    role_id = _role(client, auth_headers, server_id, "Moderador")
    target = uuid.uuid4()
    _join(db, server_id, target, role_id)

    _kick(client, auth_headers, server_id, target)

    assert (
        db.query(models.MemberRole).filter(models.MemberRole.role_id == uuid.UUID(role_id)).count()
        == 0
    )


# --- CA2: hierarchy ---


def test_a_higher_role_can_kick_a_lower_one(client: TestClient, db: Session, published: list):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    high = _role(client, owner, server_id, "Admin")
    low = _role(client, owner, server_id, "Mod")
    # A new role is born at the bottom (ADR 0001), so the one created first ends up higher.
    _grant(db, high, permissions.KICK_MEMBERS)
    actor, target = uuid.uuid4(), uuid.uuid4()
    _join(db, server_id, actor, high)
    _join(db, server_id, target, low)

    res = _kick(client, {"X-User-Id": str(actor)}, server_id, target)

    assert res.status_code == 204
    assert not _is_member(db, server_id, target)


def test_cannot_kick_a_member_with_a_higher_role(client: TestClient, db: Session, published: list):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    high = _role(client, owner, server_id, "Admin")
    low = _role(client, owner, server_id, "Mod")
    _grant(db, low, permissions.KICK_MEMBERS)
    actor, target = uuid.uuid4(), uuid.uuid4()
    _join(db, server_id, actor, low)
    _join(db, server_id, target, high)

    res = _kick(client, {"X-User-Id": str(actor)}, server_id, target)

    assert res.status_code == 403
    assert res.json()["detail"] == HIERARCHY
    assert _is_member(db, server_id, target)


def test_cannot_kick_someone_of_the_same_role(client: TestClient, db: Session, published: list):
    # A tie is not enough: otherwise two members of the same role could kick each other.
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    role_id = _role(client, owner, server_id, "Mod")
    _grant(db, role_id, permissions.KICK_MEMBERS)
    actor, target = uuid.uuid4(), uuid.uuid4()
    _join(db, server_id, actor, role_id)
    _join(db, server_id, target, role_id)

    res = _kick(client, {"X-User-Id": str(actor)}, server_id, target)

    assert res.status_code == 403
    assert res.json()["detail"] == HIERARCHY
    assert _is_member(db, server_id, target)


def test_the_owner_cannot_be_kicked_even_by_an_administrator(
    client: TestClient, db: Session, published: list
):
    owner_id = uuid.uuid4()
    owner = {"X-User-Id": str(owner_id)}
    server_id = _server(client, owner)
    role_id = _role(client, owner, server_id, "Admin")
    _grant(db, role_id, permissions.ADMINISTRATOR)
    actor = uuid.uuid4()
    _join(db, server_id, actor, role_id)

    res = _kick(client, {"X-User-Id": str(actor)}, server_id, owner_id)

    assert res.status_code == 403
    assert res.json()["detail"] == HIERARCHY
    assert _is_member(db, server_id, owner_id)


def test_nobody_can_kick_themselves(client: TestClient, db: Session, published: list):
    # To leave there is `DELETE /members/me`.
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    role_id = _role(client, owner, server_id, "Mod")
    _grant(db, role_id, permissions.KICK_MEMBERS)
    actor = uuid.uuid4()
    _join(db, server_id, actor, role_id)

    res = _kick(client, {"X-User-Id": str(actor)}, server_id, actor)

    assert res.status_code == 403
    assert res.json()["detail"] == HIERARCHY
    assert _is_member(db, server_id, actor)


# --- CA3: no permission ---


def test_a_member_without_kick_members_cannot_kick(
    client: TestClient, db: Session, published: list
):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    actor, target = uuid.uuid4(), uuid.uuid4()
    _join(db, server_id, actor)
    _join(db, server_id, target)

    res = _kick(client, {"X-User-Id": str(actor)}, server_id, target)

    assert res.status_code == 403
    assert res.json()["detail"] == NO_PERMISSION
    assert _is_member(db, server_id, target)


def test_ban_members_does_not_allow_kicking(client: TestClient, db: Session, published: list):
    # Different bits: having one does not grant the other.
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    role_id = _role(client, owner, server_id, "Mod")
    _grant(db, role_id, permissions.BAN_MEMBERS)
    actor, target = uuid.uuid4(), uuid.uuid4()
    _join(db, server_id, actor, role_id)
    _join(db, server_id, target)

    res = _kick(client, {"X-User-Id": str(actor)}, server_id, target)

    assert res.status_code == 403
    assert res.json()["detail"] == NO_PERMISSION
    assert _is_member(db, server_id, target)


def test_administrator_can_kick(client: TestClient, db: Session, published: list):
    # Without the KICK_MEMBERS bit: `has()` takes care of it.
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    role_id = _role(client, owner, server_id, "Admin")
    _grant(db, role_id, permissions.ADMINISTRATOR)
    actor, target = uuid.uuid4(), uuid.uuid4()
    _join(db, server_id, actor, role_id)
    _join(db, server_id, target)

    res = _kick(client, {"X-User-Id": str(actor)}, server_id, target)

    assert res.status_code == 204
    assert not _is_member(db, server_id, target)


def test_a_non_member_cannot_kick(client: TestClient, db: Session, published: list):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    target = uuid.uuid4()
    _join(db, server_id, target)

    res = _kick(client, {"X-User-Id": str(uuid.uuid4())}, server_id, target)

    assert res.status_code == 403
    assert res.json()["detail"] == NO_PERMISSION
    assert _is_member(db, server_id, target)


def test_the_permission_is_checked_before_the_404(client: TestClient, db: Session, published: list):
    # Whoever lacks the permission gets 403 whether or not the user is a member,
    # so the status code cannot be used to enumerate members.
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    actor = uuid.uuid4()
    _join(db, server_id, actor)

    res = _kick(client, {"X-User-Id": str(actor)}, server_id, uuid.uuid4())

    assert res.status_code == 403
    assert res.json()["detail"] == NO_PERMISSION


# --- Everything else ---


def test_a_refused_kick_publishes_nothing(client: TestClient, db: Session, published: list):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    actor, target = uuid.uuid4(), uuid.uuid4()
    _join(db, server_id, actor)
    _join(db, server_id, target)

    res = _kick(client, {"X-User-Id": str(actor)}, server_id, target)

    assert res.status_code == 403
    assert res.json()["detail"] == NO_PERMISSION
    assert published == []


def test_kicking_someone_who_is_not_a_member_is_404(
    client: TestClient, auth_headers: dict, published: list
):
    server_id = _server(client, auth_headers)

    res = _kick(client, auth_headers, server_id, uuid.uuid4())

    # The `detail` too: without it, the generic 404 of a missing route would pass.
    assert res.status_code == 404
    assert res.json()["detail"] == "El usuario no es miembro de este servidor"


def test_a_server_that_does_not_exist_is_404(
    client: TestClient, auth_headers: dict, published: list
):
    res = _kick(client, auth_headers, str(uuid.uuid4()), uuid.uuid4())

    assert res.status_code == 404
    assert res.json()["detail"] == "Servidor no encontrado"


def test_leaving_still_works_next_to_the_kick_route(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    # `/members/me` and `/members/{user_id}` share a shape: the first one wins
    # because `servers.router` is registered before `members.router`.
    server_id = _server(client, auth_headers)
    member = uuid.uuid4()
    _join(db, server_id, member)

    res = client.delete(f"/servers/{server_id}/members/me", headers={"X-User-Id": str(member)})

    assert res.status_code == 204
    assert not _is_member(db, server_id, member)
    assert published == [
        (
            moderation.MEMBER_LEFT_EVENT,
            {
                "serverId": server_id,
                "userId": str(member),
                "reason": moderation.REASON_LEFT,
            },
        )
    ]
