"""Stage 6 end-to-end integration, PostgreSQL URL normalization, and failure tests."""

import json
from pathlib import Path
import sys

import httpx2
import pytest
from sqlalchemy.orm import Session

REPO_ROOT = Path(__file__).resolve().parents[2]
MCP_DIR = REPO_ROOT / "mcp_server"
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

from app.core.config import Settings  # noqa: E402
from app.core.exceptions import ServiceUnavailableError  # noqa: E402
from app.database.session import normalize_database_url  # noqa: E402
from app.services.llm_provider import BaseLLMProvider, LLMMessage, LLMResponse, LLMToolCall  # noqa: E402
from app.services.mcp_client import MCPToolDefinition  # noqa: E402
from src.server import create_mcp_server  # noqa: E402
from tests.test_ai_chat import ScriptedLLMProvider, mint_auth_headers, open_wired_chat_client  # noqa: E402


@pytest.fixture()
def anyio_backend() -> str:
    return "asyncio"


def test_normalize_database_url_for_managed_postgresql() -> None:
    assert normalize_database_url("postgres://u:p@host:5432/db") == "postgresql+psycopg://u:p@host:5432/db"
    assert normalize_database_url("postgresql://u:p@host:5432/db") == "postgresql+psycopg://u:p@host:5432/db"
    assert normalize_database_url("sqlite:///./test.db") == "sqlite:///./test.db"


@pytest.mark.anyio
async def test_mcp_server_custom_health_route() -> None:
    mcp_server = create_mcp_server()
    starlette_app = mcp_server.streamable_http_app(streamable_http_path="/mcp", host="127.0.0.1")
    async with starlette_app.router.lifespan_context(starlette_app):
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=starlette_app),
            base_url="http://127.0.0.1:8001",
            headers={"Host": "127.0.0.1:8001"},
        ) as client:
            resp = await client.get("/health")
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "ok"
            assert data["transport"] == "streamable-http"


