import uuid

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models
from app.models.report import REVIEWED


def _server(db: Session) -> models.Server:
    server = models.Server(name="S", owner_id=uuid.uuid4())
    db.add(server)
    db.flush()
    return server


def _report(
    db: Session,
    server: models.Server,
    reporter_id: uuid.UUID,
    target_id: uuid.UUID,
    target_type: str = "user",
) -> models.Report:
    report = models.Report(
        server_id=server.id,
        reporter_id=reporter_id,
        target_type=target_type,
        target_id=target_id,
        reason="Spam",
        client_report_id=uuid.uuid4(),
    )
    db.add(report)
    db.flush()
    return report


def test_deleting_the_server_deletes_its_reports(db: Session):
    server = _server(db)
    report_id = _report(db, server, uuid.uuid4(), uuid.uuid4()).id

    db.delete(server)
    db.flush()
    db.expire_all()

    assert db.query(models.Report).filter(models.Report.id == report_id).first() is None


def test_deleting_the_memberships_keeps_the_report(db: Session):
    server = _server(db)
    reporter, target = uuid.uuid4(), uuid.uuid4()
    for user_id in (reporter, target):
        db.add(models.ServerMember(server_id=server.id, user_id=user_id))
    db.flush()
    report_id = _report(db, server, reporter, target).id

    db.query(models.ServerMember).filter(models.ServerMember.server_id == server.id).delete()
    db.flush()
    db.expire_all()

    assert db.query(models.Report).filter(models.Report.id == report_id).first() is not None


def test_a_reporter_cannot_have_two_pending_reports_on_the_same_thing(db: Session):
    server = _server(db)
    reporter, target = uuid.uuid4(), uuid.uuid4()
    _report(db, server, reporter, target)

    with pytest.raises(IntegrityError):
        _report(db, server, reporter, target)


def test_a_reviewed_report_lets_the_reporter_report_again(db: Session):
    server = _server(db)
    reporter, target = uuid.uuid4(), uuid.uuid4()
    first = _report(db, server, reporter, target)
    first.status = REVIEWED
    db.flush()

    second = _report(db, server, reporter, target)

    assert second.status == "pending"


def test_the_same_target_in_two_servers_are_two_reports(db: Session):
    reporter, target = uuid.uuid4(), uuid.uuid4()
    _report(db, _server(db), reporter, target)
    _report(db, _server(db), reporter, target)

    assert db.query(models.Report).filter(models.Report.target_id == target).count() == 2


def test_a_reporter_cannot_reuse_a_client_report_id(db: Session):
    server = _server(db)
    reporter = uuid.uuid4()
    first = _report(db, server, reporter, uuid.uuid4())

    duplicate = models.Report(
        server_id=server.id,
        reporter_id=reporter,
        target_type="user",
        target_id=uuid.uuid4(),
        reason="Spam",
        client_report_id=first.client_report_id,
    )
    db.add(duplicate)
    with pytest.raises(IntegrityError):
        db.flush()


def test_created_at_keeps_its_time_zone(db: Session):
    report = _report(db, _server(db), uuid.uuid4(), uuid.uuid4())
    db.expire(report)

    assert report.created_at.tzinfo is not None
