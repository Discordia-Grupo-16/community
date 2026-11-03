import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models, moderation, permissions
from app.routers import bans

OWNER = uuid.UUID("550e8400-e29b-41d4-a716-446655440000")


@pytest.fixture
def published(monkeypatch):
    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        "app.moderation.publish",
        lambda event_type, data, correlation_id="": events.append((event_type, data)),
    )
    for router in ("servers", "roles", "invitations"):
        monkeypatch.setattr(f"app.routers.{router}.publish", lambda *a, **k: None)
    return events


def _server(client: TestClient, headers: dict) -> str:
    res = client.post("/servers/", data={"name": "Test Server"}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


def _role(client: TestClient, headers: dict, server_id: str, name: str) -> str:
    """Crea un rol. **El orden importa:** un rol nuevo nace abajo de la
    jerarquía, así que el primero que se crea queda por encima de los que
    vienen después (ver `docs/adr/0001-posicion-de-los-roles-nuevos.md`).
    """
    res = client.post(f"/servers/{server_id}/roles/", data={"name": name}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


def _grant(db: Session, role_id: str, perms: int):
    role = db.query(models.Role).filter(models.Role.id == uuid.UUID(role_id)).first()
    role.permissions = perms
    db.flush()


def _join(db: Session, server_id: str, user_id: uuid.UUID, role_id: str | None = None):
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


def _ban(client: TestClient, headers: dict, server_id: str, user_id):
    return client.put(f"/servers/{server_id}/bans/{user_id}", headers=headers)


def _is_member(db: Session, server_id: str, user_id: uuid.UUID) -> bool:
    return (
        db.query(models.ServerMember)
        .filter(
            models.ServerMember.server_id == uuid.UUID(server_id),
            models.ServerMember.user_id == user_id,
        )
        .first()
        is not None
    )


# --- CA1: baneo exitoso ---


def test_the_banned_member_loses_access(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)

    res = _ban(client, auth_headers, server_id, target)

    assert res.status_code == 204
    assert not _is_member(db, server_id, target)


def test_banning_publishes_member_left_with_the_reason(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    # Reutiliza el evento que `chat` ya consume para cortar el acceso, en vez
    # de publicar uno nuevo (D3 del plan del sprint).
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)

    _ban(client, auth_headers, server_id, target)

    assert published == [
        (
            moderation.MEMBER_LEFT_EVENT,
            {
                "serverId": server_id,
                "userId": str(target),
                "reason": moderation.REASON_BANNED,
            },
        )
    ]


def test_the_banned_member_cannot_come_back_with_an_invitation(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    # La segunda mitad del CA1. El chequeo ya existía contra esta tabla; lo que
    # faltaba era algo que escribiera en ella.
    server_id = _server(client, auth_headers)
    invite = client.post(f"/servers/{server_id}/invitations/", headers=auth_headers)
    code = invite.json()["data"]["code"]
    target = uuid.uuid4()
    _join(db, server_id, target)
    _ban(client, auth_headers, server_id, target)

    res = client.post(f"/invites/{code}/accept", headers={"X-User-Id": str(target)})

    assert res.status_code == 403


def test_banning_takes_the_roles_away_too(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    # Las asignaciones cuelgan de la membresía, así que se van con ella. Si
    # quedaran, un reingreso traería los roles viejos.
    server_id = _server(client, auth_headers)
    role_id = _role(client, auth_headers, server_id, "Moderador")
    target = uuid.uuid4()
    _join(db, server_id, target, role_id)

    _ban(client, auth_headers, server_id, target)

    assert (
        db.query(models.MemberRole).filter(models.MemberRole.role_id == uuid.UUID(role_id)).count()
        == 0
    )


def test_banning_records_who_did_it_and_why(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)

    client.put(
        f"/servers/{server_id}/bans/{target}",
        data={"reason": "spam"},
        headers=auth_headers,
    )

    ban = db.query(models.BannedMember).filter(models.BannedMember.user_id == target).first()
    assert ban.banned_by == OWNER
    assert ban.reason == "spam"


def test_the_reason_is_optional(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)

    _ban(client, auth_headers, server_id, target)

    ban = db.query(models.BannedMember).filter(models.BannedMember.user_id == target).first()
    assert ban.reason is None


def test_banning_twice_leaves_the_same_state(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)

    first = _ban(client, auth_headers, server_id, target)
    published.clear()
    second = _ban(client, auth_headers, server_id, target)

    assert first.status_code == 204
    assert second.status_code == 204
    assert (
        db.query(models.BannedMember)
        .filter(
            models.BannedMember.server_id == uuid.UUID(server_id),
            models.BannedMember.user_id == target,
        )
        .count()
        == 1
    )
    assert published == [], "el segundo no vuelve a anunciar nada"


def test_a_reason_longer_than_the_limit_is_refused(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    # La columna es `Text`: sin este tope, una llamada directa a la API guarda
    # cualquier largo. El corte del front es una comodidad, no una validación.
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)

    res = client.put(
        f"/servers/{server_id}/bans/{target}",
        data={"reason": "x" * (bans.MAX_REASON_LENGTH + 1)},
        headers=auth_headers,
    )

    assert res.status_code == 422
    assert _is_member(db, server_id, target), "no se banea a nadie con un motivo inválido"


def test_a_reason_exactly_at_the_limit_is_accepted(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)

    res = client.put(
        f"/servers/{server_id}/bans/{target}",
        data={"reason": "x" * bans.MAX_REASON_LENGTH},
        headers=auth_headers,
    )

    assert res.status_code == 204


def test_the_reason_is_measured_after_trimming(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    # Si se midiera antes del strip, un motivo válido rodeado de espacios se
    # rechazaría.
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)

    res = client.put(
        f"/servers/{server_id}/bans/{target}",
        data={"reason": "  " + "x" * bans.MAX_REASON_LENGTH + "  "},
        headers=auth_headers,
    )

    assert res.status_code == 204


def test_the_reason_is_validated_before_everything_else(
    client: TestClient, auth_headers: dict, published: list
):
    # Es validación de entrada pura, así que no depende del estado y puede ir
    # primera. Con un servidor inexistente igual contesta 422 y no 404.
    res = client.put(
        f"/servers/{uuid.uuid4()}/bans/{uuid.uuid4()}",
        data={"reason": "x" * (bans.MAX_REASON_LENGTH + 1)},
        headers=auth_headers,
    )

    assert res.status_code == 422


# --- CA2: jerarquía ---


def test_cannot_ban_a_member_with_an_equal_or_higher_role(
    client: TestClient, db: Session, published: list
):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    high = _role(client, owner, server_id, "Admin")
    low = _role(client, owner, server_id, "Mod")
    _grant(db, low, permissions.BAN_MEMBERS)
    actor, target = uuid.uuid4(), uuid.uuid4()
    _join(db, server_id, actor, low)
    _join(db, server_id, target, high)

    res = _ban(client, {"X-User-Id": str(actor)}, server_id, target)

    assert res.status_code == 403
    assert _is_member(db, server_id, target)


def test_cannot_ban_someone_of_the_same_role(client: TestClient, db: Session, published: list):
    # Empatar no alcanza: si no, dos miembros del mismo rol se banean entre sí.
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    role_id = _role(client, owner, server_id, "Mod")
    _grant(db, role_id, permissions.BAN_MEMBERS)
    actor, target = uuid.uuid4(), uuid.uuid4()
    _join(db, server_id, actor, role_id)
    _join(db, server_id, target, role_id)

    res = _ban(client, {"X-User-Id": str(actor)}, server_id, target)

    assert res.status_code == 403


def test_the_owner_cannot_be_banned(client: TestClient, db: Session, published: list):
    # Es la única garantía de que un servidor no se queda sin dueño.
    owner_id = uuid.uuid4()
    owner = {"X-User-Id": str(owner_id)}
    server_id = _server(client, owner)
    role_id = _role(client, owner, server_id, "Admin")
    _grant(db, role_id, permissions.ADMINISTRATOR)
    actor = uuid.uuid4()
    _join(db, server_id, actor, role_id)

    res = _ban(client, {"X-User-Id": str(actor)}, server_id, owner_id)

    assert res.status_code == 403
    assert _is_member(db, server_id, owner_id)


def test_nobody_can_ban_themselves(client: TestClient, db: Session, published: list):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    role_id = _role(client, owner, server_id, "Mod")
    _grant(db, role_id, permissions.BAN_MEMBERS)
    actor = uuid.uuid4()
    _join(db, server_id, actor, role_id)

    res = _ban(client, {"X-User-Id": str(actor)}, server_id, actor)

    assert res.status_code == 403


def test_banning_someone_already_banned_still_needs_the_permission(
    client: TestClient, db: Session, published: list
):
    # Sin este chequeo el camino idempotente convierte al endpoint en un oráculo
    # de "¿está baneado tal usuario?": contestaría 204 a cualquiera que acierte
    # un baneado y 403 con cualquier otro.
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    target = uuid.uuid4()
    _join(db, server_id, target)
    _ban(client, owner, server_id, target)
    actor = uuid.uuid4()
    _join(db, server_id, actor)

    res = _ban(client, {"X-User-Id": str(actor)}, server_id, target)

    assert res.status_code == 403


def test_two_simultaneous_bans_keep_the_promised_idempotency(
    client: TestClient, auth_headers: dict, db: Session, published: list, monkeypatch
):
    # Dos requests a la vez pasan las dos el chequeo de "ya está baneado" con
    # None, y la segunda choca con la constraint `(server_id, user_id)` al
    # commitear. Un test sincrónico no puede tener las dos en vuelo, así que se
    # fuerza el error que la base devolvería; lo que se fija es que el endpoint
    # responda 204 y no 500, que es lo que el contrato promete.
    server_id = _server(client, auth_headers)
    target = uuid.uuid4()
    _join(db, server_id, target)

    def failing_commit(self):
        raise IntegrityError("duplicate key", None, Exception("ya existe"))

    monkeypatch.setattr(Session, "commit", failing_commit)
    published.clear()

    res = _ban(client, auth_headers, server_id, target)

    assert res.status_code == 204
    assert published == [], "la request que ganó ya anunció el evento"


# --- CA3: sin permisos ---


def test_a_member_without_ban_members_cannot_ban(client: TestClient, db: Session, published: list):
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    actor, target = uuid.uuid4(), uuid.uuid4()
    _join(db, server_id, actor)
    _join(db, server_id, target)

    res = _ban(client, {"X-User-Id": str(actor)}, server_id, target)

    assert res.status_code == 403
    assert _is_member(db, server_id, target)


def test_the_permission_is_checked_before_the_404s(
    client: TestClient, db: Session, published: list
):
    # Quien no tiene el permiso recibe 403 también cuando el blanco no es
    # miembro, que es el caso que daría 404 si el orden fuera el otro. Así el
    # código de respuesta no sirve para enumerar miembros.
    owner = {"X-User-Id": str(uuid.uuid4())}
    server_id = _server(client, owner)
    actor = uuid.uuid4()
    _join(db, server_id, actor)
    headers = {"X-User-Id": str(actor)}

    not_a_member = _ban(client, headers, server_id, uuid.uuid4())

    assert not_a_member.status_code == 403


def test_banning_someone_who_is_not_a_member_is_404(
    client: TestClient, auth_headers: dict, published: list
):
    server_id = _server(client, auth_headers)

    res = _ban(client, auth_headers, server_id, uuid.uuid4())

    assert res.status_code == 404


def test_a_server_that_does_not_exist_is_404(
    client: TestClient, auth_headers: dict, published: list
):
    res = _ban(client, auth_headers, str(uuid.uuid4()), uuid.uuid4())

    assert res.status_code == 404
