"""SQLAlchemy engine, session factory, and database initialization utilities."""

from collections.abc import Generator
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings


class Base(DeclarativeBase):
    """Base declarative class for all ORM models."""


def normalize_database_url(url: str) -> str:
    """Normalize managed PostgreSQL URLs to SQLAlchemy psycopg driver syntax."""
    cleaned = url.strip()
    if cleaned.startswith("postgres://"):
        return "postgresql+psycopg://" + cleaned.removeprefix("postgres://")
    if cleaned.startswith("postgresql://"):
        return "postgresql+psycopg://" + cleaned.removeprefix("postgresql://")
    return cleaned


def _is_sqlite(url: str) -> bool:
    return url.startswith("sqlite")


def _ensure_sqlite_parent_dir(url: str) -> None:
    """Create parent directory for file-backed SQLite URLs if needed."""
    if not _is_sqlite(url) or ":memory:" in url:
        return
    if url.startswith("sqlite:///"):
        db_path = Path(url.removeprefix("sqlite:///"))
        if db_path.parent and str(db_path.parent) != ".":
            db_path.parent.mkdir(parents=True, exist_ok=True)


def create_db_engine(database_url: str) -> Engine:
    """Create a SQLAlchemy engine compatible with SQLite and PostgreSQL."""
    normalized_url = normalize_database_url(database_url)
    _ensure_sqlite_parent_dir(normalized_url)
    connect_args: dict[str, Any] = {}
    if _is_sqlite(normalized_url):
        connect_args["check_same_thread"] = False
        connect_args["timeout"] = 15.0

    db_engine = create_engine(
        normalized_url,
        connect_args=connect_args,
        pool_pre_ping=True,
    )

    if _is_sqlite(normalized_url):
        @event.listens_for(db_engine, "connect")
        def _enable_sqlite_foreign_keys(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.close()

    return db_engine


settings = get_settings()
engine = create_db_engine(settings.database_url)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, class_=Session)


def init_db(target_engine: Engine | None = None) -> None:
    """Import ORM models, create missing tables, and apply safe schema migrations."""
    import app.models.entities  # noqa: F401
    from app.database.migrations import apply_migrations

    resolved_engine = target_engine or engine
    Base.metadata.create_all(bind=resolved_engine)
    apply_migrations(resolved_engine)


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency that provides a scoped database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
