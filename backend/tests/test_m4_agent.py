"""Comprehensive M4 AI Agent tests: multi-step ordering, personalization, loop guards, and Gemini errors."""

import asyncio
from types import SimpleNamespace
from typing import Any

from google.genai import errors as genai_errors
from google.genai import types as genai_types
import pytest
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import ConfigurationError, ServiceUnavailableError
from app.services.llm_provider import (
    GeminiLLMProvider,
    LLMMessage,
    LLMResponse,
    LLMToolCall,
)
from app.services.mcp_client import MCPClient, MCPToolDefinition
from tests.test_ai_chat import ScriptedLLMProvider, mint_auth_headers, open_wired_chat_client


@pytest.fixture()
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_m4_multi_item_preview_confirm_place_track_and_cancel_workflow(
    test_db_engine,
    db_session: Session,
) -> None:
    """Exercise full multi-step AI journey: search -> menu -> 2x add -> view -> preview -> confirm -> track -> cancel."""
    def step_select_menu(msgs: list[LLMMessage], _tools: list[MCPToolDefinition]) -> LLMResponse:
        search_payload = next(m for m in reversed(msgs) if m.role == "tool")
        import json
        spice_id = json.loads(search_payload.content)["restaurants"][0]["restaurant_id"]
        return LLMResponse(
            tool_calls=[LLMToolCall(id="m4_menu", name="get_menu", arguments={"restaurant_id": spice_id})]
        )

    def step_add_two_items(msgs: list[LLMMessage], _tools: list[MCPToolDefinition]) -> LLMResponse:
        import json
        menu_payload = json.loads(next(m for m in reversed(msgs) if m.role == "tool").content)
        avail = [i for i in menu_payload["menu_items"] if i["is_available"]]
        paneer = next(i for i in avail if i["name"] == "Paneer Tikka Masala")
        butter_chicken = next(i for i in avail if i["name"] == "Butter Chicken")
        rest_id = menu_payload["restaurant"]["restaurant_id"]
        return LLMResponse(
            tool_calls=[
                LLMToolCall(
                    id="m4_add1",
                    name="add_to_cart",
                    arguments={"restaurant_id": rest_id, "menu_item_id": paneer["menu_item_id"], "quantity": 2},
                ),
                LLMToolCall(
                    id="m4_add2",
                    name="add_to_cart",
                    arguments={"restaurant_id": rest_id, "menu_item_id": butter_chicken["menu_item_id"], "quantity": 1},
                ),
            ]
        )

    def step_preview_order(msgs: list[LLMMessage], _tools: list[MCPToolDefinition]) -> LLMResponse:
        return LLMResponse(
            tool_calls=[
                LLMToolCall(
                    id="m4_prev",
                    name="preview_order",
                    arguments={"delivery_address": "12 Indiranagar 100ft Rd, Bengaluru"},
                )
            ]
        )

    def step_present_preview(msgs: list[LLMMessage], _tools: list[MCPToolDefinition]) -> LLMResponse:
        import json
        prev = json.loads(next(m for m in reversed(msgs) if m.role == "tool").content)["preview"]
        return LLMResponse(
            text=(
                f"Order summary from {prev['restaurant_name']}: "
                f"{prev['item_count']} items, total ₹{prev['total_amount']}. Please confirm."
            )
        )

    def step_place_after_confirm(msgs: list[LLMMessage], _tools: list[MCPToolDefinition]) -> LLMResponse:
        return LLMResponse(
            tool_calls=[
                LLMToolCall(
                    id="m4_place",
                    name="place_order",
                    arguments={
                        "confirmation_id": "conf_llm_ignored",
                        "delivery_address": "12 Indiranagar 100ft Rd, Bengaluru",
                    },
                )
            ]
        )

    def step_track_latest(msgs: list[LLMMessage], _tools: list[MCPToolDefinition]) -> LLMResponse:
        # Read latest order_id from the structured untrusted JSON context embedded in the user turn
        from app.services.agent_security import extract_untrusted_context

        ctx_payload = extract_untrusted_context(
            next(m.content for m in reversed(msgs) if m.role == "user")
        )
        recent_orders = ctx_payload["untrusted_context"]["user_profile"]["recent_orders"]
        oid = int(next(o["order_id"] for o in recent_orders if o["restaurant_name"] == "Spice Route Kitchen"))
        return LLMResponse(
            tool_calls=[LLMToolCall(id="m4_track", name="track_order", arguments={"order_id": oid})]
        )

    def step_cancel_latest(msgs: list[LLMMessage], _tools: list[MCPToolDefinition]) -> LLMResponse:
        import json
        tracked = json.loads(next(m for m in reversed(msgs) if m.role == "tool").content)["order"]
        return LLMResponse(
            tool_calls=[
                LLMToolCall(
                    id="m4_cancel",
                    name="cancel_order",
                    arguments={"order_id": tracked["id"], "note": "Customer requested cancellation"},
                )
            ]
        )

    mock_llm = ScriptedLLMProvider(
        [
            # Turn 1: Search -> Menu -> Add 2 items
            LLMResponse(tool_calls=[LLMToolCall(id="m4_s", name="search_restaurants", arguments={"search": "Spice Route"})]),
            step_select_menu,
            step_add_two_items,
            LLMResponse(text="Added both items to your cart."),
            # Turn 2: View cart & preview_order
            LLMResponse(tool_calls=[LLMToolCall(id="m4_vc", name="view_cart", arguments={})]),
            step_preview_order,
            step_present_preview,
            # Turn 3: Ambiguous question must NOT place order
            LLMResponse(text="Would you like me to go ahead and place it?"),
            # Turn 4: Explicit approval -> place_order using real backend confirmation_id
            step_place_after_confirm,
            LLMResponse(text="Order placed!"),
            # Turn 5: Track latest order -> Cancel order
            step_track_latest,
            step_cancel_latest,
            LLMResponse(text="Your order has been cancelled."),
        ]
    )

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: mock_llm,
    ) as (api_client, _store):
        # Provide verified allergen metadata on Spice Route Kitchen's fixture items so
        # M5.2 authenticated discovery allows safe non-peanut items for this peanut-allergic user.
        from app.models.entities import MenuItem, Restaurant

        spice = db_session.query(Restaurant).filter_by(name="Spice Route Kitchen").one()
        for menu_item in db_session.query(MenuItem).filter_by(restaurant_id=spice.id).all():
            menu_item.allergens_verified = True
        db_session.commit()

        _uid, headers = await mint_auth_headers(api_client)
        # Update user profile with diet, allergens, preferences, and budget
        await api_client.patch(
            "/api/users/me",
            json={
                "full_name": "Kiran Rao",
                "city": "Bengaluru",
                "diet": "nonveg",
                "allergens": ["peanut"],
                "default_budget": 600,
                "delivery_address": "12 Indiranagar 100ft Rd, Bengaluru",
            },
            headers=headers,
        )

        # Turn 1: multi-item add with explicit dish names and quantities
        t1 = await api_client.post(
            "/api/chat",
            json={
                "message": "Find Spice Route Kitchen and add 2 Paneer Tikka Masalas and 1 Butter Chicken"
            },
            headers=headers,
        )
        assert t1.status_code == 200
        sess_id = t1.json()["session_id"]
        assert [c["tool_name"] for c in t1.json()["tool_calls"]] == ["search_restaurants", "get_menu", "add_to_cart", "add_to_cart"]

        # Verify static system prompt excludes user strings while structured JSON context carries profile
        from app.services.agent_security import extract_untrusted_context

        sys_prompt = mock_llm.recorded_calls[0][0][0].content or ""
        ctx_dict = extract_untrusted_context(mock_llm.recorded_calls[0][0][1].content)
        profile_ctx = ctx_dict["untrusted_context"]["user_profile"]
        assert "Kiran Rao" not in sys_prompt
        assert profile_ctx["full_name"] == "Kiran Rao"
        assert profile_ctx["allergens"] == ["peanut"]
        assert profile_ctx["city"] == "Bengaluru"
        assert profile_ctx["default_budget"] == 600

        # Turn 2: preview_order
        t2 = await api_client.post(
            "/api/chat",
            json={"session_id": sess_id, "message": "I want to place my order"},
            headers=headers,
        )
        assert t2.status_code == 200
        assert t2.json()["requires_confirmation"] is True
        assert t2.json()["order"] is None

        # Turn 3: ambiguous question does NOT place order
        t3 = await api_client.post(
            "/api/chat",
            json={"session_id": sess_id, "message": "Should I confirm?"},
            headers=headers,
        )
        assert t3.status_code == 200
        assert t3.json()["order"] is None
        assert t3.json()["requires_confirmation"] is True

        # Turn 4: explicit approval places order
        t4 = await api_client.post(
            "/api/chat",
            json={"session_id": sess_id, "message": "Yes, confirm and place it"},
            headers=headers,
        )
        assert t4.status_code == 200
        assert t4.json()["order"]["order_status"] == "PLACED"
        order_id = t4.json()["order"]["id"]

        # Turn 5: track and cancel order via MCP
        t5 = await api_client.post(
            "/api/chat",
            json={"session_id": sess_id, "message": "Track and cancel my latest order"},
            headers=headers,
        )
        assert t5.status_code == 200
        assert [c["tool_name"] for c in t5.json()["tool_calls"]] == ["track_order", "cancel_order"]
        assert t5.json()["tool_calls"][1]["result"]["order"]["order_status"] == "CANCELLED"
        assert t5.json()["tool_calls"][1]["result"]["order"]["id"] == order_id


