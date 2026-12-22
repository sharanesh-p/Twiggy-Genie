"""Tests for order creation, item/price snapshots, cart clearing, and order history."""

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import MenuItem, Restaurant


def test_create_order_snapshots_clears_cart_and_lists_history(
    client: TestClient,
    db_session: Session,
) -> None:
    user_id = "session-order-1"
    restaurants = client.get("/api/restaurants").json()
    dosa_darbar = next(r for r in restaurants if r["name"] == "Dosa Darbar")
    menu = client.get(f"/api/restaurants/{dosa_darbar['id']}/menu").json()
    item_a = next(i for i in menu if i["is_available"])
    item_b = [i for i in menu if i["is_available"] and i["id"] != item_a["id"]][0]

    client.post(
        "/api/cart/items",
        json={"user_id": user_id, "menu_item_id": item_a["id"], "quantity": 2},
    )
    client.post(
        "/api/cart/items",
        json={"user_id": user_id, "menu_item_id": item_b["id"], "quantity": 1},
    )

    expected_total = round(item_a["price"] * 2 + item_b["price"], 2)

    # Attempt to pass a forged total_amount; backend must ignore extra fields and compute total
    order_resp = client.post(
        "/api/orders",
        json={
            "user_id": user_id,
            "delivery_address": "42 MG Road, Indiranagar, Bengaluru",
            "total_amount": 1.0,
        },
    )
    assert order_resp.status_code == 201
    order = order_resp.json()
    assert order["order_status"] == "PLACED"
    assert order["total_amount"] == expected_total
    assert len(order["items"]) == 2
    assert order["items"][0]["item_name"] == item_a["name"]
    assert order["items"][0]["unit_price"] == item_a["price"]

    # Cart must be cleared after order placement
    cart_after = client.get(f"/api/cart/{user_id}").json()
    assert cart_after["items"] == []
    assert cart_after["restaurant_id"] is None
    assert cart_after["total_amount"] == 0.0

    # Mutate menu item price/name in DB to confirm order preserves historical snapshot
    db_item = db_session.scalar(select(MenuItem).where(MenuItem.id == item_a["id"]))
    assert db_item is not None
    db_item.name = "Renamed Dosa"
    db_item.price = 999.0
    db_session.commit()

    order_detail = client.get(
        f"/api/orders/{order['id']}",
        params={"user_id": user_id},
    ).json()
    assert order_detail["items"][0]["item_name"] == item_a["name"]
    assert order_detail["items"][0]["unit_price"] == item_a["price"]
    assert order_detail["total_amount"] == expected_total

    # Order history endpoint
    history_resp = client.get(f"/api/orders/user/{user_id}")
    assert history_resp.status_code == 200
    history = history_resp.json()
    assert len(history) == 1
    assert history[0]["id"] == order["id"]


def test_order_retrieval_requires_ownership_and_handles_missing(client: TestClient) -> None:
    restaurants = client.get("/api/restaurants").json()
    dosa_darbar = next(r for r in restaurants if r["name"] == "Dosa Darbar")
    menu = client.get(f"/api/restaurants/{dosa_darbar['id']}/menu").json()
    avail_item = next(i for i in menu if i["is_available"])

    owner_id = "order-owner-1"
    client.post(
        "/api/cart/items",
        json={"user_id": owner_id, "menu_item_id": avail_item["id"], "quantity": 1},
    )
    order = client.post(
        "/api/orders",
        json={"user_id": owner_id, "delivery_address": "15 Jayanagar 4th Block, Bengaluru"},
    ).json()

    # Missing user_id query parameter must be rejected
    missing_user_resp = client.get(f"/api/orders/{order['id']}")
    assert missing_user_resp.status_code == 422

    # Another user must receive HTTP 403 Forbidden
    forbidden_resp = client.get(
        f"/api/orders/{order['id']}",
        params={"user_id": "other-user"},
    )
    assert forbidden_resp.status_code == 403

    # Non-existent order must receive HTTP 404 Not Found
    not_found_resp = client.get(
        "/api/orders/99999",
        params={"user_id": owner_id},
    )
    assert not_found_resp.status_code == 404


def test_order_validation_empty_cart_and_unavailable_restaurant(
    client: TestClient,
    db_session: Session,
) -> None:
    # Empty cart cannot place order
    empty_order_resp = client.post(
        "/api/orders",
        json={"user_id": "empty-user", "delivery_address": "100 Church Street, Bengaluru"},
    )
    assert empty_order_resp.status_code == 400

    # Add item from open restaurant, then mark restaurant unavailable before checkout
    restaurants = client.get("/api/restaurants").json()
    bella = next(r for r in restaurants if r["name"] == "Bella Napoli Pizzeria")
    menu = client.get(f"/api/restaurants/{bella['id']}/menu").json()
    avail_item = next(i for i in menu if i["is_available"])

    user_id = "closing-test-user"
    client.post(
        "/api/cart/items",
        json={"user_id": user_id, "menu_item_id": avail_item["id"], "quantity": 1},
    )

    db_rest = db_session.scalar(select(Restaurant).where(Restaurant.id == bella["id"]))
    assert db_rest is not None
    db_rest.is_available = False
    db_session.commit()

    failed_order = client.post(
        "/api/orders",
        json={"user_id": user_id, "delivery_address": "12 HSR Sector 2, Bengaluru"},
    )
    assert failed_order.status_code == 409

    # Cart must NOT be cleared if order creation fails
    cart_still_present = client.get(f"/api/cart/{user_id}").json()
    assert len(cart_still_present["items"]) == 1
