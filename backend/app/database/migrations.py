"""Non-destructive, versioned schema migrations compatible with SQLite and PostgreSQL."""

from datetime import datetime, timezone
import logging

from sqlalchemy import Engine, inspect, text

logger = logging.getLogger(__name__)

MIGRATION_VERSION_001 = "001_official_dataset_schema"


def _apply_001_official_dataset_schema(engine: Engine) -> None:
    """Safely extend restaurants and menu_items without dropping tables or losing rows."""
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    dialect = engine.dialect.name

    with engine.begin() as conn:
        if "restaurants" in tables:
            existing_rest_cols = {c["name"] for c in inspector.get_columns("restaurants")}
            added_rest_is_open = False
            rest_additions = [
                ("dataset_id", "VARCHAR(32)"),
                ("city", "VARCHAR(100) NOT NULL DEFAULT ''"),
                ("cuisine", "VARCHAR(100) NOT NULL DEFAULT ''"),
                ("latitude", "FLOAT"),
                ("longitude", "FLOAT"),
                ("opening_hours", "VARCHAR(50)"),
                ("is_open", "BOOLEAN NOT NULL DEFAULT TRUE"),
                ("price_band", "INTEGER"),
            ]
            for col_name, col_def in rest_additions:
                if col_name not in existing_rest_cols:
                    conn.execute(text(f"ALTER TABLE restaurants ADD COLUMN {col_name} {col_def}"))
                    if col_name == "is_open":
                        added_rest_is_open = True

            # Synchronize legacy rows only when newly upgraded
            if "city" not in existing_rest_cols and "location" in existing_rest_cols:
                conn.execute(text("UPDATE restaurants SET city = location WHERE city = ''"))
            if "cuisine" not in existing_rest_cols and "cuisine_type" in existing_rest_cols:
                conn.execute(text("UPDATE restaurants SET cuisine = cuisine_type WHERE cuisine = ''"))
            if added_rest_is_open and "is_available" in existing_rest_cols:
                conn.execute(text("UPDATE restaurants SET is_open = is_available"))

            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS ix_restaurants_dataset_id "
                    "ON restaurants (dataset_id)"
                )
            )
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_restaurants_city ON restaurants (city)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_restaurants_cuisine ON restaurants (cuisine)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_restaurants_is_open ON restaurants (is_open)"))

            if dialect == "postgresql":
                conn.execute(text("ALTER TABLE restaurants ALTER COLUMN delivery_time DROP NOT NULL"))

        if "menu_items" in tables:
            existing_item_cols = {c["name"] for c in inspector.get_columns("menu_items")}
            added_veg_type = False
            item_additions = [
                ("dataset_id", "VARCHAR(32)"),
                ("veg_type", "VARCHAR(20) NOT NULL DEFAULT 'veg'"),
                ("jain_friendly", "BOOLEAN NOT NULL DEFAULT FALSE"),
                ("spice_level", "INTEGER"),
                ("allergens", "JSON NOT NULL DEFAULT '[]'"),
                ("prep_minutes", "INTEGER"),
                ("rating", "FLOAT"),
            ]
            for col_name, col_def in item_additions:
                if col_name not in existing_item_cols:
                    conn.execute(text(f"ALTER TABLE menu_items ADD COLUMN {col_name} {col_def}"))
                    if col_name == "veg_type":
                        added_veg_type = True

            if added_veg_type and "is_vegetarian" in existing_item_cols:
                conn.execute(
                    text(
                        "UPDATE menu_items SET veg_type = CASE "
                        "WHEN is_vegetarian THEN 'veg' ELSE 'nonveg' END"
                    )
                )

            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS ix_menu_items_dataset_id "
                    "ON menu_items (dataset_id)"
                )
            )
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_menu_items_name ON menu_items (name)"))
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_menu_items_restaurant_name "
                    "ON menu_items (restaurant_id, name)"
                )
            )
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_menu_items_veg_type ON menu_items (veg_type)"))
            conn.execute(
                text("CREATE INDEX IF NOT EXISTS ix_menu_items_jain_friendly ON menu_items (jain_friendly)")
            )

            if dialect == "postgresql":
                conn.execute(
                    text(
                        "ALTER TABLE menu_items DROP CONSTRAINT IF EXISTS uq_menu_item_restaurant_name"
                    )
                )
                conn.execute(text("ALTER TABLE menu_items ALTER COLUMN description DROP NOT NULL"))
                conn.execute(text("ALTER TABLE menu_items ALTER COLUMN category DROP NOT NULL"))


MIGRATIONS = [
    (
        MIGRATION_VERSION_001,
        "Add official Round 2 restaurant and dish dataset columns and indexes",
        _apply_001_official_dataset_schema,
    ),
]


def apply_migrations(engine: Engine) -> list[str]:
    """Run any unapplied versioned schema migrations non-destructively.

    Returns the list of migration versions newly applied during this call.
    """
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "version VARCHAR(64) PRIMARY KEY, "
                "description VARCHAR(255) NOT NULL, "
                "applied_at VARCHAR(64) NOT NULL"
                ")"
            )
        )
        applied_rows = conn.execute(text("SELECT version FROM schema_migrations")).fetchall()
        applied_versions = {row[0] for row in applied_rows}

    newly_applied: list[str] = []
    for version, description, fn in MIGRATIONS:
        if version in applied_versions:
            continue
        logger.info("Applying schema migration %s: %s", version, description)
        fn(engine)
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO schema_migrations (version, description, applied_at) "
                    "VALUES (:version, :description, :applied_at)"
                ),
                {
                    "version": version,
                    "description": description,
                    "applied_at": datetime.now(timezone.utc).isoformat(),
                },
            )
        newly_applied.append(version)

    return newly_applied
