"""Automated tests for AI orchestration, LLM config, MCP discovery/execution, memory, and order safety."""

from collections.abc import AsyncGenerator, Callable, Generator
from contextlib import asynccontextmanager
import json
from pathlib import Path
import sys
from typing import Any

import httpx
import httpx2
import pytest
from sqlalchemy.orm import Session, sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[2]
MCP_DIR = REPO_ROOT / "mcp_server"
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

from app.api.routes.chat import get_chat_orchestrator, get_conversation_store, get_mcp_client  # noqa: E402
from app.core.config import Settings  # noqa: E402
from app.core.exceptions import ConfigurationError  # noqa: E402
from app.database.session import get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.services.chat_orchestrator import ChatOrchestrator  # noqa: E402
from app.services.conversation_store import DatabaseConversationStore  # noqa: E402
from app.services.llm_provider import (  # noqa: E402
    BaseLLMProvider,
    GeminiLLMProvider,
    LLMMessage,
    LLMResponse,
    LLMToolCall,
    OpenAICompatibleLLMProvider,
    create_llm_provider,
)
from app.services.mcp_client import MCPClient, MCPToolDefinition  # noqa: E402
from src.backend_client import TwiggyBackendClient  # noqa: E402
from src.server import create_mcp_server  # noqa: E402


@pytest.fixture()
def anyio_backend() -> str:
    return "asyncio"


class ScriptedLLMProvider(BaseLLMProvider):
    """Deterministic test double returning scripted responses and recording calls."""

    def __init__(self, script: list[LLMResponse | Callable[[list[LLMMessage], list[MCPToolDefinition]], LLMResponse]]) -> None:
        self.provider_name = "mock"
        self.model_name = "mock-model"
        self._script = list(script)
        self.recorded_calls: list[tuple[list[LLMMessage], list[str]]] = []

    async def generate(
        self,
        messages: list[LLMMessage],
        tools: list[MCPToolDefinition],
    ) -> LLMResponse:
        self.recorded_calls.append((list(messages), [t.name for t in tools]))
        if not self._script:
            return LLMResponse(text="No more scripted responses.")
        step = self._script.pop(0)
        if callable(step):
            return step(messages, tools)
        return step


def _last_tool_json(messages: list[LLMMessage]) -> dict[str, Any]:
    for msg in reversed(messages):
        if msg.role == "tool" and msg.content:
            return json.loads(msg.content)
    return {}


@asynccontextmanager
async def open_wired_chat_client(
    test_db_engine,
    db_session: Session,
    *,
    llm_factory: Callable[[Settings], BaseLLMProvider] | None = None,
    settings_override: Settings | None = None,
    mcp_client_override: MCPClient | None = None,
    max_history: int = 20,
) -> AsyncGenerator[tuple[httpx.AsyncClient, DatabaseConversationStore], None]:
    """Wire FastAPI app -> real MCPClient (Streamable HTTP) -> real MCPServer -> test DB."""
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

    store = DatabaseConversationStore(
        session_factory=TestingSessionLocal,
        max_history=max_history,
    )
    effective_settings = settings_override or Settings(
        llm_provider="openai_compatible",
        llm_api_key="test-key-not-secret",
        llm_model="gpt-test",
        llm_base_url="https://api.example.com/v1",
        mcp_server_url="http://127.0.0.1:8001/mcp",
        chat_history_limit=max_history,
    )

    backend_client = TwiggyBackendClient(
        base_url="http://test-backend",
        transport=httpx.ASGITransport(app=app),
    )
    mcp_server = create_mcp_server(backend_client=backend_client)
    starlette_mcp_app = mcp_server.streamable_http_app(
        streamable_http_path="/mcp",
        host="127.0.0.1",
    )

    async with starlette_mcp_app.router.lifespan_context(starlette_mcp_app):
        mcp_client = mcp_client_override or MCPClient(
            server_url="http://127.0.0.1:8001/mcp",
            http_client_factory=lambda: httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=starlette_mcp_app),
                base_url="http://127.0.0.1:8001",
                headers={"Host": "127.0.0.1:8001"},
            ),
        )
        effective_llm_factory = llm_factory or create_llm_provider

        app.dependency_overrides[get_conversation_store] = lambda: store
        app.dependency_overrides[get_mcp_client] = lambda: mcp_client
        app.dependency_overrides[get_chat_orchestrator] = lambda: ChatOrchestrator(
            settings=effective_settings,
            mcp_client=mcp_client,
            conversation_store=store,
            llm_provider_factory=effective_llm_factory,
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test-api",
        ) as api_client:
            try:
                yield api_client, store
            finally:
                app.dependency_overrides.clear()


