from app.domains.staff.repositories import AdminServerRepository
from app.domains.staff.schemas import (
    AdminServerListResponse,
    AdminServerResponse,
    PaginationMeta,
)


class AdminServerService:
    def __init__(self, repository: AdminServerRepository):
        self.repository = repository

    def list_servers(
        self,
        search: str | None,
        limit: int,
        offset: int,
    ) -> AdminServerListResponse:
        term = search.strip() if search else None

        # El repositorio devuelve una lista de tuplas (Server, member_count) y el total
        results, total = self.repository.list_servers(search=term, limit=limit, offset=offset)

        # Mapeamos los resultados al esquema de respuesta
        data = [
            AdminServerResponse(
                id=server.id,
                name=server.name,
                memberCount=member_count,
                createdAt=server.created_at,
            )
            for server, member_count in results
        ]

        return AdminServerListResponse(
            data=data,
            meta=PaginationMeta(total=total, limit=limit, offset=offset),
        )
