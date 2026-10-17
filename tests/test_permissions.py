import uuid

import pytest
from sqlalchemy.orm import Session

from app import models, permissions


def _server(db: Session, owner_id: uuid.UUID) -> models.Server:
    server = models.Server(name="Test Server", owner_id=owner_id)
    db.add(server)
    db.flush()
    return server


def _member(db: Session, server: models.Server, user_id: uuid.UUID) -> models.ServerMember:
    member = models.ServerMember(server_id=server.id, user_id=user_id)
    db.add(member)
    db.flush()
    return member


def _role(
    db: Session, server: models.Server, name: str, perms: int, position: int = 0
) -> models.Role:
    role = models.Role(server_id=server.id, name=name, permissions=perms, position=position)
    db.add(role)
    db.flush()
    return role


def _assign(db: Session, member: models.ServerMember, role: models.Role) -> None:
    db.add(models.MemberRole(member_id=member.id, role_id=role.id))
    db.flush()


# --- Bits: names and values ---


def test_every_bit_has_a_distinct_value():
    values = list(permissions.BY_NAME.values())
    assert len(values) == len(set(values)), "two permissions share a bit: one would grant the other"


def test_all_contains_every_bit():
    for name, bit in permissions.BY_NAME.items():
        assert permissions.ALL & bit, f"{name} is missing from ALL, so the owner would not have it"


def test_names_round_trip():
    names = ["VIEW_CHANNEL", "BAN_MEMBERS"]
    assert sorted(permissions.to_names(permissions.from_names(names))) == sorted(names)


def test_from_names_rejects_an_unknown_permission():
    # Silently dropping it would leave the role with fewer permissions than the
    # user believed they granted.
    with pytest.raises(ValueError):
        permissions.from_names(["VIEW_CHANNEL", "FLY"])


def test_to_names_is_stable():
    mask = permissions.SEND_MESSAGES | permissions.VIEW_CHANNEL
    assert permissions.to_names(mask) == permissions.to_names(mask)


# --- has(): bit checking ---


def test_has_is_true_only_for_the_granted_bit():
    mask = permissions.VIEW_CHANNEL
    assert permissions.has(mask, permissions.VIEW_CHANNEL)
    assert not permissions.has(mask, permissions.SEND_MESSAGES)


def test_has_requires_every_bit_asked_for():
    mask = permissions.VIEW_CHANNEL
    both = permissions.VIEW_CHANNEL | permissions.SEND_MESSAGES
    assert not permissions.has(mask, both), "a partial match must not pass"


def test_administrator_implies_everything():
    # The rule lives here so no endpoint has to remember to check it.
    mask = permissions.ADMINISTRATOR
    assert permissions.has(mask, permissions.BAN_MEMBERS)
    assert permissions.has(mask, permissions.MANAGE_SERVER)


def test_nobody_has_anything_with_no_permissions():
    assert not permissions.has(permissions.NONE, permissions.VIEW_CHANNEL)


# --- effective(): the OR of the member's roles ---


def test_owner_has_every_permission_without_any_role(db: Session):
    owner = uuid.uuid4()
    server = _server(db, owner)
    assert permissions.effective(db, server, owner) == permissions.ALL


def test_a_non_member_has_no_permissions(db: Session):
    server = _server(db, uuid.uuid4())
    assert permissions.effective(db, server, uuid.uuid4()) == permissions.NONE


def test_a_member_without_roles_has_no_permissions(db: Session):
    server = _server(db, uuid.uuid4())
    user = uuid.uuid4()
    _member(db, server, user)
    assert permissions.effective(db, server, user) == permissions.NONE


def test_permissions_are_the_or_of_every_role(db: Session):
    server = _server(db, uuid.uuid4())
    user = uuid.uuid4()
    member = _member(db, server, user)
    _assign(db, member, _role(db, server, "Reader", permissions.VIEW_CHANNEL))
    _assign(db, member, _role(db, server, "Writer", permissions.SEND_MESSAGES))

    got = permissions.effective(db, server, user)
    assert got == permissions.VIEW_CHANNEL | permissions.SEND_MESSAGES


def test_a_role_with_administrator_grants_everything(db: Session):
    # effective() expands it so the bitmask that travels on the bus already
    # tells the whole truth and `chat` does not need to know this rule.
    server = _server(db, uuid.uuid4())
    user = uuid.uuid4()
    member = _member(db, server, user)
    _assign(db, member, _role(db, server, "Admin", permissions.ADMINISTRATOR))

    assert permissions.effective(db, server, user) == permissions.ALL


def test_member_has_combines_effective_and_has(db: Session):
    server = _server(db, uuid.uuid4())
    user = uuid.uuid4()
    member = _member(db, server, user)
    _assign(db, member, _role(db, server, "Writer", permissions.SEND_MESSAGES))

    assert permissions.member_has(db, server, user, permissions.SEND_MESSAGES)
    assert not permissions.member_has(db, server, user, permissions.BAN_MEMBERS)


# --- effective_if_role_changes(): the CA2 simulation ---


