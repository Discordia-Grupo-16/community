"""Dominio de la eliminación de un rol (SCRUM-64, Eliminar rol)."""

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import event
from sqlalchemy.orm import Session

from app import models, permissions, role_deletion
from tests.conftest import RecordingEventPublisher

NO_PERMISSION = "No tenés permiso para eliminar roles"
GONE = "Ese rol ya no existe"
HIERARCHY = "No podés eliminar un rol que está a tu altura o por encima en la jerarquía"
DEFAULT_ROLE = "Es el rol por defecto. Elegí otro rol por defecto antes de eliminarlo"
SOLE_ADMIN = "No podés eliminar este rol: es el que te da la administración del servidor"


@pytest.fixture
def recorder() -> RecordingEventPublisher:
    return RecordingEventPublisher()


@pytest.fixture
def owner() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture
def server(db: Session, owner: uuid.UUID) -> models.Server:
    server = models.Server(name="Grupo 16", owner_id=owner)
    db.add(server)
    db.flush()
    db.add(models.ServerMember(server_id=server.id, user_id=owner))
    db.add(
        models.Role(
            server_id=server.id,
            name="everyone",
            is_default=True,
            permissions=permissions.DEFAULT_ROLE_PERMISSIONS,
            position=0,
        )
    )
    db.flush()
    return server


def _role(db: Session, server: models.Server, name: str, perms: int, position: int) -> models.Role:
    role = models.Role(server_id=server.id, name=name, permissions=perms, position=position)
    db.add(role)
    db.flush()
    return role


def _member(db: Session, server: models.Server, user_id: uuid.UUID, *roles: models.Role):
    member = db.query(models.ServerMember).filter_by(server_id=server.id, user_id=user_id).first()
    if member is None:
        member = models.ServerMember(server_id=server.id, user_id=user_id)
        db.add(member)
        db.flush()
    for role in roles:
        db.add(models.MemberRole(member_id=member.id, role_id=role.id))
    db.flush()
    return member


def _default_role(db: Session, server: models.Server) -> models.Role:
    return db.query(models.Role).filter_by(server_id=server.id, is_default=True).one()


def _failure(call) -> tuple[int, str]:
    with pytest.raises(HTTPException) as exc:
        call()
    return exc.value.status_code, exc.value.detail


def _exists(db: Session, role_id: uuid.UUID) -> bool:
    db.expire_all()
    return db.get(models.Role, role_id) is not None


# --- CA1: el rol se elimina y los que lo tenían pierden lo que daba ---


def test_a_member_keeps_what_their_other_roles_give(db, server, owner):
    x = _role(db, server, "X", permissions.MANAGE_CHANNELS | permissions.KICK_MEMBERS, 3)
    other = _role(db, server, "Otro", permissions.KICK_MEMBERS, 2)
    m = uuid.uuid4()
    _member(db, server, m, x, other)

    role_deletion.delete(db, server, owner, x.id)

    assert permissions.effective(db, server, m) == permissions.KICK_MEMBERS


def test_a_member_whose_only_role_was_deleted_stays_without_permissions(db, server, owner):
    x = _role(db, server, "X", permissions.MANAGE_CHANNELS, 3)
    m = uuid.uuid4()
    member = _member(db, server, m, x)

    role_deletion.delete(db, server, owner, x.id)

    assert permissions.effective(db, server, m) == permissions.NONE
    assert db.query(models.ServerMember).filter_by(id=member.id).one() is not None


def test_the_owner_keeps_everything_even_with_the_deleted_role(db, server, owner):
    x = _role(db, server, "X", permissions.MANAGE_CHANNELS, 3)
    _member(db, server, owner, x)

    role_deletion.delete(db, server, owner, x.id)

    assert permissions.effective(db, server, owner) == permissions.ALL


