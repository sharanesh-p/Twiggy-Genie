"""P0.3.14 regression tests: purpose binding (M1), exact MCP 409 correlation (M2), and safety checks."""

from datetime import datetime, timezone
import json
from pathlib import Path
import sys

from fastapi.testclient import TestClient
import httpx
import httpx2
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError
from app.models.entities import AllergyAcknowledgement, MenuItem, Restaurant, User
from app.services.agent_security import CANONICAL_MCP_TOOLS
from app.services.llm_provider import LLMMessage, LLMResponse, LLMToolCall
from app.services.mcp_client import MCPClient, MCPToolDefinition
from app.services.safety_service import (
    compute_cart_state_fingerprint,
    find_latest_pending_allergy_acknowledgement,
    raise_allergy_acknowledgement_required,
)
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


def _seed_items(db: Session) -> dict[str, int]:
    rest = Restaurant(
        dataset_id="R914",
        name="Hardening Kitchen",
        city="Bengaluru",
        cuisine="South Indian",
        cuisine_type="South Indian",
        description="P0.3.14 test restaurant",
        location="Bengaluru",
        latitude=12.9716,
        longitude=77.5946,
        rating=4.5,
        is_open=True,
        is_available=True,
    )
    db.add(rest)
    db.flush()

    peanut = MenuItem(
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
    )
    oos_dish = MenuItem(
        dataset_id=None,
        restaurant_id=rest.id,
        name="Sold Out Upma",
        veg_type="veg",
        jain_friendly=True,
        allergens=["peanut"],
        allergens_verified=True,
        price=100.0,
        prep_minutes=10,
        is_vegetarian=True,
        is_available=False,
    )
    db.add_all([peanut, oos_dish])
    db.commit()
    return {"restaurant_id": rest.id, "peanut": peanut.id, "oos": oos_dish.id}


def test_cross_purpose_token_reuse_rejected_and_cross_user_blocked(
    client: TestClient,
    db_session: Session,
) -> None:
    """M1: tokens bound to cart_add / cart_update / checkout cannot be reused across purposes or users."""
    ids = _seed_items(db_session)
    uid_a, _tok_a, headers_a = _mint_eval_user(client, diet="veg", allergens=["peanut"])
    _uid_b, _tok_b, headers_b = _mint_eval_user(client, diet="veg", allergens=["peanut"])

    # 1. Create a cart_add ack and confirm it
    w_add = client.post(
        "/api/cart/items",
        headers=headers_a,
        json={"menu_item_id": ids["peanut"], "quantity": 1},
    )
    assert w_add.status_code == 409
    assert w_add.json()["purpose"] == "cart_add"
    tok_add = w_add.json()["acknowledgement_token"]

    # Cross-user confirm blocked
    assert client.post(f"/api/cart/allergy-acknowledgements/{tok_add}/confirm", headers=headers_b).status_code == 403
    assert client.post(f"/api/cart/allergy-acknowledgements/{tok_add}/confirm", headers=headers_a).status_code == 200

    # Add succeeds with matching cart_add purpose
    added = client.post(
        "/api/cart/items",
        headers=headers_a,
        json={"menu_item_id": ids["peanut"], "quantity": 1, "allergy_acknowledgement_token": tok_add},
    )
    assert added.status_code == 201
    ci_id = added.json()["items"][0]["id"]

    # 2. Mint & confirm a checkout token matching exact live cart state, then try using it on cart_update
    live_fp = compute_cart_state_fingerprint(ids["restaurant_id"], [(ids["peanut"], 1, 120.0)])
    peanut_row = db_session.get(MenuItem, ids["peanut"])
    assert peanut_row is not None
    with pytest.raises(ConflictError) as exc_info:
        raise_allergy_acknowledgement_required(
            db_session,
            user_id=uid_a,
            menu_item=peanut_row,
            quantity=1,
            matched_allergens=["peanut"],
            cart_fingerprint=live_fp,
            purpose="checkout",
            cart_item_id=ci_id,
        )
    tok_checkout = exc_info.value.payload["acknowledgement_token"]
    assert client.post(f"/api/cart/allergy-acknowledgements/{tok_checkout}/confirm", headers=headers_a).status_code == 200

    cross_purpose_patch = client.patch(
        f"/api/cart/items/{ci_id}",
        headers=headers_a,
        json={"quantity": 1, "allergy_acknowledgement_token": tok_checkout},
    )
    assert cross_purpose_patch.status_code == 409
    assert "different action" in cross_purpose_patch.json()["detail"].lower()

    # 3. Mint & confirm a cart_update token (qty 2), then try using it on cart_add
    w_upd = client.patch(
        f"/api/cart/items/{ci_id}",
        headers=headers_a,
        json={"quantity": 2},
    )
    assert w_upd.status_code == 409
    assert w_upd.json()["purpose"] == "cart_update"
    tok_upd = w_upd.json()["acknowledgement_token"]
    assert client.post(f"/api/cart/allergy-acknowledgements/{tok_upd}/confirm", headers=headers_a).status_code == 200

    # Cross-purpose POST /api/cart/items with cart_update token MUST fail (even with matching qty/state)
    cross_purpose_add = client.post(
        "/api/cart/items",
        headers=headers_a,
        json={"menu_item_id": ids["peanut"], "quantity": 1, "allergy_acknowledgement_token": tok_upd},
    )
    assert cross_purpose_add.status_code == 409

    # Valid cart_update with matching cart_update token succeeds
    ok_upd = client.patch(
        f"/api/cart/items/{ci_id}",
        headers=headers_a,
        json={"quantity": 2, "allergy_acknowledgement_token": tok_upd},
    )
    assert ok_upd.status_code == 200
    assert ok_upd.json()["items"][0]["quantity"] == 2


