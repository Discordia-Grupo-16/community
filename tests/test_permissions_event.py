import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import models, permissions


@pytest.fixture
def published(monkeypatch):
    """Captures what the routers publish, so the tests do not need a broker.

    `publish` swallows every error, so without this a missing event would look
    exactly like a successful one.
    """
    events: list[tuple[str, dict]] = []

    def fake_publish(event_type, data, correlation_id=""):
        events.append((event_type, data))

    monkeypatch.setattr("app.routers.servers.publish", fake_publish)
    monkeypatch.setattr("app.routers.invitations.publish", fake_publish)
    return events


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
        "members": [{"userId": str(owner), "permissions": permissions.ALL}],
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


def test_the_permissions_travel_resolved_not_as_role_ids(db: Session):
    # `chat` only checks bits, so ADMINISTRATOR has to arrive expanded.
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


# --- The routers publish it ---


def test_creating_a_server_publishes_the_owner_permissions(
    client: TestClient, auth_headers: dict, published: list
):
    res = client.post("/servers/", data={"name": "Test Server"}, headers=auth_headers)
    assert res.status_code == 201

    events = _of_type(published, permissions.CHANGED_EVENT)
    assert len(events) == 1, "the owner's permissions were never announced"
    assert events[0]["members"] == [
        {"userId": auth_headers["X-User-Id"], "permissions": permissions.ALL}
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
    client: TestClient, auth_headers: dict, published: list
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
        }
    ]