def test_llm_provider_configuration_and_missing_key_validation() -> None:
    # Missing API key
    with pytest.raises(ConfigurationError, match="LLM_API_KEY"):
        create_llm_provider(Settings(llm_provider="openai_compatible", llm_api_key="", llm_model="gpt-4o-mini"))

    # Placeholder API key rejected
    with pytest.raises(ConfigurationError, match="LLM_API_KEY"):
        create_llm_provider(
            Settings(
                llm_provider="openai_compatible",
                llm_api_key="your_llm_api_key_here",
                llm_model="gpt-4o-mini",
            )
        )

    # Unsupported provider rejected
    with pytest.raises(ConfigurationError, match="Unsupported LLM_PROVIDER"):
        create_llm_provider(
            Settings(llm_provider="unknown_llm", llm_api_key="sk-test", llm_model="model-x")
        )

    # Invalid temperature rejected
    with pytest.raises(ConfigurationError, match="LLM_TEMPERATURE"):
        create_llm_provider(
            Settings(
                llm_provider="openai_compatible",
                llm_api_key="sk-test",
                llm_model="model-x",
                llm_temperature=3.5,
            )
        )

    # Valid OpenAI-compatible provider creation
    openai_provider = create_llm_provider(
        Settings(
            llm_provider="openai_compatible",
            llm_api_key="sk-test-valid",
            llm_model="gpt-4o-mini",
            llm_base_url="https://api.openai.com/v1",
        )
    )
    assert isinstance(openai_provider, OpenAICompatibleLLMProvider)

    # Valid Gemini provider creation
    gemini_provider = create_llm_provider(
        Settings(
            llm_provider="gemini",
            llm_api_key="gemini-test-valid",
            llm_model="gemini-2.5-flash",
        )
    )
    assert isinstance(gemini_provider, GeminiLLMProvider)


@pytest.mark.anyio
async def test_chat_missing_api_key_returns_503_and_health_reports_mcp(
    test_db_engine,
    db_session: Session,
) -> None:
    unconfigured = Settings(
        llm_provider="openai_compatible",
        llm_api_key="your_llm_api_key_here",
        llm_model="your_model_name_here",
        mcp_server_url="http://127.0.0.1:8001/mcp",
    )
    # Override get_settings used by /api/chat/health as well
    from app.core.config import get_settings

    app.dependency_overrides[get_settings] = lambda: unconfigured
    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        settings_override=unconfigured,
    ) as (api_client, _store):
        health_resp = await api_client.get("/api/chat/health")
        assert health_resp.status_code == 200
        health = health_resp.json()
        assert health["status"] == "degraded"
        assert health["llm_configured"] is False
        assert health["mcp_connected"] is True
        assert len(health["discovered_tools"]) == 9
        assert "search_restaurants" in health["discovered_tools"]

        chat_resp = await api_client.post(
            "/api/chat",
            json={"user_id": "u1", "message": "Find South Indian food"},
        )
        assert chat_resp.status_code == 503
        assert "LLM_API_KEY" in chat_resp.json()["detail"]


