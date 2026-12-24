"""Comprehensive M5.2 tests for authenticated REST discovery and menu safety enforcement."""

import asyncio
from datetime import timedelta
from pathlib import Path
import sys

from fastapi.testclient import TestClient
import httpx
import httpx2
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.database.session import get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models.entities import MenuItem, Restaurant  # noqa: E402
from app.services.auth_service import create_access_token  # noqa: E402
from dataset.seed import seed_database  # noqa: E402


def _mint_eval_headers(
    client: TestClient,
    *,
    diet: str = "veg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
    budget: float = 500,
) -> dict[str, str]:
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
    return {"Authorization": f"Bearer {resp.json()['token']}"}


def test_optional_authentication_handling_on_discovery_endpoints(client: TestClient) -> None:
    """Tests 1-6: Anonymous allowed without header; invalid/malformed/expired tokens return 401."""
    # Public endpoints preserve anonymous behavior when no Authorization header is supplied
    for path in ("/api/restaurants", "/api/restaurants/1", "/api/restaurants/1/menu"):
        assert client.get(path).status_code == 200
    assert client.get("/api/restaurants/food-search", params={"query": "dosa"}).status_code == 200

    # Valid Bearer token works cleanly
    headers = _mint_eval_headers(client, diet="veg")
    assert client.get("/api/restaurants", headers=headers).status_code == 200

    expired = create_access_token("usr_expired_1", expires_delta=timedelta(minutes=-5))
    bad_headers_list = [
        {"Authorization": "not.a.valid.jwt"},
        {"Authorization": "Bearer not.a.valid.jwt"},
        {"Authorization": f"Bearer {expired}"},
        {"Authorization": "Basic dXNlcjpwYXNz"},
        {"Authorization": "Bearer"},
        {"Authorization": "Bearer   "},
        {"Authorization": "Token some-random-token"},
    ]

    for bad_headers in bad_headers_list:
        for path, params in (
            ("/api/restaurants", None),
            ("/api/restaurants/food-search", {"query": "dosa"}),
            ("/api/restaurants/1", None),
            ("/api/restaurants/1/menu", None),
        ):
            resp = client.get(path, params=params, headers=bad_headers)
            assert resp.status_code == 401, (path, bad_headers, resp.text)