@pytest.mark.anyio
async def test_complete_end_to_end_user_journey(test_db_engine, db_session: Session) -> None:
    """Exercise all 15 E2E steps: REST catalog/cart + AI/MCP add + confirmation + order verification."""
    user_id = "e2e-journey-user"

    def step_ai_add(msgs: list[LLMMessage], _tools: list[MCPToolDefinition]) -> LLMResponse:
        # Inspect menu result from MCP and add item
        menu_payload = json.loads(msgs[-1].content)
        rest_id = menu_payload["restaurant"]["restaurant_id"]
        coffee = next(i for i in menu_payload["menu_items"] if i["name"] == "Madras Filter Coffee")
        return LLMResponse(
            tool_calls=[
                LLMToolCall(
                    id="e2e_add",
                    name="add_to_cart",
                    arguments={
                        "user_id": user_id,
                        "restaurant_id": rest_id,
                        "menu_item_id": coffee["menu_item_id"],
                        "quantity": 1,
                    },
                )
            ]
        )

    mock_llm = ScriptedLLMProvider(
        [
            # Natural-language request -> get_menu -> add_to_cart
            LLMResponse(
                tool_calls=[
                    LLMToolCall(id="e2e_menu", name="get_menu", arguments={"restaurant_id": 2})
                ]
            ),
            step_ai_add,
            LLMResponse(text="Added 1 Madras Filter Coffee to your cart."),
            # Request order -> blocked for confirmation
            LLMResponse(
                tool_calls=[
                    LLMToolCall(
                        id="e2e_order",
                        name="place_order",
                        arguments={"user_id": user_id, "delivery_address": "14 Residency Road, Bengaluru"},
                    )
                ]
            ),
            LLMResponse(text="Please review your cart summary and confirm your order."),
        ]
    )

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: mock_llm,
    ) as (api_client, _store):
        user_id, headers = await mint_auth_headers(api_client)
        _other_id, other_headers = await mint_auth_headers(api_client)
        # 1-4: Load restaurants, select Dosa Darbar, load menu
        restaurants = (await api_client.get("/api/restaurants")).json()
        dosa = next(r for r in restaurants if r["name"] == "Dosa Darbar")
        menu = (await api_client.get(f"/api/restaurants/{dosa['id']}/menu")).json()
        masala_dosa = next(i for i in menu if i["name"] == "Mysore Masala Dosa")
        vada_combo = next(i for i in menu if i["name"] == "Idli Vada Combo")

        # 5-6: Add items via authenticated REST, change quantity, remove one item
        await api_client.post(
            "/api/cart/items",
            json={"menu_item_id": masala_dosa["id"], "quantity": 1},
            headers=headers,
        )
        cart_2 = (
            await api_client.post(
                "/api/cart/items",
                json={"menu_item_id": vada_combo["id"], "quantity": 1},
                headers=headers,
            )
        ).json()
        dosa_cart_item_id = cart_2["items"][0]["id"]
        vada_cart_item_id = cart_2["items"][1]["id"]

        await api_client.patch(
            f"/api/cart/items/{dosa_cart_item_id}",
            json={"quantity": 2},
            headers=headers,
        )
        await api_client.delete(
            f"/api/cart/items/{vada_cart_item_id}",
            headers=headers,
        )

        # 7-8: Natural-language AI request invokes real authenticated MCP tools
        chat_add = await api_client.post(
            "/api/chat",
            json={"message": "Also add a Madras Filter Coffee from Dosa Darbar"},
            headers=headers,
        )
        assert chat_add.status_code == 200
        chat_add_data = chat_add.json()
        assert [t["tool_name"] for t in chat_add_data["tool_calls"]] == [
            "get_menu",
            "add_to_cart",
        ]

        # 9: Retrieve live cart
        live_cart = (await api_client.get("/api/cart/me", headers=headers)).json()
        assert live_cart["item_count"] == 3
        expected_total = round(masala_dosa["price"] * 2 + 60.0, 2)
        assert live_cart["total_amount"] == expected_total

        # 10-11: Request order -> backend requires explicit confirmation
        chat_order = await api_client.post(
            "/api/chat",
            json={
                "session_id": chat_add_data["session_id"],
                "message": "Place my order to 14 Residency Road, Bengaluru",
            },
            headers=headers,
        )
        assert chat_order.status_code == 200
        assert chat_order.json()["requires_confirmation"] is True
        assert chat_order.json()["order"] is None

        # 12: Confirm order with delivery address
        confirm_resp = await api_client.post(
            "/api/chat/confirm",
            json={
                "session_id": chat_add_data["session_id"],
                "confirm": True,
                "delivery_address": "14 Residency Road, Bengaluru",
            },
            headers=headers,
        )
        assert confirm_resp.status_code == 200
        confirmed_order = confirm_resp.json()["order"]
        assert confirmed_order["order_status"] == "PLACED"
        assert confirmed_order["total_amount"] == expected_total

        # 13-15: Retrieve order from My Orders & order detail with ownership check
        orders_list = (await api_client.get("/api/orders/me", headers=headers)).json()
        assert len(orders_list) == 1
        assert orders_list[0]["id"] == confirmed_order["id"]
        assert orders_list[0]["total_amount"] == expected_total
        assert len(orders_list[0]["items"]) == 2

        detail_ok = await api_client.get(
            f"/api/orders/{confirmed_order['id']}",
            headers=headers,
        )
        assert detail_ok.status_code == 200
        detail_forbidden = await api_client.get(
            f"/api/orders/{confirmed_order['id']}",
            headers=other_headers,
        )
        assert detail_forbidden.status_code == 403


@pytest.mark.anyio
async def test_llm_provider_error_and_missing_session_handling(
    test_db_engine,
    db_session: Session,
) -> None:
    class FailingLLMProvider(BaseLLMProvider):
        provider_name = "mock"
        model_name = "mock-model"

        async def generate(self, messages: list[LLMMessage], tools: list[MCPToolDefinition]) -> LLMResponse:
            raise ServiceUnavailableError(
                "LLM provider returned an error while generating a response.",
                status_code=502,
            )

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: FailingLLMProvider(),
        settings_override=Settings(
            llm_provider="openai_compatible",
            llm_api_key="sk-secret-must-never-leak",
            llm_model="gpt-test",
            mcp_server_url="http://127.0.0.1:8001/mcp",
        ),
    ) as (api_client, _store):
        _uid, headers = await mint_auth_headers(api_client)
        # LLM outage returns 502 without leaking secret
        fail_resp = await api_client.post(
            "/api/chat",
            json={"message": "Hello"},
            headers=headers,
        )
        assert fail_resp.status_code == 502
        assert "sk-secret-must-never-leak" not in fail_resp.text

        # Missing/expired session returns 404 on both history and confirm endpoints
        missing_hist = await api_client.get(
            "/api/chat/sessions/sess_missing_999",
            headers=headers,
        )
        assert missing_hist.status_code == 404

        missing_confirm = await api_client.post(
            "/api/chat/confirm",
            json={"session_id": "sess_missing_999", "confirm": True},
            headers=headers,
        )
        assert missing_confirm.status_code == 404
