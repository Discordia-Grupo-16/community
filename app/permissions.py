"""Modelo de permisos de un servidor (ADR-0011).

`community` es el único servicio que calcula permisos. Los demás reciben el
bitmask ya resuelto por el bus y solo chequean bits; por eso las reglas del OR,
del owner y de la jerarquía viven acá y en ningún otro lado.
"""

import uuid

from sqlalchemy.orm import Session

from app import models

# --- Bits ------------------------------------------------------------------
#
# Los números son fijos y no se reusan: el valor ya está guardado en la columna
# `roles.permissions` de todos los servidores, así que cambiar un bit de lugar
# le cambia los permisos a todo el mundo en silencio. Si un permiso se elimina,
# su bit queda libre para siempre.

VIEW_CHANNEL = 1 << 0
SEND_MESSAGES = 1 << 1
CONNECT = 1 << 2
MANAGE_CHANNELS = 1 << 3
MANAGE_ROLES = 1 << 4
KICK_MEMBERS = 1 << 5
BAN_MEMBERS = 1 << 6
MANAGE_SERVER = 1 << 7
ADMINISTRATOR = 1 << 8
#: Borrar mensajes de otros en los canales del servidor (SCRUM-45). Es de
#: moderación: no está en el rol por defecto.
MANAGE_MESSAGES = 1 << 9
#: Crear, listar y revocar las invitaciones del servidor ("Generar
#: invitación"). No está en el rol por defecto: hasta que alguien lo conceda,
#: invita solo el owner, como antes de que existiera el bit.
CREATE_INVITE = 1 << 10
#: Reaccionar a los mensajes (SCRUM-49). Lo chequea `chat`. Está en el rol por
#: defecto.
ADD_REACTIONS = 1 << 11
#: Mencionar a todo el servidor y a un rol (SCRUM-47). Lo chequea `chat`. No
#: está en el rol por defecto: avisarle a todos a la vez es un permiso aparte.
MENTION_EVERYONE = 1 << 12
#: Adjuntar archivos a los mensajes (SCRUM-48). Lo chequea `chat`. Está en el
#: rol por defecto.
ATTACH_FILES = 1 << 13
#: Silenciar temporalmente a un miembro (SCRUM-71) y editar las palabras
#: prohibidas (SCRUM-74). Es de moderación: no está en el rol por defecto.
MODERATE_MEMBERS = 1 << 14
#: Ver el registro de auditoría de moderación (SCRUM-72). No está en el rol
#: por defecto.
VIEW_AUDIT_LOG = 1 << 15

#: Nombre público de cada bit. Es lo que entienden la API y las pantallas: el
#: cliente manda `["VIEW_CHANNEL", "SEND_MESSAGES"]` y nunca el entero, que no
#: se puede leer ni revisar en un PR.
BY_NAME = {
    "VIEW_CHANNEL": VIEW_CHANNEL,
    "SEND_MESSAGES": SEND_MESSAGES,
    "CONNECT": CONNECT,
    "MANAGE_CHANNELS": MANAGE_CHANNELS,
    "MANAGE_ROLES": MANAGE_ROLES,
    "KICK_MEMBERS": KICK_MEMBERS,
    "BAN_MEMBERS": BAN_MEMBERS,
    "MANAGE_SERVER": MANAGE_SERVER,
    "ADMINISTRATOR": ADMINISTRATOR,
    "MANAGE_MESSAGES": MANAGE_MESSAGES,
    "CREATE_INVITE": CREATE_INVITE,
    "ADD_REACTIONS": ADD_REACTIONS,
    "MENTION_EVERYONE": MENTION_EVERYONE,
    "ATTACH_FILES": ATTACH_FILES,
    "MODERATE_MEMBERS": MODERATE_MEMBERS,
    "VIEW_AUDIT_LOG": VIEW_AUDIT_LOG,
}

#: Todos los bits definidos. Es lo que tiene el owner, y lo que implica
#: ADMINISTRATOR.
ALL = 0
for _bit in BY_NAME.values():
    ALL |= _bit

#: Lo que recibe un miembro que entra a un servidor sin rol por defecto.
NONE = 0


def to_names(permissions: int) -> list[str]:
    """Traduce un bitmask a la lista de nombres que expone la API.

    Devuelve los nombres en el orden de `BY_NAME`, que es el de los bits, para
    que dos respuestas con los mismos permisos sean siempre iguales.
    """
    return [name for name, bit in BY_NAME.items() if permissions & bit]


