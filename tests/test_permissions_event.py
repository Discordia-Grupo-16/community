import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import models, permissions


def _of_type(events: list[tuple[str, dict]], event_type: str) -> list[dict]:
    return [data for name, data in events if name == event_type]


# --- changed_event(): the payload ---


def test_the_payload_carries_the_server_and_its_members(db: Session):
    owner = uuid.uuid4()
    server = models.Server(name="S", owner_id=owner)
    db.add(server)
    db.flush()

    payload = permissions.changed_event(db, server, [owner])

    assert payload == {
        "serverId": str(server.id),
        "members": [{"userId": str(owner), "permissions": permissions.ALL, "roleIds": []}],
    }


def test_one_event_carries_every_affected_member(db: Session):
    # The whole point of the ADR-0011 shape: editing a role that fifty people
    # hold publishes one event with fifty entries, not fifty events.
    server = models.Server(name="S", owner_id=uuid.uuid4())
    db.add(server)
    db.flush()
    role = models.Role(server_id=server.id, name="Writer", permissions=permissions.SEND_MESSAGES)
    db.add(role)
    db.flush()

    users = [uuid.uuid4() for _ in range(3)]
    for user in users:
        member = models.ServerMember(server_id=server.id, user_id=user)
        db.add(member)
        db.flush()
        db.add(models.MemberRole(member_id=member.id, role_id=role.id))
    db.flush()

    payload = permissions.changed_event(db, server, users)

    assert len(payload["members"]) == 3
    assert {m["permissions"] for m in payload["members"]} == {permissions.SEND_MESSAGES}


def test_the_payload_keeps_the_order_and_drops_repeats(db: Session):
    server = models.Server(name="S", owner_id=uuid.uuid4())
    db.add(server)
    db.flush()
    first, second = uuid.uuid4(), uuid.uuid4()

    payload = permissions.changed_event(db, server, [first, second, first])

    assert [m["userId"] for m in payload["members"]] == [str(first), str(second)]


def test_the_permissions_travel_resolved(db: Session):
    # `chat` only checks bits, so ADMINISTRATOR has to arrive expanded. The role
    # ids travel too (SCRUM-47), but only to resolve a role mention: `chat`
    # never works out what a user can do from them.
    server = models.Server(name="S", owner_id=uuid.uuid4())
    db.add(server)
    db.flush()
    user = uuid.uuid4()
    member = models.ServerMember(server_id=server.id, user_id=user)
    db.add(member)
    db.flush()
    role = models.Role(server_id=server.id, name="Admin", permissions=permissions.ADMINISTRATOR)
    db.add(role)
    db.flush()
    db.add(models.MemberRole(member_id=member.id, role_id=role.id))
    db.flush()

    payload = permissions.changed_event(db, server, [user])

    assert payload["members"][0]["permissions"] == permissions.ALL


# --- changed_event(): roleIds (SCRUM-47) ---


def _server_with_member(db: Session, *role_names: str):
    """A server with one member holding one role per name. Returns all three."""
    server = models.Server(name="S", owner_id=uuid.uuid4())
    db.add(server)
    db.flush()
    user = uuid.uuid4()
    member = models.ServerMember(server_id=server.id, user_id=user)
    db.add(member)
    db.flush()
    roles = []
    for name in role_names:
        role = models.Role(server_id=server.id, name=name, permissions=permissions.SEND_MESSAGES)
        db.add(role)
        db.flush()
        db.add(models.MemberRole(member_id=member.id, role_id=role.id))
        roles.append(role)
    db.flush()
    return server, user, roles


def test_role_ids_list_every_role_of_the_member(db: Session):
    server, user, roles = _server_with_member(db, "Default", "Mods", "Writers")

    payload = permissions.changed_event(db, server, [user])

    assert payload["members"][0]["roleIds"] == sorted(str(r.id) for r in roles), (
        "all the roles, the default one included, in a stable order"
    )


def test_a_member_without_roles_travels_with_an_empty_list_and_not_a_missing_field(db: Session):
    server, user, _ = _server_with_member(db)

    entry = permissions.changed_event(db, server, [user])["members"][0]

    assert entry["roleIds"] == [], (
        "the consumer must tell 'no roles' from 'an old event without the field'"
    )


