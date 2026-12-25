"""Tests for authenticated cart operations, validation rules, and ownership enforcement."""

from fastapi.testclient import TestClient


def _auth_headers(client: TestClient, email: str = "cartuser@example.com") -> tuple[str, dict[str, str]]:
    resp = client.post(
        "/api/auth/register",
        json={"email": email, "password": "StrongPassword!123", "city": "Bengaluru", "diet": "veg"},
    )
    assert resp.status_code == 201
    body = resp.json()
    return body["user"]["user_id"], {"Authorization": f"Bearer {body['access_token']}"}


def _find_restaurant_and_items(
    client: TestClient,
    restaurant_name: str,
    headers: dict[str, str] | None = None,
):
    restaurants = client.get("/api/restaurants", headers=headers).json()
    rest = next(r for r in restaurants if r["name"] == restaurant_name)
    menu = client.get(f"/api/restaurants/{rest['id']}/menu", headers=headers).json()
    return rest, menu


def test_cart_lifecycle_add_view_update_remove(client: TestClient) -> None:
    user_id, headers = _auth_headers(client, "cart-life@example.com")

    # Unauthenticated cart access must be rejected with 401
    assert client.get("/api/cart/me").status_code == 401

    empty_resp = client.get("/api/cart/me", headers=headers)
    assert empty_resp.status_code == 200
    assert empty_resp.json()["items"] == []
    assert empty_resp.json()["total_amount"] == 0.0
    assert empty_resp.json()["user_id"] == user_id

    rest, menu = _find_restaurant_and_items(client, "Spice Route Kitchen", headers=headers)
    avail_items = [item for item in menu if item["is_available"]]
    item1 = avail_items[0]
    item2 = avail_items[1]

    # Add first item using JWT identity
    add_1 = client.post(
        "/api/cart/items",
        headers=headers,
        json={"menu_item_id": item1["id"], "quantity": 2},
    )
    assert add_1.status_code == 201
    cart = add_1.json()
    assert cart["restaurant_id"] == rest["id"]
    assert cart["item_count"] == 2
    assert cart["total_amount"] == round(item1["price"] * 2, 2)

    # Add second item from same restaurant
    add_2 = client.post(
        "/api/cart/items",
        headers=headers,
        json={"menu_item_id": item2["id"], "quantity": 1},
    )
    assert add_2.status_code == 201
    cart_2 = add_2.json()
    assert len(cart_2["items"]) == 2
    expected_total = round(item1["price"] * 2 + item2["price"], 2)
    assert cart_2["total_amount"] == expected_total

    # Update quantity of first item
    cart_item_1_id = cart_2["items"][0]["id"]
    patch_resp = client.patch(
        f"/api/cart/items/{cart_item_1_id}",
        headers=headers,
        json={"quantity": 3},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["items"][0]["quantity"] == 3
    assert patch_resp.json()["total_amount"] == round(item1["price"] * 3 + item2["price"], 2)

    # Remove both items and verify restaurant lock clears
    del_1 = client.delete(f"/api/cart/items/{cart_item_1_id}", headers=headers)
    assert del_1.status_code == 200
    remaining_item_id = del_1.json()["items"][0]["id"]

    del_2 = client.delete(f"/api/cart/items/{remaining_item_id}", headers=headers)
    assert del_2.status_code == 200
    assert del_2.json()["items"] == []
    assert del_2.json()["restaurant_id"] is None
    assert del_2.json()["total_amount"] == 0.0


def test_cart_rejects_invalid_quantities(client: TestClient) -> None:
    _, headers = _auth_headers(client, "cart-qty@example.com")
    _, menu = _find_restaurant_and_items(client, "Dosa Darbar", headers=headers)
    avail_item = next(item for item in menu if item["is_available"])

    for bad_qty in (0, -3, 51):
        resp = client.post(
            "/api/cart/items",
            headers=headers,
            json={"menu_item_id": avail_item["id"], "quantity": bad_qty},
        )
        assert resp.status_code == 422


def test_cart_rejects_unavailable_item_and_unavailable_restaurant(client: TestClient) -> None:
    _, headers = _auth_headers(client, "cart-unavail@example.com")
    _, spice_menu = _find_restaurant_and_items(client, "Spice Route Kitchen", headers=headers)
    unavailable_item = next(item for item in spice_menu if not item["is_available"])

    resp_item = client.post(
        "/api/cart/items",
        headers=headers,
        json={"menu_item_id": unavailable_item["id"], "quantity": 1},
    )
    assert resp_item.status_code == 409

    _, closed_menu = _find_restaurant_and_items(client, "Nizam Royal Biryani", headers=headers)
    closed_rest_item = next(item for item in closed_menu if item["is_available"])

    resp_rest = client.post(
        "/api/cart/items",
        headers=headers,
        json={"menu_item_id": closed_rest_item["id"], "quantity": 1},
    )
    assert resp_rest.status_code == 409


def test_cart_rejects_mixing_restaurants_and_unauthorized_user(client: TestClient) -> None:
    owner_id, owner_headers = _auth_headers(client, "cart-owner@example.com")
    _, other_headers = _auth_headers(client, "cart-other@example.com")

    _, spice_menu = _find_restaurant_and_items(client, "Spice Route Kitchen", headers=owner_headers)
    _, dosa_menu = _find_restaurant_and_items(client, "Dosa Darbar", headers=owner_headers)

    spice_item = next(item for item in spice_menu if item["is_available"])
    dosa_item = next(item for item in dosa_menu if item["is_available"])

    add_ok = client.post(
        "/api/cart/items",
        headers=owner_headers,
        json={"menu_item_id": spice_item["id"], "quantity": 1},
    )
    assert add_ok.status_code == 201
    cart_item_id = add_ok.json()["items"][0]["id"]

    # Mixing items from another restaurant is allowed in the unified multi-restaurant cart
    mix_resp = client.post(
        "/api/cart/items",
        headers=owner_headers,
        json={"menu_item_id": dosa_item["id"], "quantity": 1},
    )
    assert mix_resp.status_code == 201
    mixed = mix_resp.json()
    assert mixed["is_multi_restaurant"] is True
    assert mixed["restaurant_count"] == 2
    assert len(mixed["restaurant_groups"]) == 2
    assert mixed["item_count"] == 2

    # Another authenticated user cannot read, modify, or delete owner's cart
    assert client.get(f"/api/cart/{owner_id}", headers=other_headers).status_code == 403
    assert (
        client.patch(
            f"/api/cart/items/{cart_item_id}",
            headers=other_headers,
            json={"quantity": 2},
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/api/cart/items/{cart_item_id}",
            headers=other_headers,
        ).status_code
        == 403
    )


def test_cart_authoritative_decimal_pricing_tampering_clear_and_switch(
    client: TestClient,
    db_session,
) -> None:
    from sqlalchemy import select
    from app.models.entities import MenuItem

    _, headers_a = _auth_headers(client, "cart-dec-a@example.com")
    _, headers_b = _auth_headers(client, "cart-dec-b@example.com")
    spice_rest, spice_menu = _find_restaurant_and_items(client, "Spice Route Kitchen", headers=headers_a)
    dosa_rest, dosa_menu = _find_restaurant_and_items(client, "Dosa Darbar", headers=headers_a)

    item_a = next(i for i in spice_menu if i["is_available"])
    item_b = [i for i in spice_menu if i["is_available"] and i["id"] != item_a["id"]][0]
    other_rest_item = next(i for i in dosa_menu if i["is_available"])

    # Set decimal DB prices to verify exact Decimal arithmetic without float drift
    db_a = db_session.scalar(select(MenuItem).where(MenuItem.id == item_a["id"]))
    db_b = db_session.scalar(select(MenuItem).where(MenuItem.id == item_b["id"]))
    assert db_a is not None and db_b is not None
    db_a.price = 180.25
    db_b.price = 210.50
    db_session.commit()

    # Client sends forged price — backend must ignore it and use DB authoritative price
    add_a = client.post(
        "/api/cart/items",
        headers=headers_a,
        json={"menu_item_id": item_a["id"], "quantity": 3, "unit_price": 0.01, "price": 0.01},
    )
    assert add_a.status_code == 201
    assert add_a.json()["items"][0]["unit_price"] == 180.25
    assert add_a.json()["items"][0]["subtotal"] == 540.75

    add_b = client.post(
        "/api/cart/items",
        headers=headers_a,
        json={"menu_item_id": item_b["id"], "quantity": 2},
    )
    assert add_b.status_code == 201
    assert add_b.json()["total_amount"] == 961.75  # 540.75 + 421.00

    # User B also adds item to verify clear on A does not affect B
    b_add = client.post(
        "/api/cart/items",
        headers=headers_b,
        json={"menu_item_id": other_rest_item["id"], "quantity": 1},
    )
    assert b_add.status_code == 201

    # DB price change reflects immediately when cart is refreshed
    db_a.price = 343.00
    db_session.commit()
    refreshed = client.get("/api/cart/me", headers=headers_a).json()
    assert refreshed["total_amount"] == 1450.00  # 3*343.00 + 2*210.50

    # Clear cart A resets items, total, and restaurant lock while leaving B intact
    cleared = client.delete("/api/cart/me", headers=headers_a)
    assert cleared.status_code == 200
    assert cleared.json()["items"] == []
    assert cleared.json()["restaurant_id"] is None
    assert cleared.json()["total_amount"] == 0.0
    assert len(client.get("/api/cart/me", headers=headers_b).json()["items"]) == 1

    # After clear, user A can switch to Dosa Darbar cleanly
    switched = client.post(
        "/api/cart/items",
        headers=headers_a,
        json={"menu_item_id": other_rest_item["id"], "quantity": 1},
    )
    assert switched.status_code == 201
    assert switched.json()["restaurant_id"] == dosa_rest["id"]

    # Boundary: max quantity 50 allowed, incrementing to 51 rejected with 400
    max_resp = client.patch(
        f"/api/cart/items/{switched.json()['items'][0]['id']}",
        headers=headers_a,
        json={"quantity": 50},
    )
    assert max_resp.status_code == 200
    overflow = client.post(
        "/api/cart/items",
        headers=headers_a,
        json={"menu_item_id": other_rest_item["id"], "quantity": 1},
    )
    assert overflow.status_code == 400
    assert client.get("/api/cart/me", headers=headers_a).json()["items"][0]["quantity"] == 50