def test_authenticated_food_search_enforces_diets_allergens_and_cannot_be_weakened(
    client: TestClient,
    db_session: Session,
) -> None:
    """Tests 7-17: Food search enforces stored restrictions across diets, allergens, and query spoofing."""
    seed_database(db_session)

    # Inject a custom restaurant with an unverified dish and a verified egg dish with empty allergens
    rest = Restaurant(
        name="M5 Safety Bistro",
        city="Bengaluru",
        cuisine="Multi",
        cuisine_type="Multi",
        description="Test restaurant for dietary & allergen safety.",
        location="Bengaluru",
        rating=4.5,
        is_open=True,
        is_available=True,
    )
    db_session.add(rest)
    db_session.flush()
    db_session.add_all(
        [
            MenuItem(
                restaurant_id=rest.id,
                name="Unverified Masala Dosa",
                veg_type="veg",
                jain_friendly=True,
                allergens=[],
                allergens_verified=False,
                price=180.0,
                is_vegetarian=True,
                is_available=True,
            ),
            MenuItem(
                restaurant_id=rest.id,
                name="Silent Egg Dosa",
                veg_type="egg",
                jain_friendly=False,
                allergens=[],
                allergens_verified=True,
                price=210.0,
                is_vegetarian=False,
                is_available=True,
            ),
        ]
    )
    db_session.commit()

    # 7: Veg rejects egg and nonveg, even if query tries to ask for nonveg
    veg_headers = _mint_eval_headers(client, diet="veg")
    veg_biryani = client.get(
        "/api/restaurants/food-search",
        params={"query": "biryani", "veg_type": "nonveg"},
        headers=veg_headers,
    )
    assert veg_biryani.status_code == 200
    assert veg_biryani.json()["count"] == 0

    veg_dosa = client.get(
        "/api/restaurants/food-search",
        params={"query": "dosa", "is_vegetarian": False},
        headers=veg_headers,
    )
    assert veg_dosa.status_code == 200
    assert veg_dosa.json()["count"] == 0

    veg_ok = client.get(
        "/api/restaurants/food-search",
        params={"query": "dosa"},
        headers=veg_headers,
    ).json()
    assert veg_ok["count"] > 0
    assert all(r["item"]["veg_type"] == "veg" for r in veg_ok["results"])

    # 8: Jain receives strictly jain_friendly veg dishes
    jain_headers = _mint_eval_headers(client, diet="jain")
    jain_res = client.get(
        "/api/restaurants/food-search",
        params={"query": "paneer"},
        headers=jain_headers,
    ).json()
    assert jain_res["count"] > 0
    assert all(
        r["item"]["veg_type"] == "veg" and r["item"]["jain_friendly"] is True
        for r in jain_res["results"]
    )

    # 9: Eggetarian receives veg and egg (subject to allergens)
    egg_diet_headers = _mint_eval_headers(client, diet="eggetarian")
    egg_res = client.get(
        "/api/restaurants/food-search",
        params={"query": "egg"},
        headers=egg_diet_headers,
    ).json()
    assert egg_res["count"] > 0
    assert all(r["item"]["veg_type"] in {"veg", "egg"} for r in egg_res["results"])

    # 10: Non-veg preserves existing dishes
    nonveg_headers = _mint_eval_headers(client, diet="nonveg")
    nonveg_chicken = client.get(
        "/api/restaurants/food-search",
        params={"query": "chicken"},
        headers=nonveg_headers,
    ).json()
    assert nonveg_chicken["count"] > 0
    assert any(r["item"]["veg_type"] == "nonveg" for r in nonveg_chicken["results"])

    # 11: Egg allergy overrides eggetarian and rejects egg dishes with empty allergen list
    egg_allergy_headers = _mint_eval_headers(client, diet="eggetarian", allergens=["egg"])
    egg_only_blocked = client.get(
        "/api/restaurants/food-search",
        params={"query": "egg", "exclude_allergens": ""},
        headers=egg_allergy_headers,
    ).json()
    assert egg_only_blocked["count"] == 0

    egg_dosa_safe = client.get(
        "/api/restaurants/food-search",
        params={"query": "egg dosa", "exclude_allergens": ""},
        headers=egg_allergy_headers,
    ).json()
    assert all(
        r["item"]["veg_type"] != "egg"
        and "egg" not in r["item"]["allergens"]
        and r["item"]["name"] != "Silent Egg Dosa"
        for r in egg_dosa_safe["results"]
    )

    # 12 & 14 & 16: Peanut allergy rejects peanut dishes AND unverified dishes; query exclude_allergens cannot weaken
    peanut_headers = _mint_eval_headers(client, diet="veg", allergens=["peanut"])
    peanut_dosa = client.get(
        "/api/restaurants/food-search",
        params={"query": "dosa", "exclude_allergens": "dairy"},
        headers=peanut_headers,
    ).json()
    assert peanut_dosa["count"] > 0
    for hit in peanut_dosa["results"]:
        assert "peanut" not in hit["item"]["allergens"]
        assert hit["item"]["name"] != "Unverified Masala Dosa"

    # 13: Unsupported allergen yields zero falsely safe dishes
    cashew_headers = _mint_eval_headers(client, diet="veg", allergens=["cashew"])
    cashew_dosa = client.get(
        "/api/restaurants/food-search",
        params={"query": "dosa", "exclude_allergens": "peanut"},
        headers=cashew_headers,
    ).json()
    assert cashew_dosa["count"] == 0
    assert cashew_dosa["results"] == []

    # 17: Anonymous search still sees egg dosa & unverified dosa
    anon_dosa = client.get("/api/restaurants/food-search", params={"query": "dosa"}).json()
    anon_names = {r["item"]["name"] for r in anon_dosa["results"]}
    assert "Unverified Masala Dosa" in anon_names
    assert "Silent Egg Dosa" in anon_names