def test_someone_who_is_not_a_member_travels_with_no_roles(db: Session):
    server = models.Server(name="S", owner_id=uuid.uuid4())
    db.add(server)
    db.flush()
    gone = uuid.uuid4()

    entry = permissions.changed_event(db, server, [gone])["members"][0]

    assert entry == {"userId": str(gone), "permissions": permissions.NONE, "roleIds": []}


def test_the_owner_carries_the_roles_assigned_to_them(db: Session):
    # The owner's permissions do not come from a role, but a mention of a role
    # they hold has to reach them all the same.
    server = models.Server(name="S", owner_id=uuid.uuid4())
    db.add(server)
    db.flush()
    member = models.ServerMember(server_id=server.id, user_id=server.owner_id)
    db.add(member)
    db.flush()
    role = models.Role(server_id=server.id, name="Mods", permissions=permissions.NONE)
    db.add(role)
    db.flush()
    db.add(models.MemberRole(member_id=member.id, role_id=role.id))
    db.flush()

    entry = permissions.changed_event(db, server, [server.owner_id])["members"][0]

    assert entry["permissions"] == permissions.ALL
    assert entry["roleIds"] == [str(role.id)]


def test_the_roles_of_one_member_do_not_leak_into_another(db: Session):
    server, first, roles = _server_with_member(db, "Mods")
    other = models.ServerMember(server_id=server.id, user_id=uuid.uuid4())
    db.add(other)
    db.flush()

    by_user = {
        m["userId"]: m["roleIds"]
        for m in permissions.changed_event(db, server, [first, other.user_id])["members"]
    }

    assert by_user == {str(first): [str(roles[0].id)], str(other.user_id): []}


# --- The routers publish it ---


def _default_role_id(db: Session, server_id: str) -> str:
    role = (
        db.query(models.Role)
        .filter(models.Role.server_id == uuid.UUID(server_id), models.Role.is_default.is_(True))
        .one()
    )
    return str(role.id)


def _join(client: TestClient, owner: dict, server_id: str) -> dict:
    code = client.post(f"/servers/{server_id}/invitations/", headers=owner).json()["data"]["code"]
    newcomer = {"X-User-Id": str(uuid.uuid4())}
    assert client.post(f"/invites/{code}/accept", headers=newcomer).status_code == 200
    return newcomer


def _new_role(client: TestClient, owner: dict, server_id: str, name: str) -> str:
    res = client.post(f"/servers/{server_id}/roles/", data={"name": name}, headers=owner)
    assert res.status_code == 201
    return res.json()["data"]["id"]


