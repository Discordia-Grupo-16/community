import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app import audit_log, models, moderation, mutes, ownership, permissions
from app.database import get_db, utcnow
from app.dependencies import get_current_user, require_permission
from app.events import EventPublisher, get_event_publisher
from app.schemas import DataResponse, MuteCreate, MuteOut

router = APIRouter(prefix="/servers/{server_id}/mutes", tags=["mutes"])


@router.put("/{user_id}", response_model=DataResponse[MuteOut])
def mute_member(
    server_id: uuid.UUID,
    user_id: uuid.UUID,
    body: MuteCreate,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
    publisher: EventPublisher = Depends(get_event_publisher),
):
    """Mutes a member for a while (SCRUM-71).

    Authorizes like kick and ban, the shared `authorize_removal` asked with
    MODERATE_MEMBERS: permission first, then hierarchy, and only then the 404.
    Unlike them it does not end the membership: the muted member keeps seeing
    the channels, and `chat` is the one that refuses their messages.

    A PUT as the ban: it asserts a state, so muting someone already muted just
    replaces the duration (and publishes again). The client sends a duration
    and the server computes the instant, so the client clock decides nothing.
    `muted_until` is truncated to the second: it travels in the event and the
    response, and a fraction would make the same instant read differently.

    Publishes `community.member.muted` after the commit. Nothing is published
    when the mute expires: `chat` compares `mutedUntil` with its own clock.

    Every mute applied leaves its entry in the audit log, with the duration and
    the end, in the same transaction: muting again leaves another one.
    """
    server = ownership.lock_server(db, server_id)
    if not server:
        raise HTTPException(status_code=404, detail="Servidor no encontrado")

    moderation.authorize_removal(
        db,
        server,
        current_user,
        user_id,
        permissions.MODERATE_MEMBERS,
        "No tenés permiso para silenciar miembros de este servidor",
    )

    muted_until = utcnow().replace(microsecond=0) + timedelta(seconds=body.duration_seconds)

    # The server lock above serializes two moderators muting the same member, so
    # a lookup plus insert cannot race against the unique constraint.
    mute = (
        db.query(models.ServerMute)
        .filter(models.ServerMute.server_id == server_id, models.ServerMute.user_id == user_id)
        .first()
    )
    if mute is None:
        mute = models.ServerMute(server_id=server_id, user_id=user_id)
        db.add(mute)
    mute.muted_until = muted_until
    mute.muted_by = current_user
    entry = audit_log.record_mute(
        db, server_id, current_user, user_id, body.duration_seconds, muted_until
    )
    db.commit()

    publisher.publish(
        mutes.MUTED_EVENT,
        {
            "serverId": str(server_id),
            "userId": str(user_id),
            "mutedUntil": mutes.iso_utc(muted_until),
        },
        x_correlation_id,
    )
    audit_log.announce_recorded(entry, x_correlation_id, publisher)
    return {"data": MuteOut(user_id=user_id, muted_until=muted_until, muted_by=current_user)}


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def unmute_member(
    server_id: uuid.UUID,
    user_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
    publisher: EventPublisher = Depends(get_event_publisher),
):
    """Lifts a mute before it expires (SCRUM-71).

    Idempotent, as revoking a ban: it asserts "not muted", so a missing mute
    answers 204 too, and only a missing server is a 404. The permission goes
    first, so the answer never tells someone without MODERATE_MEMBERS whether
    the user is muted.

    It does not ask the user to be a member: they may have left, and the mute
    outlives the membership (N4).

    One `DELETE ... RETURNING` and not a lookup plus an ORM delete: two
    moderators lifting at once both get 204, and the second matches no rows.
    The event is published only if the deleted row was still in force. An
    expired row is deleted all the same, but silently: for everyone it was no
    longer muted, and the audit log must not record that something already
    over was lifted. Its entry is written under the same condition, before the
    commit.
    """
    server = ownership.lock_server(db, server_id)
    if not server:
        raise HTTPException(status_code=404, detail="Servidor no encontrado")

    require_permission(
        db,
        server,
        current_user,
        permissions.MODERATE_MEMBERS,
        "No tenés permiso para levantar silencios en este servidor",
    )
    if not permissions.can_act_on(db, server, current_user, user_id):
        raise HTTPException(
            status_code=403,
            detail="No podés moderar a un miembro con jerarquía igual o superior a la tuya",
        )

    lifted_until = db.execute(
        delete(models.ServerMute)
        .where(models.ServerMute.server_id == server_id, models.ServerMute.user_id == user_id)
        .returning(models.ServerMute.muted_until)
    ).scalar_one_or_none()
    was_in_force = lifted_until is not None and lifted_until > utcnow()
    entry = audit_log.record_unmute(db, server_id, current_user, user_id) if was_in_force else None
    db.commit()

    if was_in_force:
        publisher.publish(
            mutes.UNMUTED_EVENT,
            {"serverId": str(server_id), "userId": str(user_id)},
            x_correlation_id,
        )
        audit_log.announce_recorded(entry, x_correlation_id, publisher)
