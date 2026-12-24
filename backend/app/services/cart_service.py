"""Service functions for authenticated, concurrency-safe shopping cart management.

Concurrency strategy:
- Database enforces UNIQUE(user_id) on carts and UNIQUE(cart_id, menu_item_id) on cart_items.
- On PostgreSQL, cart and cart-item lookups use SELECT ... FOR UPDATE row locks inside the
  request transaction.
- On SQLite, connections enable PRAGMA busy_timeout=5000 and writers serialize cleanly.
- Quantity increments use an atomic conditional SQL UPDATE (quantity = quantity + delta WHERE
  quantity + delta <= MAX_ITEM_QUANTITY) instead of unsafe Python read-then-write math,
  preventing lost updates and duplicate cart_items rows under concurrent requests.
"""

from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationDomainError,
)
from app.models.entities import Cart, CartItem, MenuItem, Restaurant
from app.schemas.cart import (
    AddCartItemRequest,
    CartItemResponse,
    CartResponse,
    UpdateCartItemRequest,
)
from app.services.preference_catalog import resolve_dish_image_url
from app.services.safety_service import (
    TrustedSafetyContext,
    assert_dish_safe,
    load_trusted_safety_context,
)

MAX_ITEM_QUANTITY = 50


def _to_money(value: Decimal | float | int | str) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _is_postgresql(db: Session) -> bool:
    return db.bind is not None and db.bind.dialect.name == "postgresql"


def _assert_restaurant_open(restaurant: Restaurant) -> None:
    """Enforce closed-restaurant rejection using both is_open and is_available."""
    if not restaurant.is_open or not restaurant.is_available:
        raise ConflictError(f"Restaurant '{restaurant.name}' is currently closed/unavailable.")


def _load_cart_by_user(db: Session, user_id: str, *, for_update: bool = False) -> Cart | None:
    stmt = (
        select(Cart)
        .options(
            selectinload(Cart.restaurant),
            selectinload(Cart.items).selectinload(CartItem.menu_item),
        )
        .where(Cart.user_id == user_id)
    )
    if for_update and _is_postgresql(db):
        stmt = stmt.with_for_update()
    return db.scalar(stmt)


def _build_cart_response(cart: Cart | None, user_id: str) -> CartResponse:
    if cart is None or not cart.items:
        return CartResponse(
            id=cart.id if cart is not None else None,
            user_id=user_id,
            restaurant_id=None,
            restaurant_name=None,
            items=[],
            item_count=0,
            total_amount=0.0,
        )

    item_responses: list[CartItemResponse] = []
    total_dec = Decimal("0.00")
    item_count = 0

    for item in cart.items:
        unit_price_dec = _to_money(item.menu_item.price)
        subtotal_dec = _to_money(unit_price_dec * item.quantity)
        total_dec = _to_money(total_dec + subtotal_dec)
        item_count += item.quantity
        item_responses.append(
            CartItemResponse(
                id=item.id,
                menu_item_id=item.menu_item_id,
                item_name=item.menu_item.name,
                is_vegetarian=item.menu_item.veg_type == "veg",
                veg_type=item.menu_item.veg_type,
                quantity=item.quantity,
                unit_price=float(unit_price_dec),
                subtotal=float(subtotal_dec),
                image_url=resolve_dish_image_url(
                    item.menu_item.dataset_id,
                    item.menu_item.name,
                    item.menu_item.image_url,
                ),
            )
        )

    return CartResponse(
        id=cart.id,
        user_id=cart.user_id,
        restaurant_id=cart.restaurant_id,
        restaurant_name=cart.restaurant.name if cart.restaurant else None,
        items=item_responses,
        item_count=item_count,
        total_amount=float(total_dec),
    )


def get_cart(db: Session, user_id: str) -> CartResponse:
    """Return the active cart for the authenticated user."""
    cleaned_user_id = user_id.strip()
    cart = _load_cart_by_user(db, cleaned_user_id)
    return _build_cart_response(cart, cleaned_user_id)


