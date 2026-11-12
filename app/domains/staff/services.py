import uuid

from starlette import status

from app.core.error import ProblemException
from app.domains.staff.repositories import AdminServerRepository
from app.domains.staff.schemas import (
    AdminServerListResponse,
    AdminServerResponse,
    PaginationMeta,
)
from app.events import EventPublisher


class AdminServerService:
    def __init__(self, repository: AdminServerRepository, publisher: EventPublisher):
        self.repository = repository
        self.publisher = publisher

    def list_servers(
        self,
        search: str | None,
        limit: int,
        offset: int,
    ) -> AdminServerListResponse:
        term = search.strip() if search else None

        results, total = self.repository.list_servers(search=term, limit=limit, offset=offset)

        data = [
            AdminServerResponse(
                id=server.id,
                name=server.name,
                memberCount=member_count,
                createdAt=server.created_at,
                is_suspended=server.is_suspended,
            )
            for server, member_count in results
        ]

        return AdminServerListResponse(
            data=data,
            meta=PaginationMeta(total=total, limit=limit, offset=offset),
        )

    def delete_server(self, server_id: uuid.UUID, x_correlation_id: str):
        server = self.repository.get_server_by_id(server_id)
        if not server:
            raise ProblemException(
                status_code=status.HTTP_404_NOT_FOUND,
                title="Servidor no encontrado",
                detail="El servidor que intenta eliminar no existe.",
            )
        self.repository.delete_server(server)
        self.publisher.publish(
            "community.server.deleted", {"serverId": str(server.id)}, x_correlation_id
        )

    def update_server_suspension(
        self, server_id: uuid.UUID, x_correlation_id: str, suspension: bool
    ):
        server = self.repository.get_server_by_id(server_id)
        if not server:
            raise ProblemException(
                status_code=status.HTTP_404_NOT_FOUND,
                title="Servidor no encontrado",
                detail="El servidor que intenta eliminar no existe.",
            )
        server.is_suspended = suspension
        self.repository.update_server(server)
        if suspension:
            self.publisher.publish(
                "community.server.suspended", {"serverId": str(server.id)}, x_correlation_id
            )
        else:
            self.publisher.publish(
                "community.server.reactivated", {"serverId": str(server.id)}, x_correlation_id
            )
        return AdminServerResponse(
            id=server.id,
            name=server.name,
            memberCount=len(server.members),
            createdAt=server.created_at,
            is_suspended=server.is_suspended,
        )
