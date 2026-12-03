"""The server's moderation audit log.

Like `moderation` and `mutes`: it touches the database and names the event, and
the router commits and publishes after the commit. It knows nothing about HTTP.

Each `record_*` adds the entry to the session and flushes it, without
committing: the router commits the action and its entry together, so there is
never an action without its entry or an entry without its action.
"""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy.orm import Session

from app import models
from app.events import EventPublisher

ENTRY_RECORDED_EVENT = "community.audit-entry.recorded"
PAGE_SIZE_DEFAULT = 20
PAGE_SIZE_MAX = 50


class Action(StrEnum):
    KICK = "kick"
    BAN = "ban"
    UNBAN = "unban"
    MUTE = "mute"
    UNMUTE = "unmute"
    ROLE_DELETE = "role_delete"


class UnknownCursor(LookupError):
    """`before` is not an entry of that server."""


def record_kick(
    db: Session, server_id: uuid.UUID, actor_id: uuid.UUID, user_id: uuid.UUID
) -> models.AuditLogEntry:
    return None  # type: ignore[return-value]


def record_ban(
    db: Session,
    server_id: uuid.UUID,
    actor_id: uuid.UUID,
    user_id: uuid.UUID,
    reason: str | None,
) -> models.AuditLogEntry:
    return None  # type: ignore[return-value]


def record_unban(
    db: Session, server_id: uuid.UUID, actor_id: uuid.UUID, user_id: uuid.UUID
) -> models.AuditLogEntry:
    return None  # type: ignore[return-value]


def record_mute(
    db: Session,
    server_id: uuid.UUID,
    actor_id: uuid.UUID,
    user_id: uuid.UUID,
    duration_seconds: int,
    muted_until: datetime,
) -> models.AuditLogEntry:
    return None  # type: ignore[return-value]


def record_unmute(
    db: Session, server_id: uuid.UUID, actor_id: uuid.UUID, user_id: uuid.UUID
) -> models.AuditLogEntry:
    return None  # type: ignore[return-value]


def record_role_delete(
    db: Session, server_id: uuid.UUID, actor_id: uuid.UUID, role_name: str
) -> models.AuditLogEntry:
    return None  # type: ignore[return-value]


def announce_recorded(
    entry: models.AuditLogEntry, correlation_id: str, publisher: EventPublisher
) -> None:
    return None


def page(
    db: Session, server_id: uuid.UUID, before: uuid.UUID | None, limit: int
) -> tuple[list[models.AuditLogEntry], bool]:
    return [], False
