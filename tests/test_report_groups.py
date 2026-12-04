import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app import models, reports
from app.reports import GroupKey

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def _server(db: Session) -> models.Server:
    server = models.Server(name="S", owner_id=uuid.uuid4())
    db.add(server)
    db.flush()
    return server


def _report(
    db: Session,
    server: models.Server,
    target: uuid.UUID,
    at: datetime,
    target_type: str = "user",
    reporter: uuid.UUID | None = None,
) -> models.Report:
    report = models.Report(
        server_id=server.id,
        reporter_id=reporter or uuid.uuid4(),
        target_type=target_type,
        target_id=target,
        channel_id=uuid.uuid4() if target_type == "message" else None,
        reason="Spam",
        client_report_id=uuid.uuid4(),
        created_at=at,
    )
    db.add(report)
    db.flush()
    return report


def test_groups_newest_report_first(db: Session):
    server = _server(db)
    old, new = uuid.uuid4(), uuid.uuid4()
    _report(db, server, old, T0)
    _report(db, server, new, T0 + timedelta(minutes=1))
    _report(db, server, old, T0 + timedelta(minutes=2), target_type="user")

    groups, cursor = reports.pending_groups(db, server.id, None, 20)

    assert [g.key.target_id for g in groups] == [old, new]
    assert groups[0].count == 2
    assert groups[0].last_reported_at == T0 + timedelta(minutes=2)
    assert [r.created_at for r in groups[0].reports] == [
        T0 + timedelta(minutes=2),
        T0,
    ]
    assert cursor is None


def test_groups_keep_message_and_user_apart(db: Session):
    server = _server(db)
    same_id = uuid.uuid4()
    _report(db, server, same_id, T0, target_type="message")
    _report(db, server, same_id, T0 + timedelta(seconds=1), target_type="user")

    groups, _ = reports.pending_groups(db, server.id, None, 20)

    assert {g.key.target_type for g in groups} == {"message", "user"}
    message_group = next(g for g in groups if g.key.target_type == "message")
    assert message_group.channel_id is not None


def test_groups_leave_out_reviewed_reports_and_other_servers(db: Session):
    server, other = _server(db), _server(db)
    reviewed = _report(db, server, uuid.uuid4(), T0)
    reviewed.status = "reviewed"
    _report(db, other, uuid.uuid4(), T0)
    db.flush()

    groups, _ = reports.pending_groups(db, server.id, None, 20)

    assert groups == []


def test_groups_page_with_a_cursor(db: Session):
    server = _server(db)
    targets = [uuid.uuid4() for _ in range(5)]
    for i, target in enumerate(targets):
        _report(db, server, target, T0 + timedelta(minutes=i))

    first, cursor = reports.pending_groups(db, server.id, None, 2)
    second, cursor2 = reports.pending_groups(db, server.id, cursor, 2)
    third, cursor3 = reports.pending_groups(db, server.id, cursor2, 2)

    seen = [g.key.target_id for g in first + second + third]
    assert seen == list(reversed(targets))
    assert cursor is not None and cursor2 is not None
    assert cursor3 is None


def test_groups_with_the_same_last_date_page_without_repeating(db: Session):
    server = _server(db)
    targets = [uuid.uuid4() for _ in range(3)]
    for target in targets:
        _report(db, server, target, T0)

    first, cursor = reports.pending_groups(db, server.id, None, 2)
    second, _ = reports.pending_groups(db, server.id, cursor, 2)

    seen = [g.key.target_id for g in first + second]
    assert sorted(seen) == sorted(targets)
    assert len(set(seen)) == 3


def test_count_counts_groups_not_reports(db: Session):
    server = _server(db)
    message = uuid.uuid4()
    for i in range(5):
        _report(db, server, message, T0 + timedelta(seconds=i), target_type="message")
    _report(db, server, uuid.uuid4(), T0)

    assert reports.count_pending_groups(db, server.id) == 2


def test_review_changes_the_pending_reports_up_to_the_date(db: Session):
    server = _server(db)
    target = uuid.uuid4()
    for i in range(3):
        _report(db, server, target, T0 + timedelta(seconds=i))
    reviewer = uuid.uuid4()

    changed = reports.review_group(
        db, server.id, GroupKey("user", target), T0 + timedelta(seconds=2), reviewer
    )

    assert changed == 3
    assert reports.count_pending_groups(db, server.id) == 0
    rows = db.query(models.Report).filter(models.Report.target_id == target).all()
    assert {r.reviewed_by for r in rows} == {reviewer}
    assert all(r.reviewed_at is not None for r in rows)


def test_review_leaves_later_report_pending(db: Session):
    server = _server(db)
    target = uuid.uuid4()
    _report(db, server, target, T0)
    later = _report(db, server, target, T0 + timedelta(seconds=5))

    changed = reports.review_group(db, server.id, GroupKey("user", target), T0, uuid.uuid4())
    db.expire_all()

    assert changed == 1
    assert later.status == "pending"
    assert reports.count_pending_groups(db, server.id) == 1


def test_second_review_changes_nothing(db: Session):
    server = _server(db)
    target = uuid.uuid4()
    _report(db, server, target, T0)
    key = GroupKey("user", target)
    first = reports.review_group(db, server.id, key, T0, uuid.uuid4())

    second = reports.review_group(db, server.id, key, T0, uuid.uuid4())

    assert (first, second) == (1, 0)


def test_review_only_touches_that_group(db: Session):
    server = _server(db)
    target, other = uuid.uuid4(), uuid.uuid4()
    _report(db, server, target, T0)
    _report(db, server, other, T0)

    reports.review_group(db, server.id, GroupKey("user", target), T0, uuid.uuid4())

    assert reports.count_pending_groups(db, server.id) == 1


def test_reviewed_allows_reporting_again(db: Session):
    server = _server(db)
    reporter, target = uuid.uuid4(), uuid.uuid4()
    _report(db, server, target, T0, reporter=reporter)
    reports.review_group(db, server.id, GroupKey("user", target), T0, uuid.uuid4())

    again, created = reports.create_report(
        db,
        models.Report(
            server_id=server.id,
            reporter_id=reporter,
            target_type="user",
            target_id=target,
            reason="Otra vez",
            client_report_id=uuid.uuid4(),
        ),
    )

    assert created is True
    assert again.status == "pending"