def _atomic_increment_cart_item(
    db: Session,
    cart_id: int,
    menu_item_id: int,
    delta: int,
    authoritative_price: float,
) -> bool:
    """Atomically increment quantity if row exists and stays <= MAX_ITEM_QUANTITY.

    Returns True if incremented, False if row does not exist.
    Raises ValidationDomainError if row exists but increment would exceed MAX_ITEM_QUANTITY.
    """
    upd_stmt = (
        update(CartItem)
        .where(
            CartItem.cart_id == cart_id,
            CartItem.menu_item_id == menu_item_id,
            CartItem.quantity + delta <= MAX_ITEM_QUANTITY,
        )
        .values(
            quantity=CartItem.quantity + delta,
            unit_price=authoritative_price,
        )
    )
    res = db.execute(upd_stmt)
    if res.rowcount == 1:
        return True

    exists = db.scalar(
        select(CartItem.id).where(
            CartItem.cart_id == cart_id,
            CartItem.menu_item_id == menu_item_id,
        )
    )
    if exists is not None:
        raise ValidationDomainError(f"Maximum quantity per item is {MAX_ITEM_QUANTITY}.")
    return False


def add_item_to_cart(
    db: Session,
    payload: AddCartItemRequest,
    *,
    authenticated_user_id: str | None = None,
    safety_context: TrustedSafetyContext | None = None,
) -> CartResponse:
    """Add a menu item to the authenticated user's cart safely under concurrent calls."""
    effective_user_id = (authenticated_user_id or payload.user_id or "").strip()
    if not effective_user_id:
        raise ValidationDomainError("user_id must not be empty.")
    if payload.user_id is not None and authenticated_user_id is not None:
        if payload.user_id.strip() != authenticated_user_id.strip():
            raise ForbiddenError("Supplied user_id does not match authenticated user.")

    trusted_context = load_trusted_safety_context(
        db,
        effective_user_id,
        provided_context=safety_context,
    )

    for attempt in range(3):
        menu_item = db.scalar(
            select(MenuItem)
            .options(selectinload(MenuItem.restaurant))
            .where(MenuItem.id == payload.menu_item_id)
        )
        if menu_item is None:
            raise NotFoundError(f"Menu item with id {payload.menu_item_id} was not found.")

        _assert_restaurant_open(menu_item.restaurant)

        if not menu_item.is_available:
            raise ConflictError(f"Menu item '{menu_item.name}' is currently unavailable.")

        assert_dish_safe(trusted_context, menu_item)

        authoritative_price = float(_to_money(menu_item.price))

        try:
            cart = _load_cart_by_user(db, effective_user_id, for_update=True)
            if cart is None:
                cart = Cart(user_id=effective_user_id, restaurant_id=menu_item.restaurant_id)
                db.add(cart)
                db.flush()
            else:
                for existing_item in cart.items:
                    assert_dish_safe(
                        trusted_context,
                        existing_item.menu_item,
                        cart_conflict=True,
                    )
                if (
                    cart.items
                    and cart.restaurant_id is not None
                    and cart.restaurant_id != menu_item.restaurant_id
                ):
                    raise ConflictError(
                        "Cart already contains items from another restaurant. "
                        "Remove existing items before adding from a different restaurant."
                    )
                cart.restaurant_id = menu_item.restaurant_id

            incremented = _atomic_increment_cart_item(
                db=db,
                cart_id=cart.id,
                menu_item_id=menu_item.id,
                delta=payload.quantity,
                authoritative_price=authoritative_price,
            )
            if not incremented:
                db.add(
                    CartItem(
                        cart_id=cart.id,
                        menu_item_id=menu_item.id,
                        quantity=payload.quantity,
                        unit_price=authoritative_price,
                    )
                )

            db.commit()
            db.expire_all()
            refreshed_cart = _load_cart_by_user(db, effective_user_id)
            return _build_cart_response(refreshed_cart, effective_user_id)
        except IntegrityError:
            db.rollback()
            if attempt == 2:
                raise ConflictError("Concurrent cart update conflict. Please retry.")

    refreshed_cart = _load_cart_by_user(db, effective_user_id)
    return _build_cart_response(refreshed_cart, effective_user_id)


