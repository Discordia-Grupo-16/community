"""Reports on a message or a user, for the server's moderators (ADR-0020).

Like `moderation` and `mutes`: it touches the database and names the events,
and the router commits and publishes after the commit. It knows nothing about
HTTP.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from app import models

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
    return raw


def create_report(db: Session, report: models.Report) -> tuple[models.Report, bool]:
    return report, True


def has_pending(db: Session, server_id: uuid.UUID, reporter_id: uuid.UUID, key: GroupKey) -> bool:
    return False
