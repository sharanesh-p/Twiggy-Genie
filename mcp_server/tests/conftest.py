"""Pytest fixtures connecting the MCP server to an isolated test backend & SQLite DB."""

import importlib.util
import sys
from collections.abc import AsyncGenerator, Generator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import httpx2
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database.session import Base, get_db  # noqa: E402
from app.main import app as backend_app  # noqa: E402
from src.backend_client import TwiggyBackendClient  # noqa: E402
from src.server import create_mcp_server  # noqa: E402

_legacy_seed_spec = importlib.util.spec_from_file_location(
    "legacy_seed",
    BACKEND_DIR / "tests" / "fixtures" / "legacy_seed.py",
)
assert _legacy_seed_spec is not None and _legacy_seed_spec.loader is not None
_legacy_seed_mod = importlib.util.module_from_spec(_legacy_seed_spec)
_legacy_seed_spec.loader.exec_module(_legacy_seed_mod)
seed_legacy_database = _legacy_seed_mod.seed_legacy_database


@pytest.fixture()
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture()
def isolated_backend_app(tmp_path: Path) -> Generator[object, None, None]:
    """Wire the FastAPI Commerce Backend to a fresh temporary SQLite database."""
    db_file = tmp_path / "test_mcp_twiggy.db"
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
    TestingSessionLocal = sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=engine,
        class_=Session,
    )
    with TestingSessionLocal() as session:
        seed_legacy_database(session)

    def _override_get_db() -> Generator[Session, None, None]:
        with TestingSessionLocal() as session:
            yield session

    backend_app.dependency_overrides[get_db] = _override_get_db
    yield backend_app
    backend_app.dependency_overrides.clear()
    engine.dispose()


async def issue_eval_token(
    isolated_backend_app,
    *,
    diet: str = "veg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
    budget: float = 500,
) -> str:
    """Create a fresh evaluation user via POST /api/eval/token and return its exact Bearer JWT."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=isolated_backend_app),
        base_url="http://test-backend",
    ) as client:
        resp = await client.post(
            "/api/eval/token",
            json={
                "diet": diet,
                "allergens": allergens or [],
                "city": city,
                "budget": budget,
            },
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert list(body.keys()) == ["token"]
        return str(body["token"])


@asynccontextmanager
async def open_mcp_session(
    isolated_backend_app,
    *,
    auth_token: str | None = None,
    authorization_header: str | None = None,
) -> AsyncGenerator[ClientSession, None]:
    """Create an MCPServer backed by the isolated FastAPI app and connect via Streamable HTTP."""
    backend_client = TwiggyBackendClient(
        base_url="http://test-backend",
        transport=httpx.ASGITransport(app=isolated_backend_app),
    )
    mcp_server = create_mcp_server(backend_client=backend_client)
    starlette_app = mcp_server.streamable_http_app(
        streamable_http_path="/mcp",
        host="127.0.0.1",
    )

    headers = {"Host": "127.0.0.1:8001"}
    if authorization_header is not None:
        headers["Authorization"] = authorization_header
    elif auth_token is not None:
        headers["Authorization"] = f"Bearer {auth_token}"

    async with starlette_app.router.lifespan_context(starlette_app):
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=starlette_app),
            base_url="http://127.0.0.1:8001",
            headers=headers,
        ) as http_client:
            async with streamable_http_client(
                "http://127.0.0.1:8001/mcp",
                http_client=http_client,
            ) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    yield session