def test_authenticated_restaurant_discovery_filtering_and_pagination(
    client: TestClient,
    db_session: Session,
) -> None:
    """Tests 18-23: Excludes restaurants with 0 safe dishes, accurate pagination & X-Total-Count."""
    seed_database(db_session)

    # Create 2 restaurants: one with only nonveg/unverified dishes, one with a verified Jain dish
    rest_unsafe = Restaurant(
        name="NonVeg Only Place",
        city="Bengaluru",
        cuisine="BBQ",
        cuisine_type="BBQ",
        description="Only non-veg grilled meats.",
        location="Bengaluru",
        rating=4.9,
        is_open=True,
        is_available=True,
    )
    rest_safe = Restaurant(
        name="Jain Oasis",
        city="Bengaluru",
        cuisine="South Indian",
        cuisine_type="South Indian",
        description="Dedicated Jain kitchen.",
        location="Bengaluru",
        rating=4.8,
        is_open=True,
        is_available=True,
    )
    db_session.add_all([rest_unsafe, rest_safe])
    db_session.flush()
    db_session.add_all(
        [
            MenuItem(
                restaurant_id=rest_unsafe.id,
                name="BBQ Ribs",
                veg_type="nonveg",
                jain_friendly=False,
                allergens=[],
                allergens_verified=True,
                price=450.0,
                is_vegetarian=False,
                is_available=True,
            ),
            MenuItem(
                restaurant_id=rest_safe.id,
                name="Jain Steamed Idli",
                veg_type="veg",
                jain_friendly=True,
                allergens=[],
                allergens_verified=True,
                price=120.0,
                is_vegetarian=True,
                is_available=True,
            ),
        ]
    )
    db_session.commit()

    jain_headers = _mint_eval_headers(client, diet="jain", allergens=["peanut"])
    full_resp = client.get("/api/restaurants", headers=jain_headers)
    assert full_resp.status_code == 200
    full_list = full_resp.json()
    full_total = int(full_resp.headers["X-Total-Count"])
    assert full_total == len(full_list)
    names = {r["name"] for r in full_list}
    assert "Jain Oasis" in names
    assert "NonVeg Only Place" not in names

    # Pagination operates strictly on filtered list and X-Total-Count reflects filtered total
    page_1 = client.get(
        "/api/restaurants",
        params={"limit": 5, "offset": 0},
        headers=jain_headers,
    )
    assert page_1.status_code == 200
    assert len(page_1.json()) == min(5, full_total)
    assert int(page_1.headers["X-Total-Count"]) == full_total
    assert page_1.json() == full_list[:5]

    if full_total > 5:
        page_2 = client.get(
            "/api/restaurants",
            params={"limit": 5, "offset": 5},
            headers=jain_headers,
        )
        assert page_2.status_code == 200
        assert len(page_2.json()) == min(5, full_total - 5)
        assert int(page_2.headers["X-Total-Count"]) == full_total
        assert page_2.json() == full_list[5:10]

    # Unsupported allergen user receives 0 restaurants and X-Total-Count = 0
    sesame_headers = _mint_eval_headers(client, diet="veg", allergens=["sesame"])
    sesame_resp = client.get("/api/restaurants", headers=sesame_headers)
    assert sesame_resp.status_code == 200
    assert sesame_resp.json() == []
    assert sesame_resp.headers["X-Total-Count"] == "0"

    # Anonymous listing still includes NonVeg Only Place
    anon_resp = client.get("/api/restaurants")
    assert anon_resp.status_code == 200
    assert any(r["name"] == "NonVeg Only Place" for r in anon_resp.json())
    assert int(anon_resp.headers["X-Total-Count"]) > full_total


