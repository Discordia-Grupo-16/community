import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import models, permissions, reports

NO_PERMISSION = "No tenés permiso para ver los reportes"


def _server(client: TestClient, headers: dict) -> str:
    res = client.post("/servers/", data={"name": "Test Server"}, headers=headers)
    assert res.status_code == 201
    return res.json()["data"]["id"]


def _join(db: Session, server_id: str, user_id: uuid.UUID, role_id: str | None = None):
    member = models.ServerMember(server_id=uuid.UUID(server_id), user_id=user_id)
    db.add(member)
    db.flush()
    role = permissions.default_role(db, uuid.UUID(server_id))
    db.add(models.MemberRole(member_id=member.id, role_id=role.id))
    if role_id:
        db.add(models.MemberRole(member_id=member.id, role_id=uuid.UUID(role_id)))
    db.flush()
    return member


def _member(db: Session, server_id: str) -> dict:
    user_id = uuid.uuid4()
    _join(db, server_id, user_id)
    return {"X-User-Id": str(user_id)}


def _with_role(client: TestClient, db: Session, owner: dict, server_id: str, perms: int) -> dict:
    res = client.post(f"/servers/{server_id}/roles/", data={"name": "Rol"}, headers=owner)
    assert res.status_code == 201
    role_id = res.json()["data"]["id"]
    role = db.get(models.Role, uuid.UUID(role_id))
    role.permissions = perms
    db.flush()
    user_id = uuid.uuid4()
    _join(db, server_id, user_id, role_id)
    return {"X-User-Id": str(user_id)}


def _report_user(client: TestClient, headers: dict, server_id: str, target: str, reason="Spam"):
    res = client.post(
        f"/servers/{server_id}/reports",
        json={
            "targetType": "user",
            "targetId": target,
            "reason": reason,
            "clientReportId": str(uuid.uuid4()),
        },
        headers=headers,
    )
    assert res.status_code == 201
    return res.json()["data"]


def _groups(client: TestClient, headers: dict, server_id: str, **params):
    return client.get(f"/servers/{server_id}/report-groups", params=params, headers=headers)


def _summary(client: TestClient, headers: dict, server_id: str):
    return client.get(f"/servers/{server_id}/report-summary", headers=headers)


def _review(client: TestClient, headers: dict, server_id: str, target: str, up_to: str):
    return client.post(
        f"/servers/{server_id}/report-reviews",
        json={"targetType": "user", "targetId": target, "upTo": up_to},
        headers=headers,
    )


# --- Who can see them ---


def test_plain_member_gets_403(client: TestClient, auth_headers: dict, db: Session):
    server_id = _server(client, auth_headers)
    member = _member(db, server_id)

    for res in (
        _groups(client, member, server_id),
        _summary(client, member, server_id),
        _review(client, member, server_id, str(uuid.uuid4()), "2026-12-01T12:00:00Z"),
    ):
        assert res.status_code == 403
        assert res.json()["detail"] == NO_PERMISSION


def test_non_member_gets_403(client: TestClient, auth_headers: dict):
    server_id = _server(client, auth_headers)

    res = _groups(client, {"X-User-Id": str(uuid.uuid4())}, server_id)

    assert res.status_code == 403


def test_missing_server_gets_404(client: TestClient, auth_headers: dict):
    assert _summary(client, auth_headers, str(uuid.uuid4())).status_code == 404


