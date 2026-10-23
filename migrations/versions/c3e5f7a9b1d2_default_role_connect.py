"""default_role_connect

Revision ID: c3e5f7a9b1d2
Revises: a1c7f3e90b42
Create Date: 2026-10-22 23:00:00.000000

Con la voz (SCRUM-51), el rol por defecto suma CONNECT para que cualquier
miembro pueda entrar a los canales de voz sin que el dueño tenga que editar el
rol. El código ya crea `everyone` con ese bit en los servidores nuevos; esta
migración se lo agrega al rol por defecto de los que ya existían.

Lo que esta migración NO puede hacer es publicar
`community.member.permissions-changed`: una migración no tiene bus. La
proyección de `chat` sigue con el bitmask viejo y le niega el token de voz a
esos miembros hasta que llegue un evento nuevo. Después de aplicarla hay que
reeditar un rol en cada servidor (lo que dispara el evento) o borrar el
volumen de Mongo de `chat`.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c3e5f7a9b1d2"
down_revision: str | None = "a1c7f3e90b42"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# El mismo valor que `app.permissions.CONNECT`, copiado a propósito: una
# migración describe un momento del esquema y no puede depender del código de
# la aplicación, que va a seguir cambiando.
CONNECT = 1 << 2


def upgrade() -> None:
    op.get_bind().execute(
        sa.text("UPDATE roles SET permissions = permissions | :connect WHERE is_default IS TRUE"),
        {"connect": CONNECT},
    )


def downgrade() -> None:
    # No se puede saber qué roles por defecto ya tenían CONNECT antes de la
    # migración (el dueño pudo habérselo dado a mano), así que se les saca a
    # todos: es el estado que el código anterior creaba.
    op.get_bind().execute(
        sa.text("UPDATE roles SET permissions = permissions & ~:connect WHERE is_default IS TRUE"),
        {"connect": CONNECT},
    )
