import uuid

import pytest
from sqlalchemy.orm import Session

from app import models, reports
from app.models.report import REVIEWED


def _server(db: Session) -> models.Server:
    server = models.Server(name="S", owner_id=uuid.uuid4())
    db.add(server)
    db.flush()
    return server


def _new(
    server: models.Server,
    reporter_id: uuid.UUID,
    target_id: uuid.UUID,
    client_report_id: uuid.UUID | None = None,
    target_type: str = "user",
) -> models.Report:
    return models.Report(
        server_id=server.id,
        reporter_id=reporter_id,
        target_type=target_type,
        target_id=target_id,
        reason="Spam",
        client_report_id=client_report_id or uuid.uuid4(),
    )


# --- The reason ---


def test_reason_trims_the_edges():
    assert reports.normalize_reason("  Spam en todos los canales \n") == (
        "Spam en todos los canales"
    )


@pytest.mark.parametrize("raw", ["", "   ", "\n\t"])
def test_reason_rejects_an_empty_one(raw: str):
    with pytest.raises(reports.InvalidReportReason):
        reports.normalize_reason(raw)


def test_reason_accepts_500_code_points():
    assert len(reports.normalize_reason("a" * 500)) == 500


def test_reason_rejects_501_code_points():
    rejected = False
    try:
        reports.normalize_reason("a" * 501)
    except reports.InvalidReportReason:
        rejected = True
    assert rejected is True


def test_reason_counts_an_emoji_as_one():
    reason = "😀" * 500

    assert reports.normalize_reason(f"  {reason}  ") == reason


def test_reason_edge_spaces_do_not_count():
    assert len(reports.normalize_reason(" " * 10 + "a" * 500 + " " * 10)) == 500


# --- Creating ---


def test_create_stores_a_new_report(db: Session):
    server = _server(db)
    stored, created = reports.create_report(db, _new(server, uuid.uuid4(), uuid.uuid4()))

    assert created is True
    assert db.query(models.Report).filter(models.Report.id == stored.id).count() == 1


def test_retry_with_same_client_report_id_returns_existing(db: Session):
    server = _server(db)
    reporter, client_report_id = uuid.uuid4(), uuid.uuid4()
    first, _ = reports.create_report(db, _new(server, reporter, uuid.uuid4(), client_report_id))

    again, created = reports.create_report(
        db, _new(server, reporter, uuid.uuid4(), client_report_id)
    )

    assert created is False
    assert again.id == first.id


def test_retry_after_review_still_returns_existing(db: Session):
    server = _server(db)
    reporter, target, client_report_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    first, _ = reports.create_report(db, _new(server, reporter, target, client_report_id))
    first.status = REVIEWED
    db.flush()

    again, created = reports.create_report(db, _new(server, reporter, target, client_report_id))

    assert created is False
    assert again.id == first.id


def test_second_pending_raises_already_pending(db: Session):
    server = _server(db)
    reporter, target = uuid.uuid4(), uuid.uuid4()
    reports.create_report(db, _new(server, reporter, target))

    with pytest.raises(reports.ReportAlreadyPending):
        reports.create_report(db, _new(server, reporter, target))


def test_already_pending_leaves_the_session_usable(db: Session):
    server = _server(db)
    reporter, target = uuid.uuid4(), uuid.uuid4()
    reports.create_report(db, _new(server, reporter, target))
    with pytest.raises(reports.ReportAlreadyPending):
        reports.create_report(db, _new(server, reporter, target))

    assert db.query(models.Report).filter(models.Report.target_id == target).count() == 1


def test_another_reporter_on_the_same_thing_is_not_a_duplicate(db: Session):
    server = _server(db)
    target = uuid.uuid4()
    reports.create_report(db, _new(server, uuid.uuid4(), target))

    _, created = reports.create_report(db, _new(server, uuid.uuid4(), target))

    assert created is True


# --- Pending check ---


def test_has_pending_after_reporting(db: Session):
    server = _server(db)
    reporter, target = uuid.uuid4(), uuid.uuid4()
    reports.create_report(db, _new(server, reporter, target))

    assert reports.has_pending(db, server.id, reporter, reports.GroupKey("user", target)) is True


def test_has_pending_is_false_once_reviewed(db: Session):
    server = _server(db)
    reporter, target = uuid.uuid4(), uuid.uuid4()
    stored, _ = reports.create_report(db, _new(server, reporter, target))
    stored.status = REVIEWED
    db.flush()

    assert reports.has_pending(db, server.id, reporter, reports.GroupKey("user", target)) is False


def test_has_pending_is_per_server(db: Session):
    reporter, target = uuid.uuid4(), uuid.uuid4()
    reports.create_report(db, _new(_server(db), reporter, target))

    other = _server(db)

    assert reports.has_pending(db, other.id, reporter, reports.GroupKey("user", target)) is False


def test_has_pending_on_a_message_does_not_cover_its_author(db: Session):
    server = _server(db)
    reporter, message_id, author = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    message_report = _new(server, reporter, message_id, target_type="message")
    message_report.channel_id = uuid.uuid4()
    reports.create_report(db, message_report)

    assert reports.has_pending(db, server.id, reporter, reports.GroupKey("user", author)) is False
