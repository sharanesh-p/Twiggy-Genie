"""Comprehensive tests for multi-restaurant cart, atomic checkout, high-value gate, and allergy isolation."""

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session

from app.database.migrations import apply_migrations
from app.database.session import Base
from app.models.entities import Checkout, MenuItem, Order, OrderStatus, Restaurant


def _mint_user(
    client: TestClient,
    *,
    diet: str = "nonveg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
) -> tuple[str, dict[str, str]]:
    tok = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": 5000},
    ).json()["token"]
    headers = {"Authorization": f"Bearer {tok}"}
    uid = client.get("/api/users/me", headers=headers).json()["user_id"]
    return uid, headers


def _seed_three_restaurants(db: Session) -> dict[str, int]:
    ra = Restaurant(
        dataset_id="R801",
        name="Spice Garden A",
        city="Bengaluru",
        cuisine="North Indian",
        cuisine_type="North Indian",
        description="North Indian dishes",
        location="Bengaluru",
        latitude=12.9716,
        longitude=77.5946,
        rating=4.6,
        is_open=True,
        is_available=True,
    )
    rb = Restaurant(
        dataset_id="R802",
        name="Royal Biryani B",
        city="Bengaluru",
        cuisine="Biryani",
        cuisine_type="Biryani",
        description="Hyderabadi biryani house",
        location="Bengaluru",
        latitude=12.975,
        longitude=77.6,
        rating=4.5,
        is_open=True,
        is_available=True,
    )
    rc = Restaurant(
        dataset_id="R803",
        name="Wok Express C",
        city="Bengaluru",
        cuisine="Chinese",
        cuisine_type="Chinese",
        description="Indo-Chinese noodles and rice",
        location="Bengaluru",
        latitude=12.968,
        longitude=77.59,
        rating=4.4,
        is_open=True,
        is_available=True,
    )
    db.add_all([ra, rb, rc])
    db.flush()

    a_paneer = MenuItem(
        restaurant_id=ra.id,
        name="Paneer Butter Masala",
        veg_type="veg",
        jain_friendly=False,
        allergens=["dairy"],
        allergens_verified=True,
        price=300.0,
        prep_minutes=15,
        is_vegetarian=True,
        is_available=True,
    )
    a_naan = MenuItem(
        restaurant_id=ra.id,
        name="Butter Naan",
        veg_type="veg",
        jain_friendly=False,
        allergens=["gluten", "dairy"],
        allergens_verified=True,
        price=60.0,
        prep_minutes=8,
        is_vegetarian=True,
        is_available=True,
    )
    a_high = MenuItem(
        restaurant_id=ra.id,
        name="Royal Feast A",
        veg_type="veg",
        jain_friendly=True,
        allergens=[],
        allergens_verified=True,
        price=1100.0,
        prep_minutes=20,
        is_vegetarian=True,
        is_available=True,
    )
    a_peanut = MenuItem(
        restaurant_id=ra.id,
        name="Peanut Salad A",
        veg_type="veg",
        jain_friendly=True,
        allergens=["peanut"],
        allergens_verified=True,
        price=120.0,
        prep_minutes=5,
        is_vegetarian=True,
        is_available=True,
    )
    b_biryani = MenuItem(
        restaurant_id=rb.id,
        name="Chicken Biryani",
        veg_type="nonveg",
        jain_friendly=False,
        allergens=[],
        allergens_verified=True,
        price=350.0,
        prep_minutes=22,
        is_vegetarian=False,
        is_available=True,
    )
    b_gulab = MenuItem(
        restaurant_id=rb.id,
        name="Gulab Jamun",
        veg_type="veg",
        jain_friendly=False,
        allergens=["dairy"],
        allergens_verified=True,
        price=90.0,
        prep_minutes=5,
        is_vegetarian=True,
        is_available=True,
    )
    b_high = MenuItem(
        restaurant_id=rb.id,
        name="Family Platter B",
        veg_type="veg",
        jain_friendly=True,
        allergens=[],
        allergens_verified=True,
        price=1100.0,
        prep_minutes=25,
        is_vegetarian=True,
        is_available=True,
    )
    b_peanut = MenuItem(
        restaurant_id=rb.id,
        name="Peanut Chutney B",
        veg_type="veg",
        jain_friendly=True,
        allergens=["peanut"],
        allergens_verified=True,
        price=80.0,
        prep_minutes=5,
        is_vegetarian=True,
        is_available=True,
    )
    c_rice = MenuItem(
        restaurant_id=rc.id,
        name="Veg Fried Rice",
        veg_type="veg",
        jain_friendly=False,
        allergens=["soy"],
        allergens_verified=True,
        price=220.0,
        prep_minutes=12,
        is_vegetarian=True,
        is_available=True,
    )
    db.add_all([a_paneer, a_naan, a_high, a_peanut, b_biryani, b_gulab, b_high, b_peanut, c_rice])
    db.commit()
    return {
        "ra": ra.id,
        "rb": rb.id,
        "rc": rc.id,
        "a_paneer": a_paneer.id,
        "a_naan": a_naan.id,
        "a_high": a_high.id,
        "a_peanut": a_peanut.id,
        "b_biryani": b_biryani.id,
        "b_gulab": b_gulab.id,
        "b_high": b_high.id,
        "b_peanut": b_peanut.id,
        "c_rice": c_rice.id,
    }


