import uuid

from fastapi import APIRouter, Depends, Form, Header, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import audit_log, models, ownership, permissions, role_deletion, role_order
from app.database import get_db
from app.dependencies import get_current_user, require_permission
from app.events import EventPublisher, get_event_publisher
from app.schemas import DataResponse, RoleOrderUpdate, RoleOut, RolePermissionsUpdate

router = APIRouter(prefix="/servers/{server_id}/roles", tags=["roles"])


def _get_server_or_404(server_id: uuid.UUID, db: Session):
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=404, detail="Servidor no encontrado")
    return server


def _get_role_or_404(role_id: uuid.UUID, server_id: uuid.UUID, db: Session):
    role = (
        db.query(models.Role)
        .filter(models.Role.id == role_id, models.Role.server_id == server_id)
        .first()
    )
    if not role:
        raise HTTPException(status_code=404, detail="Ese rol ya no existe")
    return role


def _require_member(db: Session, server_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """Corta con 403 si el usuario no es miembro del servidor.

    Mismo mensaje que `GET /members/`: ver los roles de un servidor y ver sus
    miembros son la misma clase de pregunta, y los bitmasks dicen qué puede
    hacer cada rol, así que no son dato público para cualquier autenticado que
    conozca un UUID.
    """
    member = (
        db.query(models.ServerMember)
        .filter(
            models.ServerMember.server_id == server_id,
            models.ServerMember.user_id == user_id,
        )
        .first()
    )
    if member is None:
        raise HTTPException(status_code=403, detail="No sos miembro de este servidor")


def _require_manage_roles(db: Session, server, current_user: uuid.UUID):
    """Crear y editar roles pide MANAGE_ROLES (ADR-0011)."""
    require_permission(
        db,
        server,
        current_user,
        permissions.MANAGE_ROLES,
        "No tenés permiso para gestionar los roles de este servidor",
    )


def _make_room_at_the_bottom(db: Session, server_id: uuid.UUID) -> int:
    """Hace lugar para un rol nuevo abajo de la jerarquía y devuelve su posición.

    Un rol nuevo nace **justo encima del rol por defecto**, y todo lo que estaba
    encima sube un lugar. El rol por defecto es el `everyone` que tiene todo el
    mundo (SCRUM-63): un rol por debajo de ese no le sirve a nadie para moderar,
    porque la regla 4 del ADR-0011 pide estar *estrictamente* por encima. Ver
    `docs/adr/0001-posicion-de-los-roles-nuevos.md`.

    Desde que se puede reordenar (SCRUM-65), puede haber roles por debajo del rol
    por defecto: esos quedan donde están. Sin rol por defecto, el rol nuevo nace
    encima del más bajo. Ver `docs/adr/0002-reordenar-la-jerarquia-de-roles.md`.

    Las posiciones quedan distintas entre sí, que es lo que la jerarquía
    necesita para no empatar.
    """
    default = permissions.default_role(db, server_id)
    if default is not None:
        floor = default.position or 0
    else:
        floor = (
            db.query(func.min(models.Role.position))
            .filter(models.Role.server_id == server_id)
            .scalar()
        )
    if floor is None:
        # Un servidor sin ningún rol. No pasa con los que crea este servicio,
        # que nacen con `everyone`, pero sí con los que quedaron de antes.
        return 0

    db.query(models.Role).filter(
        models.Role.server_id == server_id,
        models.Role.position > floor,
    ).update(
        {models.Role.position: models.Role.position + 1},
        synchronize_session=False,
    )
    db.flush()
    return floor + 1


@router.put("/order", response_model=DataResponse[list[RoleOut]])
def reorder_roles(
    server_id: uuid.UUID,
    body: RoleOrderUpdate,
    response: Response,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    if_match: str | None = Header(default=None),
    x_correlation_id: str = Header(default=""),
    publisher: EventPublisher = Depends(get_event_publisher),
):
    """Reordena la jerarquía de roles (SCRUM-65, Reordenar jerarquía de roles).

    Los chequeos y la renumeración viven en `role_order`; acá se resuelve el
    servidor, se commitea y se publica después del commit, solo si el orden
    cambió. Va antes de las rutas con `/{role_id}`, igual que el resto de los
    segmentos fijos.
    """
    server = _get_server_or_404(server_id, db)
    roles, changed = role_order.reorder(db, server, current_user, body.role_ids, if_match)
    if changed:
        db.commit()
        role_order.announce_reordered(server, x_correlation_id, publisher)
    response.headers["ETag"] = role_order.order_etag(roles)
    return {"data": roles}


@router.post("/", response_model=DataResponse[RoleOut], status_code=status.HTTP_201_CREATED)
def create_role(
    server_id: uuid.UUID,
    name: str = Form(...),
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
):
    """Crea un rol sin permisos y en el punto más bajo de la jerarquía.

    Sin permisos para que crear un rol nunca sea una forma indirecta de
    conceder algo: los permisos se le dan después con el `PATCH`, que sí chequea
    jerarquía. Abajo por lo que explica `_make_room_at_the_bottom`.
    """
    name = name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="El nombre del rol no puede estar vacío")
    if len(name) > 100:
        raise HTTPException(
            status_code=422, detail="El nombre del rol no puede superar los 100 caracteres"
        )

    server = _get_server_or_404(server_id, db)
    _require_manage_roles(db, server, current_user)

    # El lock serializa la creación con un reorden del mismo servidor: si no,
    # el rol nuevo podría quedar a la misma altura que otro.
    ownership.lock_server(db, server_id)
    position = _make_room_at_the_bottom(db, server_id)

    role = models.Role(
        server_id=server_id,
        name=name,
        permissions=0,
        position=position,
    )
    db.add(role)
    db.commit()
    db.refresh(role)
    return {"data": role}


