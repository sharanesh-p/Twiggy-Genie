"""Shared pytest fixtures using an isolated temporary SQLite database."""

import sys
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.database.session import Base, get_db  # noqa: E402
from app.main import app  # noqa: E402
from tests.fixtures.legacy_seed import seed_legacy_database  # noqa: E402


@pytest.fixture()
def test_db_engine(tmp_path: Path):
    """Create a fresh isolated SQLite file database per test."""
    db_file = tmp_path / "test_twiggy_genie.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    import app.models.entities  # noqa: F401

    Base.metadata.create_all(bind=engine)
    yield engine
    engine.dispose()


@pytest.fixture()
def db_session(test_db_engine) -> Generator[Session, None, None]:
    """Provide a seeded SQLAlchemy session bound to the isolated test DB."""
    TestingSessionLocal = sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=test_db_engine,
        class_=Session,
    )
    with TestingSessionLocal() as session:
        seed_legacy_database(session)
        yield session


@pytest.fixture()
def client(test_db_engine, db_session: Session) -> Generator[TestClient, None, None]:
    """FastAPI TestClient wired to the isolated test database."""
    TestingSessionLocal = sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=test_db_engine,
        class_=Session,
    )

    def _override_get_db() -> Generator[Session, None, None]:
        with TestingSessionLocal() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