def test_simulating_a_change_on_a_role_the_user_holds(db: Session):
    server = _server(db, uuid.uuid4())
    user = uuid.uuid4()
    member = _member(db, server, user)
    role = _role(db, server, "Admin", permissions.ADMINISTRATOR)
    _assign(db, member, role)

    # Dropping ADMINISTRATOR from their only role leaves them with just the bit
    # asked for: this is what makes the CA2 check refuse the edit.
    got = permissions.effective_if_role_changes(db, server, user, role.id, permissions.VIEW_CHANNEL)
    assert got == permissions.VIEW_CHANNEL


def test_simulating_a_change_on_a_role_the_user_does_not_hold(db: Session):
    server = _server(db, uuid.uuid4())
    user = uuid.uuid4()
    member = _member(db, server, user)
    _assign(db, member, _role(db, server, "Mine", permissions.SEND_MESSAGES))
    other = _role(db, server, "Other", permissions.ADMINISTRATOR)

    got = permissions.effective_if_role_changes(db, server, user, other.id, permissions.NONE)
    assert got == permissions.SEND_MESSAGES, "editing someone else's role changes nothing for them"


def test_simulating_a_change_for_the_owner_keeps_everything(db: Session):
    owner = uuid.uuid4()
    server = _server(db, owner)
    role = _role(db, server, "Admin", permissions.ADMINISTRATOR)

    got = permissions.effective_if_role_changes(db, server, owner, role.id, permissions.NONE)
    assert got == permissions.ALL


def test_simulating_a_change_for_a_non_member(db: Session):
    server = _server(db, uuid.uuid4())
    role = _role(db, server, "Admin", permissions.ADMINISTRATOR)

    got = permissions.effective_if_role_changes(db, server, uuid.uuid4(), role.id, permissions.ALL)
    assert got == permissions.NONE, "a role grants nothing to someone who is not a member"


# --- Hierarchy ---


def test_a_higher_role_can_act_on_a_lower_one(db: Session):
    server = _server(db, uuid.uuid4())
    actor, target = uuid.uuid4(), uuid.uuid4()
    actor_member, target_member = _member(db, server, actor), _member(db, server, target)
    _assign(db, actor_member, _role(db, server, "Mod", permissions.KICK_MEMBERS, position=5))
    _assign(db, target_member, _role(db, server, "Member", permissions.NONE, position=1))

    assert permissions.can_act_on(db, server, actor, target)


def test_the_same_position_is_not_enough(db: Session):
    # Otherwise two members of the same role could kick each other.
    server = _server(db, uuid.uuid4())
    actor, target = uuid.uuid4(), uuid.uuid4()
    role = _role(db, server, "Mod", permissions.KICK_MEMBERS, position=3)
    _assign(db, _member(db, server, actor), role)
    _assign(db, _member(db, server, target), role)

    assert not permissions.can_act_on(db, server, actor, target)


def test_a_lower_role_cannot_act_on_a_higher_one(db: Session):
    server = _server(db, uuid.uuid4())
    actor, target = uuid.uuid4(), uuid.uuid4()
    _assign(db, _member(db, server, actor), _role(db, server, "Low", permissions.NONE, position=1))
    _assign(
        db, _member(db, server, target), _role(db, server, "High", permissions.NONE, position=9)
    )

    assert not permissions.can_act_on(db, server, actor, target)


def test_the_owner_can_act_on_anyone(db: Session):
    server = _server(db, uuid.uuid4())
    target = uuid.uuid4()
    _assign(
        db, _member(db, server, target), _role(db, server, "High", permissions.NONE, position=99)
    )

    assert permissions.can_act_on(db, server, server.owner_id, target)


def test_nobody_can_act_on_the_owner(db: Session):
    # Not even an administrator: it is the only guarantee that a server is
    # never left without an owner.
    server = _server(db, uuid.uuid4())
    actor = uuid.uuid4()
    _assign(
        db,
        _member(db, server, actor),
        _role(db, server, "Admin", permissions.ADMINISTRATOR, position=50),
    )

    assert not permissions.can_act_on(db, server, actor, server.owner_id)


def test_highest_position_of_a_member_without_roles(db: Session):
    server = _server(db, uuid.uuid4())
    user = uuid.uuid4()
    _member(db, server, user)
    # Below 0, which is the lowest position create_role assigns.
    assert permissions.highest_position(db, server, user) == -1


def test_highest_position_of_a_non_member(db: Session):
    # Happens when moderating someone who already left: they rank below
    # everyone, so the action is allowed rather than crashing.
    server = _server(db, uuid.uuid4())
    assert permissions.highest_position(db, server, uuid.uuid4()) == -1


def test_highest_position_takes_the_top_role(db: Session):
    server = _server(db, uuid.uuid4())
    user = uuid.uuid4()
    member = _member(db, server, user)
    _assign(db, member, _role(db, server, "Low", permissions.NONE, position=2))
    _assign(db, member, _role(db, server, "High", permissions.NONE, position=7))

    assert permissions.highest_position(db, server, user) == 7
