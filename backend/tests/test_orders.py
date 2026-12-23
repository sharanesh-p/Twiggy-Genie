"""Tests for authenticated order preview-confirm placement, snapshots, cart clearing, and ownership."""

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import MenuItem, Restaurant


def _auth_headers(client: TestClient, email: str) -> tuple[str, dict[str, str]]:
    resp = client.post(
        "/api/auth/register",
        json={"email": email, "password": "StrongPassword!123", "city": "Bengaluru", "diet": "veg"},
    )
    assert resp.status_code == 201
    body = resp.json()
    return body["user"]["user_id"], {"Authorization": f"Bearer {body['access_token']}"}


def test_create_order_snapshots_clears_cart_and_lists_history(
    client: TestClient,
    db_session: Session,
) -> None:
    user_id, headers = _auth_headers(client, "order-snap@example.com")
    restaurants = client.get("/api/restaurants").json()
    dosa_darbar = next(r for r in restaurants if r["name"] == "Dosa Darbar")
    menu = client.get(f"/api/restaurants/{dosa_darbar['id']}/menu").json()
    item_a = next(i for i in menu if i["is_available"])
    item_b = [i for i in menu if i["is_available"] and i["id"] != item_a["id"]][0]

    client.post(
        "/api/cart/items",
        headers=headers,
        json={"menu_item_id": item_a["id"], "quantity": 2},
    )
    client.post(
        "/api/cart/items",
        headers=headers,
        json={"menu_item_id": item_b["id"], "quantity": 1},
    )

    expected_total = round(item_a["price"] * 2 + item_b["price"], 2)

    # Preview order first to get single-use confirmation_id
    preview_resp = client.post(
        "/api/orders/preview",
        headers=headers,
        json={"delivery_address": "42 MG Road, Indiranagar, Bengaluru"},
    )
    assert preview_resp.status_code == 200
    preview = preview_resp.json()
    assert preview["total_amount"] == expected_total
    conf_id = preview["confirmation_id"]

    # Attempt to pass a forged total_amount; backend must ignore extra fields and compute total
    order_resp = client.post(
        "/api/orders",
        headers=headers,
        json={
            "confirmation_id": conf_id,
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
    assert order["status_history"][0]["status"] == "PLACED"

    # Cart must be cleared after order placement
    cart_after = client.get("/api/cart/me", headers=headers).json()
    assert cart_after["items"] == []
    assert cart_after["restaurant_id"] is None
    assert cart_after["total_amount"] == 0.0

    # Mutate menu item price/name in DB to confirm order preserves historical snapshot
    db_item = db_session.scalar(select(MenuItem).where(MenuItem.id == item_a["id"]))
    assert db_item is not None
    db_item.name = "Renamed Dosa"
    db_item.price = 999.0
    db_session.commit()

    order_detail = client.get(f"/api/orders/{order['id']}", headers=headers).json()
    assert order_detail["items"][0]["item_name"] == item_a["name"]
    assert order_detail["items"][0]["unit_price"] == item_a["price"]
    assert order_detail["total_amount"] == expected_total

    # Order history endpoints
    history_resp = client.get("/api/orders/me", headers=headers)
    assert history_resp.status_code == 200
    assert len(history_resp.json()) == 1
    assert history_resp.json()[0]["id"] == order["id"]

    legacy_history = client.get(f"/api/orders/user/{user_id}", headers=headers)
    assert legacy_history.status_code == 200
    assert len(legacy_history.json()) == 1


def test_order_retrieval_requires_ownership_and_handles_missing(client: TestClient) -> None:
    owner_id, owner_headers = _auth_headers(client, "order-own@example.com")
    _, other_headers = _auth_headers(client, "order-oth@example.com")

    restaurants = client.get("/api/restaurants").json()
    dosa_darbar = next(r for r in restaurants if r["name"] == "Dosa Darbar")
    menu = client.get(f"/api/restaurants/{dosa_darbar['id']}/menu").json()
    avail_item = next(i for i in menu if i["is_available"])

    client.post(
        "/api/cart/items",
        headers=owner_headers,
        json={"menu_item_id": avail_item["id"], "quantity": 1},
    )
    preview = client.post(
        "/api/orders/preview",
        headers=owner_headers,
        json={"delivery_address": "15 Jayanagar 4th Block, Bengaluru"},
    ).json()
    order = client.post(
        "/api/orders",
        headers=owner_headers,
        json={"confirmation_id": preview["confirmation_id"]},
    ).json()

    # Unauthenticated retrieval must receive 401
    assert client.get(f"/api/orders/{order['id']}").status_code == 401

    # Another authenticated user must receive HTTP 403 Forbidden
    assert client.get(f"/api/orders/{order['id']}", headers=other_headers).status_code == 403
    assert client.get(f"/api/orders/user/{owner_id}", headers=other_headers).status_code == 403

    # Non-existent order must receive HTTP 404 Not Found
    assert client.get("/api/orders/99999", headers=owner_headers).status_code == 404


def test_order_validation_empty_cart_and_unavailable_restaurant(
    client: TestClient,
    db_session: Session,
) -> None:
    _, empty_headers = _auth_headers(client, "order-empty@example.com")
    # Empty cart cannot preview order
    empty_preview = client.post(
        "/api/orders/preview",
        headers=empty_headers,
        json={"delivery_address": "100 Church Street, Bengaluru"},
    )
    assert empty_preview.status_code == 400

    # Add item from open restaurant, preview, then mark restaurant closed before final placement
    restaurants = client.get("/api/restaurants").json()
    bella = next(r for r in restaurants if r["name"] == "Bella Napoli Pizzeria")
    menu = client.get(f"/api/restaurants/{bella['id']}/menu").json()
    avail_item = next(i for i in menu if i["is_available"])

    _, headers = _auth_headers(client, "order-closing@example.com")
    client.post(
        "/api/cart/items",
        headers=headers,
        json={"menu_item_id": avail_item["id"], "quantity": 1},
    )
    preview = client.post(
        "/api/orders/preview",
        headers=headers,
        json={"delivery_address": "12 HSR Sector 2, Bengaluru"},
    ).json()

    db_rest = db_session.scalar(select(Restaurant).where(Restaurant.id == bella["id"]))
    assert db_rest is not None
    db_rest.is_open = False
    db_rest.is_available = False
    db_session.commit()

    failed_order = client.post(
        "/api/orders",
        headers=headers,
        json={"confirmation_id": preview["confirmation_id"]},
    )
    assert failed_order.status_code == 409

    # Cart must NOT be cleared if order creation fails
    cart_still_present = client.get("/api/cart/me", headers=headers).json()
    assert len(cart_still_present["items"]) == 1