@pytest.mark.anyio
async def test_m4_duplicate_tool_call_guard_and_iteration_limit(
    test_db_engine,
    db_session: Session,
) -> None:
    """Identical repeated tool calls in one turn are blocked; bounded loop terminates cleanly."""
    mock_llm = ScriptedLLMProvider(
        [
            # Two identical search calls in the same turn -> second skipped
            LLMResponse(
                tool_calls=[
                    LLMToolCall(id="d1", name="search_restaurants", arguments={"search": "Dosa"}),
                    LLMToolCall(id="d2", name="search_restaurants", arguments={"search": "Dosa"}),
                ]
            ),
            # Keep calling distinct queries past max_tool_iterations=2
            LLMResponse(tool_calls=[LLMToolCall(id="d3", name="search_restaurants", arguments={"search": "Biryani"})]),
            LLMResponse(tool_calls=[LLMToolCall(id="d4", name="search_restaurants", arguments={"search": "Idli"})]),
        ]
    )

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: mock_llm,
    ) as (api_client, _store):
        from app.api.routes.chat import get_chat_orchestrator
        from app.main import app

        orig_factory = app.dependency_overrides[get_chat_orchestrator]
        orch = orig_factory()
        orch.max_tool_iterations = 2
        app.dependency_overrides[get_chat_orchestrator] = lambda: orch

        _uid, headers = await mint_auth_headers(api_client)
        resp = await api_client.post(
            "/api/chat",
            json={"message": "Search dosa"},
            headers=headers,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["tool_calls"][0]["is_error"] is False
        assert data["tool_calls"][1]["is_error"] is True
        assert "duplicate" in data["tool_calls"][1]["result"]["error"].lower()
        assert "maximum number of tool steps" in data["reply"].lower()


@pytest.mark.anyio
async def test_m4_missing_required_mcp_tools_returns_503(
    test_db_engine,
    db_session: Session,
) -> None:
    class IncompleteMCP(MCPClient):
        async def list_tools(self, *, auth_token: str | None = None) -> list[MCPToolDefinition]:
            return [
                MCPToolDefinition(
                    name="search_restaurants",
                    description="Search",
                    input_schema={"type": "object", "properties": {}},
                )
            ]

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: ScriptedLLMProvider([LLMResponse(text="hi")]),
        mcp_client_override=IncompleteMCP(server_url="http://127.0.0.1:8001/mcp"),
    ) as (api_client, _store):
        _uid, headers = await mint_auth_headers(api_client)
        resp = await api_client.post("/api/chat", json={"message": "Find food"}, headers=headers)
        assert resp.status_code == 503
        assert "missing required ordering tools" in resp.json()["detail"].lower()