def test_three_restaurant_cart_grouping_updates_and_group_removal(
    client: TestClient,
    db_session: Session,
) -> None:
    ids = _seed_three_restaurants(db_session)
    _uid, h = _mint_user(client)

    # Add items from A, B, and C without clearing existing items
    assert client.post("/api/cart/items", headers=h, json={"menu_item_id": ids["a_paneer"], "restaurant_id": ids["ra"], "quantity": 1}).status_code == 201
    assert client.post("/api/cart/items", headers=h, json={"menu_item_id": ids["a_naan"], "restaurant_id": ids["ra"], "quantity": 2}).status_code == 201
    assert client.post("/api/cart/items", headers=h, json={"menu_item_id": ids["b_biryani"], "restaurant_id": ids["rb"], "quantity": 1}).status_code == 201
    assert client.post("/api/cart/items", headers=h, json={"menu_item_id": ids["b_gulab"], "restaurant_id": ids["rb"], "quantity": 2}).status_code == 201
    r_c = client.post("/api/cart/items", headers=h, json={"menu_item_id": ids["c_rice"], "restaurant_id": ids["rc"], "quantity": 1})
    assert r_c.status_code == 201

    # Mismatched restaurant_id ownership rejected
    assert client.post("/api/cart/items", headers=h, json={"menu_item_id": ids["c_rice"], "restaurant_id": ids["ra"], "quantity": 1}).status_code == 409

    cart = r_c.json()
    assert cart["is_multi_restaurant"] is True
    assert cart["restaurant_count"] == 3
    assert cart["restaurant_id"] is None
    assert cart["item_count"] == 7
    # A: 300 + 2*60 = 420, B: 350 + 2*90 = 530, C: 220 => total = 1170
    assert cart["total_amount"] == 1170.0
    groups_by_id = {g["restaurant_id"]: g for g in cart["restaurant_groups"]}
    assert groups_by_id[ids["ra"]]["subtotal_amount"] == 420.0
    assert groups_by_id[ids["rb"]]["subtotal_amount"] == 530.0
    assert groups_by_id[ids["rc"]]["subtotal_amount"] == 220.0

    # Update naan qty 2 -> 3 without touching B or C
    naan_ci = next(i["id"] for i in cart["items"] if i["menu_item_id"] == ids["a_naan"])
    upd = client.patch(f"/api/cart/items/{naan_ci}", headers=h, json={"quantity": 3}).json()
    assert upd["total_amount"] == 1230.0

    # Remove single item from B without touching A or C
    gulab_ci = next(i["id"] for i in upd["items"] if i["menu_item_id"] == ids["b_gulab"])
    after_del = client.delete(f"/api/cart/items/{gulab_ci}", headers=h).json()
    assert after_del["restaurant_count"] == 3
    assert after_del["total_amount"] == 1050.0  # 480 + 350 + 220

    # Remove entire restaurant A group -> B and C remain
    after_grp = client.delete(f"/api/cart/restaurants/{ids['ra']}", headers=h)
    assert after_grp.status_code == 200
    g2 = after_grp.json()
    assert g2["restaurant_count"] == 2
    assert g2["total_amount"] == 570.0

    # Remove restaurant B group -> only C remains, restaurant_id collapses back to C
    after_grp_2 = client.delete(f"/api/cart/restaurants/{ids['rb']}", headers=h).json()
    assert after_grp_2["restaurant_count"] == 1
    assert after_grp_2["is_multi_restaurant"] is False
    assert after_grp_2["restaurant_id"] == ids["rc"]
    assert after_grp_2["total_amount"] == 220.0

    # Removing missing restaurant group returns 404
    assert client.delete(f"/api/cart/restaurants/{ids['ra']}", headers=h).status_code == 404


