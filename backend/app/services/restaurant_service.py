"""Service functions for restaurant and menu queries."""

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.exceptions import NotFoundError
from app.models.entities import MenuItem, Restaurant


def list_restaurants(
    db: Session,
    cuisine: str | None = None,
    location: str | None = None,
    is_available: bool | None = None,
    search: str | None = None,
) -> list[Restaurant]:
    """Return restaurants filtered by optional cuisine, location, availability, or search query."""
    stmt = select(Restaurant)

    if cuisine:
        stmt = stmt.where(Restaurant.cuisine_type.ilike(f"%{cuisine.strip()}%"))
    if location:
        stmt = stmt.where(Restaurant.location.ilike(f"%{location.strip()}%"))
    if is_available is not None:
        stmt = stmt.where(Restaurant.is_available.is_(is_available))
    if search:
        term = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                Restaurant.name.ilike(term),
                Restaurant.description.ilike(term),
                Restaurant.cuisine_type.ilike(term),
            )
        )

    stmt = stmt.order_by(Restaurant.rating.desc(), Restaurant.id.asc())
    return list(db.scalars(stmt).all())


def get_restaurant(db: Session, restaurant_id: int) -> Restaurant:
    """Return restaurant details with menu items or raise NotFoundError."""
    stmt = (
        select(Restaurant)
        .options(selectinload(Restaurant.menu_items))
        .where(Restaurant.id == restaurant_id)
    )
    restaurant = db.scalar(stmt)
    if restaurant is None:
        raise NotFoundError(f"Restaurant with id {restaurant_id} was not found.")
    return restaurant


def get_restaurant_menu(
    db: Session,
    restaurant_id: int,
    category: str | None = None,
    is_vegetarian: bool | None = None,
    is_available: bool | None = None,
) -> list[MenuItem]:
    """Return menu items for a restaurant, validating that the restaurant exists."""
    restaurant_exists = db.scalar(select(Restaurant.id).where(Restaurant.id == restaurant_id))
    if restaurant_exists is None:
        raise NotFoundError(f"Restaurant with id {restaurant_id} was not found.")

    stmt = select(MenuItem).where(MenuItem.restaurant_id == restaurant_id)

    if category:
        stmt = stmt.where(MenuItem.category.ilike(f"%{category.strip()}%"))
    if is_vegetarian is not None:
        stmt = stmt.where(MenuItem.is_vegetarian.is_(is_vegetarian))
    if is_available is not None:
        stmt = stmt.where(MenuItem.is_available.is_(is_available))

    stmt = stmt.order_by(MenuItem.category.asc(), MenuItem.id.asc())
    return list(db.scalars(stmt).all())
