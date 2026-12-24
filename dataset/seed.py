"""Idempotent database seed script for the official Round 2 Twiggy Genie dataset."""

from collections import Counter
import json
from pathlib import Path
import sys
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

# Allow running directly as `python dataset/seed.py`
REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database.session import SessionLocal, init_db  # noqa: E402
from app.models.entities import MenuItem, Restaurant  # noqa: E402
from app.services.preference_catalog import (  # noqa: E402
    resolve_dish_image_url,
    resolve_restaurant_image_url,
)

DATASET_DIR = Path(__file__).resolve().parent
DEFAULT_RESTAURANTS_PATH = DATASET_DIR / "restaurants.json"
DEFAULT_DISHES_PATH = DATASET_DIR / "dishes.json"
DEFAULT_DATASET_PATH = DEFAULT_RESTAURANTS_PATH


def load_and_validate_dataset(
    restaurants_path: Path | None = None,
    dishes_path: Path | None = None,
    *,
    validate_official_counts: bool = True,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Load canonical JSON files and validate IDs and restaurant-to-dish integrity."""
    r_path = restaurants_path or DEFAULT_RESTAURANTS_PATH
    d_path = dishes_path or (
        r_path.parent / "dishes.json" if restaurants_path else DEFAULT_DISHES_PATH
    )

    restaurants = json.loads(r_path.read_text(encoding="utf-8"))
    dishes = json.loads(d_path.read_text(encoding="utf-8"))

    if not isinstance(restaurants, list) or not isinstance(dishes, list):
        raise ValueError("restaurants.json and dishes.json must contain JSON arrays.")

    restaurant_ids = [r["id"] for r in restaurants]
    if len(restaurant_ids) != len(set(restaurant_ids)):
        raise ValueError("Duplicate restaurant dataset IDs detected.")
    restaurant_id_set = set(restaurant_ids)

    dish_ids = [d["id"] for d in dishes]
    if len(dish_ids) != len(set(dish_ids)):
        raise ValueError("Duplicate dish dataset IDs detected.")

    per_restaurant_counts: Counter[str] = Counter()
    for dish in dishes:
        rid = dish.get("restaurant_id")
        if rid not in restaurant_id_set:
            raise ValueError(
                f"Dish {dish.get('id')} references unknown restaurant_id '{rid}'."
            )
        per_restaurant_counts[rid] += 1

    if validate_official_counts:
        if len(restaurants) != 120:
            raise ValueError(f"Expected 120 restaurants in official dataset, found {len(restaurants)}.")
        if len(dishes) != 3000:
            raise ValueError(f"Expected 3000 dishes in official dataset, found {len(dishes)}.")
        bad_counts = {
            rid: per_restaurant_counts[rid]
            for rid in restaurant_ids
            if per_restaurant_counts[rid] != 25
        }
        if bad_counts:
            raise ValueError(f"Expected 25 dishes per restaurant, found mismatch: {bad_counts}")

    return restaurants, dishes


def seed_database(
    db: Session,
    dataset_path: Path | None = None,
    dishes_path: Path | None = None,
    *,
    validate_official_counts: bool = True,
) -> dict[str, int]:
    """Idempotently seed restaurants and dishes keyed by official dataset_id."""
    restaurants_data, dishes_data = load_and_validate_dataset(
        restaurants_path=dataset_path,
        dishes_path=dishes_path,
        validate_official_counts=validate_official_counts,
    )

    restaurants_created = 0
    restaurants_updated = 0
    menu_items_created = 0
    menu_items_updated = 0

    existing_rests = list(db.scalars(select(Restaurant)).all())
    by_rest_dataset_id: dict[str, Restaurant] = {
        r.dataset_id: r for r in existing_rests if r.dataset_id
    }
    by_rest_name: dict[str, Restaurant] = {r.name: r for r in existing_rests}

    dataset_id_to_restaurant: dict[str, Restaurant] = {}
    new_restaurants: list[Restaurant] = []

    for r in restaurants_data:
        r_dataset_id = str(r["id"])
        existing = by_rest_dataset_id.get(r_dataset_id) or by_rest_name.get(r["name"])

        target_values = {
            "dataset_id": r_dataset_id,
            "name": r["name"],
            "city": r["city"],
            "cuisine": r["cuisine"],
            "cuisine_type": r["cuisine"],
            "description": r["description"],
            "location": r["city"],
            "latitude": float(r["lat"]),
            "longitude": float(r["lng"]),
            "rating": float(r["rating"]),
            "opening_hours": r["open_hours"],
            "is_open": bool(r["is_open"]),
            "is_available": bool(r["is_open"]),
            "price_band": int(r["price_band"]),
            "image_url": resolve_restaurant_image_url(r_dataset_id),
        }

        if existing is None:
            rest_obj = Restaurant(**target_values, delivery_time=None)
            new_restaurants.append(rest_obj)
            dataset_id_to_restaurant[r_dataset_id] = rest_obj
            restaurants_created += 1
        else:
            changed = False
            for field, value in target_values.items():
                if getattr(existing, field) != value:
                    setattr(existing, field, value)
                    changed = True
            if changed:
                restaurants_updated += 1
            dataset_id_to_restaurant[r_dataset_id] = existing

    if new_restaurants:
        db.add_all(new_restaurants)
    db.flush()

    existing_items = list(db.scalars(select(MenuItem)).all())
    by_item_dataset_id: dict[str, MenuItem] = {
        item.dataset_id: item for item in existing_items if item.dataset_id
    }

    new_items: list[MenuItem] = []
    for d in dishes_data:
        d_dataset_id = str(d["id"])
        parent_restaurant = dataset_id_to_restaurant[str(d["restaurant_id"])]
        veg_type = str(d["veg_type"])
        target_allergens = list(d["allergens"])

        target_values = {
            "dataset_id": d_dataset_id,
            "restaurant_id": parent_restaurant.id,
            "name": d["name"],
            "veg_type": veg_type,
            "is_vegetarian": veg_type == "veg",
            "jain_friendly": bool(d["jain_friendly"]),
            "spice_level": int(d["spice_level"]),
            "allergens": target_allergens,
            "allergens_verified": True,
            "price": float(d["price"]),
            "prep_minutes": int(d["prep_minutes"]),
            "rating": float(d["rating"]),
            "image_url": resolve_dish_image_url(d_dataset_id, d["name"]),
        }

        existing_item = by_item_dataset_id.get(d_dataset_id)
        if existing_item is None:
            item_obj = MenuItem(
                **target_values,
                description=None,
                category=None,
                is_available=True,
            )
            new_items.append(item_obj)
            menu_items_created += 1
        else:
            changed = False
            for field, value in target_values.items():
                current = getattr(existing_item, field)
                if field == "price":
                    if float(current) != float(value):
                        setattr(existing_item, field, value)
                        changed = True
                elif current != value:
                    setattr(existing_item, field, value)
                    changed = True
            if changed:
                menu_items_updated += 1

    if new_items:
        db.add_all(new_items)

    db.commit()
    return {
        "restaurants_created": restaurants_created,
        "restaurants_updated": restaurants_updated,
        "menu_items_created": menu_items_created,
        "menu_items_updated": menu_items_updated,
    }


def main() -> None:
    """Initialize schema safely and run idempotent official dataset seeding."""
    init_db()
    with SessionLocal() as db:
        summary = seed_database(db)
    print(f"Seed complete: {summary}")


if __name__ == "__main__":
    main()