def test_atomic_multi_restaurant_checkout_replay_and_independent_cancel(
    client: TestClient,
    db_session: Session,
) -> None:
    ids = _seed_three_restaurants(db_session)
    _uid_a, h_a = _mint_user(client)
    _uid_b, h_b = _mint_user(client)

    client.post("/api/cart/items", headers=h_a, json={"menu_item_id": ids["a_paneer"], "quantity": 1})
    client.post("/api/cart/items", headers=h_a, json={"menu_item_id": ids["b_biryani"], "quantity": 1})
    client.post("/api/cart/items", headers=h_a, json={"menu_item_id": ids["c_rice"], "quantity": 1})

    prev_resp = client.post(
        "/api/orders/preview",
        headers=h_a,
        json={"delivery_address": "12 MG Road, Bengaluru"},
    )
    assert prev_resp.status_code == 200
    prev = prev_resp.json()
    assert prev["is_multi_restaurant"] is True
    assert prev["restaurant_count"] == 3
    assert len(prev["restaurant_groups"]) == 3
    assert prev["total_amount"] == 870.0  # 300 + 350 + 220

    # Atomic failure: close Restaurant B after preview -> ZERO orders created, cart untouched
    rest_b = db_session.get(Restaurant, ids["rb"])
    assert rest_b is not None
    rest_b.is_open = False
    db_session.commit()

    fail_place = client.post(
        "/api/orders",
        headers=h_a,
        json={"confirmation_id": prev["confirmation_id"]},
    )
    assert fail_place.status_code == 409
    assert db_session.scalars(select(Order)).all() == []
    assert db_session.scalars(select(Checkout)).all() == []
    assert client.get("/api/cart/me", headers=h_a).json()["item_count"] == 3

    # Re-open Restaurant B, re-preview, and place atomically
    rest_b.is_open = True
    db_session.commit()
    prev2 = client.post(
        "/api/orders/preview",
        headers=h_a,
        json={"delivery_address": "12 MG Road, Bengaluru"},
    ).json()
    placed_resp = client.post(
        "/api/orders",
        headers=h_a,
        json={"confirmation_id": prev2["confirmation_id"]},
    )
    assert placed_resp.status_code == 201
    placed = placed_resp.json()
    assert placed["checkout_ref"].startswith("chk_")
    assert len(placed["created_orders"]) == 3
    assert sum(o["total_amount"] for o in placed["created_orders"]) == 870.0
    assert client.get("/api/cart/me", headers=h_a).json()["item_count"] == 0

    # Replay with same confirmation_id rejected
    assert client.post("/api/orders", headers=h_a, json={"confirmation_id": prev2["confirmation_id"]}).status_code == 409

    # Checkout lookup owner-only
    checkout_ref = placed["checkout_ref"]
    assert client.get(f"/api/orders/checkouts/{checkout_ref}", headers=h_b).status_code == 403
    chk = client.get(f"/api/orders/checkouts/{checkout_ref}", headers=h_a)
    assert chk.status_code == 200
    assert len(chk.json()["orders"]) == 3
    assert chk.json()["total_amount"] == 870.0

    # Cancelling Restaurant A's order must NOT cancel B or C
    ord_ids = [o["id"] for o in placed["created_orders"]]
    cancel_a = client.post(f"/api/orders/{ord_ids[0]}/cancel", headers=h_a)
    assert cancel_a.status_code == 200
    assert cancel_a.json()["order_status"] == OrderStatus.CANCELLED.value
    assert client.get(f"/api/orders/{ord_ids[1]}", headers=h_a).json()["order_status"] == OrderStatus.PLACED.value
    assert client.get(f"/api/orders/{ord_ids[2]}", headers=h_a).json()["order_status"] == OrderStatus.PLACED.value


