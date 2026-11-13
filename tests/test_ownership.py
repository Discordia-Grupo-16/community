"""Dominio de la transferencia de propiedad (SCRUM-35, Transferir propiedad del servidor)."""

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app import models, ownership, permissions
from tests.conftest import RecordingEventPublisher


@pytest.fixture
def recorder() -> RecordingEventPublisher:
    return RecordingEventPublisher()


def _of_type(events: list[tuple[str, dict]], event_type: str) -> list[dict]:
    return [data for name, data in events if name == event_type]


def _server(db: Session, owner: uuid.UUID) -> models.Server:
    server = models.Server(name="Grupo 16", owner_id=owner)
    db.add(server)
    db.flush()
    db.add(models.ServerMember(server_id=server.id, user_id=owner))
    db.flush()
    return server


def _member(db: Session, server: models.Server, user_id: uuid.UUID) -> models.ServerMember:
    member = models.ServerMember(server_id=server.id, user_id=user_id)
    db.add(member)
    db.flush()
    return member


def _give_role(
    db: Session, server: models.Server, member: models.ServerMember, perms: int
) -> models.Role:
    role = models.Role(server_id=server.id, name="Admin", permissions=perms, position=5)
    db.add(role)
    db.flush()
    db.add(models.MemberRole(member_id=member.id, role_id=role.id))
    db.flush()
    return role


@pytest.fixture
def owner() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture
def recipient() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture
def server(db: Session, owner: uuid.UUID, recipient: uuid.UUID) -> models.Server:
    server = _server(db, owner)
    _member(db, server, recipient)
    return server


def _status_of(call) -> int:
    with pytest.raises(HTTPException) as exc:
        call()
    return exc.value.status_code


# --- lock_server ---


def test_lock_server_returns_the_server(db: Session, server: models.Server):
    assert ownership.lock_server(db, server.id) is server


def test_lock_server_returns_none_for_an_unknown_server(db: Session):
    assert ownership.lock_server(db, uuid.uuid4()) is None


# --- propose ---


def test_propose_creates_a_pending_transfer(db, server, owner, recipient):
    transfer = ownership.propose(db, server, owner, recipient)

    assert transfer.status == ownership.PENDING
    assert transfer.from_user_id == owner
    assert transfer.to_user_id == recipient
    assert transfer.resolved_at is None
    assert server.owner_id == owner


def test_proposing_does_not_change_anyones_permissions(db, server, owner, recipient):
    before = (
        permissions.effective(db, server, owner),
        permissions.effective(db, server, recipient),
    )

    ownership.propose(db, server, owner, recipient)

    after = (permissions.effective(db, server, owner), permissions.effective(db, server, recipient))
    assert after == before


def test_an_administrator_who_is_not_the_owner_cannot_propose(db, server, owner):
    admin = uuid.uuid4()
    _give_role(db, server, _member(db, server, admin), permissions.ADMINISTRATOR)

    assert _status_of(lambda: ownership.propose(db, server, admin, owner)) == 403


def test_proposing_to_a_non_member_is_rejected(db, server, owner):
    stranger = uuid.uuid4()

    assert _status_of(lambda: ownership.propose(db, server, owner, stranger)) == 422
    assert server.ownership_transfers == []


def test_the_owner_cannot_propose_to_themselves(db, server, owner):
    assert _status_of(lambda: ownership.propose(db, server, owner, owner)) == 422


def test_a_second_proposal_is_rejected_and_the_first_stays(db, server, owner, recipient):
    other = uuid.uuid4()
    _member(db, server, other)
    first = ownership.propose(db, server, owner, recipient)

    assert _status_of(lambda: ownership.propose(db, server, owner, other)) == 409
    assert first.status == ownership.PENDING
    assert first.to_user_id == recipient


def test_a_resolved_transfer_does_not_block_a_new_one(db, server, owner, recipient):
    ownership.propose(db, server, owner, recipient)
    ownership.reject(db, server, recipient)

    transfer = ownership.propose(db, server, owner, recipient)

    assert transfer.status == ownership.PENDING


# --- cancel ---


def test_cancel_resolves_the_pending_transfer(db, server, owner, recipient):
    ownership.propose(db, server, owner, recipient)

    transfer = ownership.cancel(db, server, owner)

    assert transfer.status == ownership.CANCELLED
    assert transfer.resolved_at is not None


def test_cancel_without_a_pending_transfer_returns_none(db, server, owner):
    assert ownership.cancel(db, server, owner) is None


def test_an_administrator_who_is_not_the_owner_cannot_cancel(db, server, owner, recipient):
    admin = uuid.uuid4()
    _give_role(db, server, _member(db, server, admin), permissions.ADMINISTRATOR)
    ownership.propose(db, server, owner, recipient)

    assert _status_of(lambda: ownership.cancel(db, server, admin)) == 403


# --- accept (CA1) ---


def test_accept_hands_the_server_to_the_recipient(db, server, owner, recipient):
    ownership.propose(db, server, owner, recipient)

    transfer = ownership.accept(db, server, recipient)

    assert server.owner_id == recipient
    assert transfer.status == ownership.ACCEPTED
    assert transfer.resolved_at is not None


def test_the_previous_owner_keeps_their_roles_and_loses_the_rest(db, server, owner, recipient):
    previous = db.query(models.ServerMember).filter_by(server_id=server.id, user_id=owner).one()
    role = _give_role(db, server, previous, permissions.SEND_MESSAGES | permissions.VIEW_CHANNEL)
    ownership.propose(db, server, owner, recipient)

    ownership.accept(db, server, recipient)

    roles = db.query(models.MemberRole).filter_by(member_id=previous.id).all()
    assert [r.role_id for r in roles] == [role.id]
    assert permissions.effective(db, server, recipient) == permissions.ALL
    assert permissions.effective(db, server, owner) == role.permissions


