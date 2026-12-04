import uuid
from datetime import datetime, timezone
from enum import StrEnum
from typing import Annotated, Generic, TypeVar

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    computed_field,
    field_validator,
)
from pydantic.alias_generators import to_camel

from app import mutes, permissions

T = TypeVar("T")


class DataResponse(BaseModel, Generic[T]):
    data: T


# A date in UTC ending in `Z`, with its microseconds: a report's `lastReportedAt`
# comes back as the review's `upTo`, and has to name the same instant.
UtcDatetime = Annotated[
    datetime,
    PlainSerializer(
        lambda dt: dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        return_type=str,
    ),
]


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


# --- Reports (ADR-0021) ---
#
# camelCase on the wire, as `procesos/convenciones.md` asks: the report endpoints
# are new, so they do not inherit the snake_case of the older ones.


class _CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)


class ReportTargetType(StrEnum):
    MESSAGE = "message"
    USER = "user"


class ReportCreate(_CamelModel):
    """Body of `POST /servers/{id}/reports`.

    The reason is a plain string here: its length is checked after the other
    rules, so the answer never tells a non-member whether their reason was valid.
    """

    target_type: ReportTargetType
    target_id: uuid.UUID
    channel_id: uuid.UUID | None = None
    reason: str = Field(max_length=2000)
    client_report_id: uuid.UUID


class ReportOut(_CamelModel):
    id: uuid.UUID
    server_id: uuid.UUID
    target_type: ReportTargetType
    target_id: uuid.UUID
    channel_id: uuid.UUID | None
    reason: str
    status: str
    created_at: UtcDatetime


class MyPendingReportOut(_CamelModel):
    pending: bool


class ReportEntryOut(_CamelModel):
    id: uuid.UUID
    reporter_id: uuid.UUID
    reason: str
    created_at: UtcDatetime


class ReportGroupOut(_CamelModel):
    target_type: ReportTargetType
    target_id: uuid.UUID
    channel_id: uuid.UUID | None
    count: int
    last_reported_at: UtcDatetime
    reports: list[ReportEntryOut]


class ReportGroupPageMeta(_CamelModel):
    next_cursor: str | None


class ReportGroupPageOut(_CamelModel):
    data: list[ReportGroupOut]
    meta: ReportGroupPageMeta


class ReportSummaryOut(_CamelModel):
    pending_groups: int


class ReportReviewCreate(_CamelModel):
    target_type: ReportTargetType
    target_id: uuid.UUID
    up_to: AwareDatetime


# --- Audit log ---
#
# snake_case on the wire, like the moderation endpoints it records. The dates go
# in UTC with `Z`.


class AuditLogEntryOut(BaseModel):
    """One entry. Each action carries only its fields; the others go as null.

    Only ids: names and photos are identity's, and the client resolves them.
    """

    id: uuid.UUID
    action: str
    actor_id: uuid.UUID
    target_user_id: uuid.UUID | None
    target_role_name: str | None
    ban_reason: str | None
    mute_duration_seconds: int | None
    muted_until: UtcDatetime | None
    created_at: UtcDatetime

    model_config = {"from_attributes": True}


class AuditLogPageMeta(BaseModel):
    has_more: bool


class AuditLogPage(BaseModel):
    data: list[AuditLogEntryOut]
    meta: AuditLogPageMeta
