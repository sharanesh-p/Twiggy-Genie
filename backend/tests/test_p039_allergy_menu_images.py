"""P0.3.9 regression tests: compact visual menu replies, MCP images, and allergy acknowledgements."""

from pathlib import Path
import re
import sys

from fastapi.testclient import TestClient
import httpx
import httpx2
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.database.migrations import apply_migrations
from app.database.session import Base, init_db
from app.models.entities import MenuItem, Restaurant, User
from app.schemas.chat import ToolExecutionRecord
from app.services.agent_security import CANONICAL_MCP_TOOLS, STATIC_SYSTEM_PROMPT
from app.services.chat_orchestrator import (
    compact_menu_reply_when_cards_present,
    ensure_delivery_time_disclosure,
)
from app.services.mcp_client import MCPClient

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
) -> tuple[str, dict[str, str]]:
    tok_resp = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": 600},
    )
    assert tok_resp.status_code == 200
    token = tok_resp.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    me = client.get("/api/users/me", headers=headers).json()
    return me["user_id"], headers


def _seed_p039_menu(db: Session) -> dict[str, int]:
    rest = Restaurant(
        dataset_id="R901",
        name="Chaat Hub Test",
        city="Bengaluru",
        cuisine="South Indian",
        cuisine_type="South Indian",
        description="Fresh South Indian dishes",
        location="Bengaluru",
        latitude=12.9716,
        longitude=77.5946,
        rating=4.6,
        is_open=True,
        is_available=True,
        image_url="/images/restaurants/south-indian-1.webp",
    )
    db.add(rest)
    db.flush()

    peanut_dish = MenuItem(
        dataset_id="D9001",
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
        image_url="/images/dishes/peanut-chikki.webp",
    )
    safe_dish = MenuItem(
        dataset_id="D9002",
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
        image_url="/images/dishes/idli-sambar.webp",
    )
    unverified_dish = MenuItem(
        dataset_id="D9003",
        restaurant_id=rest.id,
        name="Mystery Salad",
        veg_type="veg",
        jain_friendly=False,
        allergens=[],
        allergens_verified=False,
        price=180.0,
        prep_minutes=10,
        is_vegetarian=True,
        is_available=True,
        image_url=None,
    )
    nonveg_dish = MenuItem(
        dataset_id="D9004",
        restaurant_id=rest.id,
        name="Chicken Curry",
        veg_type="nonveg",
        jain_friendly=False,
        allergens=[],
        allergens_verified=True,
        price=260.0,
        prep_minutes=20,
        is_vegetarian=False,
        is_available=True,
        image_url="/images/dishes/chettinad-chicken.webp",
    )
    db.add_all([peanut_dish, safe_dish, unverified_dish, nonveg_dish])
    db.commit()
    return {
        "restaurant_id": rest.id,
        "peanut": peanut_dish.id,
        "safe": safe_dish.id,
        "unverified": unverified_dish.id,
        "nonveg": nonveg_dish.id,
    }


