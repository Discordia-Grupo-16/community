"""Reports on a message or a user, for the server's moderators (ADR-0020).

Like `moderation` and `mutes`: it touches the database and names the events,
and the router commits and publishes after the commit. It knows nothing about
HTTP.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, literal, select, tuple_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models
from app.database import utcnow
from app.models.report import PENDING, REVIEWED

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


def _pending_in(server_id: uuid.UUID):
    return (models.Report.server_id == server_id, models.Report.status == PENDING)


def pending_groups(
    db: Session, server_id: uuid.UUID, after: GroupCursor | None, limit: int
) -> tuple[list[ReportGroup], GroupCursor | None]:
    """A page of pending groups and the cursor of the next one (None on the last).

    Groups go from the one with the newest report to the oldest, tied by the key,
    so two groups with the same date never repeat or skip between pages. Each
    group brings all its pending reports, newest first.
    """
    last = func.max(models.Report.created_at).label("last_reported_at")
    keys = (
        select(models.Report.target_type, models.Report.target_id, last)
        .where(*_pending_in(server_id))
        .group_by(models.Report.target_type, models.Report.target_id)
    )
    if after is not None:
        keys = keys.having(
            tuple_(last, models.Report.target_type, models.Report.target_id)
            < tuple_(
                literal(after.last_reported_at),
                literal(after.key.target_type),
                literal(after.key.target_id),
            )
        )
    keys = keys.order_by(
        last.desc(), models.Report.target_type.desc(), models.Report.target_id.desc()
    ).limit(limit + 1)
    rows = db.execute(keys).all()

    has_more = len(rows) > limit
    rows = rows[:limit]
    if not rows:
        return [], None

    by_key: dict[GroupKey, list[models.Report]] = {
        GroupKey(row.target_type, row.target_id): [] for row in rows
    }
    reports = (
        db.query(models.Report)
        .filter(
            *_pending_in(server_id),
            tuple_(models.Report.target_type, models.Report.target_id).in_(
                [(key.target_type, key.target_id) for key in by_key]
            ),
        )
        .order_by(models.Report.created_at.desc(), models.Report.id.desc())
        .all()
    )
    for report in reports:
        by_key[GroupKey(report.target_type, report.target_id)].append(report)

    groups = [
        ReportGroup(
            key=key,
            # The channel of the newest report: every report of a message names it.
            channel_id=items[0].channel_id,
            count=len(items),
            last_reported_at=items[0].created_at,
            reports=items,
        )
        for key, items in by_key.items()
    ]
    if not has_more:
        return groups, None
    tail = groups[-1]
    return groups, GroupCursor(last_reported_at=tail.last_reported_at, key=tail.key)


def count_pending_groups(db: Session, server_id: uuid.UUID) -> int:
    """How many groups have a pending report. Computed, never stored."""
    groups = (
        select(models.Report.target_type, models.Report.target_id)
        .where(*_pending_in(server_id))
        .group_by(models.Report.target_type, models.Report.target_id)
        .subquery()
    )
    return db.execute(select(func.count()).select_from(groups)).scalar_one()


def review_group(
    db: Session,
    server_id: uuid.UUID,
    key: GroupKey,
    up_to: datetime,
    reviewer_id: uuid.UUID,
) -> int:
    """Marks as reviewed the pending reports of the group created up to `up_to`.

    `up_to` is the newest report the moderator had on the card: a report created
    later stays pending and brings the group back. One UPDATE, so two moderators
    reviewing at once cannot both change the same rows; the second gets 0.
    Returns how many reports changed.
    """
    result = db.execute(
        update(models.Report)
        .where(
            *_pending_in(server_id),
            models.Report.target_type == key.target_type,
            models.Report.target_id == key.target_id,
            models.Report.created_at <= up_to,
        )
        .values(status=REVIEWED, reviewed_at=utcnow(), reviewed_by=reviewer_id)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount


def is_member(db: Session, server: models.Server, user_id: uuid.UUID) -> bool:
    """The owner, or anyone with a membership row in the server."""
    if server.owner_id == user_id:
        return True
    return db.query(
        db.query(models.ServerMember)
        .filter(
            models.ServerMember.server_id == server.id,
            models.ServerMember.user_id == user_id,
        )
        .exists()
    ).scalar()


def created_event(report: models.Report) -> dict:
    """The payload of `community.report.created`. Never the reason."""
    return {
        "reportId": str(report.id),
        "serverId": str(report.server_id),
        "reporterId": str(report.reporter_id),
        "targetType": report.target_type,
        "targetId": str(report.target_id),
        "channelId": str(report.channel_id) if report.channel_id else None,
    }
