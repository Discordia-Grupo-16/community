import unicodedata
import uuid

from fastapi import HTTPException

from app import models, permissions
from app.dependencies import require_permission
from app.domains.banned_words.repositories import BannedWordsRepository
from app.domains.banned_words.schemas import (
    BannedWordListResponse,
    BannedWordResponse,
    BanWordRequest,
    PaginationMeta,
)
from app.events import EventPublisher


class BannedWordsService:
    def __init__(self, repository: BannedWordsRepository, publisher: EventPublisher):
        self.repository = repository
        self.publisher = publisher

    def add_ban_word(
        self, body: BanWordRequest, current_user: uuid.UUID, correlation_id: str
    ) -> BannedWordResponse:
        server = self._authorize(body.server_id, current_user)
        word = _normalize_word(body.word)
        if not word:
            raise HTTPException(status_code=422, detail="La palabra no puede estar vacía")
        if len(word) > 20:
            raise HTTPException(
                status_code=422, detail="La palabra no puede superar los 20 caracteres"
            )

        banned_word, created = self.repository.add_word(server.id, word)
        if created:
            self.publisher.publish(
                "community.banned-word.created",
                {
                    "serverId": str(server.id),
                    "wordId": str(banned_word.id),
                    "word": banned_word.word,
                },
                correlation_id,
            )
        return self._response(banned_word)

    def list_banned_words(
        self, server_id: uuid.UUID, current_user: uuid.UUID, limit: int, offset: int
    ) -> BannedWordListResponse:
        self._authorize(server_id, current_user)
        words, total = self.repository.list_words(server_id, limit, offset)
        return BannedWordListResponse(
            data=[self._response(word) for word in words],
            meta=PaginationMeta(total=total, limit=limit, offset=offset),
        )

    def remove_ban_word(
        self,
        server_id: uuid.UUID,
        word_id: uuid.UUID,
        current_user: uuid.UUID,
        correlation_id: str,
    ) -> None:
        self._authorize(server_id, current_user)
        banned_word = self.repository.get_word(server_id, word_id)
        if not banned_word:
            raise HTTPException(status_code=404, detail="Palabra baneada no encontrada")
        self.repository.delete_word(banned_word)
        self.publisher.publish(
            "community.banned-word.deleted",
            {
                "serverId": str(server_id),
                "wordId": str(banned_word.id),
                "word": banned_word.word,
            },
            correlation_id,
        )

    def _authorize(self, server_id: uuid.UUID, current_user: uuid.UUID) -> models.Server:
        server = self.repository.get_server(server_id)
        if not server:
            raise HTTPException(status_code=404, detail="Servidor no encontrado")

        require_permission(
            self.repository.session,
            server,
            current_user,
            permissions.MODERATE_MEMBERS,
            "No tenés permiso de moderación para editar las palabras baneadas de este servidor",
        )
        return server

    @staticmethod
    def _response(word: models.BannedWord) -> BannedWordResponse:
        return BannedWordResponse(id=word.id, server_id=word.server_id, word=word.word)


def _normalize_word(word: str) -> str:
    decomposed = unicodedata.normalize("NFD", word.strip().lower())
    return "".join(character for character in decomposed if unicodedata.category(character) != "Mn")