def test_compact_menu_reply_and_rule_17() -> None:
    """Duplicate full textual menus compact to a concise intro when visual cards exist."""
    rule_matches = re.findall(r"^(\d+)\.\s+(.+)$", STATIC_SYSTEM_PROMPT, flags=re.MULTILINE)
    rules = {int(n): body for n, body in rule_matches}
    assert 17 in rules
    assert "here is the menu for" in rules[17].lower()

    menu_tools = [
        ToolExecutionRecord(
            tool_name="get_menu",
            arguments={"restaurant_id": 1},
            is_error=False,
            result={
                "success": True,
                "restaurant": {"restaurant_id": 1, "name": "Chaat Hub 1", "delivery_time": None},
                "menu_items": [
                    {"menu_item_id": 1, "name": "Idli Sambar"},
                    {"menu_item_id": 2, "name": "Masala Dosa"},
                    {"menu_item_id": 3, "name": "Medu Vada"},
                ],
            },
        )
    ]
    verbose = (
        "Here is the menu for Chaat Hub 1:\n"
        "- Idli Sambar — ₹150\n"
        "- Masala Dosa — ₹220\n"
        "- Medu Vada — ₹120\n"
    )
    compacted = compact_menu_reply_when_cards_present(verbose, menu_tools)
    assert compacted == "Here is the menu for Chaat Hub 1."

    # Delivery-time disclosure still appends cleanly after compaction
    with_note = ensure_delivery_time_disclosure("menu arriving in 30 minutes", compacted, menu_tools)
    assert with_note.startswith("Here is the menu for Chaat Hub 1.")
    assert "Delivery time is currently unavailable" in with_note

    # Empty menu / error -> preserve full textual fallback
    empty_menu = [
        ToolExecutionRecord(
            tool_name="get_menu",
            arguments={"restaurant_id": 1},
            is_error=False,
            result={"restaurant": {"name": "Chaat Hub 1"}, "menu_items": []},
        )
    ]
    assert compact_menu_reply_when_cards_present(verbose, empty_menu) == verbose

    # Allergy refusal / safe-alternative reply must never be swallowed by compaction
    refusal = (
        "I cannot fulfill the shellfish-restricted request due to your shellfish allergy. "
        "Safe alternatives in Bengaluru include: Idli Sambar, Masala Dosa, and Medu Vada. "
        "Would you like to order one of those?"
    )
    assert compact_menu_reply_when_cards_present(refusal, menu_tools) == refusal

    # Markdown table duplicating the menu also compacts cleanly when visual cards exist
    md_table = (
        "Here is the menu for Chaat Hub 1:\n"
        "| Dish | Price |\n"
        "| --- | --- |\n"
        "| Idli Sambar | ₹150 |\n"
        "| Masala Dosa | ₹220 |\n"
        "| Medu Vada | ₹120 |\n"
    )
    assert compact_menu_reply_when_cards_present(md_table, menu_tools) == "Here is the menu for Chaat Hub 1."

    # Concise recommendation / budget / confirmation prose must be preserved
    recommendation = (
        "I recommend these safe options under ₹250 from Chaat Hub 1:\n"
        "- Idli Sambar — ₹150\n"
        "- Masala Dosa — ₹220\n"
        "- Medu Vada — ₹120\n"
        "Would you like me to add one to your cart?"
    )
    assert compact_menu_reply_when_cards_present(recommendation, menu_tools) == recommendation


@pytest.mark.anyio
async def test_mcp_forwards_images_and_blocks_allergy_bypass(
    client: TestClient,
    db_session: Session,
) -> None:
    """MCP preserves exact 8 canonical tools, forwards image_url, and enforces backend allergy warnings."""
    ids = _seed_p039_menu(db_session)
    _uid_ok, ok_h = _mint_eval_user(client, diet="nonveg", allergens=[])
    _uid_peanut, peanut_h = _mint_eval_user(client, diet="veg", allergens=["peanut"])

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
        tools = await mcp_client.list_tools(auth_token=ok_h["Authorization"].split()[1])
        assert {t.name for t in tools} == CANONICAL_MCP_TOOLS
        assert len(tools) == 8

        # Images & allergens_verified forwarded on get_menu
        menu_res = await mcp_client.call_tool(
            "get_menu",
            {"restaurant_id": ids["restaurant_id"]},
            auth_token=ok_h["Authorization"].split()[1],
        )
        assert not menu_res.is_error
        assert menu_res.data["restaurant"]["image_url"] == "/images/restaurants/south-indian-1.webp"
        by_id = {m["menu_item_id"]: m for m in menu_res.data["menu_items"]}
        assert by_id[ids["peanut"]]["image_url"] == "/images/dishes/peanut-chikki.webp"
        assert by_id[ids["safe"]]["image_url"] == "/images/dishes/idli-sambar.webp"
        assert by_id[ids["peanut"]]["image_url"] != by_id[ids["safe"]]["image_url"]
        assert by_id[ids["unverified"]]["image_url"] is None
        assert by_id[ids["unverified"]]["allergens_verified"] is False

        # Food search forwards restaurant_image_url & item image_url
        search_res = await mcp_client.call_tool(
            "search_restaurants",
            {"search": "Idli"},
            auth_token=ok_h["Authorization"].split()[1],
        )
        assert not search_res.is_error
        matches_by_id = {m["menu_item_id"]: m for m in search_res.data["matching_items"]}
        assert ids["safe"] in matches_by_id
        match_item = matches_by_id[ids["safe"]]
        assert match_item["image_url"] == "/images/dishes/idli-sambar.webp"
        assert match_item["restaurant_image_url"] == "/images/restaurants/south-indian-1.webp"

        # MCP add_to_cart cannot bypass backend allergy warning & never exposes raw token to LLM
        blocked = await mcp_client.call_tool(
            "add_to_cart",
            {"menu_item_id": ids["peanut"], "quantity": 1},
            auth_token=peanut_h["Authorization"].split()[1],
        )
        assert blocked.is_error is True
        assert "you have declared an allergy to peanuts" in blocked.data["error"].lower()
        assert "aa_" not in blocked.data["error"]


