import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, status

from app.core.error import problem_response_spec
from app.database import SessionDep
from app.dependencies import get_current_user
from app.domains.banned_words.repositories import BannedWordsRepository
from app.domains.banned_words.schemas import (
    BannedWordListResponse,
    BannedWordWrapper,
    BanWordRequest,
)
from app.domains.banned_words.services import BannedWordsService
from app.events import EventPublisher, get_event_publisher

router = APIRouter(
    prefix="/banned_words",
    tags=["banned_words"],
)


def get_banned_words_service(
    session: SessionDep,
    publisher: Annotated[EventPublisher, Depends(get_event_publisher)],
) -> BannedWordsService:
    return BannedWordsService(BannedWordsRepository(session), publisher)


BannedWordServiceDep = Annotated[BannedWordsService, Depends(get_banned_words_service)]
CurrentUserDep = Annotated[uuid.UUID, Depends(get_current_user)]

_SERVER_ERRORS = {
    status.HTTP_404_NOT_FOUND: problem_response_spec("El servidor no existe"),
    status.HTTP_403_FORBIDDEN: problem_response_spec(
        "El usuario no tiene el permiso MODERATE_MEMBERS para editar las palabras baneadas"
    ),
}


@router.post(
    "",
    summary="Agregar una palabra a la lista de baneadas",
    description="Agrega una palabra baneada al servidor indicado. Requiere el permiso MODERATE_MEMBERS.",
    response_model=BannedWordWrapper,
    status_code=status.HTTP_201_CREATED,
    responses={
        **_SERVER_ERRORS,
        status.HTTP_422_UNPROCESSABLE_ENTITY: problem_response_spec(
            "La palabra debe tener entre 1 y 20 caracteres"
        ),
    },
)
def ban_word(
    body: BanWordRequest,
    service: BannedWordServiceDep,
    current_user: CurrentUserDep,
    x_correlation_id: str = Header(default=""),
) -> BannedWordWrapper:
    return BannedWordWrapper(data=service.add_ban_word(body, current_user, x_correlation_id))


@router.get(
    "",
    summary="Listar las palabras baneadas de un servidor",
    description=(
        "Devuelve las palabras baneadas del servidor indicado con paginación por limit y offset. "
        "Requiere el permiso MODERATE_MEMBERS."
    ),
    response_model=BannedWordListResponse,
    responses=_SERVER_ERRORS,
)
def list_banned_words(
    service: BannedWordServiceDep,
    current_user: CurrentUserDep,
    server_id: Annotated[uuid.UUID, Query()],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> BannedWordListResponse:
    return service.list_banned_words(server_id, current_user, limit, offset)


@router.delete(
    "/{word_id}",
    summary="Desbanear una palabra",
    description=(
        "Elimina la palabra baneada identificada por word_id del servidor indicado. "
        "Requiere el permiso MODERATE_MEMBERS."
    ),
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        status.HTTP_403_FORBIDDEN: _SERVER_ERRORS[status.HTTP_403_FORBIDDEN],
        status.HTTP_404_NOT_FOUND: problem_response_spec(
            "El servidor o la palabra baneada no existe"
        ),
    },
)
def unban_word(
    word_id: uuid.UUID,
    service: BannedWordServiceDep,
    current_user: CurrentUserDep,
    server_id: Annotated[uuid.UUID, Query()],
    x_correlation_id: str = Header(default=""),
) -> None:
    service.remove_ban_word(server_id, word_id, current_user, x_correlation_id)
