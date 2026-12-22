"""Tests for cart operations, validation rules, and ownership enforcement."""

from fastapi.testclient import TestClient


def _find_restaurant_and_items(client: TestClient, restaurant_name: str):
    restaurants = client.get("/api/restaurants").json()
    rest = next(r for r in restaurants if r["name"] == restaurant_name)
    menu = client.get(f"/api/restaurants/{rest['id']}/menu").json()
    return rest, menu


def test_cart_lifecycle_add_view_update_remove(client: TestClient) -> None:
    user_id = "session-cart-1"

    empty_resp = client.get(f"/api/cart/{user_id}")
    assert empty_resp.status_code == 200
    assert empty_resp.json()["items"] == []
    assert empty_resp.json()["total_amount"] == 0.0

    rest, menu = _find_restaurant_and_items(client, "Spice Route Kitchen")
    avail_items = [item for item in menu if item["is_available"]]
    item1 = avail_items[0]
    item2 = avail_items[1]

    # Add first item
    add_1 = client.post(
        "/api/cart/items",
        json={"user_id": user_id, "menu_item_id": item1["id"], "quantity": 2},
    )
    assert add_1.status_code == 201
    cart = add_1.json()
    assert cart["restaurant_id"] == rest["id"]
    assert cart["item_count"] == 2
    assert cart["total_amount"] == round(item1["price"] * 2, 2)

    # Add second item from same restaurant
    add_2 = client.post(
        "/api/cart/items",
        json={"user_id": user_id, "menu_item_id": item2["id"], "quantity": 1},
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
        json={"user_id": user_id, "quantity": 3},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["items"][0]["quantity"] == 3
    assert patch_resp.json()["total_amount"] == round(item1["price"] * 3 + item2["price"], 2)

    # Remove both items and verify restaurant lock clears
    del_1 = client.delete(f"/api/cart/items/{cart_item_1_id}", params={"user_id": user_id})
    assert del_1.status_code == 200
    remaining_item_id = del_1.json()["items"][0]["id"]

    del_2 = client.delete(f"/api/cart/items/{remaining_item_id}", params={"user_id": user_id})
    assert del_2.status_code == 200
    assert del_2.json()["items"] == []
    assert del_2.json()["restaurant_id"] is None
    assert del_2.json()["total_amount"] == 0.0


def test_cart_rejects_invalid_quantities(client: TestClient) -> None:
    _, menu = _find_restaurant_and_items(client, "Dosa Darbar")
    avail_item = next(item for item in menu if item["is_available"])

    for bad_qty in (0, -3):
        resp = client.post(
            "/api/cart/items",
            json={"user_id": "session-bad-qty", "menu_item_id": avail_item["id"], "quantity": bad_qty},
        )
        assert resp.status_code == 422


def test_cart_rejects_unavailable_item_and_unavailable_restaurant(client: TestClient) -> None:
    _, spice_menu = _find_restaurant_and_items(client, "Spice Route Kitchen")
    unavailable_item = next(item for item in spice_menu if not item["is_available"])

    resp_item = client.post(
        "/api/cart/items",
        json={"user_id": "session-unavail", "menu_item_id": unavailable_item["id"], "quantity": 1},
    )
    assert resp_item.status_code == 409

    _, closed_menu = _find_restaurant_and_items(client, "Nizam Royal Biryani")
    closed_rest_item = next(item for item in closed_menu if item["is_available"])

    resp_rest = client.post(
        "/api/cart/items",
        json={"user_id": "session-unavail", "menu_item_id": closed_rest_item["id"], "quantity": 1},
    )
    assert resp_rest.status_code == 409


def test_cart_rejects_mixing_restaurants_and_unauthorized_user(client: TestClient) -> None:
    _, spice_menu = _find_restaurant_and_items(client, "Spice Route Kitchen")
    _, dosa_menu = _find_restaurant_and_items(client, "Dosa Darbar")

    spice_item = next(item for item in spice_menu if item["is_available"])
    dosa_item = next(item for item in dosa_menu if item["is_available"])

    add_ok = client.post(
        "/api/cart/items",
        json={"user_id": "owner-user", "menu_item_id": spice_item["id"], "quantity": 1},
    )
    assert add_ok.status_code == 201
    cart_item_id = add_ok.json()["items"][0]["id"]

    # Mixing items from another restaurant must fail
    mix_resp = client.post(
        "/api/cart/items",
        json={"user_id": "owner-user", "menu_item_id": dosa_item["id"], "quantity": 1},
    )
    assert mix_resp.status_code == 409

    # Another user cannot modify or delete owner-user's cart item
    patch_other = client.patch(
        f"/api/cart/items/{cart_item_id}",
        json={"user_id": "other-user", "quantity": 2},
    )
    assert patch_other.status_code == 403

    del_other = client.delete(f"/api/cart/items/{cart_item_id}", params={"user_id": "other-user"})
    assert del_other.status_code == 403
