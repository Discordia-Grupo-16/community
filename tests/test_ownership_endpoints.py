"""Endpoints de la transferencia de propiedad (SCRUM-35, Transferir propiedad del servidor)."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import models, ownership, permissions


def _types(events: list[tuple[str, dict]]) -> list[str]:
    return [name for name, _ in events]


@pytest.fixture
def owner() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture
def recipient() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture
def server(db: Session, owner: uuid.UUID, recipient: uuid.UUID) -> models.Server:
    server = models.Server(name="Grupo 16", owner_id=owner)
    db.add(server)
    db.flush()
    db.add_all(
        [
            models.ServerMember(server_id=server.id, user_id=owner),
            models.ServerMember(server_id=server.id, user_id=recipient),
        ]
    )
    db.commit()
    return server


def _as(user_id: uuid.UUID) -> dict:
    return {"X-User-Id": str(user_id)}


def _path(server: models.Server, suffix: str = "") -> str:
    return f"/servers/{server.id}/ownership-transfer{suffix}"


def _propose(client: TestClient, server, owner, recipient):
    return client.post(_path(server), json={"to_user_id": str(recipient)}, headers=_as(owner))


def _assert_problem(response, status_code: int):
    assert response.status_code == status_code
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["status"] == status_code


# --- POST: proponer ---


def test_propose_answers_the_pending_transfer(client, server, owner, recipient, published):
    response = _propose(client, server, owner, recipient)

    assert response.status_code == 201
    data = response.json()["data"]
    assert data["server_id"] == str(server.id)
    assert data["server_name"] == "Grupo 16"
    assert data["from_user_id"] == str(owner)
    assert data["to_user_id"] == str(recipient)
    assert data["status"] == "pending"
    assert data["resolved_at"] is None
    assert _types(published) == [ownership.CHANGED_EVENT]


def test_propose_by_someone_who_is_not_the_owner_is_forbidden(client, server, recipient, published):
    response = _propose(client, server, recipient, uuid.uuid4())

    _assert_problem(response, 403)
    assert published == []


def test_propose_to_a_non_member_is_unprocessable(client, server, owner, published):
    response = _propose(client, server, owner, uuid.uuid4())

    _assert_problem(response, 422)
    assert published == []


def test_propose_with_a_recipient_that_is_not_a_uuid_is_unprocessable(client, server, owner):
    response = client.post(_path(server), json={"to_user_id": "no-es-uuid"}, headers=_as(owner))

    _assert_problem(response, 422)


def test_a_second_proposal_conflicts(client, server, owner, recipient):
    _propose(client, server, owner, recipient)

    _assert_problem(_propose(client, server, owner, recipient), 409)


def test_propose_in_an_unknown_server_is_not_found(client, owner, recipient):
    response = client.post(
        f"/servers/{uuid.uuid4()}/ownership-transfer",
        json={"to_user_id": str(recipient)},
        headers=_as(owner),
    )

    _assert_problem(response, 404)


# --- GET: la última del servidor ---


def test_the_owner_reads_the_last_transfer(client, server, owner, recipient):
    _propose(client, server, owner, recipient)

    response = client.get(_path(server), headers=_as(owner))

    assert response.status_code == 200
    assert response.json()["data"]["status"] == "pending"


def test_the_owner_sees_a_rejection(client, server, owner, recipient):
    _propose(client, server, owner, recipient)
    client.post(_path(server, "/rejection"), headers=_as(recipient))

    data = client.get(_path(server), headers=_as(owner)).json()["data"]

    assert data["status"] == "rejected"
    assert data["resolved_at"] is not None


def test_reading_the_last_transfer_is_only_for_the_owner(client, server, owner, recipient):
    _propose(client, server, owner, recipient)

    _assert_problem(client.get(_path(server), headers=_as(recipient)), 403)


def test_a_server_without_transfers_has_nothing_to_read(client, server, owner):
    _assert_problem(client.get(_path(server), headers=_as(owner)), 404)


# --- DELETE: cancelar ---


def test_cancel_publishes_only_when_there_was_a_pending_transfer(
    client, server, owner, recipient, published
):
    _propose(client, server, owner, recipient)
    published.clear()

    assert client.delete(_path(server), headers=_as(owner)).status_code == 204
    assert client.delete(_path(server), headers=_as(owner)).status_code == 204

    assert _types(published) == [ownership.CHANGED_EVENT]


def test_cancel_by_someone_who_is_not_the_owner_is_forbidden(client, server, owner, recipient):
    _propose(client, server, owner, recipient)

    _assert_problem(client.delete(_path(server), headers=_as(recipient)), 403)


# --- POST /acceptance ---


def test_accept_hands_the_server_over_and_publishes_the_new_owner(
    client, db, server, owner, recipient, published
):
    _propose(client, server, owner, recipient)
    published.clear()

    response = client.post(_path(server, "/acceptance"), headers=_as(recipient))

    assert response.status_code == 204
    db.refresh(server)
    assert server.owner_id == recipient
    assert _types(published) == [ownership.TRANSFERRED_EVENT, permissions.CHANGED_EVENT]


def test_accepting_again_is_not_an_error(client, server, owner, recipient):
    _propose(client, server, owner, recipient)
    client.post(_path(server, "/acceptance"), headers=_as(recipient))

    assert client.post(_path(server, "/acceptance"), headers=_as(recipient)).status_code == 204


def test_accepting_a_transfer_meant_for_someone_else_is_forbidden(client, server, owner, recipient):
    _propose(client, server, owner, recipient)

    _assert_problem(client.post(_path(server, "/acceptance"), headers=_as(uuid.uuid4())), 403)


def test_accepting_without_a_pending_transfer_is_not_found(client, server, recipient):
    _assert_problem(client.post(_path(server, "/acceptance"), headers=_as(recipient)), 404)


# --- POST /rejection ---


def test_reject_keeps_the_owner_and_publishes(client, db, server, owner, recipient, published):
    _propose(client, server, owner, recipient)
    published.clear()

    assert client.post(_path(server, "/rejection"), headers=_as(recipient)).status_code == 204

    db.refresh(server)
    assert server.owner_id == owner
    assert _types(published) == [ownership.CHANGED_EVENT]


def test_rejecting_again_is_not_an_error(client, server, owner, recipient):
    _propose(client, server, owner, recipient)
    client.post(_path(server, "/rejection"), headers=_as(recipient))

    assert client.post(_path(server, "/rejection"), headers=_as(recipient)).status_code == 204


# --- GET /users/me/ownership-transfers ---


def test_my_transfers_are_the_pending_ones_meant_for_me(client, db, server, owner, recipient):
    other = models.Server(name="Facultad", owner_id=owner)
    db.add(other)
    db.flush()
    db.add(models.ServerMember(server_id=other.id, user_id=recipient))
    db.commit()
    _propose(client, server, owner, recipient)
    _propose(client, other, owner, recipient)
    client.post(_path(other, "/rejection"), headers=_as(recipient))

    response = client.get("/users/me/ownership-transfers", headers=_as(recipient))

    assert response.status_code == 200
    assert [t["server_name"] for t in response.json()["data"]] == ["Grupo 16"]


def test_my_transfers_are_empty_without_any(client):
    response = client.get("/users/me/ownership-transfers", headers=_as(uuid.uuid4()))

    assert response.status_code == 200
    assert response.json() == {"data": []}
