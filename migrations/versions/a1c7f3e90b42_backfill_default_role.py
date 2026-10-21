"""backfill_default_role

Revision ID: a1c7f3e90b42
Revises: d4e8b2f1a3c5
Create Date: 2026-10-16 10:00:00.000000

Los servidores creados antes de SCRUM-63 no tienen rol por defecto, y sus
miembros no tienen ningún rol. Desde que `community` aplica permisos, eso los
deja con bitmask 0: sin canales en la respuesta, 403 al listarlos y sin poder
escribir. El código solo crea `everyone` para los servidores nuevos, así que
los viejos necesitan este backfill.

Las posiciones existentes arrancan en 0, así que se corren +1 y `everyone`
queda en 0. Aceptar el empate no sirve: la jerarquía pide estar
*estrictamente* por encima, y un rol empatado con `everyone` no podría
gestionarlo.

Lo que esta migración NO puede hacer es publicar
`community.member.permissions-changed`: una migración no tiene bus. La
proyección de `chat` queda con el estado viejo, así que después de aplicarla
hay que reeditar un rol en cada servidor (lo que dispara el evento) o borrar
el volumen de Mongo de `chat`. Está anotado en su README.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a1c7f3e90b42"
down_revision: str | None = "d4e8b2f1a3c5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Los mismos valores que `app.permissions`, copiados a propósito: una
# migración describe un momento del esquema y no puede depender del código de
# la aplicación, que va a seguir cambiando.
DEFAULT_ROLE_NAME = "everyone"
VIEW_CHANNEL = 1 << 0
SEND_MESSAGES = 1 << 1
DEFAULT_ROLE_PERMISSIONS = VIEW_CHANNEL | SEND_MESSAGES

# Índice único parcial: que haya un solo rol por defecto por servidor lo
# garantizaba solo la aplicación, así que dos PUT concurrentes podían dejar
# dos marcados.
ONE_DEFAULT_PER_SERVER = "uq_roles_one_default_per_server"


def upgrade() -> None:
    connection = op.get_bind()

    servers = connection.execute(
        sa.text(
            """
            SELECT s.id
            FROM servers s
            WHERE NOT EXISTS (
                SELECT 1 FROM roles r
                WHERE r.server_id = s.id AND r.is_default IS TRUE
            )
            """
        )
    ).fetchall()

    for (server_id,) in servers:
        connection.execute(
            sa.text("UPDATE roles SET position = position + 1 WHERE server_id = :s"),
            {"s": server_id},
        )
        role_id = connection.execute(
            sa.text(
                """
                INSERT INTO roles (id, server_id, name, is_default, permissions, position, created_at)
                VALUES (gen_random_uuid(), :s, :name, TRUE, :perms, 0, NOW())
                RETURNING id
                """
            ),
            {"s": server_id, "name": DEFAULT_ROLE_NAME, "perms": DEFAULT_ROLE_PERMISSIONS},
        ).scalar_one()

        # A todos los miembros, el owner incluido: tiene todos los permisos sin
        # depender de ningún rol, pero si no lo tuviera el nombre del rol sería
        # mentira. ON CONFLICT para que reaplicarla no falle.
        connection.execute(
            sa.text(
                """
                INSERT INTO member_roles (id, member_id, role_id)
                SELECT gen_random_uuid(), sm.id, :r
                FROM server_members sm
                WHERE sm.server_id = :s
                ON CONFLICT (member_id, role_id) DO NOTHING
                """
            ),
            {"r": role_id, "s": server_id},
        )

    op.create_index(
        ONE_DEFAULT_PER_SERVER,
        "roles",
        ["server_id"],
        unique=True,
        postgresql_where=sa.text("is_default IS TRUE"),
    )


def downgrade() -> None:
    op.drop_index(ONE_DEFAULT_PER_SERVER, table_name="roles")

    connection = op.get_bind()

    # Solo los roles que esta migración pudo haber creado: el nombre y la
    # posición juntos. Un `everyone` renombrado o movido a mano no se toca.
    roles = connection.execute(
        sa.text(
            """
            SELECT id, server_id FROM roles
            WHERE is_default IS TRUE AND name = :name AND position = 0
            """
        ),
        {"name": DEFAULT_ROLE_NAME},
    ).fetchall()

    for role_id, server_id in roles:
        # Las asignaciones primero: el `delete-orphan` de `MemberRole` es del
        # ORM, y la base solo tiene la foreign key, que bloquea el borrado.
        connection.execute(sa.text("DELETE FROM member_roles WHERE role_id = :r"), {"r": role_id})
        connection.execute(sa.text("DELETE FROM roles WHERE id = :r"), {"r": role_id})
        # Y se devuelven las posiciones al lugar que tenían.
        connection.execute(
            sa.text("UPDATE roles SET position = position - 1 WHERE server_id = :s"),
            {"s": server_id},
        )
