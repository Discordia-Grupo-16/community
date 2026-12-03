import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import models, mutes, permissions

# Two different refusals with two different messages: comparing `detail` is what tells
# "you lack the permission" apart from "you cannot act on that member".
NO_PERMISSION = "No tenés permiso para silenciar miembros de este servidor"
NO_PERMISSION_UNMUTE = "No tenés permiso para levantar silencios en este servidor"
HIERARCHY = "No podés moderar a un miembro con jerarquía igual o superior a la tuya"


def _without_audit_log(published: list) -> list:
    """The events of the mute itself: its entry in the audit log goes with its own."""
    return [e for e in published if e[0] != "community.audit-entry.recorded"]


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


def _moderator(client: TestClient, db: Session, owner: dict, server_id: str) -> dict:
    """A member whose role has MODERATE_MEMBERS, above the roles created afterwards."""
    role_id = _role(client, owner, server_id, "Mod")
    _grant(db, role_id, permissions.MODERATE_MEMBERS)
    actor = uuid.uuid4()
    _join(db, server_id, actor, role_id)
    return {"X-User-Id": str(actor)}


def _mute(client: TestClient, headers: dict, server_id: str, user_id, seconds=600):
    return client.put(
        f"/servers/{server_id}/mutes/{user_id}",
        json={"duration_seconds": seconds},
        headers=headers,
    )


def _unmute(client: TestClient, headers: dict, server_id: str, user_id):
    return client.delete(f"/servers/{server_id}/mutes/{user_id}", headers=headers)


def _insert_mute(db: Session, server_id: str, user_id: uuid.UUID, until: datetime):
    db.add(
        models.ServerMute(
            server_id=uuid.UUID(server_id),
            user_id=user_id,
            muted_until=until,
            muted_by=uuid.uuid4(),
        )
    )
    db.flush()


def _count(db: Session, server_id: str, user_id: uuid.UUID) -> int:
    return (
        db.query(models.ServerMute)
        .filter(
            models.ServerMute.server_id == uuid.UUID(server_id),
            models.ServerMute.user_id == user_id,
        )
        .count()
    )


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


# --- CA1a: muting ---


def test_muting_answers_200_with_the_computed_date_in_utc(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)

    res = _mute(client, auth_headers, server_id, target, 600)

    assert res.status_code == 200
    data = res.json()["data"]
    assert data["user_id"] == str(target)
    assert data["muted_by"] == auth_headers["X-User-Id"]
    assert data["muted_until"].endswith("Z")
    expected = datetime.now(timezone.utc) + timedelta(seconds=600)
    assert abs(_parse(data["muted_until"]) - expected) < timedelta(seconds=3)
    assert _parse(data["muted_until"]).microsecond == 0


def test_muting_publishes_member_muted_with_a_utc_date(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)

    published.clear()
    res = _mute(client, auth_headers, server_id, target)

    assert _without_audit_log(published) == [
        (
            mutes.MUTED_EVENT,
            {
                "serverId": server_id,
                "userId": str(target),
                "mutedUntil": res.json()["data"]["muted_until"],
            },
        )
    ]
    assert published[0][1]["mutedUntil"].endswith("Z")


def test_a_moderator_with_the_bit_can_mute(client: TestClient, db: Session, published: list):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    moderator = _moderator(client, db, owner, server_id)
    low = _role(client, owner, server_id, "Member")
    target = uuid.uuid4()
    _join(db, server_id, target, low)

    res = _mute(client, moderator, server_id, target)

    assert res.status_code == 200
    assert res.json()["data"]["muted_by"] == moderator["X-User-Id"]


def test_muting_again_replaces_the_duration_and_publishes_again(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)
    first = _mute(client, auth_headers, server_id, target, 600)
    assert first.status_code == 200

    published.clear()
    second = _mute(client, auth_headers, server_id, target, 3600)

    assert second.status_code == 200
    assert _parse(second.json()["data"]["muted_until"]) > _parse(
        first.json()["data"]["muted_until"]
    )
    assert _count(db, server_id, target) == 1
    assert [event for event, _ in _without_audit_log(published)] == [mutes.MUTED_EVENT]


# --- CA4: permission and hierarchy ---


def test_a_member_without_the_bit_cannot_mute(client: TestClient, db: Session, published: list):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    actor, target = uuid.uuid4(), uuid.uuid4()
    _join(db, server_id, actor)
    _join(db, server_id, target)

    published.clear()
    res = _mute(client, {"X-User-Id": str(actor)}, server_id, target)

    assert res.status_code == 403
    assert res.json()["detail"] == NO_PERMISSION
    assert _count(db, server_id, target) == 0
    assert published == []


