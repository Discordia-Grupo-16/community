import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app import audit_log, models, permissions
from app.database import get_db
from app.dependencies import get_current_user, require_permission
from app.schemas import AuditLogEntryOut, AuditLogPage, AuditLogPageMeta

router = APIRouter(prefix="/servers/{server_id}/audit-log", tags=["audit-log"])


@router.get("", response_model=AuditLogPage)
def list_audit_log(
    server_id: uuid.UUID,
    before: str | None = Query(default=None),
    limit: str | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
):
    """The server's moderation audit log, newest first.

    The checks go in this order so nobody learns anything they cannot see: the
    server exists, the caller has VIEW_AUDIT_LOG (ADMINISTRATOR and the owner
    have it), the server is not suspended, and only then the parameters. That is
    why `before` and `limit` are read as plain strings and validated here, after
    the permission, instead of by FastAPI before the handler runs.

    Only ids: names and photos are identity's. The ban reason goes to anyone
    with the bit, with or without BAN_MEMBERS, and it is never logged.
    """
    server = db.get(models.Server, server_id)
    if server is None:
        raise HTTPException(status_code=404, detail="Servidor no encontrado")

    require_permission(
        db,
        server,
        current_user,
        permissions.VIEW_AUDIT_LOG,
        "No tenés permiso para ver el registro de auditoría",
    )
    if server.is_suspended:
        raise HTTPException(status_code=403, detail="El servidor está suspendido")

    size = _page_size(limit)
    cursor = _cursor(before)
    try:
        entries, has_more = audit_log.page(db, server.id, cursor, size)
    except audit_log.UnknownCursor:
        raise HTTPException(
            status_code=422, detail="`before` no es una entrada de este servidor"
        ) from None

    return AuditLogPage(
        data=[AuditLogEntryOut.model_validate(entry) for entry in entries],
        meta=AuditLogPageMeta(has_more=has_more),
    )


def _page_size(raw: str | None) -> int:
    if raw is None:
        return audit_log.PAGE_SIZE_DEFAULT
    try:
        size = int(raw)
    except ValueError:
        size = 0
    if not 1 <= size <= audit_log.PAGE_SIZE_MAX:
        raise HTTPException(
            status_code=422,
            detail=f"`limit` tiene que estar entre 1 y {audit_log.PAGE_SIZE_MAX}",
        )
    return size


def _cursor(raw: str | None) -> uuid.UUID | None:
    if raw is None:
        return None
    try:
        return uuid.UUID(raw)
    except ValueError:
        raise HTTPException(
            status_code=422, detail="`before` no es una entrada de este servidor"
        ) from None