def test_the_other_roles_keep_their_position_and_nobody_gets_a_new_role(db, server, owner):
    high = _role(db, server, "Alto", permissions.NONE, 4)
    x = _role(db, server, "X", permissions.NONE, 3)
    low = _role(db, server, "Bajo", permissions.NONE, 2)
    m = uuid.uuid4()
    member = _member(db, server, m, x)

    role_deletion.delete(db, server, owner, x.id)

    assert not _exists(db, x.id)
    assert (high.position, low.position) == (4, 2)
    assert db.query(models.MemberRole).filter_by(member_id=member.id).count() == 0


def test_delete_returns_the_users_that_had_the_role(db, server, owner):
    x = _role(db, server, "X", permissions.NONE, 3)
    m1, m2 = uuid.uuid4(), uuid.uuid4()
    _member(db, server, m1, x)
    _member(db, server, m2, x)

    affected = role_deletion.delete(db, server, owner, x.id)

    assert sorted(affected) == sorted([m1, m2])


def test_a_role_nobody_has_is_deleted_with_no_affected_users(db, server, owner):
    x = _role(db, server, "X", permissions.NONE, 3)

    assert role_deletion.delete(db, server, owner, x.id) == []
    assert not _exists(db, x.id)


# --- CA2: sin MANAGE_ROLES no se elimina ---


def test_without_manage_roles_it_is_rejected_and_the_role_stays(db, server, owner):
    x = _role(db, server, "X", permissions.NONE, 1)
    mine = _role(db, server, "Mío", permissions.KICK_MEMBERS, 3)
    a = uuid.uuid4()
    _member(db, server, a, mine)

    assert _failure(lambda: role_deletion.delete(db, server, a, x.id)) == (403, NO_PERMISSION)
    assert _exists(db, x.id)


def test_administrator_without_the_manage_roles_bit_can_delete(db, server, owner):
    x = _role(db, server, "X", permissions.NONE, 1)
    admin = _role(db, server, "Admin", permissions.ADMINISTRATOR, 3)
    a = uuid.uuid4()
    _member(db, server, a, admin)

    role_deletion.delete(db, server, a, x.id)

    assert not _exists(db, x.id)


def test_someone_who_is_not_a_member_gets_the_same_403(db, server):
    x = _role(db, server, "X", permissions.NONE, 1)

    assert _failure(lambda: role_deletion.delete(db, server, uuid.uuid4(), x.id)) == (
        403,
        NO_PERMISSION,
    )


def test_without_manage_roles_an_unknown_role_is_403_and_not_404(db, server):
    a = uuid.uuid4()
    _member(db, server, a)

    assert _failure(lambda: role_deletion.delete(db, server, a, uuid.uuid4())) == (
        403,
        NO_PERMISSION,
    )


def test_an_unknown_role_is_not_found(db, server, owner):
    assert _failure(lambda: role_deletion.delete(db, server, owner, uuid.uuid4())) == (404, GONE)


def test_a_role_of_another_server_is_not_found(db, server, owner):
    other = models.Server(name="Otro", owner_id=owner)
    db.add(other)
    db.flush()
    foreign = _role(db, other, "Ajeno", permissions.NONE, 1)

    assert _failure(lambda: role_deletion.delete(db, server, owner, foreign.id)) == (404, GONE)


# --- Jerarquía ---


@pytest.mark.parametrize("position", [3, 4], ids=["same", "above"])
def test_a_role_at_or_above_the_actor_is_rejected(db, server, position):
    mine = _role(db, server, "Mío", permissions.MANAGE_ROLES, 3)
    x = _role(db, server, "X", permissions.NONE, position)
    a = uuid.uuid4()
    _member(db, server, a, mine)

    assert _failure(lambda: role_deletion.delete(db, server, a, x.id)) == (403, HIERARCHY)
    assert _exists(db, x.id)


def test_the_owner_deletes_any_role(db, server, owner):
    x = _role(db, server, "X", permissions.ADMINISTRATOR, 99)

    role_deletion.delete(db, server, owner, x.id)

    assert not _exists(db, x.id)


# --- CA2 de SCRUM-63: el rol por defecto no se elimina ---


