"""Reports on a message or a user, for the server's moderators (ADR-0020).

Like `moderation` and `mutes`: it touches the database and names the events,
and the router commits and publishes after the commit. It knows nothing about
HTTP.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models
from app.models.report import PENDING

CREATED_EVENT = "community.report.created"
REVIEWED_EVENT = "community.report.reviewed"

REPORT_REASON_MAX = 500


class ReportAlreadyPending(Exception):
    """The reporter already has a pending report on that message or user."""


class InvalidReportReason(ValueError):
    """The reason is empty or too long once its edges are trimmed."""


@dataclass(frozen=True)
class GroupKey:
    target_type: str
    target_id: uuid.UUID


@dataclass(frozen=True)
class GroupCursor:
    last_reported_at: datetime
    key: GroupKey


def normalize_reason(raw: str) -> str:
    """The reason without its edge spaces, from 1 to 500 code points.

    Counted in code points (`len` of a `str`), so an emoji counts one, the same
    way the client counts it. The edges do not count: they are not stored.
    """
    reason = raw.strip()
    if not reason:
        raise InvalidReportReason("El motivo no puede estar vacío")
    if len(reason) > REPORT_REASON_MAX:
        raise InvalidReportReason(f"El motivo no puede superar los {REPORT_REASON_MAX} caracteres")
    return reason


def create_report(db: Session, report: models.Report) -> tuple[models.Report, bool]:
    """Stores `report` and returns `(stored, created)`.

    The two unique indexes decide, not a lookup first: two tabs submitting at the
    same time would both pass a lookup. The insert runs in a savepoint, so a
    conflict leaves the caller's transaction usable.

    - A retry of the same submission (same reporter and `client_report_id`)
      returns the report already stored, with `created=False`, even if it was
      reviewed since. It is checked first: a retry of a still pending report
      conflicts with both indexes.
    - Otherwise a conflict means the reporter already has a pending report on the
      same thing: `ReportAlreadyPending`.
    """
    try:
        with db.begin_nested():
            db.add(report)
            db.flush()
    except IntegrityError:
        existing = (
            db.query(models.Report)
            .filter(
                models.Report.reporter_id == report.reporter_id,
                models.Report.client_report_id == report.client_report_id,
            )
            .first()
        )
        if existing is not None:
            return existing, False
        raise ReportAlreadyPending() from None
    return report, True


def has_pending(db: Session, server_id: uuid.UUID, reporter_id: uuid.UUID, key: GroupKey) -> bool:
    """Whether the reporter has a pending report on that message or user in that server."""
    return db.query(
        db.query(models.Report)
        .filter(
            models.Report.server_id == server_id,
            models.Report.reporter_id == reporter_id,
            models.Report.target_type == key.target_type,
            models.Report.target_id == key.target_id,
            models.Report.status == PENDING,
        )
        .exists()
    ).scalar()


@dataclass(frozen=True)
class ReportGroup:
    """The pending reports on the same message or user, newest first."""

    key: GroupKey
    channel_id: uuid.UUID | None
    count: int
    last_reported_at: datetime
    reports: list[models.Report]


DEFAULT_GROUP_PAGE = 20
MAX_GROUP_PAGE = 50


def pending_groups(
    db: Session, server_id: uuid.UUID, after: GroupCursor | None, limit: int
) -> tuple[list[ReportGroup], GroupCursor | None]:
    return [], None


def count_pending_groups(db: Session, server_id: uuid.UUID) -> int:
    return 0


def review_group(
    db: Session,
    server_id: uuid.UUID,
    key: GroupKey,
    up_to: datetime,
    reviewer_id: uuid.UUID,
) -> int:
    return 0
