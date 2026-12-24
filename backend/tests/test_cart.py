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

    # Mixing items from another restaurant must fail
    mix_resp = client.post(
        "/api/cart/items",
        headers=owner_headers,
        json={"menu_item_id": dosa_item["id"], "quantity": 1},
    )
    assert mix_resp.status_code == 409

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
