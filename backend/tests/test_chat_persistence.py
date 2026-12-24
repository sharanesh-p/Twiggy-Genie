"""Tests proving chat sessions, messages, and pending confirmations survive backend restarts."""

from pathlib import Path
import sys
from types import SimpleNamespace
from typing import Any

from google.genai import types as genai_types
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[2]
MCP_DIR = REPO_ROOT / "mcp_server"
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

from app.core.exceptions import ForbiddenError  # noqa: E402
from app.models.entities import ChatMessage, ChatSession  # noqa: E402
from app.services.conversation_store import (  # noqa: E402
    DatabaseConversationStore,
    PendingOrderConfirmation,
)
from app.services.llm_provider import GeminiLLMProvider, LLMResponse  # noqa: E402
from tests.test_ai_chat import ScriptedLLMProvider, mint_auth_headers, open_wired_chat_client  # noqa: E402


@pytest.fixture()
def anyio_backend() -> str:
    return "asyncio"


def test_store_persists_across_new_store_instances_and_isolates_users(
    test_db_engine,
) -> None:
    TestingSessionLocal = sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=test_db_engine,
        class_=Session,
    )

    # Instance 1 writes session, messages, and pending confirmation
    store_1 = DatabaseConversationStore(session_factory=TestingSessionLocal, max_history=20)
    session = store_1.get_or_create_session(None, "persist-user-1")
    store_1.append_message(session, "user", "Find South Indian food")
    store_1.append_message(session, "assistant", "Found Dosa Darbar.")
    store_1.set_pending_confirmation(
        session,
        PendingOrderConfirmation(
            confirmation_token="conf_persist_1",
            cart_fingerprint="fp_abc123",
            cart_snapshot={"restaurant_id": 2, "restaurant_name": "Dosa Darbar", "items": [], "item_count": 0, "total_amount": 140.0},
            delivery_address="42 MG Road, Bengaluru",
        ),
    )

    # Instance 2 simulates a fresh process reading from the same DB
    store_2 = DatabaseConversationStore(session_factory=TestingSessionLocal, max_history=20)
    loaded = store_2.get_session(session.session_id, "persist-user-1")
    assert loaded.session_id == session.session_id
    assert [m.content for m in loaded.messages] == [
        "Find South Indian food",
        "Found Dosa Darbar.",
    ]
    assert loaded.pending_confirmation is not None
    assert loaded.pending_confirmation.confirmation_token == "conf_persist_1"
    assert loaded.pending_confirmation.cart_fingerprint == "fp_abc123"
    assert loaded.pending_confirmation.delivery_address == "42 MG Road, Bengaluru"

    # Cross-user access must remain forbidden
    with pytest.raises(ForbiddenError):
        store_2.get_session(session.session_id, "other-user")
    with pytest.raises(ForbiddenError):
        store_2.get_or_create_session(session.session_id, "other-user")


