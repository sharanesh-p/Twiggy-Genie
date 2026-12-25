"""Comprehensive M5.3 tests for backend cart and checkout safety enforcement."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import sys

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.core.exceptions import ConflictError, UnauthorizedError  # noqa: E402
from app.models.entities import (  # noqa: E402
    Cart,
    CartItem,
    MenuItem,
    Order,
    OrderItem,
    OrderPreview,
    Restaurant,
    User,
)
from app.schemas.cart import AddCartItemRequest  # noqa: E402
from app.schemas.order import CreateOrderRequest, OrderPreviewRequest  # noqa: E402
from app.services import cart_service, order_service  # noqa: E402
from dataset.seed import seed_database  # noqa: E402


def _mint_user(
    client: TestClient,
    *,
    diet: str = "veg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
    budget: float = 500,
) -> tuple[str, dict[str, str]]:
    resp = client.post(
        "/api/eval/token",
        json={
            "diet": diet,
            "allergens": allergens or [],
            "city": city,
            "budget": budget,
        },
    )
    assert resp.status_code == 200, resp.text
    headers = {"Authorization": f"Bearer {resp.json()['token']}"}
    uid = client.get("/api/users/me", headers=headers).json()["user_id"]
    return uid, headers


def _seed_safety_test_menu(db_session: Session) -> dict[str, int]:
    """Seed official dataset plus a dedicated multi-variant restaurant for deterministic M5.3 tests."""
    seed_database(db_session)
    rest = Restaurant(
        name="M5.3 Test Kitchen",
        city="Bengaluru",
        cuisine="Multi",
        cuisine_type="Multi",
        description="Dedicated restaurant for cart/checkout safety scenarios.",
        location="Bengaluru",
        rating=4.6,
        is_open=True,
        is_available=True,
    )
    rest_b = Restaurant(
        name="M5.3 Second Kitchen",
        city="Bengaluru",
        cuisine="South Indian",
        cuisine_type="South Indian",
        description="Second restaurant for single-restaurant lock check.",
        location="Bengaluru",
        rating=4.5,
        is_open=True,
        is_available=True,
    )
    db_session.add_all([rest, rest_b])
    db_session.flush()

    dishes = {
        "veg_plain": MenuItem(
            restaurant_id=rest.id,
            name="Veg Pulao (Non-Jain)",
            veg_type="veg",
            jain_friendly=False,
            allergens=[],
            allergens_verified=True,
            price=180.25,
            is_vegetarian=True,
            is_available=True,
        ),
        "jain_ok": MenuItem(
            restaurant_id=rest.id,
            name="Jain Dal Tadka",
            veg_type="veg",
            jain_friendly=True,
            allergens=[],
            allergens_verified=True,
            price=210.50,
            is_vegetarian=True,
            is_available=True,
        ),
        "egg_dish": MenuItem(
            restaurant_id=rest.id,
            name="Egg Masala Curry",
            veg_type="egg",
            jain_friendly=False,
            allergens=[],
            allergens_verified=True,
            price=240.00,
            is_vegetarian=False,
            is_available=True,
        ),
        "nonveg_dish": MenuItem(
            restaurant_id=rest.id,
            name="Chicken Pepper Roast",
            veg_type="nonveg",
            jain_friendly=False,
            allergens=[],
            allergens_verified=True,
            price=320.00,
            is_vegetarian=False,
            is_available=True,
        ),
        "peanut_veg": MenuItem(
            restaurant_id=rest.id,
            name="Peanut Chutney Idli",
            veg_type="veg",
            jain_friendly=True,
            allergens=["peanut"],
            allergens_verified=True,
            price=150.00,
            is_vegetarian=True,
            is_available=True,
        ),
        "unverified_veg": MenuItem(
            restaurant_id=rest.id,
            name="Unverified Veg Wrap",
            veg_type="veg",
            jain_friendly=True,
            allergens=[],
            allergens_verified=False,
            price=160.00,
            is_vegetarian=True,
            is_available=True,
        ),
        "unavail_veg": MenuItem(
            restaurant_id=rest.id,
            name="Sold Out Veg Khichdi",
            veg_type="veg",
            jain_friendly=True,
            allergens=[],
            allergens_verified=True,
            price=190.00,
            is_vegetarian=True,
            is_available=False,
        ),
        "rest_b_jain": MenuItem(
            restaurant_id=rest_b.id,
            name="Second Kitchen Jain Idli",
            veg_type="veg",
            jain_friendly=True,
            allergens=[],
            allergens_verified=True,
            price=120.00,
            is_vegetarian=True,
            is_available=True,
        ),
    }
    db_session.add_all(dishes.values())
    db_session.commit()
    return {k: v.id for k, v in dishes.items()}


# ---------------------------------------------------------------------------
# Cart-addition tests (1-15)
# ---------------------------------------------------------------------------


def test_cart_addition_enforces_diets_allergens_and_identity(
    client: TestClient,
    db_session: Session,
) -> None:
    ids = _seed_safety_test_menu(db_session)

    # 1-3: Vegetarian accepts verified veg, rejects egg and nonveg via direct menu_item_id
    _, veg_h = _mint_user(client, diet="veg")
    assert client.post("/api/cart/items", headers=veg_h, json={"menu_item_id": ids["veg_plain"], "quantity": 1}).status_code == 201
    assert client.post("/api/cart/items", headers=veg_h, json={"menu_item_id": ids["egg_dish"], "quantity": 1}).status_code == 409
    assert client.post("/api/cart/items", headers=veg_h, json={"menu_item_id": ids["nonveg_dish"], "quantity": 1}).status_code == 409

    # 4-6: Jain accepts jain_friendly veg, rejects non-Jain veg, egg, nonveg
    _, jain_h = _mint_user(client, diet="jain")
    assert client.post("/api/cart/items", headers=jain_h, json={"menu_item_id": ids["jain_ok"], "quantity": 1}).status_code == 201
    assert client.post("/api/cart/items", headers=jain_h, json={"menu_item_id": ids["veg_plain"], "quantity": 1}).status_code == 409
    assert client.post("/api/cart/items", headers=jain_h, json={"menu_item_id": ids["egg_dish"], "quantity": 1}).status_code == 409
    assert client.post("/api/cart/items", headers=jain_h, json={"menu_item_id": ids["nonveg_dish"], "quantity": 1}).status_code == 409

    # 7-8: Eggetarian allows egg without egg allergy; egg allergy overrides eggetarian
    _, egg_ok_h = _mint_user(client, diet="eggetarian")
    assert client.post("/api/cart/items", headers=egg_ok_h, json={"menu_item_id": ids["egg_dish"], "quantity": 1}).status_code == 201
    _, egg_allergy_h = _mint_user(client, diet="eggetarian", allergens=["egg"])
    assert client.post("/api/cart/items", headers=egg_allergy_h, json={"menu_item_id": ids["egg_dish"], "quantity": 1}).status_code == 409

    # 9-12: Peanut allergy, unsupported allergen, unverified metadata, client exclude_allergens ignored
    _, peanut_h = _mint_user(client, diet="veg", allergens=["peanut"])
    assert client.post(
        "/api/cart/items",
        headers=peanut_h,
        json={"menu_item_id": ids["peanut_veg"], "quantity": 1, "exclude_allergens": []},
    ).status_code == 409
    assert client.post(
        "/api/cart/items",
        headers=peanut_h,
        json={"menu_item_id": ids["unverified_veg"], "quantity": 1},
    ).status_code == 409

    _, cashew_h = _mint_user(client, diet="veg", allergens=["cashew"])
    assert client.post("/api/cart/items", headers=cashew_h, json={"menu_item_id": ids["jain_ok"], "quantity": 1}).status_code == 409

    # 13: Caller-supplied user_id cannot override JWT
    uid_real, real_h = _mint_user(client, diet="veg")
    uid_other, _ = _mint_user(client, diet="nonveg")
    assert client.post(
        "/api/cart/items",
        headers=real_h,
        json={"user_id": uid_other, "menu_item_id": ids["nonveg_dish"], "quantity": 1},
    ).status_code == 403
    assert uid_real != uid_other

    # 14-15: Availability, quantity limit, and multi-restaurant cart safety remain intact
    assert client.post("/api/cart/items", headers=real_h, json={"menu_item_id": ids["unavail_veg"], "quantity": 1}).status_code == 409
    assert client.post("/api/cart/items", headers=real_h, json={"menu_item_id": ids["jain_ok"], "quantity": 51}).status_code == 422
    assert client.post("/api/cart/items", headers=real_h, json={"menu_item_id": ids["jain_ok"], "quantity": 1}).status_code == 201
    multi = client.post("/api/cart/items", headers=real_h, json={"menu_item_id": ids["rest_b_jain"], "quantity": 1})
    assert multi.status_code == 201
    assert multi.json()["restaurant_count"] == 2
    # Mismatched restaurant_id ownership claim must still be rejected
    rest_a_id = db_session.get(MenuItem, ids["jain_ok"]).restaurant_id
    assert client.post(
        "/api/cart/items",
        headers=real_h,
        json={"menu_item_id": ids["rest_b_jain"], "restaurant_id": rest_a_id, "quantity": 1},
    ).status_code == 409


# ---------------------------------------------------------------------------
# Cart-update & existing-cart safety tests (16-22)
# ---------------------------------------------------------------------------


def test_cart_update_blocks_unsafe_items_while_allowing_remove_and_clear(
    client: TestClient,
    db_session: Session,
) -> None:
    ids = _seed_safety_test_menu(db_session)
    uid, headers = _mint_user(client, diet="veg", allergens=[])
    _, other_h = _mint_user(client, diet="nonveg")

    # Add non-Jain veg item while user is veg
    add_res = client.post(
        "/api/cart/items",
        headers=headers,
        json={"menu_item_id": ids["veg_plain"], "quantity": 1},
    )
    assert add_res.status_code == 201
    cart_item_id = add_res.json()["items"][0]["id"]

    # Safe update works
    assert client.patch(f"/api/cart/items/{cart_item_id}", headers=headers, json={"quantity": 2}).status_code == 200

    # User switches to Jain -> non-Jain veg item is now unsafe!
    assert client.patch("/api/users/me", headers=headers, json={"diet": "jain"}).status_code == 200

    # 16: Cannot increase quantity of unsafe item
    assert client.patch(f"/api/cart/items/{cart_item_id}", headers=headers, json={"quantity": 3}).status_code == 409
    # Cannot add another (even Jain-safe!) dish while cart contains unsafe item
    assert client.post("/api/cart/items", headers=headers, json={"menu_item_id": ids["jain_ok"], "quantity": 1}).status_code == 409
    # Existing cart item was NOT silently deleted
    assert len(client.get("/api/cart/me", headers=headers).json()["items"]) == 1

    # 18: Allergen exclusion change makes existing item ineligible for update
    assert client.patch("/api/users/me", headers=headers, json={"diet": "veg"}).status_code == 200
    assert client.post("/api/cart/items", headers=headers, json={"menu_item_id": ids["peanut_veg"], "quantity": 1}).status_code == 201
    peanut_ci_id = client.get("/api/cart/me", headers=headers).json()["items"][1]["id"]
    assert client.patch("/api/users/me", headers=headers, json={"allergens": ["peanut"]}).status_code == 200
    assert client.patch(f"/api/cart/items/{peanut_ci_id}", headers=headers, json={"quantity": 2}).status_code == 409

    # 19: Corrupted stored safety profile fails closed on cart mutation
    user_row = db_session.scalar(select(User).where(User.user_id == uid))
    assert user_row is not None
    user_row.allergens = "peanut"  # type: ignore[assignment]
    db_session.commit()
    assert client.patch(f"/api/cart/items/{cart_item_id}", headers=headers, json={"quantity": 4}).status_code == 400

    # 22: Cross-user cart item modification rejected
    assert client.patch(f"/api/cart/items/{cart_item_id}", headers=other_h, json={"quantity": 4}).status_code == 403

    # 20-21: Removal and clear remain available even when profile/cart has unsafe state
    del_resp = client.delete(f"/api/cart/items/{peanut_ci_id}", headers=headers)
    assert del_resp.status_code == 200
    assert len(del_resp.json()["items"]) == 1

    clear_resp = client.delete("/api/cart/me", headers=headers)
    assert clear_resp.status_code == 200
    assert clear_resp.json()["items"] == []


# ---------------------------------------------------------------------------
# Order preview safety tests (23-32)
# ---------------------------------------------------------------------------


def test_order_preview_enforces_safety_without_creating_preview_or_mutating_cart(
    client: TestClient,
    db_session: Session,
) -> None:
    ids = _seed_safety_test_menu(db_session)

    # Safe cart preview succeeds
    _, h_safe = _mint_user(client, diet="veg")
    client.post("/api/cart/items", headers=h_safe, json={"menu_item_id": ids["jain_ok"], "quantity": 1})
    ok_prev = client.post("/api/orders/preview", headers=h_safe, json={"delivery_address": "10 MG Road, Bengaluru"})
    assert ok_prev.status_code == 200

    # Profile changes after cart addition block preview without creating OrderPreview or clearing cart
    scenarios = [
        ("eggetarian", [], "egg_dish", {"diet": "veg"}, None),
        ("veg", [], "peanut_veg", {"allergens": ["peanut"]}, None),
        ("veg", [], "veg_plain", {"diet": "jain"}, None),
        ("veg", [], "veg_plain", {"allergens": ["sesame"]}, None),
        ("veg", [], "veg_plain", None, ("allergens_verified", False)),
    ]

    for idx, (init_diet, init_all, dish_key, profile_patch, menu_mut) in enumerate(scenarios):
        # Need peanut-allergic user for unverified check
        eff_all = ["peanut"] if menu_mut is not None else init_all
        # Add safe item first when checking unverified mutation
        uid, h = _mint_user(client, diet=init_diet, allergens=eff_all)
        add_key = "jain_ok" if menu_mut is not None else dish_key
        assert client.post("/api/cart/items", headers=h, json={"menu_item_id": ids[add_key], "quantity": 1}).status_code == 201

        if profile_patch:
            assert client.patch("/api/users/me", headers=h, json=profile_patch).status_code == 200
        if menu_mut:
            field, val = menu_mut
            item_row = db_session.get(MenuItem, ids[add_key])
            assert item_row is not None
            setattr(item_row, field, val)
            db_session.commit()

        before_previews = db_session.scalar(select(func.count(OrderPreview.id)).where(OrderPreview.user_id == uid))
        prev_fail = client.post(
            "/api/orders/preview",
            headers=h,
            json={"delivery_address": f"{20 + idx} Indiranagar, Bengaluru"},
        )
        assert prev_fail.status_code == 409, (idx, prev_fail.text)
        after_previews = db_session.scalar(select(func.count(OrderPreview.id)).where(OrderPreview.user_id == uid))
        assert after_previews == before_previews
        assert len(client.get("/api/cart/me", headers=h).json()["items"]) == 1

        if menu_mut:
            item_row = db_session.get(MenuItem, ids[add_key])
            assert item_row is not None
            setattr(item_row, menu_mut[0], True)
            db_session.commit()


# ---------------------------------------------------------------------------
# Final placement revalidation & atomic rollback tests (33-47)
# ---------------------------------------------------------------------------


def test_final_placement_revalidates_profile_and_menu_changes_and_rolls_back_claim(
    client: TestClient,
    db_session: Session,
) -> None:
    ids = _seed_safety_test_menu(db_session)

    # Profile becomes stricter between preview and placement -> rejected, confirmation_id NOT consumed!
    uid, h = _mint_user(client, diet="veg", allergens=[])
    assert client.post("/api/cart/items", headers=h, json={"menu_item_id": ids["veg_plain"], "quantity": 2}).status_code == 201
    prev = client.post("/api/orders/preview", headers=h, json={"delivery_address": "42 MG Road, Bengaluru"})
    assert prev.status_code == 200
    conf_id = prev.json()["confirmation_id"]

    # Switch profile to Jain after preview
    assert client.patch("/api/users/me", headers=h, json={"diet": "jain"}).status_code == 200
    fail_place = client.post("/api/orders", headers=h, json={"confirmation_id": conf_id})
    assert fail_place.status_code == 409

    # 38-41: Zero orders, zero order items, cart intact, confirmation_id NOT left marked used!
    assert db_session.scalar(select(func.count(Order.id)).where(Order.user_id == uid)) == 0
    assert db_session.scalar(select(func.count(OrderItem.id))) == 0
    assert len(client.get("/api/cart/me", headers=h).json()["items"]) == 1
    db_session.expire_all()
    p_row = db_session.scalar(select(OrderPreview).where(OrderPreview.confirmation_id == conf_id))
    assert p_row is not None
    assert p_row.used_at is None
    assert p_row.order_id is None

    # Also verify unsupported allergen added after preview blocks placement & rolls back claim
    assert client.patch("/api/users/me", headers=h, json={"diet": "veg", "allergens": ["sesame"]}).status_code == 200
    assert client.post("/api/orders", headers=h, json={"confirmation_id": conf_id}).status_code == 409
    db_session.expire_all()
    p_row = db_session.scalar(select(OrderPreview).where(OrderPreview.confirmation_id == conf_id))
    assert p_row is not None and p_row.used_at is None and p_row.order_id is None

    # Restoring compatible profile allows the unconsumed confirmation_id to place cleanly
    assert client.patch("/api/users/me", headers=h, json={"diet": "veg", "allergens": []}).status_code == 200
    ok_place = client.post("/api/orders", headers=h, json={"confirmation_id": conf_id})
    assert ok_place.status_code == 201
    assert ok_place.json()["total_amount"] == float(Decimal("180.25") * 2)

    # Duplicate confirmation prevention still enforced after success
    assert client.post("/api/orders", headers=h, json={"confirmation_id": conf_id}).status_code == 409


def test_menu_metadata_mutation_after_preview_blocks_placement_and_fails_closed_without_user(
    client: TestClient,
    db_session: Session,
) -> None:
    ids = _seed_safety_test_menu(db_session)
    uid, h = _mint_user(client, diet="veg", allergens=["peanut"])

    assert client.post("/api/cart/items", headers=h, json={"menu_item_id": ids["jain_ok"], "quantity": 1}).status_code == 201
    prev = client.post("/api/orders/preview", headers=h, json={"delivery_address": "88 Indiranagar, Bengaluru"})
    assert prev.status_code == 200
    conf_id = prev.json()["confirmation_id"]

    # Simulate menu allergen update adding peanut after preview was generated
    dish_row = db_session.get(MenuItem, ids["jain_ok"])
    assert dish_row is not None
    dish_row.allergens = ["peanut"]
    db_session.commit()

    fail_place = client.post("/api/orders", headers=h, json={"confirmation_id": conf_id})
    assert fail_place.status_code == 409
    assert db_session.scalar(select(func.count(Order.id)).where(Order.user_id == uid)) == 0
    assert len(client.get("/api/cart/me", headers=h).json()["items"]) == 1
    db_session.expire_all()
    p_row = db_session.scalar(select(OrderPreview).where(OrderPreview.confirmation_id == conf_id))
    assert p_row is not None and p_row.used_at is None and p_row.order_id is None

    # Direct service calls without a persisted User row MUST fail closed
    with pytest.raises(UnauthorizedError):
        cart_service.add_item_to_cart(
            db_session,
            AddCartItemRequest(menu_item_id=ids["jain_ok"], quantity=1),
            authenticated_user_id="nonexistent_user",
        )
    with pytest.raises(UnauthorizedError):
        order_service.preview_order(
            db_session,
            "nonexistent_user",
            OrderPreviewRequest(delivery_address="42 MG Road, Bengaluru"),
        )
    with pytest.raises(UnauthorizedError):
        order_service.create_order_from_preview(
            db_session,
            "nonexistent_user",
            CreateOrderRequest(confirmation_id="conf_dummy_123456"),
        )