@pytest.mark.anyio
async def test_natural_language_search_menu_multi_tool_cart_and_update(
    test_db_engine,
    db_session: Session,
) -> None:
    # Single turn with multiple MCP tool calls: search_restaurants -> get_restaurant_menu -> add_to_cart
    def step_get_menu(msgs: list[LLMMessage], _tools: list[MCPToolDefinition]) -> LLMResponse:
        search_data = _last_tool_json(msgs)
        dosa_id = search_data["restaurants"][0]["restaurant_id"]
        return LLMResponse(
            tool_calls=[
                LLMToolCall(id="tc2", name="get_restaurant_menu", arguments={"restaurant_id": dosa_id})
            ]
        )

    def step_add_to_cart(msgs: list[LLMMessage], _tools: list[MCPToolDefinition]) -> LLMResponse:
        menu_data = _last_tool_json(msgs)
        rest_id = menu_data["restaurant"]["restaurant_id"]
        masala_dosa = next(
            i for i in menu_data["menu_items"] if i["name"] == "Mysore Masala Dosa"
        )
        return LLMResponse(
            tool_calls=[
                LLMToolCall(
                    id="tc3",
                    name="add_to_cart",
                    arguments={
                        "user_id": "spoofed-other-user",  # Orchestrator must overwrite with session user_id!
                        "restaurant_id": rest_id,
                        "menu_item_id": masala_dosa["menu_item_id"],
                        "quantity": 2,
                    },
                )
            ]
        )

    def step_final_add_reply(msgs: list[LLMMessage], _tools: list[MCPToolDefinition]) -> LLMResponse:
        cart_data = _last_tool_json(msgs)["cart"]
        return LLMResponse(
            text=(
                f"Added 2x Mysore Masala Dosa from {cart_data['restaurant_name']}. "
                f"Cart total: ₹{cart_data['total_amount']}."
            )
        )

    def step_update_cart(msgs: list[LLMMessage], _tools: list[MCPToolDefinition]) -> LLMResponse:
        cart_data = _last_tool_json(msgs)["cart"]
        cart_item_id = cart_data["items"][0]["id"]
        return LLMResponse(
            tool_calls=[
                LLMToolCall(
                    id="tc5",
                    name="update_cart_item",
                    arguments={"user_id": "u-nl", "cart_item_id": cart_item_id, "quantity": 3},
                )
            ]
        )

    def step_final_update_reply(msgs: list[LLMMessage], _tools: list[MCPToolDefinition]) -> LLMResponse:
        cart_data = _last_tool_json(msgs)["cart"]
        return LLMResponse(
            text=f"Updated quantity to {cart_data['item_count']}. New total: ₹{cart_data['total_amount']}."
        )

    mock_llm = ScriptedLLMProvider(
        [
            # Turn 1: multi-tool chain
            LLMResponse(
                tool_calls=[
                    LLMToolCall(
                        id="tc1",
                        name="search_restaurants",
                        arguments={"cuisine": "South Indian"},
                    )
                ]
            ),
            step_get_menu,
            step_add_to_cart,
            step_final_add_reply,
            # Turn 2: get_cart -> update_cart_item
            LLMResponse(
                tool_calls=[
                    LLMToolCall(id="tc4", name="get_cart", arguments={"user_id": "u-nl"})
                ]
            ),
            step_update_cart,
            step_final_update_reply,
        ]
    )

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: mock_llm,
    ) as (api_client, _store):
        turn1 = await api_client.post(
            "/api/chat",
            json={"user_id": "u-nl", "message": "Find South Indian food and add 2 Mysore Masala Dosas"},
        )
        assert turn1.status_code == 200
        body1 = turn1.json()
        assert [t["tool_name"] for t in body1["tool_calls"]] == [
            "search_restaurants",
            "get_restaurant_menu",
            "add_to_cart",
        ]
        # Verify user_id spoofing by LLM was neutralized
        assert body1["tool_calls"][2]["arguments"]["user_id"] == "u-nl"
        assert "280.0" in body1["reply"]

        # Verify actual DB cart was mutated via REST API
        rest_cart = (await api_client.get("/api/cart/u-nl")).json()
        assert rest_cart["item_count"] == 2
        assert rest_cart["total_amount"] == 280.0

        # Turn 2: quantity update in same session
        turn2 = await api_client.post(
            "/api/chat",
            json={
                "user_id": "u-nl",
                "session_id": body1["session_id"],
                "message": "Make that 3 dosas instead",
            },
        )
        assert turn2.status_code == 200
        body2 = turn2.json()
        assert [t["tool_name"] for t in body2["tool_calls"]] == ["get_cart", "update_cart_item"]
        assert "420.0" in body2["reply"]

        # Verify LLM discovered all 9 tools
        assert len(mock_llm.recorded_calls[0][1]) == 9