def test_role_with_moderate_members_lists_groups(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    moderator = _with_role(client, db, auth_headers, server_id, permissions.MODERATE_MEMBERS)
    target = _member(db, server_id)["X-User-Id"]
    first_reporter, second_reporter = _member(db, server_id), _member(db, server_id)
    _report_user(client, first_reporter, server_id, target, "Primero")
    _report_user(client, second_reporter, server_id, target, "Segundo")

    res = _groups(client, moderator, server_id)

    assert res.status_code == 200
    body = res.json()
    assert body["meta"] == {"nextCursor": None}
    [group] = body["data"]
    assert group["targetType"] == "user"
    assert group["targetId"] == target
    assert group["channelId"] is None
    assert group["count"] == 2
    assert [r["reason"] for r in group["reports"]] == ["Segundo", "Primero"]
    assert group["reports"][0]["reporterId"] == second_reporter["X-User-Id"]
    assert group["lastReportedAt"] == group["reports"][0]["createdAt"]
    assert group["lastReportedAt"].endswith("Z")


def test_administrator_and_owner_list_groups(client: TestClient, auth_headers: dict, db: Session):
    server_id = _server(client, auth_headers)
    admin = _with_role(client, db, auth_headers, server_id, permissions.ADMINISTRATOR)

    assert _groups(client, admin, server_id).status_code == 200
    assert _groups(client, auth_headers, server_id).status_code == 200


def test_reported_moderator_sees_own_group(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    moderator = _with_role(client, db, auth_headers, server_id, permissions.MODERATE_MEMBERS)
    _report_user(client, _member(db, server_id), server_id, moderator["X-User-Id"])

    [group] = _groups(client, moderator, server_id).json()["data"]

    assert group["targetId"] == moderator["X-User-Id"]


def test_suspended_server_can_still_be_read(client: TestClient, auth_headers: dict, db: Session):
    server_id = _server(client, auth_headers)
    db.get(models.Server, uuid.UUID(server_id)).is_suspended = True
    db.flush()

    assert _groups(client, auth_headers, server_id).status_code == 200
    assert _summary(client, auth_headers, server_id).status_code == 200


# --- Paging ---


def test_groups_page_with_next_cursor(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    reporter = _member(db, server_id)
    targets = [_member(db, server_id)["X-User-Id"] for _ in range(3)]
    for target in targets:
        _report_user(client, reporter, server_id, target)

    first = _groups(client, auth_headers, server_id, limit=2).json()
    second = _groups(
        client, auth_headers, server_id, limit=2, before=first["meta"]["nextCursor"]
    ).json()

    seen = [g["targetId"] for g in first["data"] + second["data"]]
    assert seen == list(reversed(targets))
    assert second["meta"]["nextCursor"] is None


def test_bad_cursor_or_limit_422(client: TestClient, auth_headers: dict):
    server_id = _server(client, auth_headers)

    assert _groups(client, auth_headers, server_id, before="nope").status_code == 422
    assert _groups(client, auth_headers, server_id, limit=51).status_code == 422


# --- Counting ---


def test_summary_counts_groups(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target, other = _member(db, server_id)["X-User-Id"], _member(db, server_id)["X-User-Id"]
    _report_user(client, _member(db, server_id), server_id, target)
    _report_user(client, _member(db, server_id), server_id, target)
    _report_user(client, _member(db, server_id), server_id, other)

    res = _summary(client, auth_headers, server_id)

    assert res.status_code == 200
    assert res.json()["data"] == {"pendingGroups": 2}


# --- Reviewing ---


def test_review_publishes_once(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = _member(db, server_id)["X-User-Id"]
    report = _report_user(client, _member(db, server_id), server_id, target)
    published.clear()

    first = _review(client, auth_headers, server_id, target, report["createdAt"])
    second = _review(client, auth_headers, server_id, target, report["createdAt"])

    assert (first.status_code, second.status_code) == (204, 204)
    assert published == [
        (
            reports.REVIEWED_EVENT,
            {"serverId": server_id, "targetType": "user", "targetId": target, "reviewedCount": 1},
        )
    ]
    assert _summary(client, auth_headers, server_id).json()["data"] == {"pendingGroups": 0}


def test_review_up_to_the_card_leaves_a_later_report(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = _member(db, server_id)["X-User-Id"]
    seen = _report_user(client, _member(db, server_id), server_id, target)
    _report_user(client, _member(db, server_id), server_id, target)

    _review(client, auth_headers, server_id, target, seen["createdAt"])

    [group] = _groups(client, auth_headers, server_id).json()["data"]
    assert group["count"] == 1


def test_review_after_losing_permission_403(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    moderator = _with_role(client, db, auth_headers, server_id, permissions.MODERATE_MEMBERS)
    target = _member(db, server_id)["X-User-Id"]
    report = _report_user(client, _member(db, server_id), server_id, target)
    for role in db.query(models.Role).filter(models.Role.name == "Rol").all():
        role.permissions = permissions.NONE
    db.flush()

    res = _review(client, moderator, server_id, target, report["createdAt"])

    assert res.status_code == 403
    assert res.json()["detail"] == NO_PERMISSION


def test_review_on_suspended_server_403(
    client: TestClient, auth_headers: dict, db: Session, published: list
):
    server_id = _server(client, auth_headers)
    target = _member(db, server_id)["X-User-Id"]
    report = _report_user(client, _member(db, server_id), server_id, target)
    db.get(models.Server, uuid.UUID(server_id)).is_suspended = True
    db.flush()
    published.clear()

    res = _review(client, auth_headers, server_id, target, report["createdAt"])

    assert res.status_code == 403
    assert published == []


def test_review_bad_body_422(client: TestClient, auth_headers: dict):
    server_id = _server(client, auth_headers)

    res = client.post(
        f"/servers/{server_id}/report-reviews",
        json={"targetType": "user", "targetId": str(uuid.uuid4()), "upTo": "2026-12-01T12:00:00"},
        headers=auth_headers,
    )

    assert res.status_code == 422
