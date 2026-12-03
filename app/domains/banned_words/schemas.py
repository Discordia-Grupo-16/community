import uuid
import unicodedata

from pydantic import BaseModel, Field, field_validator


class BanWordRequest(BaseModel):
    word: str = Field(min_length=1, max_length=20)
    server_id: uuid.UUID

    @field_validator("word", mode="before")
    @classmethod
    def normalize_word(cls, word: object) -> object:
        if not isinstance(word, str):
            return word
        decomposed = unicodedata.normalize("NFD", word.strip().lower())
        return "".join(
            character
            for character in decomposed
            if unicodedata.category(character) != "Mn"
        )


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
