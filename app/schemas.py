import uuid
from datetime import datetime
from typing import Generic, TypeVar

from pydantic import BaseModel, Field, computed_field, field_validator

from app import mutes, permissions

T = TypeVar("T")


class DataResponse(BaseModel, Generic[T]):
    data: T


# --- Category ---


class CategoryOut(BaseModel):
    id: uuid.UUID
    server_id: uuid.UUID
    name: str
    position: int
    created_at: datetime

    model_config = {"from_attributes": True}


# --- Channel ---


class ChannelOut(BaseModel):
    id: uuid.UUID
    server_id: uuid.UUID
    category_id: uuid.UUID | None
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
    banner_url: str | None
    created_at: datetime
    channels: list[ChannelOut] = []
    categories: list[CategoryOut] = []

    #: Permisos de **quien hace la request** en este servidor, ya resueltos.
    #: Sin esto el cliente no tiene con qué decidir qué mostrar: calcularlos por
    #: su cuenta le exigiría conocer los roles del miembro y rehacer el OR, que
    #: es lo que el ADR-0011 deja solo en `community`. Lo completa el router,
    #: que es quien sabe quién llama.
    my_permissions: int = permissions.NONE

    #: Hasta cuándo está silenciado **quien hace la request**, en UTC. `None` si no
    #: lo está o si el silencio ya venció. Solo lo completa `GET /servers/{id}`:
    #: en el listado de servidores sería una consulta por servidor (N2).
    my_muted_until: datetime | None = None

    @computed_field
    @property
    def my_permission_names(self) -> list[str]:
        """Los permisos propios por nombre, para no replicar la tabla de bits."""
        return permissions.to_names(self.my_permissions)

    model_config = {"from_attributes": True}


# --- Role ---


class RoleOrderUpdate(BaseModel):
    """El orden completo de los roles, del más bajo al más alto, como lo devuelve el GET."""

    role_ids: list[uuid.UUID]


class RolePermissionsUpdate(BaseModel):
    """Permisos de un rol, por nombre.

    La API habla por nombre y nunca por el entero: nadie puede revisar en un PR
    qué habilita `permissions = 73`. El bitmask es un detalle de cómo se guarda
    (ADR-0011).
    """

    permissions: list[str]


class RoleOut(BaseModel):
    id: uuid.UUID
    server_id: uuid.UUID
    name: str
    is_default: bool
    permissions: int
    position: int
    created_at: datetime

    @computed_field
    @property
    def permission_names(self) -> list[str]:
        """El bitmask traducido, para que el cliente no replique la tabla."""
        return permissions.to_names(self.permissions)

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


class ServerMemberOut(BaseModel):
    """Un miembro tal como lo necesita una pantalla de roles.

    No lleva `id`: el de la fila de `server_members` no le sirve a nadie de
    afuera, porque los endpoints de asignación se dirigen por `user_id`.

    Tampoco lleva nombre ni avatar: son de `identity`. Duplicarlos acá sería
    guardar una copia que se desactualiza sola.
    """

    user_id: uuid.UUID
    joined_at: datetime
    roles: list[RoleOut] = []
    #: Hasta cuándo está silenciado, en UTC. `None` si no lo está o ya venció.
    muted_until: datetime | None = None


class BanOut(BaseModel):
    """A ban as the bans screen needs it.

    No `id`: the row id is useless outside, because the endpoints are addressed
    by `user_id`. No names either, for the banned user or for the moderator:
    they belong to `identity`.
    """

    user_id: uuid.UUID
    banned_by: uuid.UUID
    reason: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


# --- Ownership transfer ---


class OwnershipTransferCreate(BaseModel):
    """The member the owner proposes the server to (SCRUM-35)."""

    to_user_id: uuid.UUID


class OwnershipTransferOut(BaseModel):
    """An ownership transfer as the contract shows it, with the server name for the banner.

    No names of the users: they belong to `identity`.
    """

    server_id: uuid.UUID
    server_name: str
    from_user_id: uuid.UUID
    to_user_id: uuid.UUID
    status: str
    created_at: datetime
    resolved_at: datetime | None


class MuteCreate(BaseModel):
    """Body of `PUT /servers/{id}/mutes/{user_id}` (SCRUM-71).

    The client sends a duration, not a date: its clock decides nothing, the
    server computes `muted_until` (M2).
    """

    duration_seconds: int = Field(ge=mutes.MIN_DURATION_SECONDS, le=mutes.MAX_DURATION_SECONDS)


class MuteOut(BaseModel):
    """A mute as the moderator needs it right after creating it (N3).

    `muted_until` is the exact instant the server computed, in UTC, so the UI does
    not have to work it out with its own clock.
    """

    user_id: uuid.UUID
    muted_until: datetime
    muted_by: uuid.UUID

    model_config = {"from_attributes": True}
