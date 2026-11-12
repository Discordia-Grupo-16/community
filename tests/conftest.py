import os
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
from app.main import app

EVENT_PUBLISHER_MODULES = (
    "app.moderation",
    "app.routers.channels",
    "app.routers.invitations",
    "app.routers.roles",
    "app.routers.servers",
)

TEST_DATABASE_URL = URL.create(
    "postgresql+psycopg",
    username=os.getenv("DATABASE_USER", "admin"),
    password=os.getenv("DATABASE_PASSWORD", "password"),
    host="localhost",
    port=int(os.getenv("DATABASE_PORT", "5432")),
    database="community_test_db",
)

engine = create_engine(TEST_DATABASE_URL)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


@pytest.fixture(autouse=True)
def mock_event_publisher(monkeypatch):
    publisher = Mock()
    for module_name in EVENT_PUBLISHER_MODULES:
        monkeypatch.setattr(f"{module_name}.publish", publisher)
    return publisher


def ensure_test_database():
    test_url = make_url(TEST_DATABASE_URL)
    database_name = test_url.database
    if database_name is None:
        raise ValueError("TEST_DATABASE_URL must include a database name")

    admin_engine = create_engine(
        test_url.set(database="postgres"),
        isolation_level="AUTOCOMMIT",
    )
    try:
        with admin_engine.connect() as connection:
            exists = connection.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": database_name},
            ).scalar_one_or_none()
            if exists is None:
                quoted_name = admin_engine.dialect.identifier_preparer.quote(
                    database_name
                )
                connection.exec_driver_sql(f"CREATE DATABASE {quoted_name}")
    finally:
        admin_engine.dispose()


@pytest.fixture(scope="session", autouse=True)
def setup_db():
    ensure_test_database()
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
