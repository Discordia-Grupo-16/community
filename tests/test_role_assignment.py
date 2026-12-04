import uuid

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models, permissions
from app.main import app
from tests.conftest import engine


def _server(client: TestClient, headers: dict) -> str:
    res = client.post("/servers/", data={"name": "Test Server"}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


def _role(client: TestClient, headers: dict, server_id: str, name: str) -> str:
    res = client.post(f"/servers/{server_id}/roles/", data={"name": name}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


def _member(db: Session, server_id: str, user_id: uuid.UUID):
    existing = (
        db.query(models.ServerMember)
        .filter(
            models.ServerMember.server_id == uuid.UUID(server_id),
            models.ServerMember.user_id == user_id,
        )
        .first()
    )
    if existing:
        return existing
    member = models.ServerMember(server_id=uuid.UUID(server_id), user_id=user_id)
    db.add(member)
    db.flush()
    return member


def _configure(db: Session, role_id: str, perms: int, position: int | None = None):
    role = db.query(models.Role).filter(models.Role.id == uuid.UUID(role_id)).first()
    role.permissions = perms
    if position is not None:
        role.position = position
    db.flush()


def _give(db: Session, server_id: str, user_id: uuid.UUID, role_id: str):
    member = _member(db, server_id, user_id)
    db.add(models.MemberRole(member_id=member.id, role_id=uuid.UUID(role_id)))
    db.flush()


def _url(server_id: str, role_id: str, user_id) -> str:
    return f"/servers/{server_id}/roles/{role_id}/members/{user_id}"


def _assignments(db: Session, server_id: str, user_id: uuid.UUID, role_id: str) -> int:
    """Cuenta esta asignación puntual, no las filas de la tabla.

    Los endpoints hacen commit, así que el rollback del conftest no limpia
    entre tests y un contador global arrastra lo que dejaron los anteriores.
    """
    member = _member(db, server_id, user_id)
    return (
        db.query(models.MemberRole)
        .filter(
            models.MemberRole.member_id == member.id,
            models.MemberRole.role_id == uuid.UUID(role_id),
        )
        .count()
    )


# --- CA 1: assigning a role ---


def test_the_owner_can_assign_a_role(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    server_id = _server(client, auth_headers)
    role_id = _role(client, auth_headers, server_id, "Writer")
    _configure(db, role_id, permissions.SEND_MESSAGES)
    target = uuid.uuid4()
    _member(db, server_id, target)

    res = client.put(_url(server_id, role_id, target), headers=auth_headers)

    assert res.status_code == 204
    assert _assignments(db, server_id, target, role_id) == 1


def test_assigning_announces_the_new_permissions(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    server_id = _server(client, auth_headers)
    role_id = _role(client, auth_headers, server_id, "Writer")
    _configure(db, role_id, permissions.SEND_MESSAGES)
    target = uuid.uuid4()
    _member(db, server_id, target)

    published.clear()
    client.put(_url(server_id, role_id, target), headers=auth_headers)

    assert len(published) == 1
    _, data = published[0]
    assert data["members"] == [
        {"userId": str(target), "permissions": permissions.SEND_MESSAGES, "roleIds": [role_id]}
    ]


def test_assigning_twice_is_harmless(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    # The front can retry without thinking: repeating an assignment is not a
    # client error.
    server_id = _server(client, auth_headers)
    role_id = _role(client, auth_headers, server_id, "Writer")
    target = uuid.uuid4()
    _member(db, server_id, target)

    first = client.put(_url(server_id, role_id, target), headers=auth_headers)
    second = client.put(_url(server_id, role_id, target), headers=auth_headers)

    assert (first.status_code, second.status_code) == (204, 204)
    assert _assignments(db, server_id, target, role_id) == 1


def test_two_roles_add_up(client: TestClient, auth_headers: dict, published: list, db: Session):
    server_id = _server(client, auth_headers)
    reader = _role(client, auth_headers, server_id, "Reader")
    writer = _role(client, auth_headers, server_id, "Writer")
    _configure(db, reader, permissions.VIEW_CHANNEL)
    _configure(db, writer, permissions.SEND_MESSAGES)
    target = uuid.uuid4()
    _member(db, server_id, target)

    client.put(_url(server_id, reader, target), headers=auth_headers)
    published.clear()
    client.put(_url(server_id, writer, target), headers=auth_headers)

    _, data = published[0]
    assert data["members"][0]["permissions"] == (
        permissions.VIEW_CHANNEL | permissions.SEND_MESSAGES
    )


# --- CA 2: removing a role ---


def test_removing_a_role_keeps_what_another_one_grants(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    # This is CA2 verbatim: losing a role must not take away what a different
    # role still gives.
    server_id = _server(client, auth_headers)
    reader = _role(client, auth_headers, server_id, "Reader")
    writer = _role(client, auth_headers, server_id, "Writer")
    _configure(db, reader, permissions.VIEW_CHANNEL)
    _configure(db, writer, permissions.VIEW_CHANNEL | permissions.SEND_MESSAGES)
    target = uuid.uuid4()
    _give(db, server_id, target, reader)
    _give(db, server_id, target, writer)

    published.clear()
    res = client.delete(_url(server_id, writer, target), headers=auth_headers)

    assert res.status_code == 204
    _, data = published[0]
    assert data["members"][0]["permissions"] == permissions.VIEW_CHANNEL


def test_removing_the_last_role_leaves_nothing(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    server_id = _server(client, auth_headers)
    role_id = _role(client, auth_headers, server_id, "Writer")
    _configure(db, role_id, permissions.SEND_MESSAGES)
    target = uuid.uuid4()
    _give(db, server_id, target, role_id)

    published.clear()
    client.delete(_url(server_id, role_id, target), headers=auth_headers)

    _, data = published[0]
    assert data["members"][0]["permissions"] == permissions.NONE


def test_removing_a_role_the_member_does_not_have_is_harmless(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    server_id = _server(client, auth_headers)
    role_id = _role(client, auth_headers, server_id, "Writer")
    target = uuid.uuid4()
    _member(db, server_id, target)

    published.clear()
    res = client.delete(_url(server_id, role_id, target), headers=auth_headers)

    assert res.status_code == 204
    assert published == [], "nothing changed, so there is nothing to announce"


# --- CA 3: without permission ---


def test_a_plain_member_cannot_assign(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    role_id = _role(client, owner, server_id, "Writer")
    _member(db, server_id, uuid.UUID(auth_headers["X-User-Id"]))
    target = uuid.uuid4()
    _member(db, server_id, target)

    res = client.put(_url(server_id, role_id, target), headers=auth_headers)

    assert res.status_code == 403


def test_manage_roles_is_enough_without_being_the_owner(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    manager = _role(client, owner, server_id, "Manager")
    writer = _role(client, owner, server_id, "Writer")
    _configure(db, manager, permissions.MANAGE_ROLES, position=5)
    _configure(db, writer, permissions.SEND_MESSAGES, position=1)
    _give(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), manager)
    target = uuid.uuid4()
    _member(db, server_id, target)

    res = client.put(_url(server_id, writer, target), headers=auth_headers)

    assert res.status_code == 204


# --- Hierarchy: no escalating on your own ---


def test_cannot_assign_a_role_above_your_own(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    # Without this, anyone holding MANAGE_ROLES would just hand themselves
    # ADMINISTRATOR. The acceptance criteria do not spell it out; the hierarchy
    # rule of the ADR-0011 does.
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    manager = _role(client, owner, server_id, "Manager")
    boss = _role(client, owner, server_id, "Admin")
    _configure(db, manager, permissions.MANAGE_ROLES, position=2)
    _configure(db, boss, permissions.ADMINISTRATOR, position=9)
    me = uuid.UUID(auth_headers["X-User-Id"])
    _give(db, server_id, me, manager)

    res = client.put(_url(server_id, boss, me), headers=auth_headers)

    assert res.status_code == 403


def test_cannot_touch_the_roles_of_someone_above_you(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    manager = _role(client, owner, server_id, "Manager")
    boss = _role(client, owner, server_id, "Boss")
    writer = _role(client, owner, server_id, "Writer")
    _configure(db, manager, permissions.MANAGE_ROLES, position=5)
    _configure(db, boss, permissions.NONE, position=9)
    _configure(db, writer, permissions.SEND_MESSAGES, position=1)
    _give(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), manager)
    target = uuid.uuid4()
    _give(db, server_id, target, boss)

    res = client.put(_url(server_id, writer, target), headers=auth_headers)

    assert res.status_code == 403


def test_nobody_can_touch_the_owner_roles(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    owner_id = uuid.uuid4()
    owner = {"X-User-Id": str(owner_id)}
    server_id = _server(client, owner)
    admin = _role(client, owner, server_id, "Admin")
    writer = _role(client, owner, server_id, "Writer")
    _configure(db, admin, permissions.ADMINISTRATOR, position=9)
    _configure(db, writer, permissions.SEND_MESSAGES, position=1)
    _give(db, server_id, uuid.UUID(auth_headers["X-User-Id"]), admin)

    res = client.put(_url(server_id, writer, owner_id), headers=auth_headers)

    assert res.status_code == 403


# --- Carreras con el commit ---
#
# Un test sincrónico no puede tener dos requests en vuelo, así que se fuerza el
# IntegrityError que la base devolvería al commitear. Lo que pase "mientras
# tanto" (el rol eliminado, el miembro que se fue) se hace por otra conexión,
# como lo haría la otra request. El miembro se commitea antes: el rollback del
# endpoint deshace lo que la sesión del test todavía no commiteó.


def _as_the_api_answers() -> TestClient:
    # Con las mismas dependencias que `client`, pero un error sin atrapar llega
    # como el 500 que vería el front en vez de cortar el test.
    return TestClient(app, raise_server_exceptions=False)


def _fail_commit_after(monkeypatch, meanwhile=None):
    def failing_commit(self):
        if meanwhile:
            with engine.begin() as other:
                meanwhile(other)
        raise IntegrityError("insert into member_roles", None, Exception("violates constraint"))

    monkeypatch.setattr(Session, "commit", failing_commit)


def test_assigning_a_role_deleted_meanwhile_says_it_no_longer_exists(
    client: TestClient, auth_headers: dict, published: list, db: Session, monkeypatch
):
    # Eliminar el rol bloquea su fila; el INSERT de la asignación espera ese
    # lock y, cuando la eliminación commitea, falla la clave foránea. Tiene que
    # ser el mismo 404 que cualquier rol que ya no existe, para que el front
    # relea las listas.
    server_id = _server(client, auth_headers)
    role_id = _role(client, auth_headers, server_id, "Writer")
    target = uuid.uuid4()
    _member(db, server_id, target)
    db.commit()
    published.clear()

    _fail_commit_after(
        monkeypatch,
        lambda other: other.execute(text("DELETE FROM roles WHERE id = :id"), {"id": role_id}),
    )
    res = _as_the_api_answers().put(_url(server_id, role_id, target), headers=auth_headers)

    assert res.status_code == 404
    assert res.json()["detail"] == "Ese rol ya no existe"
    assert published == []


def test_assigning_to_a_member_who_left_meanwhile_says_they_are_not_a_member(
    client: TestClient, auth_headers: dict, published: list, db: Session, monkeypatch
):
    server_id = _server(client, auth_headers)
    role_id = _role(client, auth_headers, server_id, "Writer")
    target = uuid.uuid4()
    member = _member(db, server_id, target)
    db.commit()
    published.clear()

    _fail_commit_after(
        monkeypatch,
        lambda other: other.execute(
            text("DELETE FROM server_members WHERE id = :id"), {"id": member.id}
        ),
    )
    res = _as_the_api_answers().put(_url(server_id, role_id, target), headers=auth_headers)

    assert res.status_code == 404
    assert res.json()["detail"] == "El usuario no es miembro de este servidor"
    assert published == []


def test_two_simultaneous_assignments_keep_the_promised_idempotency(
    client: TestClient, auth_headers: dict, published: list, db: Session, monkeypatch
):
    # Las dos requests pasan el chequeo de "ya lo tiene" y la segunda choca con
    # la constraint (member_id, role_id). La que ganó ya asignó y ya anunció.
    server_id = _server(client, auth_headers)
    role_id = _role(client, auth_headers, server_id, "Writer")
    target = uuid.uuid4()
    _member(db, server_id, target)
    db.commit()
    published.clear()

    _fail_commit_after(monkeypatch)
    res = _as_the_api_answers().put(_url(server_id, role_id, target), headers=auth_headers)

    assert res.status_code == 204
    assert published == [], "la request que ganó ya anunció el evento"


# --- Not found ---


def test_assigning_to_someone_who_is_not_a_member(
    client: TestClient, auth_headers: dict, published: list
):
    server_id = _server(client, auth_headers)
    role_id = _role(client, auth_headers, server_id, "Writer")

    res = client.put(_url(server_id, role_id, uuid.uuid4()), headers=auth_headers)

    assert res.status_code == 404


def test_assigning_a_role_from_another_server(
    client: TestClient, auth_headers: dict, published: list, db: Session
):
    mine = _server(client, auth_headers)
    other = _server(client, auth_headers)
    foreign = _role(client, auth_headers, other, "Writer")
    target = uuid.uuid4()
    _member(db, mine, target)

    res = client.put(_url(mine, foreign, target), headers=auth_headers)

    assert res.status_code == 404


# --- El permiso antes que los 404 (review de community#16) ---


def test_assigning_without_manage_roles_hides_whether_the_role_exists(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    # Quien no tiene el permiso recibe 403 tanto si el rol existe como si no,
    # así no puede usar el código de respuesta para enumerar roles.
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    real_role = _role(client, owner, server_id, "Writer")
    stranger = uuid.uuid4()
    _member(db, server_id, stranger)
    headers = {"X-User-Id": str(stranger)}

    existing = client.put(
        f"/servers/{server_id}/roles/{real_role}/members/{stranger}", headers=headers
    )
    made_up = client.put(
        f"/servers/{server_id}/roles/{uuid.uuid4()}/members/{stranger}", headers=headers
    )

    assert existing.status_code == 403
    assert made_up.status_code == 403


def test_removing_without_manage_roles_hides_whether_the_member_exists(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    role_id = _role(client, owner, server_id, "Writer")
    stranger = uuid.uuid4()
    _member(db, server_id, stranger)
    headers = {"X-User-Id": str(stranger)}

    a_member = client.delete(
        f"/servers/{server_id}/roles/{role_id}/members/{stranger}", headers=headers
    )
    not_a_member = client.delete(
        f"/servers/{server_id}/roles/{role_id}/members/{uuid.uuid4()}", headers=headers
    )

    assert a_member.status_code == 403
    assert not_a_member.status_code == 403
