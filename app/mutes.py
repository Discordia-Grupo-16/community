"""Silencio temporal de un miembro (SCRUM-71).

Un silencio es un instante, no un flag: `muted_until`. Al vencer no hay nada
que apagar ni nadie que publique, lo que cambia es el resultado de comparar con
la hora actual. Por eso el vencimiento natural no emite ningún evento y `chat`
llega solo a la misma conclusión con el `mutedUntil` que ya tiene.

Como `moderation` y `ownership`: toca la base y define los nombres de los
eventos. El router commitea y publica después del commit.
"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models
from app.database import utcnow

MUTED_EVENT = "community.member.muted"
UNMUTED_EVENT = "community.member.unmuted"

MIN_DURATION_SECONDS = 60
MAX_DURATION_SECONDS = 2_419_200  # 28 días


def iso_utc(dt: datetime) -> str:
    """ISO-8601 en UTC terminado en `Z` (N1).

    Una fecha sin zona se toma como UTC. El `Z` explícito es lo que evita que el
    navegador la lea como hora local.
    """
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def active_until(
    db: Session, server_id: uuid.UUID, user_ids: list[uuid.UUID]
) -> dict[uuid.UUID, datetime]:
    """Hasta cuándo sigue silenciado cada uno de `user_ids`, en UTC.

    Una sola consulta, sea cual sea el largo de la lista. Solo devuelve a los que
    siguen silenciados (`muted_until > now`): un silencio vencido es, para todos,
    como si no existiera, aunque la fila siga ahí (nadie la limpia).
    """
    if not user_ids:
        return {}
    rows = db.execute(
        select(models.ServerMute.user_id, models.ServerMute.muted_until).where(
            models.ServerMute.server_id == server_id,
            models.ServerMute.user_id.in_(user_ids),
            models.ServerMute.muted_until > utcnow(),
        )
    ).all()
    return {user_id: muted_until.astimezone(timezone.utc) for user_id, muted_until in rows}
