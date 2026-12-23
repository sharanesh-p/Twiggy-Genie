"""Tests for food search relevance, dietary filtering, and availability sorting."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.entities import MenuItem, Restaurant


def test_food_search_relevance_noodles_vs_rice_momos_and_veg_pizza(
    client: TestClient,
) -> None:
    # 1. "fried noodles" -> Veg Hakka Noodles only, NOT Burnt Garlic Fried Rice
    noodles_resp = client.get("/api/restaurants/food-search", params={"query": "fried noodles"})
    assert noodles_resp.status_code == 200
    noodles_data = noodles_resp.json()
    noodle_names = [r["item"]["name"] for r in noodles_data["results"]]
    assert "Veg Hakka Noodles" in noodle_names
    assert "Burnt Garlic Fried Rice" not in noodle_names

    # 2. "fried rice" -> Burnt Garlic Fried Rice, NOT Veg Hakka Noodles
    rice_resp = client.get("/api/restaurants/food-search", params={"query": "fried rice"})
    assert rice_resp.status_code == 200
    rice_names = [r["item"]["name"] for r in rice_resp.json()["results"]]
    assert rice_names == ["Burnt Garlic Fried Rice"]

    # 3. "chicken momos" -> Chicken Steamed Momos only
    momo_resp = client.get("/api/restaurants/food-search", params={"query": "chicken momos"})
    assert momo_resp.status_code == 200
    momo_names = [r["item"]["name"] for r in momo_resp.json()["results"]]
    assert momo_names == ["Chicken Steamed Momos"]

    # 4. "vegetarian pizza" -> only veg pizzas, excludes Peri Peri Chicken Pizza
    pizza_resp = client.get("/api/restaurants/food-search", params={"query": "vegetarian pizza"})
    assert pizza_resp.status_code == 200
    pizza_results = pizza_resp.json()["results"]
    pizza_names = [r["item"]["name"] for r in pizza_results]
    assert "Margherita Classica" in pizza_names
    assert "Truffle Mushroom Pizza" in pizza_names
    assert "Peri Peri Chicken Pizza" not in pizza_names
    assert all(r["item"]["is_vegetarian"] is True for r in pizza_results)

    # 5. Spelling variation ("veg hakka noodels") still finds Veg Hakka Noodles
    typo_resp = client.get("/api/restaurants/food-search", params={"query": "veg hakka noodels"})
    assert typo_resp.status_code == 200
    assert [r["item"]["name"] for r in typo_resp.json()["results"]] == ["Veg Hakka Noodles"]

    # 6. Non-existent dish returns 0 results without unrelated recommendations
    missing_resp = client.get("/api/restaurants/food-search", params={"query": "sushi"})
    assert missing_resp.status_code == 200
    assert missing_resp.json()["count"] == 0
    assert missing_resp.json()["results"] == []


def test_food_search_sorts_available_restaurants_and_in_stock_items_first(
    client: TestClient,
    db_session: Session,
) -> None:
    # Add an unavailable restaurant offering "Classic Hakka Noodles" and an out-of-stock noodle item
    # at an available restaurant so sorting can be verified deterministically.
    closed_rest = Restaurant(
        name="Midnight Noodle House",
        description="Late night noodle bar.",
        cuisine_type="Pan-Asian",
        location="MG Road, Bengaluru",
        rating=4.9,  # Higher rating, but restaurant is closed!
        delivery_time=20,
        is_available=False,
    )
    db_session.add(closed_rest)
    db_session.flush()
    db_session.add(
        MenuItem(
            restaurant_id=closed_rest.id,
            name="Classic Hakka Noodles",
            description="Stir-fried hakka noodles.",
            category="Noodles",
            price=210.0,
            is_vegetarian=True,
            is_available=True,
        )
    )

    open_rest = db_session.query(Restaurant).filter_by(name="Wok & Dragon").one()
    db_session.add(
        MenuItem(
            restaurant_id=open_rest.id,
            name="Schezwan Hakka Noodles",
            description="Spicy stir-fried noodles.",
            category="Noodles",
            price=245.0,
            is_vegetarian=True,
            is_available=False,  # Out of stock at an open restaurant!
        )
    )
    db_session.commit()

    resp = client.get("/api/restaurants/food-search", params={"query": "hakka noodles"})
    assert resp.status_code == 200
    results = resp.json()["results"]
    assert len(results) == 3

    # Order must be:
    # 1) Open restaurant + in-stock item (Veg Hakka Noodles @ Wok & Dragon)
    # 2) Open restaurant + out-of-stock item (Schezwan Hakka Noodles @ Wok & Dragon)
    # 3) Closed restaurant (Classic Hakka Noodles @ Midnight Noodle House)
    assert results[0]["item"]["name"] == "Veg Hakka Noodles"
    assert results[0]["restaurant"]["is_available"] is True
    assert results[0]["item"]["is_available"] is True

    assert results[1]["item"]["name"] == "Schezwan Hakka Noodles"
    assert results[1]["restaurant"]["is_available"] is True
    assert results[1]["item"]["is_available"] is False

    assert results[2]["item"]["name"] == "Classic Hakka Noodles"
    assert results[2]["restaurant"]["is_available"] is False

    # General restaurant listing also puts available restaurants before unavailable ones
    all_rests = client.get("/api/restaurants").json()
    avail_flags = [r["is_available"] for r in all_rests]
    assert avail_flags == sorted(avail_flags, reverse=True)


def test_food_search_extended_filters_exclude_egg_from_strict_veg(
    client: TestClient,
    db_session: Session,
) -> None:
    open_rest = db_session.query(Restaurant).filter_by(name="Wok & Dragon").one()
    db_session.add(
        MenuItem(
            restaurant_id=open_rest.id,
            name="Egg Hakka Noodles",
            description="Stir-fried egg noodles.",
            category="Noodles",
            veg_type="egg",
            is_vegetarian=False,
            price=230.0,
            prep_minutes=14,
            is_available=True,
        )
    )
    db_session.commit()

    # Strict vegetarian MUST exclude egg noodles
    veg_resp = client.get(
        "/api/restaurants/food-search",
        params={"query": "hakka noodles", "is_vegetarian": True, "max_price": 260},
    )
    assert veg_resp.status_code == 200
    veg_items = [r["item"] for r in veg_resp.json()["results"]]
    assert len(veg_items) >= 1
    assert all(i["veg_type"] == "veg" and i["price"] <= 260 for i in veg_items)

    # Eggetarian/egg filter returns ONLY Egg Hakka Noodles
    egg_resp = client.get(
        "/api/restaurants/food-search",
        params={"query": "hakka noodles", "veg_type": "eggetarian"},
    )
    assert egg_resp.status_code == 200
    assert [r["item"]["name"] for r in egg_resp.json()["results"]] == ["Egg Hakka Noodles"]
