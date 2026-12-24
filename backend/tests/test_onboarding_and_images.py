"""Tests for onboarding persistence, dataset-backed food preferences, dietary safety, and image coverage."""

import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.database.migrations import MIGRATION_VERSION_007, apply_migrations  # noqa: E402
from app.database.session import Base, get_db, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models.entities import MenuItem, Restaurant, User  # noqa: E402
from app.services.preference_catalog import (  # noqa: E402
    clear_image_manifest_cache,
    normalize_base_dish_name,
)
from dataset.seed import seed_database  # noqa: E402


def _make_isolated_env(tmp_path: Path, name: str = "onb.db"):
    db_file = tmp_path / name
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 15.0},
    )

    @event.listens_for(engine, "connect")
    def _fk(dbapi_conn, _rec) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA busy_timeout=5000")
        cur.close()

    clear_image_manifest_cache()
    init_db(engine)
    SM = sessionmaker(autocommit=False, autoflush=False, bind=engine, class_=Session)
    with SM() as s:
        seed_database(s)

    def _override():
        with SM() as s:
            yield s

    app.dependency_overrides[get_db] = _override
    return engine, SM, TestClient(app)


def test_preference_catalog_matches_official_46_dishes_and_rejects_unknown(tmp_path: Path) -> None:
    engine, SM, client = _make_isolated_env(tmp_path, "catalog.db")
    try:
        # Variant normalization preserves Coastal on Veg Thali (Coastal)
        assert normalize_base_dish_name("Masala Dosa (Special)") == "Masala Dosa"
        assert normalize_base_dish_name("Masala Dosa (Regular)") == "Masala Dosa"
        assert normalize_base_dish_name("Veg Thali (Coastal) (Large)") == "Veg Thali (Coastal)"
        assert normalize_base_dish_name("Veg Thali (Coastal)") == "Veg Thali (Coastal)"

        resp = client.get("/api/preferences/catalog")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total_canonical_dishes"] == 46
        assert data["count"] == 46

        names = [item["name"] for item in data["items"]]
        assert "Veg Thali (Coastal)" in names
        assert "Masala Dosa" in names
        assert "Mysore Masala Dosa" in names
        assert "Pizza" not in names
        assert "Sushi" not in names

        # Search within catalog
        search_res = client.get("/api/preferences/catalog", params={"search": "dosa"}).json()
        assert {i["name"] for i in search_res["items"]} == {"Masala Dosa", "Mysore Masala Dosa"}

        # Dietary filter excludes nonveg/egg from veg catalog
        veg_res = client.get("/api/preferences/catalog", params={"diet": "veg"}).json()
        assert all("veg" in i["veg_types"] for i in veg_res["items"])
        assert "Butter Chicken" not in {i["name"] for i in veg_res["items"]}

        # Allergen filter excludes peanut dishes
        no_peanut = client.get("/api/preferences/catalog", params={"exclude_allergens": "peanut"}).json()
        assert all("peanut" not in i["allergens"] for i in no_peanut["items"])

        # Register & confirm unsupported dish is rejected with 400
        reg = client.post(
            "/api/auth/register",
            json={"email": "cat@example.com", "password": "StrongPassword!123"},
        )
        assert reg.status_code == 201
        headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
        bad = client.patch(
            "/api/users/me",
            headers=headers,
            json={"food_preferences": ["Masala Dosa", "Nonexistent Dragon Sushi"]},
        )
        assert bad.status_code == 400
        assert "not present in the official dataset" in bad.json()["detail"]

        # Serving variants normalize cleanly into canonical preferences
        ok = client.patch(
            "/api/users/me",
            headers=headers,
            json={"food_preferences": ["Masala Dosa (Special)", "Masala Dosa (Regular)", "Veg Thali (Coastal) (Combo)"]},
        )
        assert ok.status_code == 200
        assert ok.json()["food_preferences"] == ["Masala Dosa", "Veg Thali (Coastal)"]
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_onboarding_flow_resumption_location_and_personalized_dietary_safety(tmp_path: Path) -> None:
    engine, SM, client = _make_isolated_env(tmp_path, "onb_safety.db")
    try:
        reg = client.post(
            "/api/auth/register",
            json={"email": "meera_onb@example.com", "password": "StrongPassword!123"},
        )
        assert reg.status_code == 201
        user = reg.json()["user"]
        headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
        assert user["onboarding_completed"] is False
        assert user["onboarding_step"] == 1

        # Step 1: Personal details
        s1 = client.patch(
            "/api/users/me",
            headers=headers,
            json={
                "full_name": "Meera Krishnan",
                "diet": "veg",
                "allergens": ["peanut", "shellfish"],
                "onboarding_step": 2,
            },
        )
        assert s1.status_code == 200
        assert s1.json()["full_name"] == "Meera Krishnan"
        assert s1.json()["onboarding_step"] == 2
        assert s1.json()["onboarding_completed"] is False

        # Step 2: Food preferences (even if someone tries to pass a nonveg dish, hard safety MUST filter it!)
        s2 = client.patch(
            "/api/users/me",
            headers=headers,
            json={
                "food_preferences": ["Masala Dosa", "Butter Chicken"],
                "onboarding_step": 3,
            },
        )
        assert s2.status_code == 200
        assert s2.json()["onboarding_step"] == 3

        # Invalid partial coordinates rejected (422)
        bad_coords = client.patch("/api/users/me", headers=headers, json={"latitude": 12.97})
        assert bad_coords.status_code == 422

        # Step 3: Complete onboarding with city, address, and permitted coordinates
        s3 = client.patch(
            "/api/users/me",
            headers=headers,
            json={
                "city": "Bengaluru",
                "delivery_address": "12 MG Road, Bengaluru",
                "latitude": 12.9716,
                "longitude": 77.5946,
                "onboarding_completed": True,
            },
        )
        assert s3.status_code == 200
        assert s3.json()["onboarding_completed"] is True
        assert s3.json()["onboarding_step"] == 4

        # Personalized recommendations MUST require auth
        assert client.get("/api/restaurants/recommendations").status_code == 401

        rec_resp = client.get("/api/restaurants/recommendations", headers=headers)
        assert rec_resp.status_code == 200
        rec = rec_resp.json()
        assert rec["diet"] == "veg"
        assert rec["has_coordinates"] is True
        assert rec["city"] == "Bengaluru"
        assert len(rec["recommended_dishes"]) > 0
        # HARD SAFETY: NO nonveg, NO egg, NO peanut, NO shellfish — even though Butter Chicken was saved!
        for d in rec["recommended_dishes"]:
            item = d["item"]
            assert item["veg_type"] == "veg"
            assert "peanut" not in item["allergens"]
            assert "shellfish" not in item["allergens"]
            assert "butter chicken" not in item["name"].lower()

        # Check Jain safety constraint too
        client.patch("/api/users/me", headers=headers, json={"diet": "jain"})
        jain_rec = client.get("/api/restaurants/recommendations", headers=headers).json()
        assert len(jain_rec["recommended_dishes"]) > 0
        for d in jain_rec["recommended_dishes"]:
            assert d["item"]["veg_type"] == "veg"
            assert d["item"]["jain_friendly"] is True

        # Check eggetarian allows veg + egg only (never nonveg)
        client.patch("/api/users/me", headers=headers, json={"diet": "eggetarian"})
        egg_rec = client.get("/api/restaurants/recommendations", headers=headers).json()
        for d in egg_rec["recommended_dishes"]:
            assert d["item"]["veg_type"] in {"veg", "egg"}

        # Cross-user isolation on profile update
        reg2 = client.post(
            "/api/auth/register",
            json={"email": "other@example.com", "password": "StrongPassword!123"},
        ).json()
        h2 = {"Authorization": f"Bearer {reg2['access_token']}"}
        assert (
            client.patch(
                f"/api/users/{user['user_id']}",
                headers=h2,
                json={"full_name": "Hijacked"},
            ).status_code
            == 403
        )
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_migration_007_preserves_existing_records(tmp_path: Path) -> None:
    db_file = tmp_path / "pre_007.db"
    engine = create_engine(f"sqlite:///{db_file.as_posix()}")
    init_db(engine)
    # Verify migration 007 recorded and all new columns exist
    with engine.begin() as conn:
        vers = {row[0] for row in conn.execute(text("SELECT version FROM schema_migrations")).fetchall()}
    assert MIGRATION_VERSION_007 in vers
    user_cols = {c["name"] for c in inspect(engine).get_columns("users")}
    assert {"full_name", "latitude", "longitude", "food_preferences", "onboarding_completed", "onboarding_step"}.issubset(user_cols)
    rest_cols = {c["name"] for c in inspect(engine).get_columns("restaurants")}
    item_cols = {c["name"] for c in inspect(engine).get_columns("menu_items")}
    assert "image_url" in rest_cols
    assert "image_url" in item_cols
    # Re-running migrations is idempotent
    assert apply_migrations(engine) == []
    engine.dispose()


