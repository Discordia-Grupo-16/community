import uuid
from datetime import datetime

from pydantic import BaseModel


class AdminServerResponse(BaseModel):
    id: uuid.UUID
    name: str
    memberCount: int
    createdAt: datetime


class PaginationMeta(BaseModel):
    total: int
    limit: int
    offset: int


class AdminServerListResponse(BaseModel):
    data: list[AdminServerResponse]
    meta: PaginationMeta
