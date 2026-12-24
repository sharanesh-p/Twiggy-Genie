"""Tests for the official 46-dish preference catalog, legacy exclusion, and image manifest integrity."""

from pathlib import Path
import sys

import pytest
from sqlalchemy.orm import Session

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.core.exceptions import ValidationDomainError  # noqa: E402
from app.models.entities import MenuItem, Restaurant  # noqa: E402
from app.services.preference_catalog import (  # noqa: E402
    build_preference_catalog,
    is_valid_image_url,
    normalize_base_dish_name,
    resolve_dish_image_url,
    resolve_restaurant_image_url,
    validate_and_normalize_food_preferences,
)
from dataset.seed import seed_database  # noqa: E402
from scripts.validate_image_manifest import validate_manifest  # noqa: E402


def test_official_catalog_excludes_legacy_rows_and_preserves_46_canonical_dishes(
    db_session: Session,
) -> None:
    """Even when legacy restaurants/dishes coexist in the DB, catalog must contain ONLY 46 official dishes."""
    seed_database(db_session)

    # Inject legacy records mimicking pre-dataset local SQLite rows (dataset_id=None)
    legacy_rest = Restaurant(
        name="Legacy Test Cafe",
        description="Old fixture restaurant",
        cuisine_type="Italian",
        location="Indiranagar",
        rating=4.2,
        delivery_time=25,
        is_available=True,
        is_open=True,
        dataset_id=None,
        image_url=None,
    )
    db_session.add(legacy_rest)
    db_session.flush()

    for legacy_name in (
        "Idli Vada Combo",
        "Madras Filter Coffee",
        "Malabar Parotta",
        "Mango Lassi",
        "Margherita Classica",
    ):
        db_session.add(
            MenuItem(
                restaurant_id=legacy_rest.id,
                name=legacy_name,
                description="Legacy item",
                category="Legacy",
                price=120.0,
                is_vegetarian=True,
                veg_type="veg",
                is_available=True,
                dataset_id=None,
                image_url=None,
            )
        )
    db_session.commit()

    catalog = build_preference_catalog(db_session)
    names = {item["name"] for item in catalog}

    assert len(catalog) == 46
    assert "Veg Thali (Coastal)" in names
    for legacy_name in (
        "Idli Vada Combo",
        "Madras Filter Coffee",
        "Malabar Parotta",
        "Mango Lassi",
        "Margherita Classica",
    ):
        assert legacy_name not in names
    assert all(item["image_url"] for item in catalog)
    assert all(str(item["sample_dataset_id"]).startswith("D") for item in catalog)

    # Legacy DB rows were NOT deleted
    assert db_session.query(MenuItem).filter(MenuItem.dataset_id.is_(None)).count() >= 5

    # Invalid legacy preferences are rejected cleanly
    with pytest.raises(ValidationDomainError, match="Unsupported food preference"):
        validate_and_normalize_food_preferences(db_session, ["Masala Dosa", "Margherita Classica"])

    # Valid serving variants normalize cleanly
    assert validate_and_normalize_food_preferences(
        db_session,
        ["Masala Dosa (Special)", "Veg Thali (Coastal)", "masala dosa (regular)"],
    ) == ["Masala Dosa", "Veg Thali (Coastal)"]


def test_catalog_search_diet_and_allergen_filtering(db_session: Session) -> None:
    seed_database(db_session)

    dosa_matches = build_preference_catalog(db_session, search="dosa")
    assert {i["name"] for i in dosa_matches} == {"Masala Dosa", "Mysore Masala Dosa"}

    jain_items = build_preference_catalog(db_session, diet="jain")
    assert len(jain_items) > 0
    assert all(i["jain_friendly"] is True and "veg" in i["veg_types"] for i in jain_items)

    peanut_free = build_preference_catalog(db_session, exclude_allergens=["peanut"])
    assert all("peanut" not in i["allergens"] for i in peanut_free)


def test_variant_normalization_and_image_resolver_prefers_manifest_over_stale_db_url() -> None:
    assert normalize_base_dish_name("Masala Dosa (Regular)") == "Masala Dosa"
    assert normalize_base_dish_name("Masala Dosa (Special)") == "Masala Dosa"
    assert normalize_base_dish_name("Veg Thali (Coastal)") == "Veg Thali (Coastal)"
    assert normalize_base_dish_name("Veg Thali (Coastal) (Combo)") == "Veg Thali (Coastal)"

    assert is_valid_image_url("/images/dishes/masala-dosa.webp") is True
    assert is_valid_image_url("https://example.com/photo.webp") is True
    assert is_valid_image_url("//evil.example/photo.webp") is False
    assert is_valid_image_url("javascript:alert(1)") is False
    assert is_valid_image_url("   ") is False
    assert is_valid_image_url("/images/bad path.webp") is False

    # Stale/broken DB URL must NOT override authoritative official manifest entry
    rest_url = resolve_restaurant_image_url("R001", stored_image_url="https://broken.example/404.jpg")
    assert rest_url == "/images/restaurants/south-indian-2.webp"

    dish_url = resolve_dish_image_url(
        "D0001",
        name="Mysore Masala Dosa (Special)",
        stored_image_url="https://broken.example/stale.jpg",
    )
    assert dish_url == "/images/dishes/mysore-masala-dosa.webp"

    # Legacy item without manifest entry falls back to validated stored_image_url
    assert (
        resolve_dish_image_url(None, name="Custom Dish", stored_image_url="/images/custom.webp")
        == "/images/custom.webp"
    )
    assert resolve_dish_image_url(None, name="Custom Dish", stored_image_url="//bad/url.webp") is None


def test_image_manifest_covers_all_official_restaurants_dishes_and_local_assets() -> None:
    report = validate_manifest(check_remote=False)
    assert report["valid"] is True, report
    assert report["official_restaurants"] == 120
    assert report["mapped_restaurants"] == 120
    assert report["official_dishes"] == 3000
    assert report["mapped_dishes"] == 3000
    assert report["official_canonical_dishes"] == 46
    assert report["mapped_canonical_dishes"] == 46
    assert report["missing_local_assets"] == []
    assert report["malformed_urls"] == []
    assert report["variant_mismatches"] == []
    assert report["local_assets_verified"] == 60