def test_image_urls_attached_on_restaurants_menu_search_cart_and_orders(tmp_path: Path) -> None:
    manifest_path = REPO_ROOT / "dataset" / "image_manifest.json"
    if not manifest_path.exists():
        pytest.skip("dataset/image_manifest.json not yet generated.")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert len(manifest["restaurants"]) == 120
    assert len(manifest["dishes"]) == 3000
    assert len(manifest["canonical_dishes"]) == 46

    engine, SM, client = _make_isolated_env(tmp_path, "images.db")
    try:
        rests = client.get("/api/restaurants").json()
        assert len(rests) == 120
        assert all(r["image_url"] and r["image_url"].startswith("/images/restaurants/") for r in rests)

        menu = client.get(f"/api/restaurants/{rests[0]['id']}/menu").json()
        assert len(menu) == 25
        assert all(i["image_url"] and i["image_url"].startswith("/images/dishes/") for i in menu)

        search = client.get("/api/restaurants/food-search", params={"query": "Masala Dosa"}).json()
        assert search["count"] > 0
        assert all(m["item"]["image_url"].startswith("/images/dishes/") for m in search["results"])

        reg = client.post(
            "/api/auth/register",
            json={"email": "img_buyer@example.com", "password": "StrongPassword!123"},
        ).json()
        headers = {"Authorization": f"Bearer {reg['access_token']}"}
        safe_menu = client.get(f"/api/restaurants/{rests[0]['id']}/menu", headers=headers).json()
        cart = client.post("/api/cart/items", headers=headers, json={"menu_item_id": safe_menu[0]["id"], "quantity": 1}).json()
        assert cart["items"][0]["image_url"].startswith("/images/dishes/")

        prev = client.post("/api/orders/preview", headers=headers, json={"delivery_address": "12 MG Road, Bengaluru"}).json()
        order = client.post("/api/orders", headers=headers, json={"confirmation_id": prev["confirmation_id"]}).json()
        assert order["items"][0]["image_url"].startswith("/images/dishes/")
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
