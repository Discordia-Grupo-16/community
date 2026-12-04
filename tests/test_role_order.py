"""Dominio del reorden de la jerarquía de roles (SCRUM-65, Reordenar jerarquía de roles).

En casi todos los tests el servidor tiene, de abajo hacia arriba: everyone (0),
X (1), Y (2), Z (3) y W (4). A tiene Z con MANAGE_ROLES, así que Z y W son su
zona fija y everyone, X e Y son los que puede mover. P tiene X con
KICK_MEMBERS y Q tiene Y.
"""

import uuid
from dataclasses import dataclass

import pytest
from fastapi import HTTPException
from sqlalchemy import event
from sqlalchemy.orm import Session

from app import models, ownership, permissions, role_order
from tests.conftest import RecordingEventPublisher

NO_PERMISSION = "No tenés permiso para reordenar roles"
MOVES_LOCKED = "No podés mover un rol que está a tu altura o por encima en la jerarquía"
RAISES_TO_LOCKED = "No podés subir un rol hasta tu altura o por encima"
CHANGED = (
    "La lista de roles cambió mientras la ordenabas. Revisá el orden actual y volvé a intentar"
)
MISSING_VERSION = "Falta la versión de la lista de roles. Volvé a cargarla"
DUPLICATES = "La lista de roles tiene repetidos"


@dataclass
class Hierarchy:
    server: models.Server
    owner: uuid.UUID
    a: uuid.UUID
    p: uuid.UUID
    q: uuid.UUID
    everyone: models.Role
    x: models.Role
    y: models.Role
    z: models.Role
    w: models.Role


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


@pytest.fixture
def h(db: Session) -> Hierarchy:
    owner, a, p, q = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    server = models.Server(name="Grupo 16", owner_id=owner)
    db.add(server)
    db.flush()
    everyone = models.Role(
        server_id=server.id,
        name="everyone",
        is_default=True,
        permissions=permissions.DEFAULT_ROLE_PERMISSIONS,
        position=0,
    )
    db.add(everyone)
    db.flush()
    x = _role(db, server, "X", permissions.KICK_MEMBERS, 1)
    y = _role(db, server, "Y", permissions.NONE, 2)
    z = _role(db, server, "Z", permissions.MANAGE_ROLES, 3)
    w = _role(db, server, "W", permissions.NONE, 4)
    _member(db, server, owner, everyone)
    _member(db, server, a, everyone, z)
    _member(db, server, p, everyone, x)
    _member(db, server, q, everyone, y)
    return Hierarchy(server, owner, a, p, q, everyone, x, y, z, w)


def _current(db: Session, server: models.Server) -> list[models.Role]:
    db.expire_all()
    return (
        db.query(models.Role)
        .filter(models.Role.server_id == server.id)
        .order_by(models.Role.position, models.Role.id)
        .all()
    )


def _etag(db: Session, server: models.Server) -> str:
    return role_order.order_etag(_current(db, server))


def _ids(*roles: models.Role) -> list[uuid.UUID]:
    return [role.id for role in roles]


def _failure(call) -> tuple[int, str]:
    with pytest.raises(HTTPException) as exc:
        call()
    return exc.value.status_code, exc.value.detail


# --- CA1 de SCRUM-65, Reordenar jerarquía de roles ---


def test_the_owner_puts_x_above_y(db, h):
    etag = _etag(db, h.server)
    wanted = _ids(h.everyone, h.y, h.x, h.z, h.w)

    roles, changed = role_order.reorder(db, h.server, h.owner, wanted, etag)

    assert changed is True
    assert [role.id for role in roles] == wanted
    assert [role.id for role in _current(db, h.server)] == wanted


def test_a_manager_reorders_the_roles_below_its_highest(db, h):
    etag = _etag(db, h.server)
    wanted = _ids(h.everyone, h.y, h.x, h.z, h.w)

    _, changed = role_order.reorder(db, h.server, h.a, wanted, etag)

    assert changed is True
    assert [role.id for role in _current(db, h.server)] == wanted