@router.patch("/{role_id}", response_model=DataResponse[RoleOut])
def update_role_permissions(
    server_id: uuid.UUID,
    role_id: uuid.UUID,
    payload: RolePermissionsUpdate,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
    publisher: EventPublisher = Depends(get_event_publisher),
):
    """Edita los permisos de un rol (SCRUM-61).

    El cuerpo va en JSON y no como formulario, a diferencia del resto de este
    router: una lista de nombres en `multipart/form-data` es frágil de armar y
    de leer, y el contrato de INF-01 ya usa `application/json` para todo lo que
    no lleva archivos.
    """
    server = _get_server_or_404(server_id, db)

    # CA3: hace falta MANAGE_ROLES.
    _require_manage_roles(db, server, current_user)

    role = _get_role_or_404(role_id, server_id, db)

    # La jerarquía, por la misma razón que al asignar: sin esto, cualquiera con
    # MANAGE_ROLES se agrega ADMINISTRATOR a su propio rol y escala solo. Pide
    # estar estrictamente por encima, así que nadie edita su propio rol más
    # alto. El owner no pasa por acá.
    if not permissions.can_assign_role(db, server, current_user, role):
        raise HTTPException(
            status_code=403,
            detail="No podés editar un rol que está en tu misma posición o por encima",
        )

    try:
        new_permissions = permissions.from_names(payload.permissions)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # Nadie concede ADMINISTRATOR si no lo tiene. La jerarquía impide
    # escalarse a uno mismo, pero no impedía fabricar un administrador: con
    # solo MANAGE_ROLES se podía editar un rol de menor posición para darle
    # ADMINISTRATOR y asignárselo a un miembro por debajo.
    #
    # Es el único bit con esta regla, a propósito. Los demás se pueden otorgar
    # sin tenerlos: un administrador de roles cuyo rol no incluye
    # SEND_MESSAGES tiene que poder dárselo a otros, y ese caso está probado.
    # ADMINISTRATOR es distinto porque concede todo lo demás, incluido
    # MANAGE_ROLES: regalarlo es regalar el servidor.
    if (
        server.owner_id != current_user
        and permissions.has(new_permissions, permissions.ADMINISTRATOR)
        and not permissions.has(role.permissions or permissions.NONE, permissions.ADMINISTRATOR)
        and not permissions.has(
            permissions.effective(db, server, current_user), permissions.ADMINISTRATOR
        )
    ):
        raise HTTPException(
            status_code=403,
            detail="No podés conceder ADMINISTRATOR si no lo tenés",
        )

    # CA2: nadie se deja a sí mismo sin administración, que es lo que evita que
    # el servidor quede sin nadie que pueda administrarlo. Se mira el resultado
    # efectivo y no solo este rol: si otro rol suyo le sigue dando
    # ADMINISTRATOR, el cambio es inofensivo y se permite.
    if permissions.has(permissions.effective(db, server, current_user), permissions.ADMINISTRATOR):
        resulting = permissions.effective_if_role_changes(
            db, server, current_user, role.id, new_permissions
        )
        if not permissions.has(resulting, permissions.ADMINISTRATOR):
            raise HTTPException(
                status_code=409,
                detail=(
                    "No podés quitarte a vos mismo la administración: el servidor "
                    "quedaría sin nadie que pueda administrarlo"
                ),
            )

    role.permissions = new_permissions
    db.commit()
    db.refresh(role)

    # CA1: los nuevos permisos valen de inmediato para todos los que tienen el
    # rol, así que se les recalcula y se publica el cambio en un solo evento.
    affected = role_deletion.members_with_role(db, role.id)
    if affected:
        publisher.publish(
            permissions.CHANGED_EVENT,
            permissions.changed_event(db, server, affected),
            x_correlation_id,
        )

    return {"data": role}


