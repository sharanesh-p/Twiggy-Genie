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


def test_order_preview_partial_and_out_of_range_coordinates_rejected(client: TestClient) -> None:
    _, headers = _auth_headers(client, "order-coords@example.com")
    restaurants = client.get("/api/restaurants").json()
    rest = next(r for r in restaurants if r["name"] == "Dosa Darbar")
    menu = client.get(f"/api/restaurants/{rest['id']}/menu").json()
    item = next(i for i in menu if i["is_available"])
    client.post("/api/cart/items", headers=headers, json={"menu_item_id": item["id"], "quantity": 1})

    assert (
        client.post(
            "/api/orders/preview",
            headers=headers,
            json={"delivery_address": "12 MG Road, Bengaluru", "origin_lat": 12.97},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/orders/preview",
            headers=headers,
            json={"delivery_address": "12 MG Road, Bengaluru", "origin_lng": 77.59},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/orders/preview",
            headers=headers,
            json={"delivery_address": "12 MG Road, Bengaluru", "origin_lat": 95.0, "origin_lng": 77.59},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/orders/preview",
            headers=headers,
            json={"delivery_address": "12 MG Road, Bengaluru", "origin_lat": 12.97, "origin_lng": 190.0},
        ).status_code
        == 422
    )


def test_high_value_order_threshold_boundaries_and_server_side_enforcement(
    client: TestClient,
    db_session: Session,
) -> None:
    from app.models.entities import OrderPreview

    _, owner_headers = _auth_headers(client, "order-hv@example.com")
    _, other_headers = _auth_headers(client, "order-hv-other@example.com")

    restaurants = client.get("/api/restaurants").json()
    rest = next(r for r in restaurants if r["name"] == "Dosa Darbar")
    menu = client.get(f"/api/restaurants/{rest['id']}/menu").json()
    item = next(i for i in menu if i["is_available"])
    db_item = db_session.scalar(select(MenuItem).where(MenuItem.id == item["id"]))
    assert db_item is not None

    # Boundary 1: ₹1,999.00 -> single confirmation suffices
    db_item.price = 1999.00
    db_session.commit()
    client.post("/api/cart/items", headers=owner_headers, json={"menu_item_id": item["id"], "quantity": 1})
    p_1999 = client.post(
        "/api/orders/preview",
        headers=owner_headers,
        json={"delivery_address": "12 Indiranagar, Bengaluru"},
    ).json()
    assert p_1999["high_value_confirmation_required"] is False
    o_1999 = client.post("/api/orders", headers=owner_headers, json={"confirmation_id": p_1999["confirmation_id"]})
    assert o_1999.status_code == 201
    assert o_1999.json()["total_amount"] == 1999.00

    # Boundary 2: ₹2,000.00 exactly -> single confirmation suffices (> ₹2,000 triggers 2-step)
    db_item.price = 2000.00
    db_session.commit()
    client.post("/api/cart/items", headers=owner_headers, json={"menu_item_id": item["id"], "quantity": 1})
    p_2000 = client.post(
        "/api/orders/preview",
        headers=owner_headers,
        json={"delivery_address": "12 Indiranagar, Bengaluru"},
    ).json()
    assert p_2000["high_value_confirmation_required"] is False
    o_2000 = client.post("/api/orders", headers=owner_headers, json={"confirmation_id": p_2000["confirmation_id"]})
    assert o_2000.status_code == 201
    assert o_2000.json()["total_amount"] == 2000.00

    # Boundary 3: ₹2,001.00 -> MUST enforce server-side second explicit confirmation
    db_item.price = 2001.00
    db_session.commit()
    client.post("/api/cart/items", headers=owner_headers, json={"menu_item_id": item["id"], "quantity": 1})
    p_2001 = client.post(
        "/api/orders/preview",
        headers=owner_headers,
        json={"delivery_address": "12 Indiranagar, Bengaluru"},
    ).json()
    assert p_2001["high_value_confirmation_required"] is True
    assert p_2001["high_value_confirmed"] is False
    assert p_2001["high_value_confirmation_token"] is None
    conf_id = p_2001["confirmation_id"]

    # Direct bypass without step 1 fails 409 and preserves preview unused + cart intact
    bypass = client.post("/api/orders", headers=owner_headers, json={"confirmation_id": conf_id})
    assert bypass.status_code == 409
    assert "above ₹2,000" in bypass.json()["detail"]
    prev_row = db_session.scalar(select(OrderPreview).where(OrderPreview.confirmation_id == conf_id))
    assert prev_row is not None and prev_row.used_at is None and prev_row.order_id is None
    assert client.get("/api/cart/me", headers=owner_headers).json()["item_count"] == 1

    # Another user cannot record step-1 high-value confirmation
    assert (
        client.post(f"/api/orders/preview/{conf_id}/confirm-high-value", headers=other_headers).status_code
        == 403
    )

    # Step 1 confirmation by owner issues bound token
    hv_resp = client.post(f"/api/orders/preview/{conf_id}/confirm-high-value", headers=owner_headers)
    assert hv_resp.status_code == 200
    hv_body = hv_resp.json()
    assert hv_body["high_value_confirmed"] is True
    hv_token = hv_body["high_value_confirmation_token"]
    assert hv_token and hv_token.startswith("hv_")

    # Wrong/forged high-value token fails 409 and still leaves preview unused
    bad_tok = client.post(
        "/api/orders",
        headers=owner_headers,
        json={"confirmation_id": conf_id, "high_value_confirmation_token": "hv_forged_token"},
    )
    assert bad_tok.status_code == 409
    db_session.expire_all()
    prev_row = db_session.scalar(select(OrderPreview).where(OrderPreview.confirmation_id == conf_id))
    assert prev_row is not None and prev_row.used_at is None and prev_row.order_id is None

    # Valid step 2 placement succeeds and clears cart
    ok_2001 = client.post(
        "/api/orders",
        headers=owner_headers,
        json={"confirmation_id": conf_id, "high_value_confirmation_token": hv_token},
    )
    assert ok_2001.status_code == 201
    assert ok_2001.json()["total_amount"] == 2001.00
    assert client.get("/api/cart/me", headers=owner_headers).json()["items"] == []

    # Replaying consumed confirmation fails 409
    replay = client.post(
        "/api/orders",
        headers=owner_headers,
        json={"confirmation_id": conf_id, "high_value_confirmation_token": hv_token},
    )
    assert replay.status_code == 409


