import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import models, permissions, reports

CREATED = reports.CREATED_EVENT


def _server(client: TestClient, headers: dict) -> str:
    res = client.post("/servers/", data={"name": "Test Server"}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


def _channel(client: TestClient, headers: dict, server_id: str) -> str:
    res = client.post(
        f"/servers/{server_id}/channels/",
        data={"name": f"canal-{uuid.uuid4().hex[:8]}", "type": "text"},
        headers=headers,
    )
    assert res.status_code == 201
    return res.json()["data"]["id"]


def _join(db: Session, server_id: str, user_id: uuid.UUID) -> models.ServerMember:
    """A member with the default role, as joining through an invitation leaves them."""
    member = models.ServerMember(server_id=uuid.UUID(server_id), user_id=user_id)
    db.add(member)
    db.flush()
    role = permissions.default_role(db, uuid.UUID(server_id))
    db.add(models.MemberRole(member_id=member.id, role_id=role.id))
    db.flush()
    return member


def _member(db: Session, server_id: str) -> dict:
    user_id = uuid.uuid4()
    _join(db, server_id, user_id)
    return {"X-User-Id": str(user_id)}


def _set_default_role(db: Session, server_id: str, perms: int):
    role = permissions.default_role(db, uuid.UUID(server_id))
    role.permissions = perms
    db.flush()


def _report_message(
    client: TestClient,
    headers: dict,
    server_id: str,
    channel_id: str,
    message_id: str | None = None,
    reason: str = "Insulta a todos",
    client_report_id: str | None = None,
):
    return client.post(
        f"/servers/{server_id}/reports",
        json={
            "targetType": "message",
            "targetId": message_id or str(uuid.uuid4()),
            "channelId": channel_id,
            "reason": reason,
            "clientReportId": client_report_id or str(uuid.uuid4()),
        },
        headers=headers,
    )


def _report_user(
    client: TestClient,
    headers: dict,
    server_id: str,
    user_id: str,
    reason: str = "Spam",
    client_report_id: str | None = None,
):
    return client.post(
        f"/servers/{server_id}/reports",
        json={
            "targetType": "user",
            "targetId": user_id,
            "reason": reason,
            "clientReportId": client_report_id or str(uuid.uuid4()),
        },
        headers=headers,
    )


def _mine(client: TestClient, headers: dict, server_id: str, target_type: str, target_id: str):
    return client.get(
        f"/servers/{server_id}/reports/mine",
        params={"targetType": target_type, "targetId": target_id},
        headers=headers,
    )


# --- Creating (CA1) ---


def test_member_reports_message_201_and_publishes(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    channel_id = _channel(client, auth_headers, server_id)
    reporter = _member(db, server_id)
    message_id = str(uuid.uuid4())
    published.clear()

    res = _report_message(
        client, reporter, server_id, channel_id, message_id, reason="  Insulta a todos  "
    )

    assert res.status_code == 201
    data = res.json()["data"]
    assert data["targetType"] == "message"
    assert data["targetId"] == message_id
    assert data["channelId"] == channel_id
    assert data["reason"] == "Insulta a todos"
    assert data["status"] == "pending"
    assert data["createdAt"].endswith("Z")
    assert published == [
        (
            CREATED,
            {
                "reportId": data["id"],
                "serverId": server_id,
                "reporterId": reporter["X-User-Id"],
                "targetType": "message",
                "targetId": message_id,
                "channelId": channel_id,
            },
        )
    ]


def test_member_reports_user_201_without_channel(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    reporter = _member(db, server_id)
    target = _member(db, server_id)["X-User-Id"]
    published.clear()

    res = _report_user(client, reporter, server_id, target)

    assert res.status_code == 201
    assert res.json()["data"]["channelId"] is None
    assert published[0][1]["channelId"] is None


def test_the_reason_is_not_in_the_event(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = _member(db, server_id)["X-User-Id"]
    published.clear()

    _report_user(client, auth_headers, server_id, target, reason="Motivo privado")

    assert "Motivo privado" not in str(published)


def test_a_moderator_or_the_owner_can_be_reported(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    reporter = _member(db, server_id)

    res = _report_user(client, reporter, server_id, auth_headers["X-User-Id"])

    assert res.status_code == 201


def test_a_muted_member_can_report(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    channel_id = _channel(client, auth_headers, server_id)
    reporter = _member(db, server_id)
    db.add(
        models.ServerMute(
            server_id=uuid.UUID(server_id),
            user_id=uuid.UUID(reporter["X-User-Id"]),
            muted_until=datetime.now(timezone.utc) + timedelta(hours=1),
            muted_by=uuid.UUID(auth_headers["X-User-Id"]),
        )
    )
    db.flush()

    res = _report_message(client, reporter, server_id, channel_id)

    assert res.status_code == 201


def test_a_message_that_community_does_not_know_is_accepted(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    # The message is chat's: community keeps its id, and chat marks the copy as
    # invalid if it does not exist, or if its author already left (ADR-0020).
    server_id = _server(client, auth_headers)
    channel_id = _channel(client, auth_headers, server_id)
    reporter = _member(db, server_id)

    res = _report_message(client, reporter, server_id, channel_id, str(uuid.uuid4()))

    assert res.status_code == 201


# --- Duplicate and retry (CA2) ---


def test_duplicate_pending_409(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    channel_id = _channel(client, auth_headers, server_id)
    reporter = _member(db, server_id)
    message_id = str(uuid.uuid4())
    _report_message(client, reporter, server_id, channel_id, message_id)
    published.clear()

    res = _report_message(client, reporter, server_id, channel_id, message_id)

    assert res.status_code == 409
    assert res.json()["detail"] == "Ya tenés un reporte pendiente sobre este mensaje"
    assert published == []


def test_duplicate_pending_user_409(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    reporter = _member(db, server_id)
    target = _member(db, server_id)["X-User-Id"]
    _report_user(client, reporter, server_id, target)

    res = _report_user(client, reporter, server_id, target)

    assert res.status_code == 409
    assert res.json()["detail"] == "Ya tenés un reporte pendiente sobre este usuario"


def test_retry_same_client_report_id_200_no_event(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    channel_id = _channel(client, auth_headers, server_id)
    reporter = _member(db, server_id)
    message_id, client_report_id = str(uuid.uuid4()), str(uuid.uuid4())
    first = _report_message(
        client, reporter, server_id, channel_id, message_id, client_report_id=client_report_id
    )
    published.clear()

    res = _report_message(
        client, reporter, server_id, channel_id, message_id, client_report_id=client_report_id
    )

    assert res.status_code == 200
    assert res.json()["data"]["id"] == first.json()["data"]["id"]
    assert published == []


def test_mine_says_pending_after_reporting(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    reporter = _member(db, server_id)
    target = _member(db, server_id)["X-User-Id"]
    assert _mine(client, reporter, server_id, "user", target).json()["data"] == {"pending": False}

    _report_user(client, reporter, server_id, target)
    res = _mine(client, reporter, server_id, "user", target)

    assert res.status_code == 200
    assert res.json()["data"] == {"pending": True}


def test_mine_only_looks_at_own_reports(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = _member(db, server_id)["X-User-Id"]
    _report_user(client, _member(db, server_id), server_id, target)

    res = _mine(client, _member(db, server_id), server_id, "user", target)

    assert res.json()["data"] == {"pending": False}


def test_mine_not_member_403(client: TestClient, auth_headers: dict, db: Session):
    server_id = _server(client, auth_headers)

    res = _mine(client, {"X-User-Id": str(uuid.uuid4())}, server_id, "user", str(uuid.uuid4()))

    assert res.status_code == 403


def test_mine_missing_server_404(client: TestClient, auth_headers: dict):
    res = _mine(client, auth_headers, str(uuid.uuid4()), "user", str(uuid.uuid4()))

    assert res.status_code == 404


def test_mine_bad_query_422(client: TestClient, auth_headers: dict):
    server_id = _server(client, auth_headers)

    res = _mine(client, auth_headers, server_id, "channel", str(uuid.uuid4()))

    assert res.status_code == 422


# --- Refusals, in order ---


def test_missing_server_404(client: TestClient, auth_headers: dict):
    res = _report_user(client, auth_headers, str(uuid.uuid4()), str(uuid.uuid4()))

    assert res.status_code == 404


def test_not_member_403(client: TestClient, auth_headers: dict, db: Session, published: list):
    server_id = _server(client, auth_headers)
    target = _member(db, server_id)["X-User-Id"]
    published.clear()

    res = _report_user(client, {"X-User-Id": str(uuid.uuid4())}, server_id, target)

    assert res.status_code == 403
    assert published == []


def test_suspended_server_403(client: TestClient, auth_headers: dict, db: Session, published: list):
    server_id = _server(client, auth_headers)
    target = _member(db, server_id)["X-User-Id"]
    server = db.get(models.Server, uuid.UUID(server_id))
    server.is_suspended = True
    db.flush()

    res = _report_user(client, auth_headers, server_id, target)

    assert res.status_code == 403


def test_channel_of_another_server_404(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    other_channel = _channel(client, auth_headers, _server(client, auth_headers))

    res = _report_message(client, auth_headers, server_id, other_channel)

    assert res.status_code == 404
    assert res.json()["detail"] == "Ese mensaje ya no existe"


def test_deleted_channel_404(client: TestClient, auth_headers: dict, db: Session):
    server_id = _server(client, auth_headers)

    res = _report_message(client, auth_headers, server_id, str(uuid.uuid4()))

    assert res.status_code == 404
    assert res.json()["detail"] == "Ese mensaje ya no existe"


def test_without_view_channel_403(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    channel_id = _channel(client, auth_headers, server_id)
    _set_default_role(db, server_id, permissions.SEND_MESSAGES)
    reporter = _member(db, server_id)

    res = _report_message(client, reporter, server_id, channel_id)

    assert res.status_code == 403
    assert res.json()["detail"] == "No tenés acceso a ese canal"


def test_self_report_422(client: TestClient, auth_headers: dict, db: Session, published: list):
    server_id = _server(client, auth_headers)
    reporter = _member(db, server_id)

    res = _report_user(client, reporter, server_id, reporter["X-User-Id"])

    assert res.status_code == 422


def test_user_not_member_404(client: TestClient, auth_headers: dict, db: Session):
    server_id = _server(client, auth_headers)

    res = _report_user(client, auth_headers, server_id, str(uuid.uuid4()))

    assert res.status_code == 404
    assert res.json()["detail"] == "Ese usuario ya no es miembro del servidor"


def test_message_without_channel_422(client: TestClient, auth_headers: dict, db: Session):
    server_id = _server(client, auth_headers)

    res = client.post(
        f"/servers/{server_id}/reports",
        json={
            "targetType": "message",
            "targetId": str(uuid.uuid4()),
            "reason": "Spam",
            "clientReportId": str(uuid.uuid4()),
        },
        headers=auth_headers,
    )

    assert res.status_code == 422


def test_user_with_channel_422(client: TestClient, auth_headers: dict, db: Session):
    server_id = _server(client, auth_headers)
    channel_id = _channel(client, auth_headers, server_id)
    target = _member(db, server_id)["X-User-Id"]

    res = client.post(
        f"/servers/{server_id}/reports",
        json={
            "targetType": "user",
            "targetId": target,
            "channelId": channel_id,
            "reason": "Spam",
            "clientReportId": str(uuid.uuid4()),
        },
        headers=auth_headers,
    )

    assert res.status_code == 422


def test_empty_reason_422(client: TestClient, auth_headers: dict, db: Session):
    server_id = _server(client, auth_headers)
    target = _member(db, server_id)["X-User-Id"]

    res = _report_user(client, auth_headers, server_id, target, reason="   ")

    assert res.status_code == 422


def test_reason_of_501_code_points_422(client: TestClient, auth_headers: dict, db: Session):
    server_id = _server(client, auth_headers)
    target = _member(db, server_id)["X-User-Id"]

    res = _report_user(client, auth_headers, server_id, target, reason="😀" * 501)

    assert res.status_code == 422
