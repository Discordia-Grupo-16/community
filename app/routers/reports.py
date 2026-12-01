import base64
import binascii
import json
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app import models, permissions, reports
from app.database import get_db
from app.dependencies import get_current_user, require_permission
from app.events import EventPublisher, get_event_publisher
from app.schemas import (
    DataResponse,
    MyPendingReportOut,
    ReportCreate,
    ReportEntryOut,
    ReportGroupOut,
    ReportGroupPageMeta,
    ReportGroupPageOut,
    ReportOut,
    ReportReviewCreate,
    ReportSummaryOut,
    ReportTargetType,
)

router = APIRouter(prefix="/servers/{server_id}", tags=["reports"])

NOT_MEMBER = "No sos miembro de este servidor"
NO_PERMISSION = "No tenés permiso para ver los reportes"


def _server_or_404(db: Session, server_id: uuid.UUID) -> models.Server:
    server = db.get(models.Server, server_id)
    if server is None:
        raise HTTPException(status_code=404, detail="Servidor no encontrado")
    return server


def _require_member(db: Session, server: models.Server, user_id: uuid.UUID) -> None:
    if not reports.is_member(db, server, user_id):
        raise HTTPException(status_code=403, detail=NOT_MEMBER)


@router.get("/reports/mine", response_model=DataResponse[MyPendingReportOut])
def my_pending_report(
    server_id: uuid.UUID,
    target_type: ReportTargetType = Query(alias="targetType"),
    target_id: uuid.UUID = Query(alias="targetId"),
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
):
    """Whether the caller already has a pending report on that message or user.

    The client asks before opening the form. Only the caller's own reports count:
    it never tells whether someone else reported the same thing.
    """
    server = _server_or_404(db, server_id)
    _require_member(db, server, current_user)
    pending = reports.has_pending(
        db, server.id, current_user, reports.GroupKey(target_type.value, target_id)
    )
    return {"data": MyPendingReportOut(pending=pending)}


@router.post("/reports", response_model=DataResponse[ReportOut])
def create_report(
    server_id: uuid.UUID,
    body: ReportCreate,
    response: Response,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
    publisher: EventPublisher = Depends(get_event_publisher),
):
    """Reports a message or a user to the server's moderators (ADR-0020).

    Any member can report; no permission bit is needed, and a muted member can
    too. The checks go in an order that never tells someone what they cannot
    see: server, membership, suspension, then the target, and the reason last.

    A message is not looked up: it is chat's, and chat keeps its own copy when it
    consumes `community.report.created`. Here only its channel is checked.

    Answers 201 with the new report, 200 with the existing one when it is a retry
    of the same submission (same `clientReportId`), and 409 when the caller
    already has a pending report on the same thing. Publishes only on the 201,
    after the commit.
    """
    server = _server_or_404(db, server_id)
    _require_member(db, server, current_user)
    if server.is_suspended:
        raise HTTPException(status_code=403, detail="El servidor está suspendido")

    if body.target_type is ReportTargetType.MESSAGE:
        _check_message_target(db, server, current_user, body)
    else:
        _check_user_target(db, server, current_user, body)

    try:
        reason = reports.normalize_reason(body.reason)
    except reports.InvalidReportReason as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None

    report = models.Report(
        server_id=server.id,
        reporter_id=current_user,
        target_type=body.target_type.value,
        target_id=body.target_id,
        channel_id=body.channel_id,
        reason=reason,
        client_report_id=body.client_report_id,
    )
    try:
        stored, created = reports.create_report(db, report)
    except reports.ReportAlreadyPending:
        what = "mensaje" if body.target_type is ReportTargetType.MESSAGE else "usuario"
        raise HTTPException(
            status_code=409, detail=f"Ya tenés un reporte pendiente sobre este {what}"
        ) from None
    db.commit()

    if created:
        publisher.publish(reports.CREATED_EVENT, reports.created_event(stored), x_correlation_id)
        response.status_code = status.HTTP_201_CREATED
    return {"data": ReportOut.model_validate(stored)}


def _check_message_target(
    db: Session, server: models.Server, user_id: uuid.UUID, body: ReportCreate
) -> None:
    if body.channel_id is None:
        raise HTTPException(status_code=422, detail="Falta el canal del mensaje")
    channel = db.get(models.Channel, body.channel_id)
    if channel is None or channel.server_id != server.id:
        raise HTTPException(status_code=404, detail="Ese mensaje ya no existe")
    if not permissions.member_has(db, server, user_id, permissions.VIEW_CHANNEL):
        raise HTTPException(status_code=403, detail="No tenés acceso a ese canal")


