"""Regression tests for delivery-address changes during order confirmation (M4.1)."""

import pytest
from sqlalchemy.orm import Session

from app.services.llm_provider import LLMResponse, LLMToolCall
from tests.test_ai_chat import ScriptedLLMProvider, mint_auth_headers, open_wired_chat_client


@pytest.fixture()
def anyio_backend() -> str:
    return "asyncio"


ADDR_A = "42 MG Road, Bengaluru"
ADDR_B = "88 Indiranagar 100ft Rd, Bengaluru"
ADDR_C = "15 Koramangala 4th Block, Bengaluru"


@pytest.mark.anyio
async def test_address_change_via_structured_request_and_mcp_args_forces_fresh_preview(
    test_db_engine,
    db_session: Session,
) -> None:
    """Scenarios A, B, C, D: address change rotates confirmation_id, blocks same-turn placement, and confirms on next turn."""
    mock_llm = ScriptedLLMProvider(
        [
            # Turn 1: initial preview for Address A
            LLMResponse(
                tool_calls=[
                    LLMToolCall(id="a1", name="preview_order", arguments={"delivery_address": ADDR_A})
                ]
            ),
            LLMResponse(text=f"Preview ready for {ADDR_A}. Please confirm."),
            # Turn 2 (Scenario A + B): structured request has Address B while LLM passes stale Address A
            LLMResponse(
                tool_calls=[
                    LLMToolCall(id="a2", name="place_order", arguments={"delivery_address": ADDR_A})
                ]
            ),
            LLMResponse(text=f"Address updated to {ADDR_B}. Please confirm the refreshed preview."),
            # Turn 3 (Scenario C): message changes to Address C via LLM tool args, even with "Yes" in same turn
            LLMResponse(
                tool_calls=[
                    LLMToolCall(id="a3", name="place_order", arguments={"delivery_address": ADDR_C})
                ]
            ),
            LLMResponse(text=f"Address updated to {ADDR_C}. Please confirm again."),
            # Turn 4 (Scenario D): separate subsequent affirmative turn places order at Address C
            LLMResponse(
                tool_calls=[
                    LLMToolCall(id="a4", name="place_order", arguments={"delivery_address": ADDR_C})
                ]
            ),
            LLMResponse(text=f"Order placed to {ADDR_C}!"),
        ]
    )

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: mock_llm,
    ) as (api_client, _store):
        _uid, headers = await mint_auth_headers(api_client)
        menu = (await api_client.get("/api/restaurants/2/menu")).json()
        item = next(i for i in menu if i["is_available"])
        await api_client.post(
            "/api/cart/items",
            json={"menu_item_id": item["id"], "quantity": 1},
            headers=headers,
        )

        # Turn 1: Preview at Address A
        t1 = await api_client.post(
            "/api/chat",
            json={"message": f"Preview order to {ADDR_A}"},
            headers=headers,
        )
        assert t1.status_code == 200
        d1 = t1.json()
        sess_id = d1["session_id"]
        conf_1 = d1["pending_order"]["confirmation_token"]
        assert d1["pending_order"]["delivery_address"] == ADDR_A
        assert d1["requires_confirmation"] is True
        assert d1["order"] is None

        # Turn 2 (Scenario A + B): request.delivery_address=ADDR_B overrides stale LLM ADDR_A,
        # rotates confirmation_id, and blocks same-turn placement even with confirm_order=True
        t2 = await api_client.post(
            "/api/chat",
            json={
                "session_id": sess_id,
                "message": "Yes, place my order",
                "delivery_address": ADDR_B,
                "confirm_order": True,
            },
            headers=headers,
        )
        assert t2.status_code == 200
        d2 = t2.json()
        conf_2 = d2["pending_order"]["confirmation_token"]
        assert conf_2 != conf_1
        assert d2["pending_order"]["delivery_address"] == ADDR_B
        assert d2["requires_confirmation"] is True
        assert d2["order"] is None
        assert (await api_client.get("/api/orders/me", headers=headers)).json() == []

        # Turn 3 (Scenario C): LLM supplies ADDR_C in place_order args -> fresh preview, blocked
        t3 = await api_client.post(
            "/api/chat",
            json={"session_id": sess_id, "message": f"Yes, deliver to {ADDR_C} instead"},
            headers=headers,
        )
        assert t3.status_code == 200
        d3 = t3.json()
        conf_3 = d3["pending_order"]["confirmation_token"]
        assert conf_3 not in (conf_1, conf_2)
        assert d3["pending_order"]["delivery_address"] == ADDR_C
        assert d3["requires_confirmation"] is True
        assert d3["order"] is None
        assert (await api_client.get("/api/orders/me", headers=headers)).json() == []

        # Turn 4 (Scenario D): separate subsequent affirmative places 1 order at Address C
        t4 = await api_client.post(
            "/api/chat",
            json={"session_id": sess_id, "message": "Proceed with the order."},
            headers=headers,
        )
        assert t4.status_code == 200
        d4 = t4.json()
        assert d4["order"] is not None
        assert d4["order"]["order_status"] == "PLACED"
        assert d4["order"]["delivery_address"] == ADDR_C
        assert d4["requires_confirmation"] is False
        orders = (await api_client.get("/api/orders/me", headers=headers)).json()
        assert len(orders) == 1
        assert orders[0]["delivery_address"] == ADDR_C