@pytest.mark.anyio
async def test_pending_confirmation_and_history_survive_restart_and_cart_change_invalidates(
    test_db_engine,
    db_session: Session,
) -> None:
    """Simulate two separate backend lifetimes sharing the same SQLite database."""
    user_id = "restart-user-1"
    session_id: str | None = None

    # --- Process Lifetime 1 (Gemini with thought_signature triggers confirmation gate) ---
    provider_1 = GeminiLLMProvider(api_key="sk-secret-never-store", model="gemini-2.5-flash")
    call_idx = 0

    async def fake_gemini_gen(*, model: str, contents: list[genai_types.Content], config: Any):
        nonlocal call_idx
        call_idx += 1
        if call_idx == 1:
            return SimpleNamespace(
                candidates=[
                    SimpleNamespace(
                        content=genai_types.Content(
                            role="model",
                            parts=[
                                genai_types.Part(
                                    function_call=genai_types.FunctionCall(
                                        id="call_place_1",
                                        name="place_order",
                                        args={
                                            "user_id": user_id,
                                            "delivery_address": "100 Indiranagar, Bengaluru",
                                        },
                                    ),
                                    thought_signature=b"SECRET-THOUGHT-SIGNATURE-BYTES",
                                )
                            ],
                        )
                    )
                ]
            )
        return SimpleNamespace(
            candidates=[
                SimpleNamespace(
                    content=genai_types.Content(
                        role="model",
                        parts=[genai_types.Part.from_text(text="Please confirm your Dosa Darbar order.")],
                    )
                )
            ]
        )

    provider_1._client = SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=fake_gemini_gen))
    )

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: provider_1,
    ) as (api_client_1, _store_1):
        user_id, headers = await mint_auth_headers(api_client_1)
        _intruder_id, intruder_headers = await mint_auth_headers(api_client_1)
        menu = (await api_client_1.get("/api/restaurants/2/menu")).json()
        item_a = next(i for i in menu if i["is_available"])
        item_b = [i for i in menu if i["is_available"] and i["id"] != item_a["id"]][0]

        await api_client_1.post(
            "/api/cart/items",
            json={"menu_item_id": item_a["id"], "quantity": 1},
            headers=headers,
        )

        chat_resp = await api_client_1.post(
            "/api/chat",
            json={"message": "Place my order to 100 Indiranagar, Bengaluru"},
            headers=headers,
        )
        assert chat_resp.status_code == 200
        chat_data = chat_resp.json()
        assert chat_data["requires_confirmation"] is True
        session_id = chat_data["session_id"]

    # Verify DB does NOT store API keys or Gemini thought_signatures
    with Session(test_db_engine) as check_db:
        stored_session = check_db.scalar(
            select(ChatSession).where(ChatSession.session_id == session_id)
        )
        assert stored_session is not None
        assert stored_session.pending_delivery_address == "100 Indiranagar, Bengaluru"
        assert "SECRET-THOUGHT-SIGNATURE" not in str(stored_session.pending_cart_snapshot)
        assert "sk-secret-never-store" not in str(stored_session.pending_cart_snapshot)

        stored_msgs = check_db.scalars(
            select(ChatMessage).where(ChatMessage.chat_session_id == stored_session.id)
        ).all()
        assert len(stored_msgs) == 2
        for m in stored_msgs:
            assert "SECRET-THOUGHT-SIGNATURE" not in m.content
            assert "sk-secret-never-store" not in m.content

    # --- Process Lifetime 2 (Simulated Restart: brand new wired client & store) ---
    mock_llm_2 = ScriptedLLMProvider([LLMResponse(text="Follow-up reply after restart")])
    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: mock_llm_2,
    ) as (api_client_2, _store_2):
        # 1. History & pending confirmation survived restart
        hist_resp = await api_client_2.get(
            f"/api/chat/sessions/{session_id}",
            headers=headers,
        )
        assert hist_resp.status_code == 200
        hist = hist_resp.json()
        assert len(hist["messages"]) == 2
        assert hist["requires_confirmation"] is True
        assert hist["pending_order"]["delivery_address"] == "100 Indiranagar, Bengaluru"

        # 2. Another user cannot access the persisted session
        forbidden_resp = await api_client_2.get(
            f"/api/chat/sessions/{session_id}",
            headers=intruder_headers,
        )
        assert forbidden_resp.status_code == 403

        # 3. Changing cart after restart invalidates earlier confirmation
        await api_client_2.post(
            "/api/cart/items",
            json={"menu_item_id": item_b["id"], "quantity": 1},
            headers=headers,
        )
        stale_confirm = await api_client_2.post(
            "/api/chat/confirm",
            json={"session_id": session_id, "confirm": True},
            headers=headers,
        )
        assert stale_confirm.status_code == 200
        assert stale_confirm.json()["confirmed"] is False
        assert stale_confirm.json()["requires_confirmation"] is True
        assert "changed" in stale_confirm.json()["reply"].lower()

        # 4. Valid confirmation of updated cart creates real order & clears pending state
        ok_confirm = await api_client_2.post(
            "/api/chat/confirm",
            json={"session_id": session_id, "confirm": True},
            headers=headers,
        )
        assert ok_confirm.status_code == 200
        ok_data = ok_confirm.json()
        assert ok_data["confirmed"] is True
        assert ok_data["order"]["order_status"] == "PLACED"
        assert ok_data["order"]["total_amount"] == round(item_a["price"] + item_b["price"], 2)

        # 5. Follow-up chat sees persisted history after restart
        follow_up = await api_client_2.post(
            "/api/chat",
            json={"session_id": session_id, "message": "Thanks!"},
            headers=headers,
        )
        assert follow_up.status_code == 200
        assert follow_up.json()["requires_confirmation"] is False
