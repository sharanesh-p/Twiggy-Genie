"""Comprehensive tests for deterministic confirmation-intent parsing and M4 order-gate safety."""

import pytest
from sqlalchemy.orm import Session

from app.services.chat_orchestrator import is_explicit_confirmation
from app.services.llm_provider import LLMResponse, LLMToolCall
from tests.test_ai_chat import ScriptedLLMProvider, mint_auth_headers, open_wired_chat_client


@pytest.fixture()
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.parametrize(
    "message",
    [
        "Yes.",
        "Yes",
        "Confirm.",
        "I confirm.",
        "Confirmed.",
        "Go ahead.",
        "Proceed with the order.",
        "Yes, place my order.",
        "Yes, confirm.",
        "Approved.",
        "Yes, confirm and place it",
        "Yes, confirm and deliver to 99 Koramangala, Bengaluru",
    ],
)
def test_valid_affirmative_confirmations_accepted(message: str) -> None:
    assert is_explicit_confirmation(message) is True


@pytest.mark.parametrize(
    "message",
    [
        # Negatives
        "No.",
        "I didn't confirm.",
        "I have not confirmed the order.",
        "I have not approved.",
        "I don't approve this order.",
        "No, don't place it.",
        "Don't place it.",
        "No, cancel the order.",
        # Ambiguous / uncertain / questions
        "Maybe.",
        "Maybe later.",
        "I'm not sure.",
        "Should I confirm?",
        "Can I confirm?",
        "Can I place the order?",
        "I might confirm later.",
        "Let me think.",
        "Wait a minute.",
        "Wait, let me check.",
        "I will confirm later.",
        "I want to review the order again.",
        # Mixed / conditional
        "Yes, but add another dish.",
        "Yes, but change my cart first.",
        "Yes, but change the delivery address.",
        "Confirm, but change the address.",
        "Yes, but remove one item.",
        "Go ahead after I check the total.",
        # Unrelated sentences containing confirmation words
        "My friend confirmed they like pizza",
        "I confirmed the restaurant address yesterday",
        "",
        "   ",
    ],
)
def test_negative_ambiguous_mixed_and_unrelated_confirmations_rejected(message: str) -> None:
    assert is_explicit_confirmation(message) is False


@pytest.mark.anyio
async def test_chat_endpoint_blocks_negative_ambiguous_and_mixed_responses_until_explicit_yes(
    test_db_engine,
    db_session: Session,
) -> None:
    """Verify end-to-end over real MCP that false-positive phrases never place an order."""
    mock_llm = ScriptedLLMProvider(
        [
            # Turn 1: LLM calls preview_order
            LLMResponse(
                tool_calls=[
                    LLMToolCall(
                        id="c_prev",
                        name="preview_order",
                        arguments={"delivery_address": "42 MG Road, Bengaluru"},
                    )
                ]
            ),
            LLMResponse(text="Please review your Dosa Darbar order and confirm."),
            # Turn 2: Negative ("I didn't confirm.") — even if LLM tries place_order, gate blocks it
            LLMResponse(
                tool_calls=[
                    LLMToolCall(
                        id="c_neg",
                        name="place_order",
                        arguments={"confirmation_id": "conf_any", "delivery_address": "42 MG Road, Bengaluru"},
                    )
                ]
            ),
            LLMResponse(text="Understood, I have not placed your order."),
            # Turn 3: Conditional ("Yes, but change the delivery address.") — gate blocks it
            LLMResponse(
                tool_calls=[
                    LLMToolCall(
                        id="c_mix",
                        name="place_order",
                        arguments={"confirmation_id": "conf_any", "delivery_address": "42 MG Road, Bengaluru"},
                    )
                ]
            ),
            LLMResponse(text="Sure, tell me the new delivery address."),
            # Turn 4: Ambiguous ("Can I confirm?") — gate blocks it
            LLMResponse(
                tool_calls=[
                    LLMToolCall(
                        id="c_amb",
                        name="place_order",
                        arguments={"confirmation_id": "conf_any", "delivery_address": "42 MG Road, Bengaluru"},
                    )
                ]
            ),
            LLMResponse(text="Yes, just reply 'Yes, confirm' when ready."),
            # Turn 5: Clear affirmative ("Proceed with the order.") — gate allows place_order
            LLMResponse(
                tool_calls=[
                    LLMToolCall(
                        id="c_ok",
                        name="place_order",
                        arguments={"confirmation_id": "conf_any", "delivery_address": "42 MG Road, Bengaluru"},
                    )
                ]
            ),
            LLMResponse(text="Your order has been placed!"),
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

        # Turn 1: preview
        t1 = await api_client.post(
            "/api/chat",
            json={"message": "Preview my order to 42 MG Road, Bengaluru"},
            headers=headers,
        )
        assert t1.status_code == 200
        sess_id = t1.json()["session_id"]
        assert t1.json()["requires_confirmation"] is True
        assert t1.json()["order"] is None

        # Turns 2, 3, 4: negative, mixed, ambiguous -> ZERO orders created
        for bad_msg in (
            "I didn't confirm.",
            "Yes, but change the delivery address.",
            "Can I confirm?",
        ):
            res = await api_client.post(
                "/api/chat",
                json={"session_id": sess_id, "message": bad_msg},
                headers=headers,
            )
            assert res.status_code == 200
            assert res.json()["order"] is None
            assert res.json()["requires_confirmation"] is True
            assert (await api_client.get("/api/orders/me", headers=headers)).json() == []

        # Turn 5: clear affirmative -> places exactly 1 order
        t5 = await api_client.post(
            "/api/chat",
            json={"session_id": sess_id, "message": "Proceed with the order."},
            headers=headers,
        )
        assert t5.status_code == 200
        assert t5.json()["order"] is not None
        assert t5.json()["order"]["order_status"] == "PLACED"
        orders = (await api_client.get("/api/orders/me", headers=headers)).json()
        assert len(orders) == 1
