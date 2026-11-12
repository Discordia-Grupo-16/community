"""Salidas del servidor con una transferencia de propiedad abierta (SCRUM-35)."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import models, ownership


def _changed(events: list[tuple[str, dict]]) -> list[dict]:
    return [data for name, data in events if name == ownership.CHANGED_EVENT]


@pytest.fixture
def owner() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture
def recipient() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture
def other() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture
def server(db: Session, owner: uuid.UUID, recipient: uuid.UUID, other: uuid.UUID) -> models.Server:
    server = models.Server(name="Grupo 16", owner_id=owner)
    db.add(server)
    db.flush()
    db.add_all(
        [
            models.ServerMember(server_id=server.id, user_id=owner),
            models.ServerMember(server_id=server.id, user_id=recipient),
            models.ServerMember(server_id=server.id, user_id=other),
        ]
    )
    db.commit()
    return server


def _as(user_id: uuid.UUID) -> dict:
    return {"X-User-Id": str(user_id)}


def _propose(client: TestClient, server, owner, to_user_id):
    return client.post(
        f"/servers/{server.id}/ownership-transfer",
        json={"to_user_id": str(to_user_id)},
        headers=_as(owner),
    )


def _leave(client: TestClient, server, user_id):
    return client.delete(f"/servers/{server.id}/members/me", headers=_as(user_id))


def _kick(client: TestClient, server, actor, user_id):
    return client.delete(f"/servers/{server.id}/members/{user_id}", headers=_as(actor))


def _ban(client: TestClient, server, actor, user_id):
    return client.put(f"/servers/{server.id}/bans/{user_id}", headers=_as(actor))


DEPARTURES = {
    "leave": lambda client, server, owner, recipient: _leave(client, server, recipient),
    "kick": lambda client, server, owner, recipient: _kick(client, server, owner, recipient),
    "ban": lambda client, server, owner, recipient: _ban(client, server, owner, recipient),
}


# --- R10 y E6 ---


@pytest.mark.parametrize("departure", DEPARTURES.values(), ids=DEPARTURES.keys())
def test_the_recipient_leaving_cancels_the_pending_transfer(
    client, db, server, owner, recipient, other, published, departure
):
    _propose(client, server, owner, recipient)
    published.clear()

    response = departure(client, server, owner, recipient)

    assert response.status_code == 204
    db.expire_all()
    [transfer] = server.ownership_transfers
    assert transfer.status == ownership.CANCELLED
    assert transfer.resolved_at is not None
    assert _changed(published) == [
        {"serverId": str(server.id), "fromUserId": str(owner), "toUserId": str(recipient)}
    ]
    assert _propose(client, server, owner, other).status_code == 201


@pytest.mark.parametrize("departure", DEPARTURES.values(), ids=DEPARTURES.keys())
def test_someone_else_leaving_keeps_the_pending_transfer(
    client, db, server, owner, recipient, other, published, departure
):
    _propose(client, server, owner, recipient)
    published.clear()

    response = departure(client, server, owner, other)

    assert response.status_code == 204
    db.expire_all()
    [transfer] = server.ownership_transfers
    assert transfer.status == ownership.PENDING
    assert _changed(published) == []


# --- R11 y E18 ---


def test_the_owner_cannot_leave_with_a_pending_transfer(client, server, owner, recipient):
    _propose(client, server, owner, recipient)

    response = _leave(client, server, owner)

    assert response.status_code == 409


def test_after_accepting_the_previous_owner_can_leave_and_the_new_one_cannot(
    client, server, owner, recipient
):
    _propose(client, server, owner, recipient)
    client.post(f"/servers/{server.id}/ownership-transfer/acceptance", headers=_as(recipient))

    assert _leave(client, server, recipient).status_code == 409
    assert _leave(client, server, owner).status_code == 204


# --- E7 ---


def test_deleting_the_server_drops_the_pending_transfer_silently(
    client, server, owner, recipient, published
):
    _propose(client, server, owner, recipient)
    published.clear()

    response = client.delete(f"/servers/{server.id}", headers=_as(owner))

    assert response.status_code == 204
    mine = client.get("/users/me/ownership-transfers", headers=_as(recipient))
    assert mine.json()["data"] == []
    assert _changed(published) == []


# --- E8 y DT2 ---


def test_the_new_owner_cannot_be_kicked(client, db, server, owner, recipient):
    _propose(client, server, owner, recipient)
    client.post(f"/servers/{server.id}/ownership-transfer/acceptance", headers=_as(recipient))

    response = _kick(client, server, owner, recipient)

    assert response.status_code == 403
    db.expire_all()
    assert server.owner_id == recipient
    still_member = (
        db.query(models.ServerMember).filter_by(server_id=server.id, user_id=recipient).first()
    )
    assert still_member is not None
