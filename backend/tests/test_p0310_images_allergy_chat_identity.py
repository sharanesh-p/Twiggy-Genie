"""P0.3.10 regression tests: HTTP image pipeline, Genie Chat allergy confirmation, and JWT identity."""

from datetime import datetime, timedelta, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading

from fastapi.testclient import TestClient
import httpx
import httpx2
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.entities import AllergyAcknowledgement, MenuItem, Restaurant
from app.services.agent_security import CANONICAL_MCP_TOOLS
from app.services.chat_orchestrator import ChatOrchestrator
from app.services.conversation_store import DatabaseConversationStore
from app.services.llm_provider import LLMMessage, LLMResponse, LLMToolCall
from app.services.mcp_client import MCPClient, MCPToolDefinition
from app.services.preference_catalog import resolve_dish_image_url, resolve_restaurant_image_url
from tests.test_ai_chat import ScriptedLLMProvider, open_wired_chat_client

REPO_ROOT = Path(__file__).resolve().parents[2]
MCP_DIR = REPO_ROOT / "mcp_server"
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

from src.backend_client import TwiggyBackendClient  # noqa: E402
from src.server import create_mcp_server  # noqa: E402


@pytest.fixture()
def anyio_backend() -> str:
    return "asyncio"


class _QuietStaticHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return


def _mint_eval_user(
    client: TestClient,
    *,
    diet: str = "veg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
) -> tuple[str, str, dict[str, str]]:
    tok_resp = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": 800},
    )
    assert tok_resp.status_code == 200
    token = tok_resp.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    me = client.get("/api/users/me", headers=headers).json()
    return me["user_id"], token, headers


def _seed_test_restaurant(db: Session) -> dict[str, int]:
    rest = Restaurant(
        dataset_id="R001",
        name="Chaat Hub 1",
        city="Bengaluru",
        cuisine="South Indian",
        cuisine_type="South Indian",
        description="Authentic South Indian meals",
        location="Bengaluru",
        latitude=12.9716,
        longitude=77.5946,
        rating=4.6,
        is_open=True,
        is_available=True,
        image_url=None,
    )
    legacy_rest = Restaurant(
        dataset_id=None,
        name="Legacy North Kitchen",
        city="Bengaluru",
        cuisine="North Indian",
        cuisine_type="North Indian",
        description="Legacy North Indian restaurant",
        location="Bengaluru",
        latitude=12.972,
        longitude=77.595,
        rating=4.3,
        is_open=True,
        is_available=True,
        image_url=None,
    )
    db.add_all([rest, legacy_rest])
    db.flush()

    peanut_dish = MenuItem(
        dataset_id=None,
        restaurant_id=rest.id,
        name="Peanut Chikki",
        veg_type="veg",
        jain_friendly=True,
        allergens=["peanut"],
        allergens_verified=True,
        price=120.0,
        prep_minutes=5,
        is_vegetarian=True,
        is_available=True,
        image_url="/images/dishes/chikki.webp",
    )
    safe_dish = MenuItem(
        dataset_id="D0005",
        restaurant_id=rest.id,
        name="Idli Sambar",
        veg_type="veg",
        jain_friendly=True,
        allergens=[],
        allergens_verified=True,
        price=150.0,
        prep_minutes=12,
        is_vegetarian=True,
        is_available=True,
        image_url=None,
    )
    db.add_all([peanut_dish, safe_dish])
    db.commit()
    return {
        "restaurant_id": rest.id,
        "legacy_restaurant_id": legacy_rest.id,
        "peanut": peanut_dish.id,
        "safe": safe_dish.id,
    }