@pytest.mark.anyio
async def test_mcp_tool_error_propagation_to_llm(
    test_db_engine,
    db_session: Session,
) -> None:
    def step_report_error(msgs: list[LLMMessage], _tools: list[MCPToolDefinition]) -> LLMResponse:
        err_payload = _last_tool_json(msgs)
        assert "error" in err_payload
        return LLMResponse(text=f"Sorry, that failed: {err_payload['error']}")

    mock_llm = ScriptedLLMProvider(
        [
            LLMResponse(
                tool_calls=[
                    LLMToolCall(
                        id="tc_bad",
                        name="get_restaurant_menu",
                        arguments={"restaurant_id": 99999},
                    )
                ]
            ),
            step_report_error,
        ]
    )

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: mock_llm,
    ) as (api_client, _store):
        resp = await api_client.post(
            "/api/chat",
            json={"user_id": "u-err", "message": "Show menu for restaurant 99999"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["tool_calls"][0]["is_error"] is True
        assert "not found" in data["reply"].lower()


@pytest.mark.anyio
async def test_order_confirmation_gate_prevents_unconfirmed_and_stale_orders(
    test_db_engine,
    db_session: Session,
) -> None:
    # Seed cart for user via REST API
    restaurants = None
    mock_llm = ScriptedLLMProvider(
        [
            # Turn 1: LLM tries to call place_order immediately without prior confirmation
            LLMResponse(
                tool_calls=[
                    LLMToolCall(
                        id="tc_order_try",
                        name="place_order",
                        arguments={"user_id": "u-safe", "delivery_address": "42 MG Road, Bengaluru"},
                    )
                ]
            ),
            lambda msgs, _t: LLMResponse(
                text=(
                    "Please confirm your order from "
                    f"{_last_tool_json(msgs)['cart']['restaurant_name']} "
                    f"for total ₹{_last_tool_json(msgs)['cart']['total_amount']}."
                )
            ),
            # Turn 2 (after cart modification via chat): LLM tries place_order again
            LLMResponse(
                tool_calls=[
                    LLMToolCall(
                        id="tc_add_more",
                        name="add_to_cart",
                        arguments={"user_id": "u-safe", "restaurant_id": 2, "menu_item_id": 10, "quantity": 1},
                    )
                ]
            ),
            LLMResponse(text="Added another item to your cart."),
            # Turn 3: User explicitly confirms in chat -> place_order succeeds
            LLMResponse(
                tool_calls=[
                    LLMToolCall(
                        id="tc_place_confirmed",
                        name="place_order",
                        arguments={"user_id": "u-safe", "delivery_address": "42 MG Road, Bengaluru"},
                    )
                ]
            ),
            lambda msgs, _t: LLMResponse(
                text=f"Confirmed! Order #{_last_tool_json(msgs)['order']['id']} is {_last_tool_json(msgs)['order']['order_status']}."
            ),
        ]
    )

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: mock_llm,
    ) as (api_client, _store):
        restaurants = (await api_client.get("/api/restaurants")).json()
        dosa = next(r for r in restaurants if r["name"] == "Dosa Darbar")
        menu = (await api_client.get(f"/api/restaurants/{dosa['id']}/menu")).json()
        item1 = next(i for i in menu if i["is_available"])
        item2 = [i for i in menu if i["is_available"] and i["id"] != item1["id"]][0]

        await api_client.post(
            "/api/cart/items",
            json={"user_id": "u-safe", "menu_item_id": item1["id"], "quantity": 1},
        )

        # Turn 1: Unconfirmed place_order must be blocked by server gate
        t1 = await api_client.post(
            "/api/chat",
            json={"user_id": "u-safe", "message": "Place my order to 42 MG Road, Bengaluru"},
        )
        assert t1.status_code == 200
        d1 = t1.json()
        assert d1["requires_confirmation"] is True
        assert d1["order"] is None
        assert d1["pending_order"] is not None
        assert d1["tool_calls"][0]["blocked_for_confirmation"] is True

        # Confirming without delivery_address on /confirm when cleared or missing fails;
        # first test that NO order exists in DB yet
        orders_before = (await api_client.get("/api/orders/user/u-safe")).json()
        assert orders_before == []

        # Modify cart outside or via chat -> invalidates prior confirmation!
        # Let's mutate cart via REST API to test stale fingerprint detection on /api/chat/confirm
        await api_client.post(
            "/api/cart/items",
            json={"user_id": "u-safe", "menu_item_id": item2["id"], "quantity": 1},
        )
        stale_confirm = await api_client.post(
            "/api/chat/confirm",
            json={
                "session_id": d1["session_id"],
                "user_id": "u-safe",
                "confirm": True,
                "delivery_address": "42 MG Road, Bengaluru",
            },
        )
        assert stale_confirm.status_code == 200
        stale_data = stale_confirm.json()
        assert stale_data["confirmed"] is False
        assert stale_data["requires_confirmation"] is True
        assert stale_data["order"] is None
        assert "changed" in stale_data["reply"].lower()

        # Now confirm the updated cart via POST /api/chat/confirm -> succeeds!
        ok_confirm = await api_client.post(
            "/api/chat/confirm",
            json={
                "session_id": d1["session_id"],
                "user_id": "u-safe",
                "confirm": True,
                "delivery_address": "42 MG Road, Bengaluru",
            },
        )
        assert ok_confirm.status_code == 200
        ok_data = ok_confirm.json()
        assert ok_data["confirmed"] is True
        assert ok_data["order"]["order_status"] == "PLACED"
        assert ok_data["order"]["total_amount"] == round(item1["price"] + item2["price"], 2)


@pytest.mark.anyio
async def test_confirmed_natural_language_order_and_missing_address(
    test_db_engine,
    db_session: Session,
) -> None:
    mock_llm = ScriptedLLMProvider(
        [
            # Turn 1: LLM tries place_order without delivery address
            LLMResponse(
                tool_calls=[
                    LLMToolCall(id="tc_no_addr", name="place_order", arguments={"user_id": "u-addr"})
                ]
            ),
            LLMResponse(text="Please share your delivery address and confirm your order."),
            # Turn 2: User provides address and confirms -> place_order succeeds
            LLMResponse(
                tool_calls=[
                    LLMToolCall(
                        id="tc_ok_addr",
                        name="place_order",
                        arguments={"user_id": "u-addr", "delivery_address": "99 Koramangala, Bengaluru"},
                    )
                ]
            ),
            lambda msgs, _t: LLMResponse(
                text=f"Order #{_last_tool_json(msgs)['order']['id']} placed!"
            ),
        ]
    )

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: mock_llm,
    ) as (api_client, _store):
        restaurants = (await api_client.get("/api/restaurants")).json()
        dosa = next(r for r in restaurants if r["name"] == "Dosa Darbar")
        menu = (await api_client.get(f"/api/restaurants/{dosa['id']}/menu")).json()
        item = next(i for i in menu if i["is_available"])
        await api_client.post(
            "/api/cart/items",
            json={"user_id": "u-addr", "menu_item_id": item["id"], "quantity": 1},
        )

        # Turn 1: blocked (missing address + confirmation)
        t1 = await api_client.post(
            "/api/chat",
            json={"user_id": "u-addr", "message": "Place my order"},
        )
        assert t1.status_code == 200
        assert t1.json()["requires_confirmation"] is True
        assert t1.json()["order"] is None

        # Attempting /confirm without address returns 400
        bad_confirm = await api_client.post(
            "/api/chat/confirm",
            json={"session_id": t1.json()["session_id"], "user_id": "u-addr", "confirm": True},
        )
        assert bad_confirm.status_code == 400
        assert "delivery_address" in bad_confirm.json()["detail"]

        # Turn 2: Natural language confirmation with delivery address executes place_order
        t2 = await api_client.post(
            "/api/chat",
            json={
                "user_id": "u-addr",
                "session_id": t1.json()["session_id"],
                "message": "Yes, confirm and deliver to 99 Koramangala, Bengaluru",
            },
        )
        assert t2.status_code == 200
        d2 = t2.json()
        assert d2["order"] is not None
        assert d2["order"]["order_status"] == "PLACED"
        assert d2["requires_confirmation"] is False


