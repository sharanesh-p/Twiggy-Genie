"""Tests for restaurant discovery, details, menu retrieval, and docs endpoints."""

from fastapi.testclient import TestClient


def test_health_and_swagger_docs_accessible(client: TestClient) -> None:
    health_resp = client.get("/health")
    assert health_resp.status_code == 200
    assert health_resp.json()["status"] == "ok"

    docs_resp = client.get("/docs")
    assert docs_resp.status_code == 200

    openapi_resp = client.get("/openapi.json")
    assert openapi_resp.status_code == 200
    assert "/api/restaurants" in openapi_resp.json()["paths"]


def test_list_restaurants_and_filters(client: TestClient) -> None:
    resp = client.get("/api/restaurants")
    assert resp.status_code == 200
    restaurants = resp.json()
    assert len(restaurants) >= 5

    avail_resp = client.get("/api/restaurants", params={"is_available": True})
    assert avail_resp.status_code == 200
    assert all(r["is_available"] is True for r in avail_resp.json())

    cuisine_resp = client.get("/api/restaurants", params={"cuisine": "South Indian"})
    assert cuisine_resp.status_code == 200
    assert len(cuisine_resp.json()) >= 1
    assert cuisine_resp.json()[0]["name"] == "Dosa Darbar"


def test_get_restaurant_details_and_not_found(client: TestClient) -> None:
    list_resp = client.get("/api/restaurants")
    first_id = list_resp.json()[0]["id"]

    detail_resp = client.get(f"/api/restaurants/{first_id}")
    assert detail_resp.status_code == 200
    data = detail_resp.json()
    assert data["id"] == first_id
    assert len(data["menu_items"]) >= 8

    missing_resp = client.get("/api/restaurants/99999")
    assert missing_resp.status_code == 404


def test_get_restaurant_menu_and_filters(client: TestClient) -> None:
    restaurants = client.get("/api/restaurants").json()
    spice_route = next(r for r in restaurants if r["name"] == "Spice Route Kitchen")

    menu_resp = client.get(f"/api/restaurants/{spice_route['id']}/menu")
    assert menu_resp.status_code == 200
    menu_items = menu_resp.json()
    assert len(menu_items) >= 8

    veg_resp = client.get(
        f"/api/restaurants/{spice_route['id']}/menu",
        params={"is_vegetarian": True},
    )
    assert veg_resp.status_code == 200
    assert len(veg_resp.json()) >= 1
    assert all(item["is_vegetarian"] is True for item in veg_resp.json())

    missing_resp = client.get("/api/restaurants/99999/menu")
    assert missing_resp.status_code == 404
