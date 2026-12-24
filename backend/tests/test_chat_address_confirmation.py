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


async def _setup_awaiting_address_session(
    api_client,
    headers: dict[str, str],
) -> tuple[str, list[dict]]:
    """Populate a cart and trigger an awaiting_address pending confirmation."""
    menu = (await api_client.get("/api/restaurants/2/menu")).json()
    avail = [m for m in menu if m["is_available"]]
    await api_client.post(
        "/api/cart/items",
        json={"menu_item_id": avail[0]["id"], "quantity": 1},
        headers=headers,
    )
    t1 = await api_client.post(
        "/api/chat",
        json={"message": "Place my order now"},
        headers=headers,
    )
    assert t1.status_code == 200
    d1 = t1.json()
    assert d1["requires_confirmation"] is True
    assert d1["order"] is None
    assert d1["pending_order"]["confirmation_token"] == "awaiting_address"
    assert d1["pending_order"]["delivery_address"] is None
    return d1["session_id"], avail


@pytest.mark.anyio
async def test_awaiting_address_first_confirm_generates_preview_without_placing(
    test_db_engine,
    db_session: Session,
) -> None:
    """Submitting a valid address on awaiting_address must only issue a preview, never place_order."""
    mock_llm = ScriptedLLMProvider(
        [
            LLMResponse(
                tool_calls=[LLMToolCall(id="aw1", name="place_order", arguments={})]
            ),
            LLMResponse(text="Please enter your delivery address."),
        ]
    )

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: mock_llm,
    ) as (api_client, _store):
        _uid, headers = await mint_auth_headers(api_client)
        sess_id, _avail = await _setup_awaiting_address_session(api_client, headers)

        c1 = await api_client.post(
            "/api/chat/confirm",
            json={"session_id": sess_id, "confirm": True, "delivery_address": f"  {ADDR_A}  "},
            headers=headers,
        )
        assert c1.status_code == 200
        d1 = c1.json()
        assert d1["confirmed"] is False
        assert d1["requires_confirmation"] is True
        assert d1["order"] is None
        assert d1["pending_order"] is not None
        assert d1["pending_order"]["confirmation_token"] not in ("", "awaiting_address")
        assert d1["pending_order"]["delivery_address"] == ADDR_A
        assert (await api_client.get("/api/orders/me", headers=headers)).json() == []


@pytest.mark.anyio
async def test_awaiting_address_second_confirm_places_one_order(
    test_db_engine,
    db_session: Session,
) -> None:
    """Two-step awaiting_address flow: first confirm generates preview, second confirm places one order."""
    mock_llm = ScriptedLLMProvider(
        [
            LLMResponse(
                tool_calls=[LLMToolCall(id="aw2", name="place_order", arguments={})]
            ),
            LLMResponse(text="Please enter your delivery address."),
        ]
    )

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: mock_llm,
    ) as (api_client, _store):
        _uid, headers = await mint_auth_headers(api_client)
        sess_id, _avail = await _setup_awaiting_address_session(api_client, headers)

        c1 = await api_client.post(
            "/api/chat/confirm",
            json={"session_id": sess_id, "confirm": True, "delivery_address": ADDR_A},
            headers=headers,
        )
        assert c1.status_code == 200
        assert c1.json()["confirmed"] is False
        assert c1.json()["requires_confirmation"] is True
        assert c1.json()["order"] is None
        preview_token = c1.json()["pending_order"]["confirmation_token"]
        assert preview_token != "awaiting_address"

        c2 = await api_client.post(
            "/api/chat/confirm",
            json={"session_id": sess_id, "confirm": True},
            headers=headers,
        )
        assert c2.status_code == 200
        d2 = c2.json()
        assert d2["confirmed"] is True
        assert d2["requires_confirmation"] is False
        assert d2["pending_order"] is None
        assert d2["order"] is not None
        assert d2["order"]["order_status"] == "PLACED"
        assert d2["order"]["delivery_address"] == ADDR_A
        orders = (await api_client.get("/api/orders/me", headers=headers)).json()
        assert len(orders) == 1


