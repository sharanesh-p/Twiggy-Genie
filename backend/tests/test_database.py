"""Tests for database initialization and idempotent dataset seeding."""

import sys
from pathlib import Path

from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session, sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.models.entities import MenuItem, Restaurant  # noqa: E402
from dataset.seed import seed_database  # noqa: E402


def test_database_tables_initialized(test_db_engine) -> None:
    inspector = inspect(test_db_engine)
    table_names = set(inspector.get_table_names())
    expected_tables = {
        "restaurants",
        "menu_items",
        "carts",
        "cart_items",
        "orders",
        "order_items",
        "chat_sessions",
        "chat_messages",
    }
    assert expected_tables.issubset(table_names)


def test_seed_database_populates_expected_counts_and_is_idempotent(test_db_engine) -> None:
    TestingSessionLocal = sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=test_db_engine,
        class_=Session,
    )

    with TestingSessionLocal() as session:
        first_run = seed_database(session)
        assert first_run["restaurants_created"] >= 5
        assert first_run["menu_items_created"] >= 40

        rest_count_1 = session.scalar(select(func.count(Restaurant.id)))
        item_count_1 = session.scalar(select(func.count(MenuItem.id)))

        # Second run must not insert duplicate records
        second_run = seed_database(session)
        assert second_run["restaurants_created"] == 0
        assert second_run["menu_items_created"] == 0

        rest_count_2 = session.scalar(select(func.count(Restaurant.id)))
        item_count_2 = session.scalar(select(func.count(MenuItem.id)))

        assert rest_count_2 == rest_count_1
        assert item_count_2 == item_count_1
