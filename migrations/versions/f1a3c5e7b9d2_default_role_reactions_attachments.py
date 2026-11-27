"""default_role_reactions_attachments

Revision ID: f1a3c5e7b9d2
Revises: b2d4f6a8c0e1
Create Date: 2026-11-15 21:00:00.000000

Con las reacciones (SCRUM-49) y los adjuntos (SCRUM-48), el rol por defecto
suma ADD_REACTIONS y ATTACH_FILES. El código ya crea `everyone` con esos bits
en los servidores nuevos; esta migración se los agrega al rol por defecto de
los que ya existían.

Igual que la de CONNECT, no puede publicar
`community.member.permissions-changed`: la proyección de `chat` sigue con el
bitmask viejo hasta que llegue un evento nuevo de ese servidor. Para la entrega
final se acordó arrancar con las bases vacías en local y en AWS, así que no
hace falta republicar nada.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f1a3c5e7b9d2"
down_revision: str | None = "b2d4f6a8c0e1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Los mismos valores que `app.permissions`, copiados a propósito: una migración
# describe un momento del esquema y no puede depender del código de la
# aplicación, que va a seguir cambiando.
ADD_REACTIONS = 1 << 11
ATTACH_FILES = 1 << 13
GRANTED = ADD_REACTIONS | ATTACH_FILES


def upgrade() -> None:
    op.get_bind().execute(
        sa.text("UPDATE roles SET permissions = permissions | :granted WHERE is_default IS TRUE"),
        {"granted": GRANTED},
    )


def downgrade() -> None:
    # No se puede saber qué roles por defecto ya tenían estos bits antes de la
    # migración (el dueño pudo habérselos dado a mano), así que se les sacan a
    # todos: es el estado que el código anterior creaba.
    op.get_bind().execute(
        sa.text("UPDATE roles SET permissions = permissions & ~:granted WHERE is_default IS TRUE"),
        {"granted": GRANTED},
    )