def test_high_value_aggregate_gate_cannot_be_bypassed_by_splitting_restaurants(
    client: TestClient,
    db_session: Session,
) -> None:
    """Two restaurants at ₹1,100 each (aggregate ₹2,200) MUST require 2-step high-value confirmation."""
    ids = _seed_three_restaurants(db_session)
    _uid, h = _mint_user(client)

    client.post("/api/cart/items", headers=h, json={"menu_item_id": ids["a_high"], "quantity": 1})
    client.post("/api/cart/items", headers=h, json={"menu_item_id": ids["b_high"], "quantity": 1})

    prev = client.post(
        "/api/orders/preview",
        headers=h,
        json={"delivery_address": "12 MG Road, Bengaluru"},
    ).json()
    assert prev["total_amount"] == 2200.0
    assert prev["high_value_confirmation_required"] is True
    assert prev["high_value_confirmed"] is False

    # Placement without step-1 high-value confirmation token MUST fail
    blocked = client.post("/api/orders", headers=h, json={"confirmation_id": prev["confirmation_id"]})
    assert blocked.status_code == 409
    assert db_session.scalars(select(Order)).all() == []

    # Step 1 confirm -> Step 2 place succeeds atomically with 2 child orders
    hv = client.post(f"/api/orders/preview/{prev['confirmation_id']}/confirm-high-value", headers=h)
    assert hv.status_code == 200
    hv_tok = hv.json()["high_value_confirmation_token"]
    ok = client.post(
        "/api/orders",
        headers=h,
        json={"confirmation_id": prev["confirmation_id"], "high_value_confirmation_token": hv_tok},
    )
    assert ok.status_code == 201
    assert len(ok.json()["created_orders"]) == 2


def test_allergy_acknowledgement_isolated_across_multiple_restaurants(
    client: TestClient,
    db_session: Session,
) -> None:
    """Allergy ack for Restaurant A must NOT authorize Restaurant B, and adding B invalidates A's preview ack."""
    ids = _seed_three_restaurants(db_session)
    _uid, h = _mint_user(client, diet="veg", allergens=["peanut"])

    w_a = client.post("/api/cart/items", headers=h, json={"menu_item_id": ids["a_peanut"], "quantity": 1})
    assert w_a.status_code == 409
    tok_a = w_a.json()["acknowledgement_token"]
    assert client.post(f"/api/cart/allergy-acknowledgements/{tok_a}/confirm", headers=h).status_code == 200
    assert client.post(
        "/api/cart/items",
        headers=h,
        json={"menu_item_id": ids["a_peanut"], "quantity": 1, "allergy_acknowledgement_token": tok_a},
    ).status_code == 201

    # Reusing Restaurant A token for Restaurant B peanut dish MUST fail
    cross_rest = client.post(
        "/api/cart/items",
        headers=h,
        json={"menu_item_id": ids["b_peanut"], "quantity": 1, "allergy_acknowledgement_token": tok_a},
    )
    assert cross_rest.status_code == 409

    # Adding a safe dish from Restaurant C changes the cart fingerprint -> checkout requires fresh ack for A
    assert client.post("/api/cart/items", headers=h, json={"menu_item_id": ids["c_rice"], "quantity": 1}).status_code == 201
    prev_blocked = client.post(
        "/api/orders/preview",
        headers=h,
        json={"delivery_address": "12 MG Road, Bengaluru"},
    )
    assert prev_blocked.status_code == 409
    assert prev_blocked.json()["requires_allergy_acknowledgement"] is True
    assert prev_blocked.json()["menu_item_id"] == ids["a_peanut"]


def test_migration_010_idempotent_on_sqlite() -> None:
    eng = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=eng)
    applied = apply_migrations(eng)
    assert "010_multi_restaurant_checkouts" in applied
    assert apply_migrations(eng) == []
    assert "checkouts" in set(inspect(eng).get_table_names())
    order_cols = {c["name"] for c in inspect(eng).get_columns("orders")}
    assert "checkout_id" in order_cols
    with eng.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM checkouts")).scalar() == 0
    eng.dispose()