@pytest.mark.anyio
async def test_session_history_isolation_and_history_limit(
    test_db_engine,
    db_session: Session,
) -> None:
    mock_llm = ScriptedLLMProvider(
        [
            LLMResponse(text="Reply 1"),
            LLMResponse(text="Reply 2"),
            LLMResponse(text="Reply 3"),
        ]
    )

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: mock_llm,
        max_history=4,
    ) as (api_client, _store):
        r1 = await api_client.post("/api/chat", json={"user_id": "alice", "message": "Msg 1"})
        sess_id = r1.json()["session_id"]
        await api_client.post("/api/chat", json={"user_id": "alice", "session_id": sess_id, "message": "Msg 2"})
        await api_client.post("/api/chat", json={"user_id": "alice", "session_id": sess_id, "message": "Msg 3"})

        # History limit of 4 messages retains last 2 turns (Msg 2, Reply 2, Msg 3, Reply 3)
        hist = await api_client.get(f"/api/chat/sessions/{sess_id}", params={"user_id": "alice"})
        assert hist.status_code == 200
        messages = hist.json()["messages"]
        assert len(messages) == 4
        assert [m["content"] for m in messages] == ["Msg 2", "Reply 2", "Msg 3", "Reply 3"]

        # Another user cannot read or hijack Alice's session
        bob_read = await api_client.get(f"/api/chat/sessions/{sess_id}", params={"user_id": "bob"})
        assert bob_read.status_code == 403

        bob_chat = await api_client.post(
            "/api/chat",
            json={"user_id": "bob", "session_id": sess_id, "message": "Steal session"},
        )
        assert bob_chat.status_code == 403


@pytest.mark.anyio
async def test_mcp_server_unavailable_returns_503_and_degraded_health(
    test_db_engine,
    db_session: Session,
) -> None:
    def _failing_http_client() -> httpx2.AsyncClient:
        async def _raise_connect_error(_request):
            raise httpx2.ConnectError("Connection refused")

        return httpx2.AsyncClient(
            transport=httpx2.MockTransport(_raise_connect_error),
            base_url="http://127.0.0.1:8999",
        )

    broken_mcp = MCPClient(
        server_url="http://127.0.0.1:8999/mcp",
        http_client_factory=_failing_http_client,
    )
    mock_llm = ScriptedLLMProvider([LLMResponse(text="Should not run")])

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: mock_llm,
        mcp_client_override=broken_mcp,
    ) as (api_client, _store):
        health = (await api_client.get("/api/chat/health")).json()
        assert health["mcp_connected"] is False
        assert health["status"] == "degraded"

        chat_resp = await api_client.post(
            "/api/chat",
            json={"user_id": "u1", "message": "Hello"},
        )
        assert chat_resp.status_code == 503
        assert "unavailable" in chat_resp.json()["detail"].lower()
