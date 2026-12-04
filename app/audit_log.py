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

from sqlalchemy import select, tuple_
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


def _add(db: Session, entry: models.AuditLogEntry) -> models.AuditLogEntry:
    db.add(entry)
    db.flush()
    return entry


def record_kick(
    db: Session, server_id: uuid.UUID, actor_id: uuid.UUID, user_id: uuid.UUID
) -> models.AuditLogEntry:
    return _add(
        db,
        models.AuditLogEntry(
            server_id=server_id, actor_id=actor_id, action=Action.KICK, target_user_id=user_id
        ),
    )


def record_ban(
    db: Session,
    server_id: uuid.UUID,
    actor_id: uuid.UUID,
    user_id: uuid.UUID,
    reason: str | None,
) -> models.AuditLogEntry:
    """`reason` already normalized by the caller: None when it was not given."""
    return _add(
        db,
        models.AuditLogEntry(
            server_id=server_id,
            actor_id=actor_id,
            action=Action.BAN,
            target_user_id=user_id,
            ban_reason=reason,
        ),
    )


def record_unban(
    db: Session, server_id: uuid.UUID, actor_id: uuid.UUID, user_id: uuid.UUID
) -> models.AuditLogEntry:
    return _add(
        db,
        models.AuditLogEntry(
            server_id=server_id, actor_id=actor_id, action=Action.UNBAN, target_user_id=user_id
        ),
    )


def record_mute(
    db: Session,
    server_id: uuid.UUID,
    actor_id: uuid.UUID,
    user_id: uuid.UUID,
    duration_seconds: int,
    muted_until: datetime,
) -> models.AuditLogEntry:
    return _add(
        db,
        models.AuditLogEntry(
            server_id=server_id,
            actor_id=actor_id,
            action=Action.MUTE,
            target_user_id=user_id,
            mute_duration_seconds=duration_seconds,
            muted_until=muted_until,
        ),
    )


def record_unmute(
    db: Session, server_id: uuid.UUID, actor_id: uuid.UUID, user_id: uuid.UUID
) -> models.AuditLogEntry:
    return _add(
        db,
        models.AuditLogEntry(
            server_id=server_id, actor_id=actor_id, action=Action.UNMUTE, target_user_id=user_id
        ),
    )


def record_role_delete(
    db: Session, server_id: uuid.UUID, actor_id: uuid.UUID, role_name: str
) -> models.AuditLogEntry:
    """`role_name` is the name the role had: the entry is not linked to any live role."""
    return _add(
        db,
        models.AuditLogEntry(
            server_id=server_id,
            actor_id=actor_id,
            action=Action.ROLE_DELETE,
            target_role_name=role_name,
        ),
    )


def announce_recorded(
    entry: models.AuditLogEntry, correlation_id: str, publisher: EventPublisher
) -> None:
    """After the commit, once per entry. Only ids and the action: never the ban reason."""
    publisher.publish(
        ENTRY_RECORDED_EVENT,
        {
            "serverId": str(entry.server_id),
            "entryId": str(entry.id),
            "action": str(entry.action),
        },
        correlation_id,
    )


def page(
    db: Session, server_id: uuid.UUID, before: uuid.UUID | None, limit: int
) -> tuple[list[models.AuditLogEntry], bool]:
    """Newest first, `limit` at a time, and whether there are older ones.

    The cursor is an entry, not a position: entries recorded while the client
    pages only go on top, so the next pages neither repeat nor skip any. Raises
    UnknownCursor when `before` is not an entry of that server.
    """
    Entry = models.AuditLogEntry
    query = select(Entry).where(Entry.server_id == server_id)
    if before is not None:
        cursor = db.execute(
            select(Entry.created_at, Entry.id).where(
                Entry.id == before, Entry.server_id == server_id
            )
        ).first()
        if cursor is None:
            raise UnknownCursor(before)
        query = query.where(tuple_(Entry.created_at, Entry.id) < tuple_(*cursor))

    rows = list(
        db.scalars(query.order_by(Entry.created_at.desc(), Entry.id.desc()).limit(limit + 1))
    )
    return rows[:limit], len(rows) > limit