def from_names(names: list[str]) -> int:
    """Arma el bitmask a partir de los nombres recibidos por la API.

    Lanza `ValueError` ante un nombre desconocido en vez de ignorarlo: un
    permiso mal escrito que se descarta en silencio deja al rol con menos
    permisos de los que el usuario creyó haberle dado.
    """
    permissions = NONE
    for name in names:
        if name not in BY_NAME:
            raise ValueError(f"Permiso desconocido: {name}")
        permissions |= BY_NAME[name]
    return permissions


def has(permissions: int, required: int) -> bool:
    """Indica si un bitmask habilita `required`.

    ADMINISTRATOR implica todo el resto, y se resuelve acá para que ningún
    endpoint tenga que acordarse de chequearlo aparte.
    """
    if permissions & ADMINISTRATOR:
        return True
    return permissions & required == required


# --- Permisos efectivos ----------------------------------------------------


def effective(db: Session, server: models.Server, user_id: uuid.UUID) -> int:
    """Permisos efectivos de un usuario en un servidor.

    Es el OR de los permisos de todos sus roles. El owner los tiene todos sin
    depender de ningún rol, y quien no es miembro no tiene ninguno.
    """
    if server.owner_id == user_id:
        return ALL

    member = _member(db, server.id, user_id)
    if member is None:
        return NONE

    permissions = NONE
    for role in _roles_of(db, member.id):
        permissions |= role.permissions or NONE

    # Un rol con ADMINISTRATOR habilita todo: se expande acá para que el
    # bitmask que viaja por el bus ya diga la verdad completa y `chat` no tenga
    # que conocer esta regla.
    if permissions & ADMINISTRATOR:
        return ALL
    return permissions


def member_has(db: Session, server: models.Server, user_id: uuid.UUID, required: int) -> bool:
    """Atajo de `has(effective(...), required)`, que es el chequeo de siempre."""
    return has(effective(db, server, user_id), required)


def effective_if_role_changes(
    db: Session,
    server: models.Server,
    user_id: uuid.UUID,
    role_id: uuid.UUID,
    new_permissions: int,
) -> int:
    """Permisos que tendría el usuario si ese rol pasara a valer `new_permissions`.

    Responde la pregunta del CA2 de SCRUM-61 —"¿me estoy quitando a mí mismo la
    administración?"— sin tocar la base: escribir el cambio para después
    deshacerlo dejaría la transacción a medias si algo falla en el medio.

    Para quien no tiene ese rol el resultado es el de siempre, porque editarlo
    no le cambia nada.
    """
    if server.owner_id == user_id:
        return ALL

    member = _member(db, server.id, user_id)
    if member is None:
        return NONE

    permissions = NONE
    for role in _roles_of(db, member.id):
        permissions |= new_permissions if role.id == role_id else (role.permissions or NONE)

    if permissions & ADMINISTRATOR:
        return ALL
    return permissions


# --- Jerarquía -------------------------------------------------------------


def highest_position(db: Session, server: models.Server, user_id: uuid.UUID) -> int:
    """Posición del rol más alto de un usuario, para comparar jerarquías.

    Un usuario sin roles queda en -1, por debajo de cualquier rol existente
    (la posición más baja que asigna `create_role` es 0). El owner no pasa por
    acá: `can_act_on` lo resuelve antes.
    """
    member = _member(db, server.id, user_id)
    if member is None:
        return -1

    positions = [role.position or 0 for role in _roles_of(db, member.id)]
    return max(positions, default=-1)


def can_act_on(
    db: Session, server: models.Server, actor_id: uuid.UUID, target_id: uuid.UUID
) -> bool:
    """Indica si `actor` puede moderar a `target` según la jerarquía.

    La regla es la del ADR-0011: hace falta estar estrictamente por encima.
    Empatar no alcanza, porque si no dos miembros del mismo rol podrían
    expulsarse entre ellos.

    No mira permisos: el llamador chequea KICK_MEMBERS o BAN_MEMBERS por su
    cuenta. Son dos preguntas distintas y juntarlas esconde cuál de las dos
    falló.
    """
    # El owner no es moderable por nadie, ni siquiera por un administrador: es
    # la única garantía de que un servidor no se queda sin dueño.
    if server.owner_id == target_id:
        return False
    if server.owner_id == actor_id:
        return True

    return highest_position(db, server, actor_id) > highest_position(db, server, target_id)


def can_assign_role(
    db: Session, server: models.Server, actor_id: uuid.UUID, role: models.Role
) -> bool:
    """Indica si `actor` puede dar o quitar ese rol.

    Hace falta estar estrictamente por encima del rol, por la misma razón que
    `can_act_on`: sin esta regla, cualquiera con MANAGE_ROLES se asignaría el
    rol de administrador y escalaría solo. El CA3 de SCRUM-62 pide el permiso;
    esto además impide usarlo para subir de nivel.

    No mira MANAGE_ROLES: el llamador lo chequea aparte, para que un 403 diga
    cuál de las dos cosas faltó.
    """
    if server.owner_id == actor_id:
        return True
    return highest_position(db, server, actor_id) > (role.position or 0)