def test_a_higher_role_can_mute_a_lower_one_but_not_the_other_way(
    client: TestClient, db: Session, published: list
):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    high = _role(client, owner, server_id, "Admin")
    low = _role(client, owner, server_id, "Mod")
    _grant(db, high, permissions.MODERATE_MEMBERS)
    _grant(db, low, permissions.MODERATE_MEMBERS)
    high_user, low_user = uuid.uuid4(), uuid.uuid4()
    _join(db, server_id, high_user, high)
    _join(db, server_id, low_user, low)

    assert _mute(client, {"X-User-Id": str(high_user)}, server_id, low_user).status_code == 200
    res = _mute(client, {"X-User-Id": str(low_user)}, server_id, high_user)

    assert res.status_code == 403
    assert res.json()["detail"] == HIERARCHY


def test_cannot_mute_someone_of_the_same_role(client: TestClient, db: Session, published: list):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    role_id = _role(client, owner, server_id, "Mod")
    _grant(db, role_id, permissions.MODERATE_MEMBERS)
    actor, target = uuid.uuid4(), uuid.uuid4()
    _join(db, server_id, actor, role_id)
    _join(db, server_id, target, role_id)

    published.clear()
    res = _mute(client, {"X-User-Id": str(actor)}, server_id, target)

    assert res.status_code == 403
    assert res.json()["detail"] == HIERARCHY
    assert published == []


def test_the_owner_cannot_be_muted_even_by_an_administrator(
    client: TestClient, db: Session, published: list
):
    owner_id = uuid.uuid4()
    owner = {"X-User-Id": str(owner_id)}
    server_id = _server(client, owner)
    role_id = _role(client, owner, server_id, "Admin")
    _grant(db, role_id, permissions.ADMINISTRATOR)
    actor = uuid.uuid4()
    _join(db, server_id, actor, role_id)

    res = _mute(client, {"X-User-Id": str(actor)}, server_id, owner_id)

    assert res.status_code == 403
    assert res.json()["detail"] == HIERARCHY


def test_nobody_can_mute_themselves(client: TestClient, db: Session, published: list):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    moderator = _moderator(client, db, owner, server_id)

    res = _mute(client, moderator, server_id, uuid.UUID(moderator["X-User-Id"]))

    assert res.status_code == 403
    assert res.json()["detail"] == HIERARCHY


def test_muting_a_non_member_is_404(client: TestClient, auth_headers: dict, published: list):
    server_id = _server(client, auth_headers)

    res = _mute(client, auth_headers, server_id, uuid.uuid4())

    assert res.status_code == 404
    assert res.json()["detail"] == "El usuario no es miembro de este servidor"


def test_the_permission_is_checked_before_the_404(client: TestClient, db: Session, published: list):
    # Without the permission it is a 403 whether or not the user is a member, so the
    # status code cannot be used to enumerate members.
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    actor = uuid.uuid4()
    _join(db, server_id, actor)

    res = _mute(client, {"X-User-Id": str(actor)}, server_id, uuid.uuid4())

    assert res.status_code == 403
    assert res.json()["detail"] == NO_PERMISSION


def test_muting_in_a_server_that_does_not_exist_is_404(
    client: TestClient, auth_headers: dict, published: list
):
    res = _mute(client, auth_headers, str(uuid.uuid4()), uuid.uuid4())

    assert res.status_code == 404
    assert res.json()["detail"] == "Servidor no encontrado"


# --- CA5: duration ---


def test_the_duration_limits_are_inclusive(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)

    assert _mute(client, auth_headers, server_id, target, 60).status_code == 200
    assert _mute(client, auth_headers, server_id, target, 2_419_200).status_code == 200


def test_a_duration_out_of_range_or_missing_is_422(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)

    published.clear()
    assert _mute(client, auth_headers, server_id, target, 59).status_code == 422
    assert _mute(client, auth_headers, server_id, target, 2_419_201).status_code == 422
    missing = client.put(f"/servers/{server_id}/mutes/{target}", json={}, headers=auth_headers)
    assert missing.status_code == 422
    assert _count(db, server_id, target) == 0
    assert published == []


# --- CA3 and CA6: lifting ---


def test_lifting_deletes_the_mute_and_publishes_unmuted(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)
    assert _mute(client, auth_headers, server_id, target).status_code == 200

    published.clear()
    res = _unmute(client, auth_headers, server_id, target)

    assert res.status_code == 204
    assert _count(db, server_id, target) == 0
    assert _without_audit_log(published) == [
        (mutes.UNMUTED_EVENT, {"serverId": server_id, "userId": str(target)})
    ]


def test_lifting_a_mute_that_does_not_exist_is_204_and_publishes_nothing(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)

    published.clear()
    res = _unmute(client, auth_headers, server_id, target)

    assert res.status_code == 204
    assert published == []


def test_lifting_an_expired_mute_deletes_the_row_without_an_event(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)
    _insert_mute(db, server_id, target, datetime.now(timezone.utc) - timedelta(minutes=5))

    published.clear()
    res = _unmute(client, auth_headers, server_id, target)

    assert res.status_code == 204
    assert _count(db, server_id, target) == 0
    assert published == []


