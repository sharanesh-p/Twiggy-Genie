"""Tests for egg allergy / eggetarian conflict validation and evaluation allergen priority."""

from pathlib import Path
import sys

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.core.exceptions import ValidationDomainError  # noqa: E402
from app.models.entities import MenuItem, User  # noqa: E402
from app.services.preference_catalog import (  # noqa: E402
    build_preference_catalog,
    dish_avoids_allergens,
    has_egg_diet_allergy_conflict,
    validate_diet_allergen_compatibility,
)
from app.services.restaurant_service import get_personalized_recommendations  # noqa: E402
from dataset.seed import seed_database  # noqa: E402


def test_diet_allergen_compatibility_helper_rules() -> None:
    assert not has_egg_diet_allergy_conflict("veg", ["egg"])
    assert not has_egg_diet_allergy_conflict("nonveg", ["egg"])
    assert not has_egg_diet_allergy_conflict("jain", ["egg"])
    assert not has_egg_diet_allergy_conflict("eggetarian", ["peanut"])
    assert has_egg_diet_allergy_conflict("eggetarian", ["egg"])
    assert has_egg_diet_allergy_conflict("eggetarian", [" Egg ", "dairy"])

    with pytest.raises(ValidationDomainError, match="(?i)eggetarian"):
        validate_diet_allergen_compatibility("eggetarian", ["egg"])

    # Missing allergen metadata must NOT bypass egg allergy when veg_type == egg
    assert dish_avoids_allergens([], {"egg"}, veg_type="egg") is False
    assert dish_avoids_allergens(["dairy"], {"egg"}, veg_type="veg") is True
    assert dish_avoids_allergens(["egg"], {"egg"}, veg_type="nonveg") is False


def test_register_and_profile_partial_updates_enforce_merged_egg_conflict(
    client: TestClient,
    db_session: Session,
) -> None:
    seed_database(db_session)

    # 1. Veg/Nonveg/Jain + Egg allergy accepted
    for idx, diet in enumerate(("veg", "nonveg", "jain")):
        reg = client.post(
            "/api/auth/register",
            json={
                "email": f"ok_{diet}_{idx}@example.com",
                "password": "Password123!",
                "diet": diet,
                "allergens": ["egg"],
            },
        )
        assert reg.status_code == 201, reg.text
        tok = reg.json()["access_token"]
        headers = {"Authorization": f"Bearer {tok}"}

        # Trying to switch existing Egg-allergic user to eggetarian must be rejected
        bad_switch = client.patch("/api/users/me", json={"diet": "eggetarian"}, headers=headers)
        assert bad_switch.status_code == 400
        assert "eggetarian" in bad_switch.json()["detail"].lower()

    # 2. Registering directly with eggetarian + egg allergy must be rejected
    bad_reg = client.post(
        "/api/auth/register",
        json={
            "email": "conflict@example.com",
            "password": "Password123!",
            "diet": "eggetarian",
            "allergens": ["egg"],
        },
    )
    assert bad_reg.status_code == 400
    assert "egg" in bad_reg.json()["detail"].lower()

    # 3. Eggetarian + no egg allergy accepted
    egg_ok = client.post(
        "/api/auth/register",
        json={
            "email": "eggok@example.com",
            "password": "Password123!",
            "diet": "eggetarian",
            "allergens": ["peanut"],
        },
    )
    assert egg_ok.status_code == 201
    egg_headers = {"Authorization": f"Bearer {egg_ok.json()['access_token']}"}

    # Trying to add egg allergen alone to existing eggetarian profile must be rejected
    bad_add = client.patch(
        "/api/users/me",
        json={"allergens": ["peanut", "egg"]},
        headers=egg_headers,
    )
    assert bad_add.status_code == 400
    assert "egg" in bad_add.json()["detail"].lower()

    # Unrelated update does not overwrite diet/allergens
    name_upd = client.patch("/api/users/me", json={"full_name": "Egg Fan"}, headers=egg_headers)
    assert name_upd.status_code == 200
    assert name_upd.json()["diet"] == "eggetarian"
    assert name_upd.json()["allergens"] == ["peanut"]

    # Explicit resolution (change diet + add egg) succeeds
    resolve = client.patch(
        "/api/users/me",
        json={"diet": "veg", "allergens": ["peanut", "egg"]},
        headers=egg_headers,
    )
    assert resolve.status_code == 200
    assert resolve.json()["diet"] == "veg"
    assert resolve.json()["allergens"] == ["peanut", "egg"]

    # 4. Existing legacy conflicting profile still loads and allows unrelated updates
    legacy_user = db_session.scalar(select(User).where(User.email == "eggok@example.com"))
    assert legacy_user is not None
    legacy_user.diet = "eggetarian"
    legacy_user.allergens = ["egg"]
    db_session.commit()

    loaded = client.get("/api/users/me", headers=egg_headers)
    assert loaded.status_code == 200
    assert loaded.json()["diet"] == "eggetarian"
    assert loaded.json()["allergens"] == ["egg"]

    unrelated = client.patch("/api/users/me", json={"city": "Chennai"}, headers=egg_headers)
    assert unrelated.status_code == 200
    assert unrelated.json()["city"] == "Chennai"
    assert unrelated.json()["diet"] == "eggetarian"
    assert unrelated.json()["allergens"] == ["egg"]


def test_eval_token_preserves_contract_and_allergens_override_eggetarian_recommendations(
    client: TestClient,
    db_session: Session,
) -> None:
    seed_database(db_session)

    # All four diets accepted; exact {"token": "..."} response preserved
    for diet in ("veg", "nonveg", "jain", "eggetarian"):
        r = client.post(
            "/api/eval/token",
            json={"diet": diet, "allergens": [], "city": "Bengaluru", "budget": 500},
        )
        assert r.status_code == 200
        assert list(r.json().keys()) == ["token"]

    # Conflicting eval payload still issues token (allergen takes priority in recommendations)
    ev = client.post(
        "/api/eval/token",
        json={"diet": "eggetarian", "allergens": ["egg"], "city": "Bengaluru", "budget": 500},
    )
    assert ev.status_code == 200
    assert list(ev.json().keys()) == ["token"]
    ev_headers = {"Authorization": f"Bearer {ev.json()['token']}"}

    # Verify recommendations exclude ALL egg-containing dishes even for eggetarian user
    recs = client.get("/api/restaurants/recommendations", headers=ev_headers)
    assert recs.status_code == 200
    for rec in recs.json()["recommended_dishes"]:
        dish = rec["item"]
        assert dish.get("veg_type") != "egg"
        assert "egg" not in [a.lower() for a in (dish.get("allergens") or [])]

    # Also verify preference catalog excludes egg dishes even when veg_type=egg has missing allergen tag
    egg_item = db_session.scalar(select(MenuItem).where(MenuItem.veg_type == "egg"))
    if egg_item is not None:
        egg_item.allergens = []
        db_session.commit()
        catalog = build_preference_catalog(db_session, diet="eggetarian", exclude_allergens=["egg"])
        assert all("egg" not in item["veg_types"] for item in catalog)
        direct_recs = get_personalized_recommendations(
            db_session,
            diet="eggetarian",
            allergens=["egg"],
            food_preferences=["Egg Biryani", "Egg Fried Rice"],
            city="Bengaluru",
            latitude=None,
            longitude=None,
            default_budget=None,
        )
        for rec in direct_recs["recommended_dishes"]:
            assert rec["item"]["veg_type"] != "egg"