def _check_user_target(
    db: Session, server: models.Server, user_id: uuid.UUID, body: ReportCreate
) -> None:
    if body.channel_id is not None:
        raise HTTPException(status_code=422, detail="Un reporte de usuario no lleva canal")
    if body.target_id == user_id:
        raise HTTPException(status_code=422, detail="No podés reportarte a vos mismo")
    if not reports.is_member(db, server, body.target_id):
        raise HTTPException(status_code=404, detail="Ese usuario ya no es miembro del servidor")


def _require_moderator(db: Session, server: models.Server, user_id: uuid.UUID) -> None:
    """MODERATE_MEMBERS, which ADMINISTRATOR and the owner include (ADR-0011).

    A non-member has no permissions, so they get the same 403.
    """
    require_permission(db, server, user_id, permissions.MODERATE_MEMBERS, NO_PERMISSION)


def _encode_cursor(cursor: reports.GroupCursor) -> str:
    raw = json.dumps(
        [
            cursor.last_reported_at.isoformat(),
            cursor.key.target_type,
            str(cursor.key.target_id),
        ]
    )
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def _decode_cursor(value: str) -> reports.GroupCursor:
    try:
        padded = value + "=" * (-len(value) % 4)
        at, target_type, target_id = json.loads(base64.urlsafe_b64decode(padded))
        last_reported_at = datetime.fromisoformat(at)
        if last_reported_at.tzinfo is None or target_type not in {"message", "user"}:
            raise ValueError
        return reports.GroupCursor(
            last_reported_at, reports.GroupKey(target_type, uuid.UUID(target_id))
        )
    except (ValueError, TypeError, binascii.Error, json.JSONDecodeError):
        raise HTTPException(status_code=422, detail="El cursor no es válido") from None


@router.get("/report-groups", response_model=ReportGroupPageOut)
def list_report_groups(
    server_id: uuid.UUID,
    before: str | None = Query(default=None),
    limit: int = Query(default=reports.DEFAULT_GROUP_PAGE, ge=1, le=reports.MAX_GROUP_PAGE),
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
):
    """The pending groups, newest report first, paged by an opaque cursor.

    Only for moderators: who reported what is moderation data. A suspended server
    can still be read. No names and no message content: the client gets them from
    identity and from chat.
    """
    server = _server_or_404(db, server_id)
    _require_moderator(db, server, current_user)
    after = _decode_cursor(before) if before else None

    groups, next_cursor = reports.pending_groups(db, server.id, after, limit)
    return ReportGroupPageOut(
        data=[
            ReportGroupOut(
                target_type=group.key.target_type,
                target_id=group.key.target_id,
                channel_id=group.channel_id,
                count=group.count,
                last_reported_at=group.last_reported_at,
                reports=[ReportEntryOut.model_validate(r) for r in group.reports],
            )
            for group in groups
        ],
        meta=ReportGroupPageMeta(next_cursor=_encode_cursor(next_cursor) if next_cursor else None),
    )


@router.get("/report-summary", response_model=DataResponse[ReportSummaryOut])
def report_summary(
    server_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
):
    """How many groups are pending: the moderators' counter. Groups, not reports."""
    server = _server_or_404(db, server_id)
    _require_moderator(db, server, current_user)
    return {"data": ReportSummaryOut(pending_groups=reports.count_pending_groups(db, server.id))}


@router.post("/report-reviews", status_code=status.HTTP_204_NO_CONTENT)
def review_report_group(
    server_id: uuid.UUID,
    body: ReportReviewCreate,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
    publisher: EventPublisher = Depends(get_event_publisher),
):
    """Marks a group as reviewed up to `upTo`, the newest report on the moderator's card.

    A report created later stays pending, so the group comes back. Idempotent:
    reviewing what is already reviewed answers 204 and publishes nothing. While
    the server is suspended nobody reviews.
    """
    server = _server_or_404(db, server_id)
    _require_moderator(db, server, current_user)
    if server.is_suspended:
        raise HTTPException(status_code=403, detail="El servidor está suspendido")

    key = reports.GroupKey(body.target_type.value, body.target_id)
    changed = reports.review_group(db, server.id, key, body.up_to, current_user)
    db.commit()

    if changed:
        publisher.publish(
            reports.REVIEWED_EVENT,
            {
                "serverId": str(server.id),
                "targetType": key.target_type,
                "targetId": str(key.target_id),
                "reviewedCount": changed,
            },
            x_correlation_id,
        )