def test_find_pending_ack_rejects_mismatched_quantity_purpose_and_allergens(
    client: TestClient,
    db_session: Session,
) -> None:
    """M2: helper refuses to match pending acks with wrong quantity, purpose, or allergen set."""
    ids = _seed_items(db_session)
    uid_a, _tok_a, headers_a = _mint_eval_user(client, diet="veg", allergens=["peanut"])
    started = datetime.now(timezone.utc)

    warn = client.post(
        "/api/cart/items",
        headers=headers_a,
        json={"menu_item_id": ids["peanut"], "quantity": 1},
    )
    assert warn.status_code == 409

    # Exact match succeeds
    found = find_latest_pending_allergy_acknowledgement(
        db_session,
        user_id=uid_a,
        menu_item_id=ids["peanut"],
        quantity=1,
        expected_purpose="cart_add",
        matched_allergens=["peanut"],
        created_after=started,
    )
    assert found is not None and found["quantity"] == 1 and found["purpose"] == "cart_add"

    # Mismatched quantity -> None
    assert (
        find_latest_pending_allergy_acknowledgement(
            db_session,
            user_id=uid_a,
            menu_item_id=ids["peanut"],
            quantity=2,
            expected_purpose="cart_add",
            matched_allergens=["peanut"],
            created_after=started,
        )
        is None
    )

    # Mismatched purpose -> None
    assert (
        find_latest_pending_allergy_acknowledgement(
            db_session,
            user_id=uid_a,
            menu_item_id=ids["peanut"],
            quantity=1,
            expected_purpose="cart_update",
            matched_allergens=["peanut"],
            created_after=started,
        )
        is None
    )

    # Mismatched allergen set -> None
    assert (
        find_latest_pending_allergy_acknowledgement(
            db_session,
            user_id=uid_a,
            menu_item_id=ids["peanut"],
            quantity=1,
            expected_purpose="cart_add",
            matched_allergens=["peanut", "dairy"],
            created_after=started,
        )
        is None
    )