def test_positions_are_renumbered_from_zero_without_repeats(db, h):
    h.w.position = 40
    h.z.position = 30
    db.flush()
    etag = _etag(db, h.server)

    role_order.reorder(db, h.server, h.owner, _ids(h.everyone, h.y, h.x, h.z, h.w), etag)

    assert [role.position for role in _current(db, h.server)] == [0, 1, 2, 3, 4]


def test_reordering_changes_no_permission_assignment_or_default(db, h):
    before = {role.id: (role.permissions, role.is_default) for role in _current(db, h.server)}
    assignments = db.query(models.MemberRole.member_id, models.MemberRole.role_id).all()
    etag = _etag(db, h.server)

    role_order.reorder(db, h.server, h.owner, _ids(h.everyone, h.y, h.x, h.z, h.w), etag)

    after = {role.id: (role.permissions, role.is_default) for role in _current(db, h.server)}
    assert after == before
    assert sorted(db.query(models.MemberRole.member_id, models.MemberRole.role_id).all()) == (
        sorted(assignments)
    )


def test_after_the_reorder_p_outranks_q_and_not_the_other_way(db, h):
    assert not permissions.can_act_on(db, h.server, h.p, h.q)
    etag = _etag(db, h.server)

    role_order.reorder(db, h.server, h.a, _ids(h.everyone, h.y, h.x, h.z, h.w), etag)

    db.expire_all()
    assert permissions.can_act_on(db, h.server, h.p, h.q)
    assert not permissions.can_act_on(db, h.server, h.q, h.p)


# --- Permiso ---


def test_without_manage_roles_it_is_rejected(db, h):
    etag = _etag(db, h.server)
    wanted = _ids(h.everyone, h.y, h.x, h.z, h.w)

    assert _failure(lambda: role_order.reorder(db, h.server, h.p, wanted, etag)) == (
        403,
        NO_PERMISSION,
    )
    assert [role.id for role in _current(db, h.server)] == _ids(h.everyone, h.x, h.y, h.z, h.w)


def test_administrator_counts_as_manage_roles(db, h):
    admin = uuid.uuid4()
    boss = _role(db, h.server, "Boss", permissions.ADMINISTRATOR, 5)
    _member(db, h.server, admin, h.everyone, boss)
    etag = _etag(db, h.server)

    _, changed = role_order.reorder(
        db, h.server, admin, _ids(h.everyone, h.y, h.x, h.z, h.w, boss), etag
    )

    assert changed is True


def test_someone_who_is_not_a_member_gets_the_same_403(db, h):
    etag = _etag(db, h.server)
    wanted = _ids(h.everyone, h.y, h.x, h.z, h.w)

    assert _failure(lambda: role_order.reorder(db, h.server, uuid.uuid4(), wanted, etag)) == (
        403,
        NO_PERMISSION,
    )


# --- Orden de los chequeos ---


def test_the_permission_goes_before_the_missing_version(db, h):
    wanted = _ids(h.everyone, h.y, h.x, h.z, h.w)

    assert _failure(lambda: role_order.reorder(db, h.server, h.p, wanted, None)) == (
        403,
        NO_PERMISSION,
    )


@pytest.mark.parametrize("if_match", [None, "", "  ", "*"])
def test_without_a_version_it_asks_for_one(db, h, if_match):
    wanted = _ids(h.everyone, h.y, h.x, h.z, h.w)

    assert _failure(lambda: role_order.reorder(db, h.server, h.owner, wanted, if_match)) == (
        428,
        MISSING_VERSION,
    )


def test_a_repeated_id_is_rejected(db, h):
    etag = _etag(db, h.server)
    wanted = _ids(h.everyone, h.x, h.x, h.z, h.w)

    assert _failure(lambda: role_order.reorder(db, h.server, h.owner, wanted, etag)) == (
        422,
        DUPLICATES,
    )


# --- CA2 de SCRUM-65: la zona fija ---


