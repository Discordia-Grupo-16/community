import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import models, permissions


@pytest.fixture
def published(monkeypatch):
    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        "app.routers.roles.publish",
        lambda event_type, data, correlation_id="": events.append((event_type, data)),
    )
    monkeypatch.setattr("app.routers.servers.publish", lambda *a, **k: None)
    return events


def _create_server(client: TestClient, headers: dict) -> str:
    res = client.post("/servers/", data={"name": "Test Server"}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


def _create_role(client: TestClient, headers: dict, server_id: str, name: str) -> str:
    """Crea un rol. **El orden importa:** un rol nuevo nace abajo de la
    jerarquía, así que el primero que se crea queda por encima de los que
    vienen después (ver `_make_room_at_the_bottom` en el router).
    """
    res = client.post(f"/servers/{server_id}/roles/", data={"name": name}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


def _join(db: Session, server_id: str, user_id: uuid.UUID, role_id: str | None = None):
    """Deja al usuario como miembro del servidor, con el rol si se pasa uno.

    Reutiliza la membresía si ya existe: el owner queda como miembro al crear
    el servidor, así que insertarla de nuevo viola la constraint.
    """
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


def _grant(db: Session, role_id: str, perms: int):
    role = db.query(models.Role).filter(models.Role.id == uuid.UUID(role_id)).first()
    role.permissions = perms
    db.flush()


# --- CA 1: successful edit ---


def test_the_owner_can_set_the_permissions_of_a_role(
    client: TestClient, auth_headers: dict, published: list
):
    server_id = _create_server(client, auth_headers)
    role_id = _create_role(client, auth_headers, server_id, "Writer")

    res = client.patch(
        f"/servers/{server_id}/roles/{role_id}",
        json={"permissions": ["VIEW_CHANNEL", "SEND_MESSAGES"]},
        headers=auth_headers,
    )

    assert res.status_code == 200
    body = res.json()["data"]
    assert body["permissions"] == permissions.VIEW_CHANNEL | permissions.SEND_MESSAGES
    assert sorted(body["permission_names"]) == ["SEND_MESSAGES", "VIEW_CHANNEL"]


def test_editing_a_role_announces_every_member_that_holds_it(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    # CA1 says the change applies "immediately to every member that has the
    # role", and that is what the event carries.
    server_id = _create_server(client, auth_headers)
    role_id = _create_role(client, auth_headers, server_id, "Writer")
    holders = [uuid.uuid4() for _ in range(2)]
    for user in holders:
        _join(db, server_id, user, role_id)

    published.clear()
    client.patch(
        f"/servers/{server_id}/roles/{role_id}",
        json={"permissions": ["SEND_MESSAGES"]},
        headers=auth_headers,
    )

    assert len(published) == 1, "one event per change, not one per member"
    _, data = published[0]
    assert {m["userId"] for m in data["members"]} == {str(u) for u in holders}
    assert {m["permissions"] for m in data["members"]} == {permissions.SEND_MESSAGES}


def test_a_role_nobody_holds_announces_nothing(
    client: TestClient, auth_headers: dict, published: list
):
    server_id = _create_server(client, auth_headers)
    role_id = _create_role(client, auth_headers, server_id, "Unused")

    published.clear()
    client.patch(
        f"/servers/{server_id}/roles/{role_id}",
        json={"permissions": ["SEND_MESSAGES"]},
        headers=auth_headers,
    )

    assert published == [], "nobody was affected, so there is nothing to announce"


def test_permissions_can_be_cleared(client: TestClient, auth_headers: dict, published: list):
    server_id = _create_server(client, auth_headers)
    role_id = _create_role(client, auth_headers, server_id, "Writer")
    client.patch(
        f"/servers/{server_id}/roles/{role_id}",
        json={"permissions": ["SEND_MESSAGES"]},
        headers=auth_headers,
    )

    res = client.patch(
        f"/servers/{server_id}/roles/{role_id}", json={"permissions": []}, headers=auth_headers
    )

    assert res.status_code == 200
    assert res.json()["data"]["permissions"] == permissions.NONE


def test_an_unknown_permission_is_rejected(client: TestClient, auth_headers: dict, published: list):
    server_id = _create_server(client, auth_headers)
    role_id = _create_role(client, auth_headers, server_id, "Writer")

    res = client.patch(
        f"/servers/{server_id}/roles/{role_id}",
        json={"permissions": ["SEND_MESSAGES", "FLY"]},
        headers=auth_headers,
    )

    assert res.status_code == 422


# --- CA 2: cannot remove your own administration ---


def test_an_admin_cannot_drop_administrator_from_their_own_role(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    # El rol con ADMINISTRATOR va abajo y el editor tiene además uno más alto
    # que no lo concede: así la jerarquía deja pasar la edición y lo que corta
    # es el CA2. Editar el rol más alto de uno mismo ya lo impide la jerarquía.
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _create_server(client, owner)
    higher = _create_role(client, owner, server_id, "Manager")
    role_id = _create_role(client, owner, server_id, "Admin")
    _grant(db, role_id, permissions.ADMINISTRATOR)
    _grant(db, higher, permissions.MANAGE_ROLES)
    admin = uuid.UUID(auth_headers["X-User-Id"])
    _join(db, server_id, admin, role_id)
    _join(db, server_id, admin, higher)

    res = client.patch(
        f"/servers/{server_id}/roles/{role_id}",
        json={"permissions": ["VIEW_CHANNEL"]},
        headers=auth_headers,
    )

    assert res.status_code == 409
    assert "administración" in res.json()["detail"]


def test_dropping_administrator_is_allowed_when_another_role_still_grants_it(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    # The rule exists so the server is never left unmanageable. With a second
    # admin role the user keeps it, so there is nothing to protect against.
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _create_server(client, owner)
    second = _create_role(client, owner, server_id, "Admin B")
    first = _create_role(client, owner, server_id, "Admin A")
    _grant(db, first, permissions.ADMINISTRATOR)
    _grant(db, second, permissions.ADMINISTRATOR)

    admin = uuid.UUID(auth_headers["X-User-Id"])
    member = _join(db, server_id, admin, first)
    db.add(models.MemberRole(member_id=member.id, role_id=uuid.UUID(second)))
    db.flush()

    res = client.patch(
        f"/servers/{server_id}/roles/{first}",
        json={"permissions": ["VIEW_CHANNEL"]},
        headers=auth_headers,
    )

    assert res.status_code == 200


def test_an_admin_can_drop_administrator_from_a_role_they_do_not_hold(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _create_server(client, owner)
    mine = _create_role(client, owner, server_id, "Admin")
    other = _create_role(client, owner, server_id, "Other Admin")
    _grant(db, mine, permissions.ADMINISTRATOR)
    _grant(db, other, permissions.ADMINISTRATOR)
    _join(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), mine)

    res = client.patch(
        f"/servers/{server_id}/roles/{other}",
        json={"permissions": ["VIEW_CHANNEL"]},
        headers=auth_headers,
    )

    assert res.status_code == 200


def test_the_owner_is_never_blocked_by_the_rule(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    # The owner holds every permission without any role, so they can never
    # leave themselves unable to administer.
    server_id = _create_server(client, auth_headers)
    role_id = _create_role(client, auth_headers, server_id, "Admin")
    _grant(db, role_id, permissions.ADMINISTRATOR)
    _join(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), role_id)

    res = client.patch(
        f"/servers/{server_id}/roles/{role_id}",
        json={"permissions": ["VIEW_CHANNEL"]},
        headers=auth_headers,
    )

    assert res.status_code == 200


# --- CA 3: without permission ---


def test_a_member_without_manage_roles_cannot_edit(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _create_server(client, owner)
    role_id = _create_role(client, owner, server_id, "Writer")
    _join(db, server_id, uuid.UUID(auth_headers["X-User-Id"]))

    res = client.patch(
        f"/servers/{server_id}/roles/{role_id}",
        json={"permissions": ["SEND_MESSAGES"]},
        headers=auth_headers,
    )

    assert res.status_code == 403


def test_a_stranger_cannot_edit(client: TestClient, auth_headers: dict, published: list):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _create_server(client, owner)
    role_id = _create_role(client, owner, server_id, "Writer")

    res = client.patch(
        f"/servers/{server_id}/roles/{role_id}",
        json={"permissions": ["SEND_MESSAGES"]},
        headers=auth_headers,
    )

    # Determinista: MANAGE_ROLES se chequea antes de resolver el rol, así que
    # un extraño ve 403 y no 404.
    assert res.status_code == 403


def test_manage_roles_is_enough_without_being_the_owner(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _create_server(client, owner)
    manager = _create_role(client, owner, server_id, "Manager")
    target = _create_role(client, owner, server_id, "Writer")
    _grant(db, manager, permissions.MANAGE_ROLES)
    _join(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), manager)

    res = client.patch(
        f"/servers/{server_id}/roles/{target}",
        json={"permissions": ["SEND_MESSAGES"]},
        headers=auth_headers,
    )

    assert res.status_code == 200


def test_manage_roles_cannot_edit_a_role_above_their_own(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _create_server(client, owner)
    manager = _create_role(client, owner, server_id, "Manager")
    higher = _create_role(client, owner, server_id, "Admin")
    _grant(db, manager, permissions.MANAGE_ROLES)
    _join(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), manager)

    res = client.patch(
        f"/servers/{server_id}/roles/{higher}",
        json={"permissions": ["ADMINISTRATOR"]},
        headers=auth_headers,
    )

    assert res.status_code == 403


def test_manage_roles_cannot_escalate_by_editing_their_own_role(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    # El agujero que esta regla cierra: con MANAGE_ROLES y sin jerarquía,
    # editarse el propio rol para agregarse ADMINISTRATOR es una escalada en un
    # solo request.
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _create_server(client, owner)
    manager = _create_role(client, owner, server_id, "Manager")
    _grant(db, manager, permissions.MANAGE_ROLES)
    _join(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), manager)

    res = client.patch(
        f"/servers/{server_id}/roles/{manager}",
        json={"permissions": ["MANAGE_ROLES", "ADMINISTRATOR"]},
        headers=auth_headers,
    )

    assert res.status_code == 403
    role = db.query(models.Role).filter(models.Role.id == uuid.UUID(manager)).first()
    assert not permissions.has(role.permissions, permissions.ADMINISTRATOR)


# --- Not found ---


def test_editing_a_role_of_another_server_is_not_found(
    client: TestClient, auth_headers: dict, published: list
):
    mine = _create_server(client, auth_headers)
    other = _create_server(client, auth_headers)
    role_id = _create_role(client, auth_headers, other, "Writer")

    res = client.patch(
        f"/servers/{mine}/roles/{role_id}",
        json={"permissions": ["SEND_MESSAGES"]},
        headers=auth_headers,
    )

    assert res.status_code == 404


# --- Conceder ADMINISTRATOR sin tenerlo (review de community#16) ---


def test_manage_roles_cannot_grant_administrator_without_having_it(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    # La jerarquía impide escalarse a uno mismo, pero no impedía fabricar un
    # administrador: editar un rol de menor posición para darle ADMINISTRATOR y
    # asignárselo a alguien por debajo.
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _create_server(client, owner)
    manager = _create_role(client, owner, server_id, "Manager")
    target = _create_role(client, owner, server_id, "Writer")
    _grant(db, manager, permissions.MANAGE_ROLES)
    _join(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), manager)

    res = client.patch(
        f"/servers/{server_id}/roles/{target}",
        json={"permissions": ["ADMINISTRATOR"]},
        headers=auth_headers,
    )

    assert res.status_code == 403
    assert "ADMINISTRATOR" in res.json()["detail"]
    role = db.query(models.Role).filter(models.Role.id == uuid.UUID(target)).first()
    assert not permissions.has(role.permissions, permissions.ADMINISTRATOR)


def test_an_admin_can_grant_administrator(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _create_server(client, owner)
    admin = _create_role(client, owner, server_id, "Admin")
    target = _create_role(client, owner, server_id, "Writer")
    _grant(db, admin, permissions.ADMINISTRATOR)
    _join(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), admin)

    res = client.patch(
        f"/servers/{server_id}/roles/{target}",
        json={"permissions": ["ADMINISTRATOR"]},
        headers=auth_headers,
    )

    assert res.status_code == 200


def test_the_owner_can_grant_administrator(client: TestClient, auth_headers: dict, published: list):
    # El owner tiene todos los bits sin depender de ningún rol, así que la
    # regla no lo toca.
    server_id = _create_server(client, auth_headers)
    target = _create_role(client, auth_headers, server_id, "Writer")

    res = client.patch(
        f"/servers/{server_id}/roles/{target}",
        json={"permissions": ["ADMINISTRATOR"]},
        headers=auth_headers,
    )

    assert res.status_code == 200


def test_editing_a_role_that_already_has_administrator_is_not_blocked(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    # La regla mira los bits que se *agregan*: editar otra cosa de un rol que
    # ya tenía ADMINISTRATOR no es conceder nada nuevo.
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _create_server(client, owner)
    manager = _create_role(client, owner, server_id, "Manager")
    target = _create_role(client, owner, server_id, "Writer")
    _grant(db, target, permissions.ADMINISTRATOR)
    _grant(db, manager, permissions.MANAGE_ROLES)
    _join(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), manager)

    res = client.patch(
        f"/servers/{server_id}/roles/{target}",
        json={"permissions": ["ADMINISTRATOR", "VIEW_CHANNEL"]},
        headers=auth_headers,
    )

    assert res.status_code == 200


def test_manage_roles_can_still_grant_a_permission_it_does_not_have(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    # ADMINISTRATOR es el único bit con la regla: un administrador de roles
    # cuyo rol no incluye SEND_MESSAGES tiene que poder dárselo a otros.
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _create_server(client, owner)
    manager = _create_role(client, owner, server_id, "Manager")
    target = _create_role(client, owner, server_id, "Writer")
    _grant(db, manager, permissions.MANAGE_ROLES)
    _join(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), manager)

    res = client.patch(
        f"/servers/{server_id}/roles/{target}",
        json={"permissions": ["SEND_MESSAGES"]},
        headers=auth_headers,
    )

    assert res.status_code == 200


def test_a_manager_can_edit_a_role_created_after_its_own(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    # El agujero que cierra `_make_room_at_the_bottom`: cuando la posición era
    # la cantidad de roles, cada rol nuevo nacía por encima de todos los
    # anteriores, así que un rol con MANAGE_ROLES no podía editar uno más débil
    # creado después. Sin endpoint para reordenar (SCRUM-65), el orden de
    # creación decidía quién manda para siempre.
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _create_server(client, owner)
    manager = _create_role(client, owner, server_id, "Manager")
    _grant(db, manager, permissions.MANAGE_ROLES)
    _join(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), manager)
    later = _create_role(client, owner, server_id, "Writer")

    res = client.patch(
        f"/servers/{server_id}/roles/{later}",
        json={"permissions": ["SEND_MESSAGES"]},
        headers=auth_headers,
    )

    assert res.status_code == 200, "un rol creado después nace abajo, no arriba"
