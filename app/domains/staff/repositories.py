from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Server, ServerMember


def escape_like(term: str) -> str:
    """Escape LIKE wildcards so the user input is matched literally (backslash first)."""
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class AdminServerRepository:
    def __init__(self, session: Session):
        self.session = session

    def list_servers(
        self,
        *,
        search: str | None,
        limit: int,
        offset: int,
    ) -> tuple[list[tuple[Server, int]], int]:
        filters = []
        if search:
            pattern = f"%{escape_like(search)}%"
            # Filtrado por coincidencia de nombre (CA 2)
            filters.append(Server.name.ilike(pattern, escape="\\"))

        # Obtenemos el total de registros para la paginación
        total_stmt = select(func.count()).select_from(Server).where(*filters)
        total = self.session.execute(total_stmt).scalar_one()

        # Obtenemos los servidores junto con el conteo de sus miembros
        stmt = (
            select(Server, func.count(ServerMember.id).label("member_count"))
            .outerjoin(Server.members)
            .where(*filters)
            .group_by(Server.id)
            .order_by(Server.created_at.desc(), Server.id.desc())
            .offset(offset)
            .limit(limit)
        )

        results = self.session.execute(stmt).all()
        return results, total