def test_the_default_role_is_rejected(db, server, owner):
    default = _default_role(db, server)

    assert _failure(lambda: role_deletion.delete(db, server, owner, default.id)) == (
        409,
        DEFAULT_ROLE,
    )
    assert _exists(db, default.id)


# --- Quedarse sin administración ---


def test_the_only_source_of_administrator_is_rejected(db, server):
    high = _role(db, server, "Alto", permissions.NONE, 5)
    x = _role(db, server, "X", permissions.ADMINISTRATOR, 3)
    a = uuid.uuid4()
    _member(db, server, a, high, x)

    assert _failure(lambda: role_deletion.delete(db, server, a, x.id)) == (409, SOLE_ADMIN)
    assert _exists(db, x.id)


def test_with_another_role_giving_administrator_it_is_deleted(db, server):
    high = _role(db, server, "Alto", permissions.ADMINISTRATOR, 5)
    x = _role(db, server, "X", permissions.ADMINISTRATOR, 3)
    a = uuid.uuid4()
    _member(db, server, a, high, x)

    role_deletion.delete(db, server, a, x.id)

    assert not _exists(db, x.id)


def test_the_owner_never_gets_the_administration_409(db, server, owner):
    x = _role(db, server, "X", permissions.ADMINISTRATOR, 3)
    _member(db, server, owner, x)

    role_deletion.delete(db, server, owner, x.id)

    assert not _exists(db, x.id)


def test_losing_manage_roles_that_only_the_role_gave_still_deletes(db, server):
    high = _role(db, server, "Alto", permissions.KICK_MEMBERS, 5)
    x = _role(db, server, "X", permissions.MANAGE_ROLES, 3)
    a = uuid.uuid4()
    _member(db, server, a, high, x)

    affected = role_deletion.delete(db, server, a, x.id)

    assert a in affected
    assert permissions.effective(db, server, a) == permissions.KICK_MEMBERS


# --- Lock ---


def test_lock_role_reads_with_for_update(db, server):
    x = _role(db, server, "X", permissions.NONE, 1)
    statements: list[str] = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        assert role_deletion.lock_role(db, server.id, x.id) is x
    finally:
        event.remove(engine, "before_cursor_execute", capture)

    assert any("FOR UPDATE" in s for s in statements)


def test_lock_role_is_none_for_an_unknown_role(db, server):
    assert role_deletion.lock_role(db, server.id, uuid.uuid4()) is None


# --- Eventos ---


def test_with_affected_users_it_announces_their_permissions_and_the_deletion(
    db, server, owner, recorder
):
    x = _role(db, server, "X", permissions.MANAGE_CHANNELS, 3)
    other = _role(db, server, "Otro", permissions.KICK_MEMBERS, 2)
    m = uuid.uuid4()
    _member(db, server, m, x, other)
    x_id, other_id = x.id, other.id
    affected = role_deletion.delete(db, server, owner, x_id)

    role_deletion.announce_deleted(db, server, x_id, affected, "corr-1", recorder)

    assert recorder.events == [
        (
            permissions.CHANGED_EVENT,
            {
                "serverId": str(server.id),
                "members": [
                    {
                        "userId": str(m),
                        "permissions": permissions.KICK_MEMBERS,
                        # Only the role that was not deleted is left.
                        "roleIds": [str(other_id)],
                    }
                ],
            },
        ),
        (role_deletion.ROLE_DELETED_EVENT, {"serverId": str(server.id), "roleId": str(x_id)}),
    ]


def test_without_affected_users_it_only_announces_the_deletion(db, server, owner, recorder):
    x = _role(db, server, "X", permissions.NONE, 3)
    x_id = x.id
    affected = role_deletion.delete(db, server, owner, x_id)

    role_deletion.announce_deleted(db, server, x_id, affected, "corr-1", recorder)

    assert recorder.events == [
        (role_deletion.ROLE_DELETED_EVENT, {"serverId": str(server.id), "roleId": str(x_id)})
    ]
