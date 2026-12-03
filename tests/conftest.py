import os
from collections.abc import Generator

# Tests never talk to RabbitMQ: the publisher is replaced per test via
# dependency_overrides (see RecordingEventPublisher below).
# Must run before any `app` import: settings is read once at module load.
os.environ["EVENT_BUS_ENABLED"] = "false"
os.environ["DATABASE_URL"] = (
    "postgresql+psycopg://postgres:postgres@localhost:5432/community_test_db"
)

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
from app.events import get_event_publisher
from app.main import app

TEST_DATABASE_URL = "postgresql+psycopg://postgres:postgres@localhost:5432/community_test_db"

engine = create_engine(TEST_DATABASE_URL)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


@pytest.fixture(scope="session", autouse=True)
def setup_db():
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def db():
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture
def client(db):
    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def auth_headers():
    """Headers que simula lo que inyectaría el API Gateway."""
    return {"X-User-Id": "550e8400-e29b-41d4-a716-446655440000"}


class RecordingEventPublisher:
    """Captura los eventos publicados para que los tests puedan asertarlos."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def publish(self, event_type: str, data: dict, correlation_id: str = "") -> None:
        self.events.append((event_type, data))


@pytest.fixture
def published(client: TestClient) -> Generator[list[tuple[str, dict]], None, None]:
    """Reemplaza el publisher por un recorder y devuelve su lista de eventos.

    El fixture depende de `client` para que `dependency_overrides` se limpie
    después del test, pero el llamador usa la lista directamente como antes.
    """
    recorder = RecordingEventPublisher()
    app.dependency_overrides[get_event_publisher] = lambda: recorder
    yield recorder.events
    # client teardown limpia dependency_overrides, no hace falta hacerlo acá
