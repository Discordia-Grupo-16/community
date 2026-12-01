import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models


class BannedWordsRepository:
    def __init__(self, session: Session):
        self.session = session

    def get_server(self, server_id: uuid.UUID) -> models.Server | None:
        return self.session.get(models.Server, server_id)

    def get_word(self, server_id: uuid.UUID, word_id: uuid.UUID) -> models.BannedWord | None:
        return (
            self.session.query(models.BannedWord)
            .filter(
                models.BannedWord.server_id == server_id,
                models.BannedWord.id == word_id,
            )
            .first()
        )

    def add_word(self, server_id: uuid.UUID, word: str) -> tuple[models.BannedWord, bool]:
        existing = self.get_word_by_text(server_id, word)
        if existing:
            return existing, False

        banned_word = models.BannedWord(server_id=server_id, word=word)
        self.session.add(banned_word)
        try:
            self.session.commit()
        except IntegrityError:
            self.session.rollback()
            existing = self.get_word_by_text(server_id, word)
            if existing is None:
                raise
            return existing, False
        self.session.refresh(banned_word)
        return banned_word, True

    def get_word_by_text(self, server_id: uuid.UUID, word: str) -> models.BannedWord | None:
        return (
            self.session.query(models.BannedWord)
            .filter(
                models.BannedWord.server_id == server_id,
                models.BannedWord.word == word,
            )
            .first()
        )

    def list_words(
        self, server_id: uuid.UUID, limit: int, offset: int
    ) -> tuple[list[models.BannedWord], int]:
        filters = [models.BannedWord.server_id == server_id]
        total = self.session.execute(
            select(func.count()).select_from(models.BannedWord).where(*filters)
        ).scalar_one()
        words = self.session.execute(
            select(models.BannedWord)
            .where(*filters)
            .order_by(
                models.BannedWord.created_at.desc(),
                models.BannedWord.id.desc(),
            )
            .offset(offset)
            .limit(limit)
        )
        return list(words.scalars().all()), total

    def delete_word(self, banned_word: models.BannedWord) -> None:
        self.session.delete(banned_word)
        self.session.commit()