def test_price_change_after_preview_and_order_cancellation_rules(
    client: TestClient,
    db_session: Session,
) -> None:
    from app.models.entities import OrderStatus
    from app.services.order_service import advance_order_status

    owner_id, owner_headers = _auth_headers(client, "order-stale-cancel@example.com")
    _, other_headers = _auth_headers(client, "order-stale-other@example.com")

    restaurants = client.get("/api/restaurants").json()
    rest = next(r for r in restaurants if r["name"] == "Dosa Darbar")
    menu = client.get(f"/api/restaurants/{rest['id']}/menu").json()
    item = next(i for i in menu if i["is_available"])
    db_item = db_session.scalar(select(MenuItem).where(MenuItem.id == item["id"]))
    assert db_item is not None

    # Add item and preview, then change DB price -> stale preview rejected with 409
    client.post("/api/cart/items", headers=owner_headers, json={"menu_item_id": item["id"], "quantity": 1})
    stale_prev = client.post(
        "/api/orders/preview",
        headers=owner_headers,
        json={"delivery_address": "12 MG Road, Bengaluru"},
    ).json()

    db_item.price = float(item["price"]) + 55.50
    db_session.commit()

    stale_place = client.post(
        "/api/orders",
        headers=owner_headers,
        json={"confirmation_id": stale_prev["confirmation_id"]},
    )
    assert stale_place.status_code == 409
    assert client.get("/api/cart/me", headers=owner_headers).json()["item_count"] == 1

    # Fresh preview with updated price succeeds
    fresh_prev = client.post(
        "/api/orders/preview",
        headers=owner_headers,
        json={"delivery_address": "12 MG Road, Bengaluru"},
    ).json()
    placed = client.post(
        "/api/orders",
        headers=owner_headers,
        json={"confirmation_id": fresh_prev["confirmation_id"]},
    )
    assert placed.status_code == 201
    oid = placed.json()["id"]

    # Another user cannot cancel
    assert client.post(f"/api/orders/{oid}/cancel", headers=other_headers).status_code == 403

    # Owner can cancel while PLACED; cancelled order stays in history; repeat cancel returns 409
    cancelled = client.post(f"/api/orders/{oid}/cancel", headers=owner_headers, json={"note": "Changed mind"})
    assert cancelled.status_code == 200
    assert cancelled.json()["order_status"] == "CANCELLED"
    assert client.post(f"/api/orders/{oid}/cancel", headers=owner_headers).status_code == 409
    assert any(o["id"] == oid and o["order_status"] == "CANCELLED" for o in client.get("/api/orders/me", headers=owner_headers).json())

    # Order in PREPARING cannot be cancelled (409)
    client.post("/api/cart/items", headers=owner_headers, json={"menu_item_id": item["id"], "quantity": 1})
    p2 = client.post(
        "/api/orders/preview",
        headers=owner_headers,
        json={"delivery_address": "12 MG Road, Bengaluru"},
    ).json()
    o2_id = client.post("/api/orders", headers=owner_headers, json={"confirmation_id": p2["confirmation_id"]}).json()["id"]
    advance_order_status(db_session, o2_id, owner_id, target_status=OrderStatus.ACCEPTED)
    advance_order_status(db_session, o2_id, owner_id, target_status=OrderStatus.PREPARING)
    assert client.post(f"/api/orders/{o2_id}/cancel", headers=owner_headers).status_code == 409