def test_moving_its_highest_role_above_another_locked_one_is_rejected(db, h):
    etag = _etag(db, h.server)
    wanted = _ids(h.everyone, h.x, h.y, h.w, h.z)

    assert _failure(lambda: role_order.reorder(db, h.server, h.a, wanted, etag)) == (
        403,
        MOVES_LOCKED,
    )


def test_swapping_two_roles_above_its_highest_is_rejected(db, h):
    v = _role(db, h.server, "V", permissions.NONE, 5)
    etag = _etag(db, h.server)
    wanted = _ids(h.everyone, h.x, h.y, h.z, v, h.w)

    assert _failure(lambda: role_order.reorder(db, h.server, h.a, wanted, etag)) == (
        403,
        MOVES_LOCKED,
    )


def test_raising_a_role_above_its_highest_is_rejected(db, h):
    etag = _etag(db, h.server)
    wanted = _ids(h.everyone, h.y, h.z, h.x, h.w)

    assert _failure(lambda: role_order.reorder(db, h.server, h.a, wanted, etag)) == (
        403,
        RAISES_TO_LOCKED,
    )
    assert [role.id for role in _current(db, h.server)] == _ids(h.everyone, h.x, h.y, h.z, h.w)


def test_the_owner_moves_any_role(db, h):
    etag = _etag(db, h.server)
    wanted = _ids(h.w, h.everyone, h.z, h.x, h.y)

    _, changed = role_order.reorder(db, h.server, h.owner, wanted, etag)

    assert changed is True
    assert [role.id for role in _current(db, h.server)] == wanted


def test_the_hierarchy_is_read_now_and_goes_before_the_stale_version(db, h):
    # A también tiene Y. Lee la lista y, antes de guardar, le sacan Z y el owner
    # baja X debajo de everyone: su If-Match queda viejo y su rol más alto pasa a
    # ser Y, así que subir X por encima de Y ya es subirlo a su altura.
    _member(db, h.server, h.a, h.y)
    stale = _etag(db, h.server)
    member = db.query(models.ServerMember).filter_by(server_id=h.server.id, user_id=h.a).one()
    db.query(models.MemberRole).filter_by(member_id=member.id, role_id=h.z.id).delete()
    h.y.permissions = permissions.MANAGE_ROLES
    db.flush()
    role_order.reorder(
        db, h.server, h.owner, _ids(h.x, h.everyone, h.y, h.z, h.w), _etag(db, h.server)
    )

    wanted = _ids(h.everyone, h.y, h.x, h.z, h.w)

    assert _failure(lambda: role_order.reorder(db, h.server, h.a, wanted, stale)) == (
        403,
        RAISES_TO_LOCKED,
    )


# --- La lista cambió mientras se ordenaba ---


def test_a_role_created_after_reading_the_version_is_a_conflict(db, h):
    etag = _etag(db, h.server)
    _role(db, h.server, "Nuevo", permissions.NONE, 5)

    wanted = _ids(h.everyone, h.y, h.x, h.z, h.w)

    assert _failure(lambda: role_order.reorder(db, h.server, h.owner, wanted, etag)) == (
        412,
        CHANGED,
    )


def test_a_role_deleted_after_reading_the_version_is_a_conflict(db, h):
    etag = _etag(db, h.server)
    db.delete(h.w)
    db.flush()

    wanted = _ids(h.everyone, h.y, h.x, h.z, h.w)

    assert _failure(lambda: role_order.reorder(db, h.server, h.owner, wanted, etag)) == (
        412,
        CHANGED,
    )


def test_another_reorder_in_between_is_a_conflict(db, h):
    etag = _etag(db, h.server)
    role_order.reorder(db, h.server, h.owner, _ids(h.x, h.everyone, h.y, h.z, h.w), etag)

    wanted = _ids(h.everyone, h.y, h.x, h.z, h.w)

    assert _failure(lambda: role_order.reorder(db, h.server, h.a, wanted, etag)) == (
        412,
        CHANGED,
    )


