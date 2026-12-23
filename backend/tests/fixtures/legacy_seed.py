"""Legacy 6-restaurant fixture loader preserved exclusively for existing unit/regression tests."""

import json
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import MenuItem, Restaurant

LEGACY_DATASET_PATH = Path(__file__).resolve().parent / "legacy_restaurants.json"


def seed_legacy_database(db: Session, dataset_path: Path | None = None) -> dict[str, int]:
    """Load the compact Stage 2-6 sample fixture into an isolated test DB."""
    path = dataset_path or LEGACY_DATASET_PATH
    payload = json.loads(path.read_text(encoding="utf-8"))

    restaurants_created = 0
    menu_items_created = 0

    for entry in payload:
        existing_rest = db.scalar(select(Restaurant).where(Restaurant.name == entry["name"]))
        if existing_rest is None:
            restaurant = Restaurant(
                name=entry["name"],
                description=entry["description"],
                cuisine=entry["cuisine_type"],
                cuisine_type=entry["cuisine_type"],
                city=entry["location"],
                location=entry["location"],
                rating=entry["rating"],
                delivery_time=entry["delivery_time"],
                is_open=entry["is_available"],
                is_available=entry["is_available"],
            )
            db.add(restaurant)
            db.flush()
            restaurants_created += 1
        else:
            restaurant = existing_rest

        for item in entry.get("menu_items", []):
            existing_item = db.scalar(
                select(MenuItem).where(
                    MenuItem.restaurant_id == restaurant.id,
                    MenuItem.name == item["name"],
                )
            )
            if existing_item is None:
                is_veg = bool(item["is_vegetarian"])
                db.add(
                    MenuItem(
                        restaurant_id=restaurant.id,
                        name=item["name"],
                        description=item["description"],
                        category=item["category"],
                        veg_type="veg" if is_veg else "nonveg",
                        jain_friendly=False,
                        allergens=[],
                        price=item["price"],
                        is_vegetarian=is_veg,
                        is_available=item["is_available"],
                    )
                )
                menu_items_created += 1

    db.commit()
    return {
        "restaurants_created": restaurants_created,
        "menu_items_created": menu_items_created,
    }