@pytest.mark.anyio
async def test_awaiting_address_invalid_short_or_whitespace_preserves_state(
    test_db_engine,
    db_session: Session,
) -> None:
    """Missing, whitespace, or <5-char address returns 400 and preserves awaiting_address without placing."""
    mock_llm = ScriptedLLMProvider(
        [
            LLMResponse(
                tool_calls=[LLMToolCall(id="aw3", name="place_order", arguments={})]
            ),
            LLMResponse(text="Please provide an address."),
        ]
    )

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: mock_llm,
    ) as (api_client, store):
        uid, headers = await mint_auth_headers(api_client)
        sess_id, _avail = await _setup_awaiting_address_session(api_client, headers)

        for bad_addr in (None, "", "   ", "abc"):
            res = await api_client.post(
                "/api/chat/confirm",
                json={"session_id": sess_id, "confirm": True, "delivery_address": bad_addr},
                headers=headers,
            )
            assert res.status_code == 400
            assert "at least 5 characters" in res.json()["detail"]

        pending = store.get_session(sess_id, uid).pending_confirmation
        assert pending is not None
        assert pending.confirmation_token == "awaiting_address"
        assert (await api_client.get("/api/orders/me", headers=headers)).json() == []


@pytest.mark.anyio
async def test_awaiting_address_changed_address_after_preview_rotates_and_requires_approval(
    test_db_engine,
    db_session: Session,
) -> None:
    """Changing address on the second confirm rotates preview again instead of placing to stale address."""
    mock_llm = ScriptedLLMProvider(
        [
            LLMResponse(
                tool_calls=[LLMToolCall(id="aw4", name="place_order", arguments={})]
            ),
            LLMResponse(text="Please provide an address."),
        ]
    )

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: mock_llm,
    ) as (api_client, _store):
        _uid, headers = await mint_auth_headers(api_client)
        sess_id, _avail = await _setup_awaiting_address_session(api_client, headers)

        c1 = await api_client.post(
            "/api/chat/confirm",
            json={"session_id": sess_id, "confirm": True, "delivery_address": ADDR_A},
            headers=headers,
        )
        tok_a = c1.json()["pending_order"]["confirmation_token"]

        c2 = await api_client.post(
            "/api/chat/confirm",
            json={"session_id": sess_id, "confirm": True, "delivery_address": ADDR_B},
            headers=headers,
        )
        assert c2.status_code == 200
        d2 = c2.json()
        assert d2["confirmed"] is False
        assert d2["requires_confirmation"] is True
        assert d2["order"] is None
        assert d2["pending_order"]["delivery_address"] == ADDR_B
        assert d2["pending_order"]["confirmation_token"] not in ("awaiting_address", tok_a)
        assert (await api_client.get("/api/orders/me", headers=headers)).json() == []

        c3 = await api_client.post(
            "/api/chat/confirm",
            json={"session_id": sess_id, "confirm": True},
            headers=headers,
        )
        assert c3.status_code == 200
        assert c3.json()["confirmed"] is True
        assert c3.json()["order"]["delivery_address"] == ADDR_B


