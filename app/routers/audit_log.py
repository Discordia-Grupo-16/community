import uuid

from fastapi import APIRouter

router = APIRouter(prefix="/servers/{server_id}/audit-log", tags=["audit-log"])


@router.get("")
def list_audit_log(server_id: uuid.UUID):
    return None
