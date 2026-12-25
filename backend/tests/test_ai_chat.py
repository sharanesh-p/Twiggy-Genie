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


async def mint_auth_headers(
    api_client: httpx.AsyncClient,
    *,
    diet: str = "veg",
    city: str = "Bengaluru",
) -> tuple[str, dict[str, str]]:
    """Issue a real evaluation JWT via POST /api/eval/token and return (user_id, auth_headers)."""
    resp = await api_client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": [], "city": city, "budget": 1000},
    )
    assert resp.status_code == 200, resp.text
    token = resp.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    me = await api_client.get("/api/users/me", headers=headers)
    assert me.status_code == 200, me.text
    return me.json()["user_id"], headers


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
        assert len(health["discovered_tools"]) == 8
        assert "search_restaurants" in health["discovered_tools"]
        assert "preview_order" in health["discovered_tools"]

        user_id, headers = await mint_auth_headers(api_client)
        chat_resp = await api_client.post(
            "/api/chat",
            json={"user_id": user_id, "message": "Find South Indian food"},
            headers=headers,
        )
        assert chat_resp.status_code == 503
        assert "LLM_API_KEY" in chat_resp.json()["detail"]


@pytest.mark.anyio
async def test_natural_language_search_menu_multi_tool_cart_and_update(
    test_db_engine,
    db_session: Session,
) -> None:
    # Single turn with multiple canonical MCP tool calls: search_restaurants -> get_menu -> add_to_cart
    def step_get_menu(msgs: list[LLMMessage], _tools: list[MCPToolDefinition]) -> LLMResponse:
        search_data = _last_tool_json(msgs)
        dosa_id = search_data["restaurants"][0]["restaurant_id"]
        return LLMResponse(
            tool_calls=[
                LLMToolCall(id="tc2", name="get_menu", arguments={"restaurant_id": dosa_id})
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
                        "user_id": "spoofed-other-user",  # Orchestrator strips user_id; JWT governs identity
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

    def step_add_more(msgs: list[LLMMessage], _tools: list[MCPToolDefinition]) -> LLMResponse:
        cart_data = _last_tool_json(msgs)["cart"]
        item_id = cart_data["items"][0]["menu_item_id"]
        return LLMResponse(
            tool_calls=[
                LLMToolCall(
                    id="tc5",
                    name="add_to_cart",
                    arguments={"menu_item_id": item_id, "quantity": 1},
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
            # Turn 2: view_cart -> add_to_cart (+1)
            LLMResponse(
                tool_calls=[
                    LLMToolCall(id="tc4", name="view_cart", arguments={})
                ]
            ),
            step_add_more,
            step_final_update_reply,
        ]
    )

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: mock_llm,
    ) as (api_client, _store):
        user_id, headers = await mint_auth_headers(api_client)
        turn1 = await api_client.post(
            "/api/chat",
            json={"message": "Find South Indian food and add 2 Mysore Masala Dosas"},
            headers=headers,
        )
        assert turn1.status_code == 200
        body1 = turn1.json()
        assert [t["tool_name"] for t in body1["tool_calls"]] == [
            "search_restaurants",
            "get_menu",
            "add_to_cart",
        ]
        # Verify user_id spoofing by LLM was stripped before MCP execution
        assert "user_id" not in body1["tool_calls"][2]["arguments"]
        assert "280.0" in body1["reply"]

        # Verify actual DB cart was mutated via authenticated REST API
        rest_cart = (await api_client.get("/api/cart/me", headers=headers)).json()
        assert rest_cart["user_id"] == user_id
        assert rest_cart["item_count"] == 2
        assert rest_cart["total_amount"] == 280.0

        # Turn 2: add another dosa in same session
        turn2 = await api_client.post(
            "/api/chat",
            json={
                "session_id": body1["session_id"],
                "message": "Make that 3 dosas instead",
            },
            headers=headers,
        )
        assert turn2.status_code == 200
        body2 = turn2.json()
        assert [t["tool_name"] for t in body2["tool_calls"]] == ["view_cart", "add_to_cart"]
        assert "420.0" in body2["reply"]

        # Verify LLM discovered all 8 canonical tools
        assert len(mock_llm.recorded_calls[0][1]) == 8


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
                        name="get_menu",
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
        _uid, headers = await mint_auth_headers(api_client)
        resp = await api_client.post(
            "/api/chat",
            json={"message": "Show menu for restaurant 99999"},
            headers=headers,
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
        _uid, headers = await mint_auth_headers(api_client)
        restaurants = (await api_client.get("/api/restaurants")).json()
        dosa = next(r for r in restaurants if r["name"] == "Dosa Darbar")
        menu = (await api_client.get(f"/api/restaurants/{dosa['id']}/menu")).json()
        item1 = next(i for i in menu if i["is_available"])
        item2 = [i for i in menu if i["is_available"] and i["id"] != item1["id"]][0]

        await api_client.post(
            "/api/cart/items",
            json={"menu_item_id": item1["id"], "quantity": 1},
            headers=headers,
        )

        # Turn 1: Unconfirmed place_order must be blocked by server gate (and issue real preview)
        t1 = await api_client.post(
            "/api/chat",
            json={"message": "Place my order to 42 MG Road, Bengaluru"},
            headers=headers,
        )
        assert t1.status_code == 200
        d1 = t1.json()
        assert d1["requires_confirmation"] is True
        assert d1["order"] is None
        assert d1["pending_order"] is not None
        assert d1["tool_calls"][0]["blocked_for_confirmation"] is True

        # Confirm NO order exists in DB yet
        orders_before = (await api_client.get("/api/orders/me", headers=headers)).json()
        assert orders_before == []

        # Mutate cart via REST API -> stale fingerprint detection on /api/chat/confirm
        await api_client.post(
            "/api/cart/items",
            json={"menu_item_id": item2["id"], "quantity": 1},
            headers=headers,
        )
        stale_confirm = await api_client.post(
            "/api/chat/confirm",
            json={
                "session_id": d1["session_id"],
                "confirm": True,
                "delivery_address": "42 MG Road, Bengaluru",
            },
            headers=headers,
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
                "confirm": True,
                "delivery_address": "42 MG Road, Bengaluru",
            },
            headers=headers,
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
                    LLMToolCall(id="tc_no_addr", name="place_order", arguments={})
                ]
            ),
            LLMResponse(text="Please share your delivery address before I can preview your order."),
            # Turn 2: User provides address -> server gate issues real backend preview & asks to confirm
            LLMResponse(
                tool_calls=[
                    LLMToolCall(
                        id="tc_prev_addr",
                        name="place_order",
                        arguments={"delivery_address": "99 Koramangala, Bengaluru"},
                    )
                ]
            ),
            LLMResponse(text="Please review and confirm your order to 99 Koramangala, Bengaluru."),
            # Turn 3: User explicitly confirms real preview -> place_order succeeds
            LLMResponse(
                tool_calls=[
                    LLMToolCall(
                        id="tc_ok_addr",
                        name="place_order",
                        arguments={"delivery_address": "99 Koramangala, Bengaluru"},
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
        _uid, headers = await mint_auth_headers(api_client)
        restaurants = (await api_client.get("/api/restaurants")).json()
        dosa = next(r for r in restaurants if r["name"] == "Dosa Darbar")
        menu = (await api_client.get(f"/api/restaurants/{dosa['id']}/menu")).json()
        item = next(i for i in menu if i["is_available"])
        await api_client.post(
            "/api/cart/items",
            json={"menu_item_id": item["id"], "quantity": 1},
            headers=headers,
        )

        # Turn 1: blocked (missing address + confirmation)
        t1 = await api_client.post(
            "/api/chat",
            json={"message": "Place my order"},
            headers=headers,
        )
        assert t1.status_code == 200
        assert t1.json()["requires_confirmation"] is True
        assert t1.json()["order"] is None

        # Attempting /confirm without address returns 400
        bad_confirm = await api_client.post(
            "/api/chat/confirm",
            json={"session_id": t1.json()["session_id"], "confirm": True},
            headers=headers,
        )
        assert bad_confirm.status_code == 400
        assert "delivery_address" in bad_confirm.json()["detail"]

        # Turn 2: Address provided -> server gate issues real preview_order confirmation_id and still requires explicit approval
        t2 = await api_client.post(
            "/api/chat",
            json={
                "session_id": t1.json()["session_id"],
                "message": "Deliver to 99 Koramangala, Bengaluru",
            },
            headers=headers,
        )
        assert t2.status_code == 200
        d2 = t2.json()
        assert d2["order"] is None
        assert d2["requires_confirmation"] is True
        assert d2["pending_order"]["confirmation_token"] not in ("", "awaiting_address")

        # Turn 3: Explicit confirmation of the verified preview executes place_order
        t3 = await api_client.post(
            "/api/chat",
            json={
                "session_id": t1.json()["session_id"],
                "message": "Yes, confirm and place it",
            },
            headers=headers,
        )
        assert t3.status_code == 200
        d3 = t3.json()
        assert d3["order"] is not None
        assert d3["order"]["order_status"] == "PLACED"
        assert d3["requires_confirmation"] is False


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
        alice_id, alice_headers = await mint_auth_headers(api_client)
        _bob_id, bob_headers = await mint_auth_headers(api_client)
        r1 = await api_client.post("/api/chat", json={"message": "Msg 1"}, headers=alice_headers)
        sess_id = r1.json()["session_id"]
        await api_client.post("/api/chat", json={"session_id": sess_id, "message": "Msg 2"}, headers=alice_headers)
        await api_client.post("/api/chat", json={"session_id": sess_id, "message": "Msg 3"}, headers=alice_headers)

        # History limit of 4 messages retains last 2 turns (Msg 2, Reply 2, Msg 3, Reply 3)
        hist = await api_client.get(f"/api/chat/sessions/{sess_id}", headers=alice_headers)
        assert hist.status_code == 200
        messages = hist.json()["messages"]
        assert len(messages) == 4
        assert [m["content"] for m in messages] == ["Msg 2", "Reply 2", "Msg 3", "Reply 3"]

        # Another user cannot read or hijack Alice's session
        bob_read = await api_client.get(f"/api/chat/sessions/{sess_id}", headers=bob_headers)
        assert bob_read.status_code == 403

        bob_chat = await api_client.post(
            "/api/chat",
            json={"session_id": sess_id, "message": "Steal session"},
            headers=bob_headers,
        )
        assert bob_chat.status_code == 403

        # User-id spoofing mismatch in body is rejected
        spoof_chat = await api_client.post(
            "/api/chat",
            json={"user_id": alice_id, "message": "Spoof Alice"},
            headers=bob_headers,
        )
        assert spoof_chat.status_code == 403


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

        _uid, headers = await mint_auth_headers(api_client)
        chat_resp = await api_client.post(
            "/api/chat",
            json={"message": "Hello"},
            headers=headers,
        )
        assert chat_resp.status_code == 503
        assert "unavailable" in chat_resp.json()["detail"].lower()


@pytest.mark.anyio
async def test_mcp_client_unwraps_nested_exception_group_and_redacts_secrets(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nested BaseExceptionGroup leaf errors are logged clearly with secrets redacted and zero retries."""
    from contextlib import asynccontextmanager
    import logging

    from mcp.shared.exceptions import MCPError

    import app.services.mcp_client as mcp_client_mod
    from app.core.exceptions import ServiceUnavailableError

    fake_jwt = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJ1c2VyXzEyMyJ9.supersecret"
    leaf_exc = MCPError(
        code=-32000,
        message=(
            f"SSE stream failed: Server-sent event exceeded the 1048576 byte limit. "
            f"Authorization: Bearer {fake_jwt} api_key=sk-secretvalue123"
        ),
    )
    inner_group = BaseExceptionGroup("unhandled errors in a TaskGroup", [leaf_exc])
    outer_group = BaseExceptionGroup("unhandled errors in a TaskGroup", [inner_group])

    attempts = 0

    @asynccontextmanager
    async def _failing_streamable_http(*_args, **_kwargs):
        nonlocal attempts
        attempts += 1
        raise outer_group
        yield  # pragma: no cover

    monkeypatch.setattr(mcp_client_mod, "streamable_http_client", _failing_streamable_http)

    client = MCPClient(server_url="http://127.0.0.1:8999/mcp")
    with caplog.at_level(logging.ERROR, logger="app.services.mcp_client"):
        with pytest.raises(ServiceUnavailableError, match="unavailable"):
            await client.call_tool(
                "add_to_cart",
                {"menu_item_id": 1, "quantity": 1},
                auth_token=fake_jwt,
            )

    # Zero blind retries on tool calls (mutation safety)
    assert attempts == 1

    combined = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "MCPError" in combined
    assert "1048576 byte limit" in combined
    assert "unhandled errors in a TaskGroup" not in combined
    assert fake_jwt not in combined
    assert "sk-secretvalue123" not in combined
    assert "[REDACTED]" in combined


@pytest.mark.anyio
async def test_mcp_client_classifies_nested_timeout_inside_exception_group(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TimeoutException wrapped in nested BaseExceptionGroup raises the dedicated timeout error."""
    from contextlib import asynccontextmanager

    import app.services.mcp_client as mcp_client_mod
    from app.core.exceptions import ServiceUnavailableError

    timeout_group = BaseExceptionGroup(
        "unhandled errors in a TaskGroup",
        [BaseExceptionGroup("inner", [httpx2.ReadTimeout("Simulated read timeout")])],
    )

    @asynccontextmanager
    async def _timeout_stream(*_args, **_kwargs):
        raise timeout_group
        yield  # pragma: no cover

    monkeypatch.setattr(mcp_client_mod, "streamable_http_client", _timeout_stream)
    client = MCPClient(server_url="http://127.0.0.1:8999/mcp")
    with pytest.raises(ServiceUnavailableError, match="Timed out waiting for MCP tool 'search_restaurants'"):
        await client.call_tool("search_restaurants", {"location": "Bengaluru"})