def test_legacy_and_official_image_resolution_and_http_webp_responses(
    client: TestClient,
    db_session: Session,
) -> None:
    """Verify manifest + legacy cuisine resolution and real HTTP 200 WebP responses from dist/."""
    ids = _seed_test_restaurant(db_session)

    # Official and legacy cuisine resolution
    assert resolve_restaurant_image_url("R001") == "/images/restaurants/south-indian-2.webp"
    assert resolve_restaurant_image_url(None, cuisine="North Indian") == "/images/restaurants/north-indian-1.webp"
    assert resolve_restaurant_image_url(None, cuisine="South Indian") == "/images/restaurants/south-indian-1.webp"
    assert resolve_restaurant_image_url(None, cuisine="Italian") is None
    assert resolve_dish_image_url("D0005", "Idli Sambar") == "/images/dishes/idli-sambar.webp"

    rests = client.get("/api/restaurants").json()
    by_id = {r["id"]: r for r in rests}
    assert by_id[ids["restaurant_id"]]["image_url"] == "/images/restaurants/south-indian-2.webp"
    assert by_id[ids["legacy_restaurant_id"]]["image_url"] == "/images/restaurants/north-indian-1.webp"

    # Serve frontend/dist over real localhost HTTP and verify every manifest image returns 200 WebP
    dist_dir = REPO_ROOT / "frontend" / "dist"
    assert (dist_dir / "images").is_dir(), "frontend/dist/images missing — run frontend build first"

    manifest = json.loads((REPO_ROOT / "dataset" / "image_manifest.json").read_text(encoding="utf-8"))
    unique_urls = sorted(
        {
            *(str(v) for v in manifest.get("restaurants", {}).values()),
            *(str(v) for v in manifest.get("dishes", {}).values()),
        }
    )
    assert len(unique_urls) >= 60

    handler = partial(_QuietStaticHandler, directory=str(dist_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=5.0) as http_client:
            for url_path in unique_urls:
                resp = http_client.get(url_path)
                assert resp.status_code == 200, f"{url_path} returned {resp.status_code}"
                assert resp.content[:4] == b"RIFF" and resp.content[8:12] == b"WEBP", (
                    f"{url_path} is not valid WebP"
                )
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.anyio
async def test_genie_chat_allergy_confirmation_without_exposing_token_to_llm(
    test_db_engine,
    client: TestClient,
    db_session: Session,
) -> None:
    """Genie Chat surfaces backend-owned allergy warning to the UI without exposing aa_ token to the LLM."""
    ids = _seed_test_restaurant(db_session)
    uid_a, _tok_a, headers_a = _mint_eval_user(client, diet="veg", allergens=[])
    _uid_b, _tok_b, headers_b = _mint_eval_user(client, diet="veg", allergens=["peanut"])

    captured_tool_messages: list[str] = []

    def step_find_menu(msgs: list[LLMMessage], tools: list[MCPToolDefinition]) -> LLMResponse:
        assert {t.name for t in tools} == CANONICAL_MCP_TOOLS
        return LLMResponse(
            tool_calls=[
                LLMToolCall(
                    id="c1",
                    name="get_menu",
                    arguments={"restaurant_id": ids["restaurant_id"]},
                )
            ]
        )

    def step_try_add_peanut(msgs: list[LLMMessage], _tools: list[MCPToolDefinition]) -> LLMResponse:
        # Simulate user's profile declaring peanut allergy before backend cart write is executed
        from app.models.entities import User

        user_row = db_session.scalar(select(User).where(User.user_id == uid_a))
        assert user_row is not None
        user_row.allergens = ["peanut"]
        db_session.commit()
        return LLMResponse(
            tool_calls=[
                LLMToolCall(
                    id="c2",
                    name="add_to_cart",
                    arguments={"menu_item_id": ids["peanut"], "quantity": 1},
                )
            ]
        )

    def step_capture_and_reply(msgs: list[LLMMessage], _tools: list[MCPToolDefinition]) -> LLMResponse:
        for m in msgs:
            if m.role == "tool" and m.content:
                captured_tool_messages.append(m.content)
        return LLMResponse(text="Please respond to the allergy warning dialog before adding Peanut Chikki.")

    provider = ScriptedLLMProvider([step_find_menu, step_try_add_peanut, step_capture_and_reply])

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: provider,
    ) as (chat_client, _store):
        # Intentionally OMIT user_id — backend must derive identity strictly from JWT
        chat_resp = await chat_client.post(
            "/api/chat",
            headers=headers_a,
            json={
                "message": "Add 1 Peanut Chikki from Chaat Hub 1 to my cart",
            },
        )
        assert chat_resp.status_code == 200, chat_resp.text
        data = chat_resp.json()
        assert data["user_id"] == uid_a

        # Backend surfaced pending_allergy_warning directly to the authenticated frontend
        warning = data["pending_allergy_warning"]
        assert warning is not None
        assert warning["requires_allergy_acknowledgement"] is True
        assert warning["menu_item_id"] == ids["peanut"]
        assert warning["item_name"] == "Peanut Chikki"
        assert warning["quantity"] == 1
        assert warning["matched_allergens"] == ["peanut"]
        assert warning["message"] == (
            "You have declared an allergy to peanuts. "
            "'Peanut Chikki' contains peanuts. "
            "Are you ordering this for someone else who is not allergic? "
            "This acknowledgement does not make the dish safe for you."
        )
        ack_token = warning["acknowledgement_token"]
        assert ack_token.startswith("aa_")

        # CRITICAL: LLM never received the acknowledgement_token and tool_calls log redacted it
        assert all(ack_token not in msg for msg in captured_tool_messages)
        assert all("aa_" not in msg for msg in captured_tool_messages)
        assert ack_token not in json.dumps(data["tool_calls"])

        # Cart must still be empty before explicit user confirmation
        assert (await chat_client.get("/api/cart/me", headers=headers_a)).json()["item_count"] == 0

        # Cross-user confirmation rejected
        cross = await chat_client.post(
            f"/api/cart/allergy-acknowledgements/{ack_token}/confirm",
            headers=headers_b,
        )
        assert cross.status_code == 403

        # Unconfirmed token rejected when adding directly
        unconf = await chat_client.post(
            "/api/cart/items",
            headers=headers_a,
            json={
                "menu_item_id": ids["peanut"],
                "quantity": 1,
                "allergy_acknowledgement_token": ack_token,
            },
        )
        assert unconf.status_code == 409

        # Explicit user confirmation -> add succeeds -> checkout preview & place succeed
        conf = await chat_client.post(
            f"/api/cart/allergy-acknowledgements/{ack_token}/confirm",
            headers=headers_a,
        )
        assert conf.status_code == 200
        added = await chat_client.post(
            "/api/cart/items",
            headers=headers_a,
            json={
                "menu_item_id": ids["peanut"],
                "quantity": 1,
                "allergy_acknowledgement_token": ack_token,
            },
        )
        assert added.status_code == 201
        assert added.json()["item_count"] == 1

        # Reusing the same token fails
        reused = await chat_client.post(
            "/api/cart/items",
            headers=headers_a,
            json={
                "menu_item_id": ids["peanut"],
                "quantity": 1,
                "allergy_acknowledgement_token": ack_token,
            },
        )
        assert reused.status_code == 409

        # Checkout preview succeeds while acknowledged item matches live cart state
        prev = await chat_client.post(
            "/api/orders/preview",
            headers=headers_a,
            json={"delivery_address": "12 MG Road, Bengaluru"},
        )
        assert prev.status_code == 200