def test_creating_a_server_publishes_the_owner_permissions(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    res = client.post("/servers/", data={"name": "Test Server"}, headers=auth_headers)
    assert res.status_code == 201
    created = res.json()

    events = _of_type(published, permissions.CHANGED_EVENT)
    assert len(events) == 1, "the owner's permissions were never announced"
    # Creating a server gives the owner the default role like anyone else, and
    # it shows up in roleIds.
    server_id = created["data"]["id"]
    assert events[0]["members"] == [
        {
            "userId": auth_headers["X-User-Id"],
            "permissions": permissions.ALL,
            "roleIds": [_default_role_id(db, server_id)],
        }
    ]


def test_the_permissions_event_comes_after_the_member_joined(
    client: TestClient, auth_headers: dict, published: list
):
    # Order matters on the consumer side: the membership has to exist before
    # its permissions are set on it.
    client.post("/servers/", data={"name": "Test Server"}, headers=auth_headers)

    names = [name for name, _ in published]
    assert names.index("community.member.joined") < names.index(permissions.CHANGED_EVENT)


def test_joining_by_invitation_publishes_the_new_member_permissions(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    created = client.post("/servers/", data={"name": "Test Server"}, headers=auth_headers)
    server_id = created.json()["data"]["id"]
    invite = client.post(f"/servers/{server_id}/invitations/", headers=auth_headers)
    code = invite.json()["data"]["code"]

    newcomer = {"X-User-Id": str(uuid.uuid4())}
    published.clear()
    res = client.post(f"/invites/{code}/accept", headers=newcomer)
    assert res.status_code == 200

    events = _of_type(published, permissions.CHANGED_EVENT)
    assert len(events) == 1
    # Llega con los permisos del rol por defecto, que se le asignó al entrar
    # (CA1 de SCRUM-63). El evento sale después de la membresía, así que el
    # bitmask ya es el definitivo y no un cero que se corrige después.
    assert events[0]["members"] == [
        {
            "userId": newcomer["X-User-Id"],
            "permissions": permissions.DEFAULT_ROLE_PERMISSIONS,
            "roleIds": [_default_role_id(db, server_id)],
        }
    ]


def test_assigning_a_role_publishes_every_role_the_member_has_now(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    server_id = client.post("/servers/", data={"name": "S"}, headers=auth_headers).json()["data"][
        "id"
    ]
    newcomer = _join(client, auth_headers, server_id)
    mods = _new_role(client, auth_headers, server_id, "Mods")
    published.clear()

    res = client.put(
        f"/servers/{server_id}/roles/{mods}/members/{newcomer['X-User-Id']}", headers=auth_headers
    )
    assert res.status_code == 204

    (event,) = _of_type(published, permissions.CHANGED_EVENT)
    (entry,) = event["members"]
    assert set(entry["roleIds"]) == {
        _default_role_id(db, server_id),
        mods,
    }, "the whole list after the change and not the delta, so the consumer replaces what it had"


def test_removing_a_role_publishes_the_member_without_it(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    server_id = client.post("/servers/", data={"name": "S"}, headers=auth_headers).json()["data"][
        "id"
    ]
    newcomer = _join(client, auth_headers, server_id)
    mods = _new_role(client, auth_headers, server_id, "Mods")
    url = f"/servers/{server_id}/roles/{mods}/members/{newcomer['X-User-Id']}"
    assert client.put(url, headers=auth_headers).status_code == 204
    published.clear()

    assert client.delete(url, headers=auth_headers).status_code == 204

    (event,) = _of_type(published, permissions.CHANGED_EVENT)
    assert event["members"][0]["roleIds"] == [_default_role_id(db, server_id)]


def test_deleting_a_role_publishes_who_had_it_without_it(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    # Without this, `chat` would keep notifying a role that no longer exists.
    server_id = client.post("/servers/", data={"name": "S"}, headers=auth_headers).json()["data"][
        "id"
    ]
    newcomer = _join(client, auth_headers, server_id)
    mods = _new_role(client, auth_headers, server_id, "Mods")
    client.put(
        f"/servers/{server_id}/roles/{mods}/members/{newcomer['X-User-Id']}", headers=auth_headers
    )
    published.clear()

    res = client.delete(f"/servers/{server_id}/roles/{mods}", headers=auth_headers)
    assert res.status_code == 204

    (event,) = _of_type(published, permissions.CHANGED_EVENT)
    by_user = {m["userId"]: m["roleIds"] for m in event["members"]}
    assert by_user == {newcomer["X-User-Id"]: [_default_role_id(db, server_id)]}


def test_editing_a_role_resends_the_same_role_ids(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    # Editing a role's permissions re-announces everyone who holds it. The role
    # ids do not change, which is harmless: the consumer replaces them with the
    # same list.
    server_id = client.post("/servers/", data={"name": "S"}, headers=auth_headers).json()["data"][
        "id"
    ]
    newcomer = _join(client, auth_headers, server_id)
    default = _default_role_id(db, server_id)
    published.clear()

    res = client.patch(
        f"/servers/{server_id}/roles/{default}",
        json={"permissions": ["VIEW_CHANNEL"]},
        headers=auth_headers,
    )
    assert res.status_code == 200, res.text

    (event,) = _of_type(published, permissions.CHANGED_EVENT)
    by_user = {m["userId"]: m["roleIds"] for m in event["members"]}
    assert by_user[newcomer["X-User-Id"]] == [default]
