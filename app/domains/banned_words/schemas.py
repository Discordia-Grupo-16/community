import uuid

from pydantic import BaseModel


class BanWordRequest(BaseModel):
    word: str
    server_id: uuid.UUID


class BannedWordResponse(BaseModel):
    id: uuid.UUID
    server_id: uuid.UUID
    word: str


class PaginationMeta(BaseModel):
    total: int
    limit: int
    offset: int


class BannedWordWrapper(BaseModel):
    data: BannedWordResponse


class BannedWordListResponse(BaseModel):
    data: list[BannedWordResponse]
    meta: PaginationMeta