# --- Rol por defecto (SCRUM-63) --------------------------------------------

#: Nombre del rol que se crea con el servidor y que reciben los que se unen.
#: Se llama así porque lo tiene todo el mundo, incluido el owner: si el owner
#: no lo tuviera, el nombre sería mentira.
DEFAULT_ROLE_NAME = "everyone"

#: Permisos con los que nace ese rol. Ver, escribir y entrar a los canales de
#: voz, porque un miembro nuevo que puede leer pero no hablar no es un default
#: razonable en una app de chat, y porque la historia pide un acceso base "sin
#: intervención manual": cualquier cosa menos que esto obliga al dueño a
#: asignar un rol a cada persona que entra. El dueño puede editarlo después
#: como cualquier otro rol (SCRUM-61).
#:
#: Reaccionar y adjuntar entran por la misma razón: son parte de escribir en
#: un canal, y un servidor nuevo donde nadie puede hacerlo parece roto. Los
#: servidores que ya existían los reciben con la migración `f1a3c5e7b9d2`.
DEFAULT_ROLE_PERMISSIONS = VIEW_CHANNEL | SEND_MESSAGES | CONNECT | ADD_REACTIONS | ATTACH_FILES


def default_role(db: Session, server_id: uuid.UUID) -> models.Role | None:
    """El rol por defecto del servidor, o None si no tiene ninguno.

    Devolver None es un estado válido: el CA1 de SCRUM-63 está escrito como
    "dado que un servidor tiene configurado un rol por defecto", así que un
    servidor sin ninguno simplemente no asigna nada al entrar.
    """
    return (
        db.query(models.Role)
        .filter(models.Role.server_id == server_id, models.Role.is_default.is_(True))
        .first()
    )


# --- Evento ----------------------------------------------------------------

#: Lo que `community` publica cuando cambian los permisos de alguien. `chat` lo
#: consume en su cola compartida y guarda el bitmask en su proyección.
CHANGED_EVENT = "community.member.permissions-changed"


def changed_event(db: Session, server: models.Server, user_ids: list[uuid.UUID]) -> dict:
    """Arma el payload de `community.member.permissions-changed` (ADR-0011).

    Va **un evento por cambio** con todos los miembros afectados, y no uno por
    miembro: editar un rol que tienen cincuenta personas publica un evento con
    cincuenta entradas. Los permisos viajan ya resueltos para que el consumidor
    no tenga que rehacer el OR ni conocer la jerarquía.

    Cada entrada lleva además `roleIds`: los ids de **todos** los roles que el
    miembro tiene en ese momento, incluido el rol por defecto, que se le asigna
    como cualquier otro. `chat` los usa solo para resolver una mención a un rol
    (`<@&roleId>`, SCRUM-47): sigue sin rehacer el OR ni saber qué permite cada
    rol. Una lista vacía es un miembro sin roles, o alguien que ya no es
    miembro.

    Los repetidos se descartan conservando el orden recibido. Aplicar dos veces
    el mismo miembro no rompe nada —el consumidor es idempotente— pero infla el
    mensaje y confunde a quien lo lee en la management UI del broker.
    """
    unique = list(dict.fromkeys(user_ids))
    return {
        "serverId": str(server.id),
        "members": [
            {
                "userId": str(user_id),
                "permissions": effective(db, server, user_id),
                "roleIds": role_ids(db, server, user_id),
            }
            for user_id in unique
        ],
    }


def role_ids(db: Session, server: models.Server, user_id: uuid.UUID) -> list[str]:
    """Ids de todos los roles de un miembro, ordenados para que el payload sea estable.

    El owner no depende de ningún rol para sus permisos, pero puede tener
    roles asignados, y una mención a ese rol también lo avisa a él. Quien no es
    miembro no tiene ninguno.
    """
    member = _member(db, server.id, user_id)
    if member is None:
        return []
    return sorted(str(role.id) for role in _roles_of(db, member.id))


# --- Consultas internas ----------------------------------------------------


def _member(db: Session, server_id: uuid.UUID, user_id: uuid.UUID) -> models.ServerMember | None:
    return (
        db.query(models.ServerMember)
        .filter(
            models.ServerMember.server_id == server_id,
            models.ServerMember.user_id == user_id,
        )
        .first()
    )


def _roles_of(db: Session, member_id: uuid.UUID) -> list[models.Role]:
    return (
        db.query(models.Role)
        .join(models.MemberRole, models.MemberRole.role_id == models.Role.id)
        .filter(models.MemberRole.member_id == member_id)
        .all()
    )