@pytest.mark.anyio
async def test_awaiting_address_cart_changed_after_preview_refreshes_preview(
    test_db_engine,
    db_session: Session,
) -> None:
    """Modifying the cart after the preview step refreshes confirmation_token without placing prematurely."""
    mock_llm = ScriptedLLMProvider(
        [
            LLMResponse(
                tool_calls=[LLMToolCall(id="aw5", name="place_order", arguments={})]
            ),
            LLMResponse(text="Please enter your address."),
        ]
    )

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: mock_llm,
    ) as (api_client, _store):
        _uid, headers = await mint_auth_headers(api_client)
        sess_id, avail = await _setup_awaiting_address_session(api_client, headers)

        c1 = await api_client.post(
            "/api/chat/confirm",
            json={"session_id": sess_id, "confirm": True, "delivery_address": ADDR_A},
            headers=headers,
        )
        tok_1 = c1.json()["pending_order"]["confirmation_token"]

        await api_client.post(
            "/api/cart/items",
            json={"menu_item_id": avail[1]["id"], "quantity": 1},
            headers=headers,
        )

        c2 = await api_client.post(
            "/api/chat/confirm",
            json={"session_id": sess_id, "confirm": True},
            headers=headers,
        )
        assert c2.status_code == 200
        d2 = c2.json()
        assert d2["confirmed"] is False
        assert d2["requires_confirmation"] is True
        assert d2["order"] is None
        assert d2["pending_order"]["confirmation_token"] not in ("awaiting_address", tok_1)
        assert len(d2["pending_order"]["items"]) == 2
        assert (await api_client.get("/api/orders/me", headers=headers)).json() == []

        c3 = await api_client.post(
            "/api/chat/confirm",
            json={"session_id": sess_id, "confirm": True},
            headers=headers,
        )
        assert c3.status_code == 200
        assert c3.json()["confirmed"] is True
        assert len(c3.json()["order"]["items"]) == 2


@pytest.mark.anyio
async def test_awaiting_address_duplicate_confirm_after_placement_rejected(
    test_db_engine,
    db_session: Session,
) -> None:
    """Repeating /api/chat/confirm after two-step order placement must fail with 400 and never double-order."""
    mock_llm = ScriptedLLMProvider(
        [
            LLMResponse(
                tool_calls=[LLMToolCall(id="aw6", name="place_order", arguments={})]
            ),
            LLMResponse(text="Please provide an address."),
        ]
    )

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: mock_llm,
    ) as (api_client, _store):
        _uid, headers = await mint_auth_headers(api_client)
        sess_id, _avail = await _setup_awaiting_address_session(api_client, headers)

        await api_client.post(
            "/api/chat/confirm",
            json={"session_id": sess_id, "confirm": True, "delivery_address": ADDR_A},
            headers=headers,
        )
        placed = await api_client.post(
            "/api/chat/confirm",
            json={"session_id": sess_id, "confirm": True},
            headers=headers,
        )
        assert placed.status_code == 200
        assert placed.json()["confirmed"] is True

        dup = await api_client.post(
            "/api/chat/confirm",
            json={"session_id": sess_id, "confirm": True},
            headers=headers,
        )
        assert dup.status_code == 400
        assert len((await api_client.get("/api/orders/me", headers=headers)).json()) == 1


@pytest.mark.anyio
async def test_awaiting_address_cancel_clears_pending_and_blocks_subsequent_confirm(
    test_db_engine,
    db_session: Session,
) -> None:
    """Cancelling an awaiting_address prompt clears pending state and places zero orders."""
    mock_llm = ScriptedLLMProvider(
        [
            LLMResponse(
                tool_calls=[LLMToolCall(id="aw7", name="place_order", arguments={})]
            ),
            LLMResponse(text="Please provide an address."),
        ]
    )

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: mock_llm,
    ) as (api_client, store):
        uid, headers = await mint_auth_headers(api_client)
        sess_id, _avail = await _setup_awaiting_address_session(api_client, headers)

        cancelled = await api_client.post(
            "/api/chat/confirm",
            json={"session_id": sess_id, "confirm": False},
            headers=headers,
        )
        assert cancelled.status_code == 200
        assert cancelled.json()["confirmed"] is False
        assert cancelled.json()["requires_confirmation"] is False
        assert cancelled.json()["pending_order"] is None
        assert cancelled.json()["order"] is None
        assert store.get_session(sess_id, uid).pending_confirmation is None

        after_cancel = await api_client.post(
            "/api/chat/confirm",
            json={"session_id": sess_id, "confirm": True, "delivery_address": ADDR_A},
            headers=headers,
        )
        assert after_cancel.status_code == 400
        assert (await api_client.get("/api/orders/me", headers=headers)).json() == []