@router.delete("/{role_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_role(
    server_id: uuid.UUID,
    role_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
    publisher: EventPublisher = Depends(get_event_publisher),
):
    """Elimina un rol y sus asignaciones (SCRUM-64, Eliminar rol).

    Los chequeos y el borrado viven en `role_deletion`; acá se resuelve el
    servidor, se commitea y se publica después del commit.

    Toma el lock del servidor, así dos eliminaciones simultáneas del mismo rol
    dejan una sola entrada en el registro de auditoría: la segunda espera y
    responde 404. La entrada guarda el nombre que tenía el rol, leído antes de
    borrarlo, y va en la misma transacción que el borrado.
    """
    server = ownership.lock_server(db, server_id)
    if not server:
        raise HTTPException(status_code=404, detail="Servidor no encontrado")
    role_name = db.scalar(
        select(models.Role.name).where(
            models.Role.id == role_id, models.Role.server_id == server.id
        )
    )
    affected = role_deletion.delete(db, server, current_user, role_id)
    entry = audit_log.record_role_delete(db, server.id, current_user, role_name)
    db.commit()
    role_deletion.announce_deleted(db, server, role_id, affected, x_correlation_id, publisher)
    audit_log.announce_recorded(entry, x_correlation_id, publisher)


def _member_or_404(db: Session, server_id: uuid.UUID, user_id: uuid.UUID):
    member = (
        db.query(models.ServerMember)
        .filter(
            models.ServerMember.server_id == server_id,
            models.ServerMember.user_id == user_id,
        )
        .first()
    )
    if not member:
        raise HTTPException(status_code=404, detail="El usuario no es miembro de este servidor")
    return member


def _authorize_assignment(
    db: Session,
    server: models.Server,
    actor: uuid.UUID,
    target: uuid.UUID,
    role: models.Role,
) -> None:
    """Chequea las dos condiciones de jerarquía de dar o quitar un rol.

    Separadas a propósito: cada una devuelve su propio mensaje, porque "el rol
    está por encima tuyo" y "el miembro está por encima tuyo" se arreglan de
    formas distintas.

    MANAGE_ROLES lo chequea el llamador antes de resolver el rol y el miembro,
    para no filtrarle a quien no tiene permiso qué roles y qué miembros existen.
    """
    if not permissions.can_assign_role(db, server, actor, role):
        raise HTTPException(
            status_code=403,
            detail="No podés gestionar un rol que está en tu misma posición o por encima",
        )
    if not permissions.can_act_on(db, server, actor, target):
        raise HTTPException(
            status_code=403,
            detail="No podés gestionar los roles de un miembro con jerarquía igual o superior",
        )


def _announce(
    db: Session, server, user_id: uuid.UUID, correlation_id: str, publisher: EventPublisher
) -> None:
    publisher.publish(
        permissions.CHANGED_EVENT,
        permissions.changed_event(db, server, [user_id]),
        correlation_id,
    )


@router.put("/{role_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def assign_role(
    server_id: uuid.UUID,
    role_id: uuid.UUID,
    user_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
    publisher: EventPublisher = Depends(get_event_publisher),
):
    """Le da un rol a un miembro (CA1 de SCRUM-62).

    Es idempotente: asignar dos veces el mismo rol deja el mismo estado y
    responde igual. Repetir una asignación no es un error del cliente, y el
    front puede reintentar sin pensarlo.
    """
    server = _get_server_or_404(server_id, db)
    # El permiso antes que los 404, igual que en el PATCH y en PUT /default:
    # si no, alguien sin permiso puede distinguir qué roles y qué miembros
    # existen por el código de respuesta.
    _require_manage_roles(db, server, current_user)
    role = _get_role_or_404(role_id, server_id, db)
    member = _member_or_404(db, server_id, user_id)
    _authorize_assignment(db, server, current_user, user_id, role)

    already = (
        db.query(models.MemberRole)
        .filter(
            models.MemberRole.member_id == member.id,
            models.MemberRole.role_id == role.id,
        )
        .first()
    )
    if already:
        return

    db.add(models.MemberRole(member_id=member.id, role_id=role.id))
    try:
        db.commit()
    except IntegrityError:
        # Otra request cambió algo entre los chequeos y el commit. Si eliminaron
        # el rol o el miembro se fue, falla la clave foránea y se responde el
        # mismo 404 que si ya no estuvieran, para que el front relea. Si no, fue
        # una asignación simultánea del mismo rol, que choca con la constraint
        # (member_id, role_id): la request que ganó ya asignó y ya anunció, así
        # que se responde 204 sin volver a anunciar.
        db.rollback()
        _get_role_or_404(role_id, server_id, db)
        _member_or_404(db, server_id, user_id)
        return

    _announce(db, server, user_id, x_correlation_id, publisher)