@pytest.mark.anyio
async def test_unchanged_address_whitespace_normalized_and_no_extra_preview(
    test_db_engine,
    db_session: Session,
) -> None:
    """Scenario E & G: unchanged address (even with extra whitespace) confirms without extra preview."""
    preview_calls = 0

    mock_llm = ScriptedLLMProvider(
        [
            LLMResponse(
                tool_calls=[
                    LLMToolCall(id="u1", name="preview_order", arguments={"delivery_address": ADDR_A})
                ]
            ),
            LLMResponse(text="Please confirm."),
            LLMResponse(
                tool_calls=[
                    LLMToolCall(
                        id="u2",
                        name="place_order",
                        arguments={"delivery_address": "  42  MG   Road, Bengaluru  "},
                    )
                ]
            ),
            LLMResponse(text="Order placed!"),
        ]
    )

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: mock_llm,
    ) as (api_client, _store):
        from app.api.routes.chat import get_chat_orchestrator
        from app.main import app

        orig_orch_factory = app.dependency_overrides[get_chat_orchestrator]
        orch = orig_orch_factory()
        orig_call_tool = orch.mcp_client.call_tool

        async def counting_call_tool(tool_name, arguments, *, auth_token=None):
            nonlocal preview_calls
            if tool_name == "preview_order":
                preview_calls += 1
            return await orig_call_tool(tool_name, arguments, auth_token=auth_token)

        orch.mcp_client.call_tool = counting_call_tool
        app.dependency_overrides[get_chat_orchestrator] = lambda: orch

        _uid, headers = await mint_auth_headers(api_client)
        menu = (await api_client.get("/api/restaurants/2/menu")).json()
        item = next(i for i in menu if i["is_available"])
        await api_client.post(
            "/api/cart/items",
            json={"menu_item_id": item["id"], "quantity": 1},
            headers=headers,
        )

        t1 = await api_client.post(
            "/api/chat",
            json={"message": f"Preview to {ADDR_A}"},
            headers=headers,
        )
        assert preview_calls == 1
        sess_id = t1.json()["session_id"]

        t2 = await api_client.post(
            "/api/chat",
            json={
                "session_id": sess_id,
                "message": "Yes, confirm.",
                "delivery_address": f"  {ADDR_A}  ",
            },
            headers=headers,
        )
        assert t2.status_code == 200
        assert preview_calls == 1  # No extra preview generated!
        assert t2.json()["order"]["order_status"] == "PLACED"
        assert t2.json()["order"]["delivery_address"] == ADDR_A


