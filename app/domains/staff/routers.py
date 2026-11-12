import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query
from fastapi import status as http_status
from sqlalchemy.orm import decl_api

from app.core.error import problem_response_spec
from app.database import SessionDep
from app.dependencies import require_staff
from app.domains.staff.repositories import AdminServerRepository
from app.domains.staff.schemas import AdminServerListResponse, AdminServerResponse
from app.domains.staff.services import AdminServerService
from app.events import EventPublisher, get_event_publisher

router = APIRouter(
    prefix="/admin/servers",
    tags=["Admin Servers"],
    dependencies=[Depends(require_staff)],
)


def get_admin_server_service(
    session: SessionDep,
    publisher: Annotated[EventPublisher, Depends(get_event_publisher)],
) -> AdminServerService:
    repository = AdminServerRepository(session)
    return AdminServerService(repository, publisher)


AdminServerServiceDep = Annotated[AdminServerService, Depends(get_admin_server_service)]


@router.get(
    "",
    response_model=AdminServerListResponse,
    summary="Listar servidores (backoffice)",
    responses={
        http_status.HTTP_403_FORBIDDEN: problem_response_spec(
            "El usuario autenticado no tiene rol de staff"
        ),
        http_status.HTTP_422_UNPROCESSABLE_ENTITY: problem_response_spec(
            "Parámetros de búsqueda o paginación inválidos"
        ),
    },
)
def list_servers(
    service: AdminServerServiceDep,
    search: Annotated[str | None, Query(max_length=100)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AdminServerListResponse:
    return service.list_servers(search, limit, offset)


@router.delete(
    "/{serverId}",
    summary="Eliminar Servidor (backoffice)",
    status_code=http_status.HTTP_204_NO_CONTENT,
    responses={
        http_status.HTTP_403_FORBIDDEN: problem_response_spec(
            "El usuario autenticado no tiene rol de staff"
        ),
        http_status.HTTP_404_NOT_FOUND: problem_response_spec("El servidor no fue encontrado"),
        http_status.HTTP_422_UNPROCESSABLE_ENTITY: problem_response_spec(
            "Parámetros de eliminación inválidos"
        ),
    },
)
def delete_server(
    service: AdminServerServiceDep,
    serverId: uuid.UUID,
    x_correlation_id: str = Header(default=""),
) -> None:
    service.delete_server(serverId, x_correlation_id)
    return


@router.post(
    "/{serverId}/suspension",
    summary="Suspender Servidor (backoffice)",
    status_code=http_status.HTTP_200_OK,
    response_model=AdminServerResponse,
    responses={
        http_status.HTTP_403_FORBIDDEN: problem_response_spec(
            "El usuario autenticado no tiene rol de staff"
        ),
        http_status.HTTP_422_UNPROCESSABLE_ENTITY: problem_response_spec("Parametros invalidos"),
        http_status.HTTP_404_NOT_FOUND: problem_response_spec("El servidor no fue encontrado"),
    },
)
def suspend_server(
    service: AdminServerServiceDep,
    serverId: uuid.UUID,
    x_correlation_id: str = Header(default=""),
) -> AdminServerResponse:
    return service.update_server_suspension(serverId, x_correlation_id, suspension=True)

@router.delete("/{serverId}/suspension",
               summary="Eliminar suspension a un servidor",
               status_code=http_status.HTTP_200_OK,
               response_model=AdminServerResponse,
               responses={
                   http_status.HTTP_403_FORBIDDEN: problem_response_spec(
                       "El usuario autenticado no tiene rol de staff"
                   ),
                   http_status.HTTP_422_UNPROCESSABLE_ENTITY: problem_response_spec("Parametros invalidos"),
                   http_status.HTTP_404_NOT_FOUND: problem_response_spec("El servidor no fue encontrado"),
               },)
def reactivate_server(
        service: AdminServerServiceDep,
        serverId: uuid.UUID,
        x_correlation_id: str = Header(default="")
) -> AdminServerResponse:
    return service.update_server_suspension(serverId, x_correlation_id, suspension=False)