@router.delete("/{role_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_role(
    server_id: uuid.UUID,
    role_id: uuid.UUID,
    user_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
    x_correlation_id: str = Header(default=""),
    publisher: EventPublisher = Depends(get_event_publisher),
):
    """Le quita un rol a un miembro (CA2 de SCRUM-62).

    Lo que le den sus otros roles se conserva solo: el permiso efectivo es el
    OR de todos, así que quitar uno no toca lo que aporta el resto. Por eso el
    evento lleva el bitmask recalculado y no una resta.

    Idempotente igual que la asignación: quitar un rol que no tiene no falla.
    """
    server = _get_server_or_404(server_id, db)
    # El permiso antes que los 404, igual que en el PATCH y en PUT /default:
    # si no, alguien sin permiso puede distinguir qué roles y qué miembros
    # existen por el código de respuesta.
    _require_manage_roles(db, server, current_user)
    role = _get_role_or_404(role_id, server_id, db)
    member = _member_or_404(db, server_id, user_id)
    _authorize_assignment(db, server, current_user, user_id, role)

    assignment = (
        db.query(models.MemberRole)
        .filter(
            models.MemberRole.member_id == member.id,
            models.MemberRole.role_id == role.id,
        )
        .first()
    )
    if not assignment:
        return

    db.delete(assignment)
    db.commit()

    _announce(db, server, user_id, x_correlation_id, publisher)


@router.put("/{role_id}/default", status_code=status.HTTP_204_NO_CONTENT)
def set_default_role(
    server_id: uuid.UUID,
    role_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
):
    """Marca el rol como el que reciben los nuevos miembros (SCRUM-63).

    Es exclusivo: marcar uno desmarca el anterior en la misma transacción, así
    que un servidor nunca tiene dos roles por defecto ni se queda sin ninguno.
    Eso cubre el CA2 —"no se lo permite hasta que se configure otro rol por
    defecto en su lugar"— por construcción: no hay forma de desmarcar, solo de
    reemplazar. El CA2 completo necesita el endpoint de eliminar un rol, que es
    una historia optativa y todavía no existe.

    Pide la jerarquía además de MANAGE_ROLES: marcar como defecto un rol por
    encima suyo sería darle ese rol a todo el que entre, que es la misma
    escalada que `can_assign_role` impide al asignarlo a mano.

    No publica nada al bus: cambiar el defecto no altera los permisos de nadie
    que ya sea miembro, solo los de quien entre después.

    Idempotente: marcar el que ya es defecto responde igual.
    """
    server = _get_server_or_404(server_id, db)
    _require_manage_roles(db, server, current_user)
    role = _get_role_or_404(role_id, server_id, db)

    if not permissions.can_assign_role(db, server, current_user, role):
        raise HTTPException(
            status_code=403,
            detail=(
                "No podés marcar como rol por defecto uno que está en tu misma "
                "posición o por encima"
            ),
        )

    current = permissions.default_role(db, server_id)
    if current is not None and current.id == role.id:
        return

    if current is not None:
        current.is_default = False
        # El flush va acá y no al final: SQLAlchemy manda los dos UPDATE en un
        # lote y pone el TRUE antes del FALSE, así que por un instante habría
        # dos roles por defecto y el índice único parcial lo rechaza. Primero
        # se desmarca, después se marca.
        db.flush()
    role.is_default = True
    db.commit()


@router.get("/", response_model=DataResponse[list[RoleOut]])
def list_roles(
    server_id: uuid.UUID,
    response: Response,
    db: Session = Depends(get_db),
    current_user: uuid.UUID = Depends(get_current_user),
):
    """Los roles de abajo hacia arriba, con el ETag del orden para reordenarlos.

    El desempate por id hace que dos lecturas den el mismo orden y el mismo
    ETag. `no-store` evita que un caché devuelva una lista vieja con un ETag
    viejo: el ETag solo identifica el orden, no el resto de cada rol.
    """
    _get_server_or_404(server_id, db)
    _require_member(db, server_id, current_user)
    roles = (
        db.query(models.Role)
        .filter(models.Role.server_id == server_id)
        .order_by(models.Role.position, models.Role.id)
        .all()
    )
    response.headers["ETag"] = role_order.order_etag(roles)
    response.headers["Cache-Control"] = "no-store"
    return {"data": roles}