@pytest.mark.anyio
async def test_cart_change_after_address_change_and_direct_confirm_api_repreview(
    test_db_engine,
    db_session: Session,
) -> None:
    """Scenario F + Part 4: cart change or address change via /api/chat/confirm requires fresh approval."""
    mock_llm = ScriptedLLMProvider(
        [
            LLMResponse(
                tool_calls=[
                    LLMToolCall(id="f1", name="preview_order", arguments={"delivery_address": ADDR_A})
                ]
            ),
            LLMResponse(text=f"Preview ready for {ADDR_A}."),
            # Invalid short address attempt -> must not place order or overwrite pending
            LLMResponse(
                tool_calls=[
                    LLMToolCall(id="f_short", name="place_order", arguments={"delivery_address": "abc"})
                ]
            ),
            LLMResponse(text="Please enter a valid address (at least 5 characters)."),
            # Negative / ambiguous after address change -> must not place
            LLMResponse(text="Order not placed."),
        ]
    )

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: mock_llm,
    ) as (api_client, _store):
        _uid, headers = await mint_auth_headers(api_client)
        menu = (await api_client.get("/api/restaurants/2/menu")).json()
        avail = [i for i in menu if i["is_available"]]
        await api_client.post(
            "/api/cart/items",
            json={"menu_item_id": avail[0]["id"], "quantity": 1},
            headers=headers,
        )

        t1 = await api_client.post(
            "/api/chat",
            json={"message": f"Preview order to {ADDR_A}"},
            headers=headers,
        )
        sess_id = t1.json()["session_id"]
        conf_1 = t1.json()["pending_order"]["confirmation_token"]

        # Direct /api/chat/confirm with changed Address B -> does NOT place order, rotates confirmation_id
        c_addr = await api_client.post(
            "/api/chat/confirm",
            json={"session_id": sess_id, "confirm": True, "delivery_address": ADDR_B},
            headers=headers,
        )
        assert c_addr.status_code == 200
        d_addr = c_addr.json()
        assert d_addr["confirmed"] is False
        assert d_addr["requires_confirmation"] is True
        assert d_addr["order"] is None
        conf_2 = d_addr["pending_order"]["confirmation_token"]
        assert conf_2 != conf_1
        assert d_addr["pending_order"]["delivery_address"] == ADDR_B
        assert (await api_client.get("/api/orders/me", headers=headers)).json() == []

        # Short invalid address via chat does not place an order
        t_short = await api_client.post(
            "/api/chat",
            json={"session_id": sess_id, "message": "Yes", "delivery_address": "abc"},
            headers=headers,
        )
        assert t_short.status_code == 200
        assert t_short.json()["order"] is None

        # Negative / ambiguous turn leaves order count at 0
        t_neg = await api_client.post(
            "/api/chat",
            json={"session_id": sess_id, "message": "I'm not sure, wait"},
            headers=headers,
        )
        assert t_neg.status_code == 200
        assert t_neg.json()["order"] is None

        # Scenario F: modify cart after address change -> /confirm forces yet another preview
        await api_client.post(
            "/api/cart/items",
            json={"menu_item_id": avail[1]["id"], "quantity": 1},
            headers=headers,
        )
        c_stale_cart = await api_client.post(
            "/api/chat/confirm",
            json={"session_id": sess_id, "confirm": True},
            headers=headers,
        )
        assert c_stale_cart.status_code == 200
        assert c_stale_cart.json()["confirmed"] is False
        assert c_stale_cart.json()["requires_confirmation"] is True
        conf_3 = c_stale_cart.json()["pending_order"]["confirmation_token"]
        assert conf_3 not in (conf_1, conf_2)

        # Final explicit confirmation of refreshed preview places 1 order at Address B
        c_ok = await api_client.post(
            "/api/chat/confirm",
            json={"session_id": sess_id, "confirm": True},
            headers=headers,
        )
        assert c_ok.status_code == 200
        assert c_ok.json()["confirmed"] is True
        assert c_ok.json()["order"]["order_status"] == "PLACED"
        assert c_ok.json()["order"]["delivery_address"] == ADDR_B

        # Duplicate confirmation attempt after placement is rejected (no second order)
        c_dup = await api_client.post(
            "/api/chat/confirm",
            json={"session_id": sess_id, "confirm": True},
            headers=headers,
        )
        assert c_dup.status_code == 400
        assert len((await api_client.get("/api/orders/me", headers=headers)).json()) == 1