def test_allergy_acknowledgement_end_to_end_and_invalidation(
    client: TestClient,
    db_session: Session,
) -> None:
    """Full lifecycle: warn -> block unconfirmed/boolean/other-user -> confirm -> checkout -> invalidate on change."""
    ids = _seed_p039_menu(db_session)
    _uid_a, headers_a = _mint_eval_user(client, diet="veg", allergens=["peanut"])
    _uid_b, headers_b = _mint_eval_user(client, diet="veg", allergens=["peanut"])

    # 1. Non-conflicting dish succeeds normally without warning
    ok_resp = client.post("/api/cart/items", headers=headers_a, json={"menu_item_id": ids["safe"], "quantity": 1})
    assert ok_resp.status_code == 201
    assert ok_resp.json()["total_amount"] == 150.0
    client.delete("/api/cart/me", headers=headers_a)

    # 2. Hard fail-closed cases issue NO acknowledgement_token
    unv_resp = client.post("/api/cart/items", headers=headers_a, json={"menu_item_id": ids["unverified"], "quantity": 1})
    assert unv_resp.status_code == 409
    assert not unv_resp.json().get("acknowledgement_token")

    diet_resp = client.post("/api/cart/items", headers=headers_a, json={"menu_item_id": ids["nonveg"], "quantity": 1})
    assert diet_resp.status_code == 409
    assert not diet_resp.json().get("acknowledgement_token")

    _, cashew_h = _mint_eval_user(client, diet="veg", allergens=["cashew"])
    cashew_resp = client.post("/api/cart/items", headers=cashew_h, json={"menu_item_id": ids["safe"], "quantity": 1})
    assert cashew_resp.status_code == 409
    assert not cashew_resp.json().get("acknowledgement_token")

    # 3. Peanut allergy + peanut dish -> 409 warning + unconfirmed aa_ token
    warn = client.post(
        "/api/cart/items",
        headers=headers_a,
        json={"menu_item_id": ids["peanut"], "quantity": 1, "acknowledged": True},
    )
    assert warn.status_code == 409
    body = warn.json()
    assert body["requires_allergy_acknowledgement"] is True
    assert "you have declared an allergy to peanuts" in body["detail"].lower()
    assert body["matched_allergens"] == ["peanut"]
    token_a = body["acknowledgement_token"]
    assert token_a.startswith("aa_")

    # 4. Unconfirmed token cannot bypass
    unconf = client.post(
        "/api/cart/items",
        headers=headers_a,
        json={"menu_item_id": ids["peanut"], "quantity": 1, "allergy_acknowledgement_token": token_a},
    )
    assert unconf.status_code == 409

    # 5. Another user cannot confirm or reuse User A's token
    assert client.post(f"/api/cart/allergy-acknowledgements/{token_a}/confirm", headers=headers_b).status_code == 403
    assert client.post(
        "/api/cart/items",
        headers=headers_b,
        json={"menu_item_id": ids["peanut"], "quantity": 1, "allergy_acknowledgement_token": token_a},
    ).status_code == 403

    # 6. User A explicitly confirms -> add succeeds
    conf = client.post(f"/api/cart/allergy-acknowledgements/{token_a}/confirm", headers=headers_a)
    assert conf.status_code == 200
    assert conf.json()["acknowledged"] is True

    added = client.post(
        "/api/cart/items",
        headers=headers_a,
        json={"menu_item_id": ids["peanut"], "quantity": 1, "allergy_acknowledgement_token": token_a},
    )
    assert added.status_code == 201
    cart_item_id = added.json()["items"][0]["id"]
    assert cart_item_id > 0
    assert added.json()["total_amount"] == 120.0

    # 7. Token cannot be replayed
    replay = client.post(
        "/api/cart/items",
        headers=headers_a,
        json={"menu_item_id": ids["peanut"], "quantity": 1, "allergy_acknowledgement_token": token_a},
    )
    assert replay.status_code == 409

    # 8. Unchanged cart proceeds through preview & order WITHOUT repeating warning
    prev_ok = client.post("/api/orders/preview", headers=headers_a, json={"delivery_address": "10 MG Road, Bengaluru"})
    assert prev_ok.status_code == 200
    conf_id = prev_ok.json()["confirmation_id"]
    placed = client.post("/api/orders", headers=headers_a, json={"confirmation_id": conf_id})
    assert placed.status_code == 201

    # 9. Changing quantity invalidates previous acknowledgement
    warn2 = client.post("/api/cart/items", headers=headers_a, json={"menu_item_id": ids["peanut"], "quantity": 1})
    tok2 = warn2.json()["acknowledgement_token"]
    assert client.post(f"/api/cart/allergy-acknowledgements/{tok2}/confirm", headers=headers_a).status_code == 200
    added2 = client.post(
        "/api/cart/items",
        headers=headers_a,
        json={"menu_item_id": ids["peanut"], "quantity": 1, "allergy_acknowledgement_token": tok2},
    )
    assert added2.status_code == 201
    ci2_id = added2.json()["items"][0]["id"]

    qty_block = client.patch(f"/api/cart/items/{ci2_id}", headers=headers_a, json={"quantity": 2})
    assert qty_block.status_code == 409
    assert qty_block.json()["requires_allergy_acknowledgement"] is True

    # 10. Declining removes conflicting item and recalculates cart total
    removed = client.delete(f"/api/cart/items/{ci2_id}", headers=headers_a)
    assert removed.status_code == 200
    assert removed.json()["item_count"] == 0
    assert removed.json()["total_amount"] == 0.0

    # 11. Adding another item to cart invalidates prior ack at checkout (cart_fingerprint change)
    warn3 = client.post("/api/cart/items", headers=headers_a, json={"menu_item_id": ids["peanut"], "quantity": 1})
    tok3 = warn3.json()["acknowledgement_token"]
    assert client.post(f"/api/cart/allergy-acknowledgements/{tok3}/confirm", headers=headers_a).status_code == 200
    assert client.post(
        "/api/cart/items",
        headers=headers_a,
        json={"menu_item_id": ids["peanut"], "quantity": 1, "allergy_acknowledgement_token": tok3},
    ).status_code == 201
    # Adding non-conflicting safe dish changes cart_fingerprint
    assert client.post("/api/cart/items", headers=headers_a, json={"menu_item_id": ids["safe"], "quantity": 1}).status_code == 201
    prev_invalid = client.post(
        "/api/orders/preview",
        headers=headers_a,
        json={"delivery_address": "10 MG Road, Bengaluru"},
    )
    assert prev_invalid.status_code == 409
    assert prev_invalid.json()["requires_allergy_acknowledgement"] is True
    assert prev_invalid.json()["menu_item_id"] == ids["peanut"]

    # 12. Dish allergen mutation invalidates prior acknowledgement on preview & preserves preview claim
    client.delete("/api/cart/me", headers=headers_a)
    warn4 = client.post("/api/cart/items", headers=headers_a, json={"menu_item_id": ids["peanut"], "quantity": 1})
    tok4 = warn4.json()["acknowledgement_token"]
    assert client.post(f"/api/cart/allergy-acknowledgements/{tok4}/confirm", headers=headers_a).status_code == 200
    assert client.post(
        "/api/cart/items",
        headers=headers_a,
        json={"menu_item_id": ids["peanut"], "quantity": 1, "allergy_acknowledgement_token": tok4},
    ).status_code == 201
    prev4 = client.post("/api/orders/preview", headers=headers_a, json={"delivery_address": "10 MG Road, Bengaluru"})
    assert prev4.status_code == 200
    conf_id_4 = prev4.json()["confirmation_id"]

    # Mutate dish allergens to add tree_nut while user also avoids tree_nut
    user_a = db_session.query(User).filter(User.user_id == _uid_a).one()
    user_a.allergens = ["peanut", "tree_nut"]
    dish = db_session.get(MenuItem, ids["peanut"])
    dish.allergens = ["peanut", "tree_nut"]
    db_session.commit()

    place_blocked = client.post("/api/orders", headers=headers_a, json={"confirmation_id": conf_id_4})
    assert place_blocked.status_code == 409
    assert place_blocked.json()["requires_allergy_acknowledgement"] is True
    assert place_blocked.json()["matched_allergens"] == ["peanut", "tree_nut"]

    # Verify preview.used_at was rolled back (not burned!)
    from app.models.entities import OrderPreview

    db_session.expire_all()
    prev_row = db_session.query(OrderPreview).filter(OrderPreview.confirmation_id == conf_id_4).one()
    assert prev_row.used_at is None
    assert prev_row.order_id is None


def test_migration_009_idempotent(tmp_path: Path) -> None:
    """Migration 009_allergy_acknowledgements applies cleanly and is idempotent."""
    db_file = tmp_path / "m009.db"
    engine = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fk(conn, _rec) -> None:
        cur = conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    init_db(engine)
    assert apply_migrations(engine) == []
    engine.dispose()