@pytest.mark.anyio
async def test_mcp_forwards_structured_token_free_409_and_chat_ignores_unrelated_409(
    test_db_engine,
    client: TestClient,
    db_session: Session,
) -> None:
    """M2: MCP forwards token-free 409 metadata; ChatOrchestrator ignores unrelated 409 errors."""
    ids = _seed_items(db_session)
    uid_a, tok_a, headers_a = _mint_eval_user(client, diet="veg", allergens=["peanut"])

    # 1. Verify MCP add_to_cart forwards token-free structured metadata on allergy 409
    backend_client = TwiggyBackendClient(
        base_url="http://test-backend",
        transport=httpx.ASGITransport(app=client.app),
    )
    mcp_server = create_mcp_server(backend_client=backend_client)
    mcp_app = mcp_server.streamable_http_app(streamable_http_path="/mcp", host="127.0.0.1")

    async with mcp_app.router.lifespan_context(mcp_app):
        mcp_client = MCPClient(
            server_url="http://127.0.0.1:8001/mcp",
            http_client_factory=lambda: httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=mcp_app),
                base_url="http://127.0.0.1:8001",
                headers={"Host": "127.0.0.1:8001"},
            ),
        )
        tools = await mcp_client.list_tools(auth_token=tok_a)
        assert {t.name for t in tools} == CANONICAL_MCP_TOOLS
        assert len(tools) == 8

        res = await mcp_client.call_tool(
            "add_to_cart",
            {"menu_item_id": ids["peanut"], "quantity": 1},
            auth_token=tok_a,
        )
        assert res.is_error is True
        assert res.data["code"] == "allergy_acknowledgement_required"
        assert res.data["requires_allergy_acknowledgement"] is True
        assert res.data["status_code"] == 409
        assert res.data["menu_item_id"] == ids["peanut"]
        assert res.data["quantity"] == 1
        assert res.data["purpose"] == "cart_add"
        assert res.data["matched_allergens"] == ["peanut"]
        assert "acknowledgement_token" not in res.data
        assert "aa_" not in json.dumps(res.data)

    # 2. Verify ChatOrchestrator does NOT attach an unrelated pending ack when MCP returns a non-allergy 409
    uid_c, _tok_c, headers_c = _mint_eval_user(client, diet="veg", allergens=[])

    def step_get_menu(_msgs: list[LLMMessage], _tools: list[MCPToolDefinition]) -> LLMResponse:
        return LLMResponse(
            tool_calls=[LLMToolCall(id="m1", name="get_menu", arguments={"restaurant_id": ids["restaurant_id"]})]
        )

    def step_seed_unrelated_ack_and_try_oos(_msgs: list[LLMMessage], _tools: list[MCPToolDefinition]) -> LLMResponse:
        # Insert an unrelated pending ack for user_c + oos_dish within this turn, then try adding unavailable oos_dish
        db_session.add(
            AllergyAcknowledgement(
                token="aa_unrelated_should_never_attach",
                user_id=uid_c,
                menu_item_id=ids["oos"],
                quantity=1,
                matched_allergens=["peanut"],
                cart_fingerprint=compute_cart_state_fingerprint(None, []),
                purpose="cart_add",
                created_at=datetime.now(timezone.utc),
                expires_at=datetime.now(timezone.utc),
                acknowledged_at=None,
                used_at=None,
            )
        )
        db_session.commit()
        return LLMResponse(
            tool_calls=[LLMToolCall(id="a1", name="add_to_cart", arguments={"menu_item_id": ids["oos"], "quantity": 1})]
        )

    def step_reply(_msgs: list[LLMMessage], _tools: list[MCPToolDefinition]) -> LLMResponse:
        return LLMResponse(text="Sold Out Upma is currently unavailable.")

    provider = ScriptedLLMProvider([step_get_menu, step_seed_unrelated_ack_and_try_oos, step_reply])
    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: provider,
    ) as (chat_client, _store):
        resp = await chat_client.post(
            "/api/chat",
            headers=headers_c,
            json={"message": "Add 1 Sold Out Upma from Hardening Kitchen to my cart"},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["pending_allergy_warning"] is None
        assert "aa_unrelated_should_never_attach" not in json.dumps(data)