def test_authenticated_restaurant_detail_and_menu_filtering(
    client: TestClient,
    db_session: Session,
) -> None:
    """Tests 24-29: Detail/menu filter safely, preserve unavailable items, and don't weaken restrictions."""
    seed_database(db_session)

    rest = Restaurant(
        name="Mixed Menu Kitchen",
        city="Bengaluru",
        cuisine="North Indian",
        cuisine_type="North Indian",
        description="Mixed diet menu.",
        location="Bengaluru",
        rating=4.4,
        is_open=True,
        is_available=True,
    )
    db_session.add(rest)
    db_session.flush()
    db_session.add_all(
        [
            MenuItem(
                restaurant_id=rest.id,
                name="Out of Stock Jain Paneer",
                category="Mains",
                veg_type="veg",
                jain_friendly=True,
                allergens=[],
                allergens_verified=True,
                price=240.0,
                is_vegetarian=True,
                is_available=False,
            ),
            MenuItem(
                restaurant_id=rest.id,
                name="Peanut Veg Salad",
                category="Salads",
                veg_type="veg",
                jain_friendly=False,
                allergens=["peanut"],
                allergens_verified=True,
                price=190.0,
                is_vegetarian=True,
                is_available=True,
            ),
            MenuItem(
                restaurant_id=rest.id,
                name="Egg Curry",
                category="Mains",
                veg_type="egg",
                jain_friendly=False,
                allergens=["egg"],
                allergens_verified=True,
                price=220.0,
                is_vegetarian=False,
                is_available=True,
            ),
        ]
    )
    db_session.commit()

    jain_headers = _mint_eval_headers(client, diet="jain", allergens=["peanut"])

    # Detail filters nested menu_items safely and preserves is_available=False
    detail = client.get(f"/api/restaurants/{rest.id}", headers=jain_headers).json()
    assert detail["name"] == "Mixed Menu Kitchen"
    assert [i["name"] for i in detail["menu_items"]] == ["Out of Stock Jain Paneer"]
    assert detail["menu_items"][0]["is_available"] is False

    # Menu endpoint returns only safe items; veg_type=nonveg or category cannot bypass stored diet/allergen
    menu_default = client.get(f"/api/restaurants/{rest.id}/menu", headers=jain_headers).json()
    assert [i["name"] for i in menu_default] == ["Out of Stock Jain Paneer"]

    bypass_attempt = client.get(
        f"/api/restaurants/{rest.id}/menu",
        params={"veg_type": "nonveg", "category": "Mains"},
        headers=jain_headers,
    )
    assert bypass_attempt.status_code == 200
    assert bypass_attempt.json() == []

    # Unsupported allergen user sees empty filtered menu (restaurant detail still returns metadata)
    cashew_headers = _mint_eval_headers(client, diet="veg", allergens=["cashew"])
    cashew_detail = client.get(f"/api/restaurants/{rest.id}", headers=cashew_headers).json()
    assert cashew_detail["id"] == rest.id
    assert cashew_detail["menu_items"] == []
    assert client.get(f"/api/restaurants/{rest.id}/menu", headers=cashew_headers).json() == []

    # Anonymous sees all 3 items
    assert len(client.get(f"/api/restaurants/{rest.id}/menu").json()) == 3
    assert len(client.get(f"/api/restaurants/{rest.id}").json()["menu_items"]) == 3


@pytest.mark.anyio
async def test_concurrent_authenticated_discovery_requests_do_not_leak_contexts(
    test_db_engine,
    db_session: Session,
) -> None:
    """Tests 43-44: Concurrent requests with distinct user tokens never share or leak safety state."""
    seed_database(db_session)
    TestingSessionLocal = sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=test_db_engine,
        class_=Session,
    )

    def _override_db():
        with TestingSessionLocal() as sess:
            yield sess

    app.dependency_overrides[get_db] = _override_db
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test-backend",
        ) as async_client:
            jain_tok = (
                await async_client.post(
                    "/api/eval/token",
                    json={"diet": "jain", "allergens": [], "city": "Bengaluru", "budget": 500},
                )
            ).json()["token"]
            nonveg_tok = (
                await async_client.post(
                    "/api/eval/token",
                    json={"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 500},
                )
            ).json()["token"]
            cashew_tok = (
                await async_client.post(
                    "/api/eval/token",
                    json={"diet": "veg", "allergens": ["cashew"], "city": "Bengaluru", "budget": 500},
                )
            ).json()["token"]

            r001_id = db_session.scalar(select(Restaurant.id).where(Restaurant.dataset_id == "R001"))
            assert r001_id is not None

            async def _fetch_menu(tok: str) -> list[dict]:
                resp = await async_client.get(
                    f"/api/restaurants/{r001_id}/menu",
                    headers={"Authorization": f"Bearer {tok}"},
                )
                assert resp.status_code == 200
                return resp.json()

            jain_menus, nonveg_menus, cashew_menus = await asyncio.gather(
                asyncio.gather(*[_fetch_menu(jain_tok) for _ in range(4)]),
                asyncio.gather(*[_fetch_menu(nonveg_tok) for _ in range(4)]),
                asyncio.gather(*[_fetch_menu(cashew_tok) for _ in range(4)]),
            )

            for items in jain_menus:
                assert all(i["veg_type"] == "veg" and i["jain_friendly"] is True for i in items)
            for items in nonveg_menus:
                assert len(items) == 25
            for items in cashew_menus:
                assert items == []
    finally:
        app.dependency_overrides.clear()