def update_cart_item(
    db: Session,
    cart_item_id: int,
    payload: UpdateCartItemRequest,
    *,
    authenticated_user_id: str | None = None,
    safety_context: TrustedSafetyContext | None = None,
) -> CartResponse:
    """Update the quantity of an existing cart item belonging to the authenticated user."""
    effective_user_id = (authenticated_user_id or payload.user_id or "").strip()
    if not effective_user_id:
        raise ValidationDomainError("user_id must not be empty.")
    if payload.user_id is not None and authenticated_user_id is not None:
        if payload.user_id.strip() != authenticated_user_id.strip():
            raise ForbiddenError("Supplied user_id does not match authenticated user.")

    trusted_context = load_trusted_safety_context(
        db,
        effective_user_id,
        provided_context=safety_context,
    )

    stmt = (
        select(CartItem)
        .options(
            selectinload(CartItem.cart)
            .selectinload(Cart.items)
            .selectinload(CartItem.menu_item),
            selectinload(CartItem.menu_item).selectinload(MenuItem.restaurant),
        )
        .where(CartItem.id == cart_item_id)
    )
    if _is_postgresql(db):
        stmt = stmt.with_for_update()

    cart_item = db.scalar(stmt)
    if cart_item is None:
        raise NotFoundError(f"Cart item with id {cart_item_id} was not found.")

    if cart_item.cart.user_id != effective_user_id:
        raise ForbiddenError("Cart item does not belong to the requesting user.")

    _assert_restaurant_open(cart_item.menu_item.restaurant)

    if not cart_item.menu_item.is_available:
        raise ConflictError(f"Menu item '{cart_item.menu_item.name}' is currently unavailable.")

    assert_dish_safe(trusted_context, cart_item.menu_item)
    for sibling_item in cart_item.cart.items:
        if sibling_item.id != cart_item.id:
            assert_dish_safe(
                trusted_context,
                sibling_item.menu_item,
                cart_conflict=True,
            )

    db.execute(
        update(CartItem)
        .where(CartItem.id == cart_item_id)
        .values(
            quantity=payload.quantity,
            unit_price=float(_to_money(cart_item.menu_item.price)),
        )
    )
    db.commit()
    db.expire_all()

    refreshed_cart = _load_cart_by_user(db, effective_user_id)
    return _build_cart_response(refreshed_cart, effective_user_id)


def remove_cart_item(db: Session, cart_item_id: int, user_id: str) -> CartResponse:
    """Remove an item from the authenticated user's cart and clear restaurant lock if empty."""
    cleaned_user_id = user_id.strip()
    cart_item = db.scalar(
        select(CartItem)
        .options(selectinload(CartItem.cart))
        .where(CartItem.id == cart_item_id)
    )
    if cart_item is None:
        raise NotFoundError(f"Cart item with id {cart_item_id} was not found.")

    if cart_item.cart.user_id != cleaned_user_id:
        raise ForbiddenError("Cart item does not belong to the requesting user.")

    cart_id = cart_item.cart_id
    db.delete(cart_item)
    db.flush()

    remaining_item = db.scalar(select(CartItem.id).where(CartItem.cart_id == cart_id))
    if remaining_item is None:
        cart = db.get(Cart, cart_id)
        if cart is not None:
            cart.restaurant_id = None

    db.commit()
    db.expire_all()

    refreshed_cart = _load_cart_by_user(db, cleaned_user_id)
    return _build_cart_response(refreshed_cart, cleaned_user_id)


def clear_cart(db: Session, user_id: str) -> CartResponse:
    """Clear all items and restaurant lock from the authenticated user's cart."""
    cleaned_user_id = user_id.strip()
    cart = _load_cart_by_user(db, cleaned_user_id, for_update=True)
    if cart is not None:
        cart.items.clear()
        cart.restaurant_id = None
        db.commit()
        db.expire_all()
    return _build_cart_response(_load_cart_by_user(db, cleaned_user_id), cleaned_user_id)