def test_accepting_twice_returns_none_the_second_time(db, server, owner, recipient):
    ownership.propose(db, server, owner, recipient)
    ownership.accept(db, server, recipient)

    assert ownership.accept(db, server, recipient) is None


def test_accepting_without_a_pending_transfer_is_not_found(db, server, recipient):
    assert _status_of(lambda: ownership.accept(db, server, recipient)) == 404


def test_accepting_a_transfer_meant_for_someone_else_is_forbidden(db, server, owner, recipient):
    other = uuid.uuid4()
    _member(db, server, other)
    ownership.propose(db, server, owner, other)

    assert _status_of(lambda: ownership.accept(db, server, recipient)) == 403
    assert server.owner_id == owner


# --- reject (CA3) ---


def test_reject_keeps_the_owner(db, server, owner, recipient):
    ownership.propose(db, server, owner, recipient)

    transfer = ownership.reject(db, server, recipient)

    assert transfer.status == ownership.REJECTED
    assert transfer.resolved_at is not None
    assert server.owner_id == owner


def test_rejecting_after_accepting_returns_none(db, server, owner, recipient):
    ownership.propose(db, server, owner, recipient)
    ownership.accept(db, server, recipient)

    assert ownership.reject(db, server, recipient) is None


def test_rejecting_a_transfer_meant_for_someone_else_is_forbidden(db, server, owner, recipient):
    other = uuid.uuid4()
    _member(db, server, other)
    ownership.propose(db, server, owner, other)

    assert _status_of(lambda: ownership.reject(db, server, recipient)) == 403


# --- latest ---


def test_latest_is_only_for_the_owner(db, server, owner, recipient):
    ownership.propose(db, server, owner, recipient)

    assert _status_of(lambda: ownership.latest(db, server, recipient)) == 403


def test_latest_without_any_transfer_is_not_found(db, server, owner):
    assert _status_of(lambda: ownership.latest(db, server, owner)) == 404


def test_latest_returns_the_most_recent_transfer(db, server, owner, recipient):
    ownership.propose(db, server, owner, recipient)
    ownership.reject(db, server, recipient)
    pending = ownership.propose(db, server, owner, recipient)

    assert ownership.latest(db, server, owner) is pending


def test_latest_shows_a_rejection(db, server, owner, recipient):
    ownership.propose(db, server, owner, recipient)
    ownership.reject(db, server, recipient)

    assert ownership.latest(db, server, owner).status == ownership.REJECTED


# --- pending_for ---


def test_pending_for_lists_only_the_pending_transfers_of_the_recipient(
    db, server, owner, recipient
):
    other_owner = uuid.uuid4()
    other_server = _server(db, other_owner)
    _member(db, other_server, recipient)
    ownership.propose(db, server, owner, recipient)
    ownership.propose(db, other_server, other_owner, recipient)
    ownership.reject(db, other_server, recipient)

    transfers = ownership.pending_for(db, recipient)

    assert [t.server_id for t in transfers] == [server.id]
    assert transfers[0].server.name == "Grupo 16"


def test_pending_for_is_empty_without_transfers(db):
    assert ownership.pending_for(db, uuid.uuid4()) == []


# --- cancel_on_departure ---


def test_cancel_on_departure_cancels_the_recipients_pending_transfer(db, server, owner, recipient):
    ownership.propose(db, server, owner, recipient)
    db.query(models.ServerMember).filter_by(server_id=server.id, user_id=recipient).delete()

    transfer = ownership.cancel_on_departure(db, server.id, recipient)

    assert transfer.status == ownership.CANCELLED
    assert transfer.resolved_at is not None


def test_cancel_on_departure_ignores_someone_who_is_not_the_recipient(db, server, owner, recipient):
    other = uuid.uuid4()
    _member(db, server, other)
    pending = ownership.propose(db, server, owner, recipient)

    assert ownership.cancel_on_departure(db, server.id, other) is None
    assert pending.status == ownership.PENDING


# --- events ---


def test_announce_changed_names_both_users(db, server, owner, recipient, recorder):
    transfer = ownership.propose(db, server, owner, recipient)

    ownership.announce_changed(transfer, "corr-1", recorder)

    assert _of_type(recorder.events, ownership.CHANGED_EVENT) == [
        {"serverId": str(server.id), "fromUserId": str(owner), "toUserId": str(recipient)}
    ]


def test_announce_accepted_publishes_the_new_owner_and_both_permissions(
    db, server, owner, recipient, recorder
):
    ownership.propose(db, server, owner, recipient)
    transfer = ownership.accept(db, server, recipient)

    ownership.announce_accepted(db, server, transfer, "corr-1", recorder)

    assert _of_type(recorder.events, ownership.TRANSFERRED_EVENT) == [
        {
            "serverId": str(server.id),
            "previousOwnerId": str(owner),
            "newOwnerId": str(recipient),
        }
    ]
    [changed] = _of_type(recorder.events, permissions.CHANGED_EVENT)
    by_user = {m["userId"]: m["permissions"] for m in changed["members"]}
    assert by_user == {
        str(owner): permissions.effective(db, server, owner),
        str(recipient): permissions.ALL,
    }
    assert _of_type(recorder.events, ownership.CHANGED_EVENT) == []