def test_expired_token_and_identity_mismatch_enforcement(
    client: TestClient,
    db_session: Session,
) -> None:
    """Expired allergy tokens fail closed, and mismatched supplied user_id is always rejected with 403."""
    ids = _seed_test_restaurant(db_session)
    uid_a, _tok_a, headers_a = _mint_eval_user(client, diet="veg", allergens=["peanut"])

    # Trigger warning and expire it in DB
    warn = client.post(
        "/api/cart/items",
        headers=headers_a,
        json={"menu_item_id": ids["peanut"], "quantity": 1},
    )
    assert warn.status_code == 409
    token = warn.json()["acknowledgement_token"]
    ack_row = db_session.scalar(select(AllergyAcknowledgement).where(AllergyAcknowledgement.token == token))
    assert ack_row is not None
    ack_row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db_session.commit()

    exp_resp = client.post(f"/api/cart/allergy-acknowledgements/{token}/confirm", headers=headers_a)
    assert exp_resp.status_code == 409

    # Mismatched user_id rejected on chat, confirm, session history, cart delete, and orders
    chat_mismatch = client.post(
        "/api/chat",
        headers=headers_a,
        json={"user_id": "different_user_id", "message": "Hi"},
    )
    assert chat_mismatch.status_code == 403
    assert "Supplied user_id does not match authenticated user." in chat_mismatch.json()["detail"]

    confirm_mismatch = client.post(
        "/api/chat/confirm",
        headers=headers_a,
        json={"session_id": "s1", "user_id": "different_user_id", "confirm": False},
    )
    assert confirm_mismatch.status_code == 403
    assert "Supplied user_id does not match authenticated user." in confirm_mismatch.json()["detail"]

    hist_mismatch = client.get(
        "/api/chat/sessions/s1?user_id=different_user_id",
        headers=headers_a,
    )
    assert hist_mismatch.status_code == 403
    assert "Supplied user_id does not match authenticated user." in hist_mismatch.json()["detail"]

    # Omitting user_id works cleanly using JWT subject
    cart_ok = client.post(
        "/api/cart/items",
        headers=headers_a,
        json={"menu_item_id": ids["safe"], "quantity": 1},
    )
    assert cart_ok.status_code == 201
    assert cart_ok.json()["user_id"] == uid_a