def test_lifting_works_for_someone_who_already_left(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    # The mute does not depend on the membership, so lifting it does not ask for one.
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _insert_mute(db, server_id, target, datetime.now(timezone.utc) + timedelta(hours=1))

    published.clear()
    res = _unmute(client, auth_headers, server_id, target)

    assert res.status_code == 204
    assert _count(db, server_id, target) == 0
    assert [event for event, _ in _without_audit_log(published)] == [mutes.UNMUTED_EVENT]


def test_lifting_without_the_bit_is_403(client: TestClient, db: Session, published: list):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    actor, target = uuid.uuid4(), uuid.uuid4()
    _join(db, server_id, actor)
    _join(db, server_id, target)
    assert _mute(client, owner, server_id, target).status_code == 200

    published.clear()
    res = _unmute(client, {"X-User-Id": str(actor)}, server_id, target)

    assert res.status_code == 403
    assert res.json()["detail"] == NO_PERMISSION_UNMUTE
    assert _count(db, server_id, target) == 1
    assert published == []


def test_lifting_the_mute_of_someone_above_is_403(client: TestClient, db: Session, published: list):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    high = _role(client, owner, server_id, "Admin")
    low = _role(client, owner, server_id, "Mod")
    _grant(db, low, permissions.MODERATE_MEMBERS)
    high_user, low_user = uuid.uuid4(), uuid.uuid4()
    _join(db, server_id, high_user, high)
    _join(db, server_id, low_user, low)
    _insert_mute(db, server_id, high_user, datetime.now(timezone.utc) + timedelta(hours=1))

    res = _unmute(client, {"X-User-Id": str(low_user)}, server_id, high_user)

    assert res.status_code == 403
    assert res.json()["detail"] == HIERARCHY
    assert _count(db, server_id, high_user) == 1


def test_lifting_in_a_server_that_does_not_exist_is_404(
    client: TestClient, auth_headers: dict, published: list
):
    res = _unmute(client, auth_headers, str(uuid.uuid4()), uuid.uuid4())

    assert res.status_code == 404
    assert res.json()["detail"] == "Servidor no encontrado"


# --- CA8: reading it back ---


def test_the_member_list_has_muted_until_only_for_the_muted_one(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    muted, expired, free = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    for user in (muted, expired, free):
        _join(db, server_id, user)
    res = _mute(client, auth_headers, server_id, muted)
    _insert_mute(db, server_id, expired, datetime.now(timezone.utc) - timedelta(minutes=1))

    members = client.get(f"/servers/{server_id}/members/", headers=auth_headers).json()["data"]

    by_user = {m["user_id"]: m["muted_until"] for m in members}
    assert by_user[str(muted)] == res.json()["data"]["muted_until"]
    assert by_user[str(expired)] is None
    assert by_user[str(free)] is None
    assert by_user[auth_headers["X-User-Id"]] is None


def test_get_server_has_my_muted_until_for_whoever_asks(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)
    res = _mute(client, auth_headers, server_id, target)

    mine = client.get(f"/servers/{server_id}", headers=auth_headers).json()["data"]
    theirs = client.get(f"/servers/{server_id}", headers={"X-User-Id": str(target)}).json()["data"]

    assert mine["my_muted_until"] is None
    assert theirs["my_muted_until"] == res.json()["data"]["muted_until"]


def test_get_server_has_null_for_an_expired_mute(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)
    _insert_mute(db, server_id, target, datetime.now(timezone.utc) - timedelta(minutes=1))

    res = client.get(f"/servers/{server_id}", headers={"X-User-Id": str(target)})

    assert res.json()["data"]["my_muted_until"] is None


def test_the_server_list_does_not_fill_my_muted_until(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    # One query per server would be the price of filling it there (N2).
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)
    assert _mute(client, auth_headers, server_id, target).status_code == 200

    res = client.get("/servers/", headers={"X-User-Id": str(target)})

    assert res.status_code == 200
    assert all(s["my_muted_until"] is None for s in res.json()["data"])


# --- N4: the mute outlives the membership ---


def test_the_mute_survives_being_kicked_and_joining_again(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)
    res = _mute(client, auth_headers, server_id, target)
    assert (
        client.delete(f"/servers/{server_id}/members/{target}", headers=auth_headers).status_code
        == 204
    )
    assert _count(db, server_id, target) == 1

    invite = client.post(f"/servers/{server_id}/invitations/", headers=auth_headers)
    code = invite.json()["data"]["code"]
    assert (
        client.post(f"/invites/{code}/accept", headers={"X-User-Id": str(target)}).status_code
        == 200
    )

    server = client.get(f"/servers/{server_id}", headers={"X-User-Id": str(target)})
    assert server.json()["data"]["my_muted_until"] == res.json()["data"]["muted_until"]
