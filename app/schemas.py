import uuid
from datetime import datetime

from pydantic import BaseModel, field_validator

# --- Channel ---


class ChannelOut(BaseModel):
    id: uuid.UUID
    server_id: uuid.UUID
    name: str
    type: str
    topic: str | None
    position: int
    created_at: datetime

    model_config = {"from_attributes": True}


# --- Server ---


class ServerCreate(BaseModel):
    name: str
    description: str | None = None

    @field_validator("name")
    @classmethod
    def name_must_be_valid(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("El nombre no puede estar vacío")
        if len(v) > 100:
            raise ValueError("El nombre no puede superar los 100 caracteres")
        return v


class ServerOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    owner_id: uuid.UUID
    avatar_url: str | None
    created_at: datetime
    channels: list[ChannelOut] = []

    model_config = {"from_attributes": True}


# --- Role ---


class RoleOut(BaseModel):
    id: uuid.UUID
    server_id: uuid.UUID
    name: str
    is_default: bool
    permissions: int
    position: int
    created_at: datetime

    model_config = {"from_attributes": True}


# --- Invitation ---


class InvitationOut(BaseModel):
    id: uuid.UUID
    server_id: uuid.UUID
    code: str
    created_by: uuid.UUID
    expires_at: datetime | None
    max_uses: int | None
    uses: int
    created_at: datetime

    model_config = {"from_attributes": True}


# --- Member ---


class MemberOut(BaseModel):
    id: uuid.UUID
    server_id: uuid.UUID
    user_id: uuid.UUID
    joined_at: datetime

    model_config = {"from_attributes": True}