def test_of_two_reorders_with_the_same_version_only_the_first_applies(db, h):
    etag = _etag(db, h.server)
    first = _ids(h.everyone, h.y, h.x, h.z, h.w)
    second = _ids(h.x, h.everyone, h.y, h.z, h.w)

    role_order.reorder(db, h.server, h.owner, first, etag)

    assert _failure(lambda: role_order.reorder(db, h.server, h.owner, second, etag)) == (
        412,
        CHANGED,
    )
    assert [role.id for role in _current(db, h.server)] == first


def test_asking_for_the_order_already_applied_succeeds_without_changes(db, h):
    etag = _etag(db, h.server)
    wanted = _ids(h.everyone, h.y, h.x, h.z, h.w)
    role_order.reorder(db, h.server, h.owner, wanted, etag)
    positions = [role.position for role in _current(db, h.server)]

    roles, changed = role_order.reorder(db, h.server, h.owner, wanted, etag)

    assert changed is False
    assert [role.id for role in roles] == wanted
    assert [role.position for role in _current(db, h.server)] == positions


# --- El rol por defecto se mueve como cualquier otro ---


def test_the_default_role_can_be_raised_and_leave_a_role_below_it(db, h):
    etag = _etag(db, h.server)
    wanted = _ids(h.x, h.everyone, h.y, h.z, h.w)

    role_order.reorder(db, h.server, h.a, wanted, etag)

    db.expire_all()
    assert h.x.position < h.everyone.position
    assert h.everyone.is_default is True


# --- El ETag ---


def test_the_etag_is_stable_and_quoted(db, h):
    first = _etag(db, h.server)

    assert first == _etag(db, h.server)
    assert first.startswith('"') and first.endswith('"') and len(first) > 2


def test_the_etag_changes_with_the_order(db, h):
    roles = _current(db, h.server)

    assert role_order.order_etag(roles) != role_order.order_etag(list(reversed(roles)))


def test_the_etag_changes_when_a_role_is_created_or_deleted(db, h):
    before = _etag(db, h.server)
    nuevo = _role(db, h.server, "Nuevo", permissions.NONE, 5)
    created = _etag(db, h.server)
    db.delete(nuevo)
    db.delete(h.w)
    db.flush()

    assert created != before
    assert _etag(db, h.server) not in (before, created)


def test_the_etag_ignores_permissions_names_and_the_default_role(db, h):
    before = _etag(db, h.server)
    h.y.permissions = permissions.ADMINISTRATOR
    h.y.name = "Otro nombre"
    h.everyone.is_default = False
    db.flush()
    h.x.is_default = True
    db.flush()

    assert _etag(db, h.server) == before


# --- Evento ---


def test_the_announcement_is_only_the_reorder_with_the_server_id(h):
    recorder = RecordingEventPublisher()

    role_order.announce_reordered(h.server, "corr-1", recorder)

    assert recorder.events == [(role_order.ROLES_REORDERED_EVENT, {"serverId": str(h.server.id)})]
    assert role_order.ROLES_REORDERED_EVENT == "community.server.roles-reordered"
    assert all(name != permissions.CHANGED_EVENT for name, _ in recorder.events)


# --- Locks ---


def test_the_reorder_locks_the_server_before_reading_the_roles(db, h, monkeypatch):
    calls: list[uuid.UUID] = []
    original = ownership.lock_server

    def spy(session, server_id):
        calls.append(server_id)
        return original(session, server_id)

    monkeypatch.setattr(ownership, "lock_server", spy)
    etag = _etag(db, h.server)

    role_order.reorder(db, h.server, h.owner, _ids(h.everyone, h.y, h.x, h.z, h.w), etag)

    assert calls == [h.server.id]


def test_lock_roles_reads_with_for_update_in_hierarchy_order(db, h):
    statements: list[str] = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        roles = role_order.lock_roles(db, h.server.id)
    finally:
        event.remove(engine, "before_cursor_execute", capture)

    assert [role.id for role in roles] == _ids(h.everyone, h.x, h.y, h.z, h.w)
    assert any("FOR UPDATE" in s for s in statements)