@pytest.mark.anyio
async def test_m4_gemini_provider_timeout_rate_limit_auth_and_malformed_args() -> None:
    """GeminiLLMProvider maps timeout, 429, 401/403, malformed args, and empty candidates safely."""
    # 1. Timeout
    p_timeout = GeminiLLMProvider(api_key="secret-gem-key", model="gemini-2.5-flash", timeout=0.05)

    async def slow_gen(**_kwargs: Any):
        await asyncio.sleep(0.2)

    p_timeout._client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=slow_gen)))
    with pytest.raises(ServiceUnavailableError, match="timed out"):
        await p_timeout.generate([LLMMessage(role="user", content="hi")], [])

    # 2. Rate limit (429)
    p_rate = GeminiLLMProvider(api_key="secret-gem-key", model="gemini-2.5-flash")

    async def rate_gen(**_kwargs: Any):
        raise genai_errors.APIError(429, {"error": {"message": "Quota exceeded"}})

    p_rate._client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=rate_gen)))
    with pytest.raises(ServiceUnavailableError, match="rate limit"):
        await p_rate.generate([LLMMessage(role="user", content="hi")], [])

    # 3. Auth error (401)
    p_auth = GeminiLLMProvider(api_key="secret-gem-key", model="gemini-2.5-flash")

    async def auth_gen(**_kwargs: Any):
        raise genai_errors.APIError(401, {"error": {"message": "API key invalid"}})

    p_auth._client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=auth_gen)))
    with pytest.raises(ConfigurationError, match="LLM_API_KEY"):
        await p_auth.generate([LLMMessage(role="user", content="hi")], [])

    # 4. Empty candidates fallback + malformed non-dict args
    p_ok = GeminiLLMProvider(api_key="secret-gem-key", model="gemini-2.5-flash")

    async def empty_gen(**_kwargs: Any):
        return SimpleNamespace(candidates=[])

    p_ok._client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=empty_gen)))
    res_empty = await p_ok.generate([LLMMessage(role="user", content="hi")], [])
    assert res_empty.text and "rephrasing" in res_empty.text.lower()

    async def odd_fc_gen(**_kwargs: Any):
        return SimpleNamespace(
            candidates=[
                SimpleNamespace(
                    content=genai_types.Content(
                        role="model",
                        parts=[
                            genai_types.Part(
                                function_call=SimpleNamespace(id="c1", name="view_cart", args=None)
                            )
                        ],
                    )
                )
            ]
        )

    p_ok._client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=odd_fc_gen)))
    res_fc = await p_ok.generate([LLMMessage(role="user", content="cart")], [])
    assert len(res_fc.tool_calls) == 1
    assert res_fc.tool_calls[0].name == "view_cart"
    assert res_fc.tool_calls[0].arguments == {}
