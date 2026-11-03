import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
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


@pytest.fixture(autouse=True)
def mock_rabbitmq(monkeypatch):
    noop = lambda *args, **kwargs: None
    monkeypatch.setattr("app.rabbitmq.publish", noop)
    monkeypatch.setattr("app.moderation.publish", noop)
    for router in ("servers", "channels", "roles", "invitations", "bans", "members"):
        try:
            monkeypatch.setattr(f"app.routers.{router}.publish", noop)
        except AttributeError:
            pass
