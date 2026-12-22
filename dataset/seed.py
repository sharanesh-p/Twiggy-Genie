"""Idempotent database seed script for Twiggy Genie restaurant & menu catalog."""

import json
import sys
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database.session import SessionLocal, init_db  # noqa: E402
from app.models.entities import MenuItem, Restaurant  # noqa: E402

DEFAULT_DATASET_PATH = Path(__file__).resolve().parent / "restaurants.json"


def seed_database(db: Session, dataset_path: Path | None = None) -> dict[str, int]:
    """Load restaurants and menu items into the DB without creating duplicates."""
    source_path = dataset_path or DEFAULT_DATASET_PATH
    with source_path.open("r", encoding="utf-8") as f:
        restaurants_data = json.load(f)

    restaurants_created = 0
    menu_items_created = 0

    for rest_payload in restaurants_data:
        existing_rest = db.scalar(
            select(Restaurant).where(Restaurant.name == rest_payload["name"])
        )
        if existing_rest is None:
            restaurant = Restaurant(
                name=rest_payload["name"],
                description=rest_payload["description"],
                cuisine_type=rest_payload["cuisine_type"],
                location=rest_payload["location"],
                rating=rest_payload["rating"],
                delivery_time=rest_payload["delivery_time"],
                is_available=rest_payload["is_available"],
            )
            db.add(restaurant)
            db.flush()
            restaurants_created += 1
        else:
            restaurant = existing_rest
            restaurant.description = rest_payload["description"]
            restaurant.cuisine_type = rest_payload["cuisine_type"]
            restaurant.location = rest_payload["location"]
            restaurant.rating = rest_payload["rating"]
            restaurant.delivery_time = rest_payload["delivery_time"]
            restaurant.is_available = rest_payload["is_available"]

        for item_payload in rest_payload.get("menu_items", []):
            existing_item = db.scalar(
                select(MenuItem).where(
                    MenuItem.restaurant_id == restaurant.id,
                    MenuItem.name == item_payload["name"],
                )
            )
            if existing_item is None:
                menu_item = MenuItem(
                    restaurant_id=restaurant.id,
                    name=item_payload["name"],
                    description=item_payload["description"],
                    category=item_payload["category"],
                    price=item_payload["price"],
                    is_vegetarian=item_payload["is_vegetarian"],
                    is_available=item_payload["is_available"],
                )
                db.add(menu_item)
                menu_items_created += 1
            else:
                existing_item.description = item_payload["description"]
                existing_item.category = item_payload["category"]
                existing_item.price = item_payload["price"]
                existing_item.is_vegetarian = item_payload["is_vegetarian"]
                existing_item.is_available = item_payload["is_available"]

    db.commit()
    return {
        "restaurants_created": restaurants_created,
        "menu_items_created": menu_items_created,
    }


def main() -> None:
    """Initialize tables and run the idempotent seed script."""
    init_db()
    with SessionLocal() as db:
        summary = seed_database(db)
    print(
        "Database seed complete: "
        f"{summary['restaurants_created']} restaurants created, "
        f"{summary['menu_items_created']} menu items created."
    )


if __name__ == "__main__":
    main()
