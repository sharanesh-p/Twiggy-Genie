"""Service functions for authenticated shopping cart management and validation."""

from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import select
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

MAX_ITEM_QUANTITY = 50


def _to_money(value: Decimal | float | int | str) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _assert_restaurant_open(restaurant: Restaurant) -> None:
    """Enforce closed-restaurant rejection using both is_open and is_available."""
    if not restaurant.is_open or not restaurant.is_available:
        raise ConflictError(f"Restaurant '{restaurant.name}' is currently closed/unavailable.")


def _load_cart_by_user(db: Session, user_id: str) -> Cart | None:
    stmt = (
        select(Cart)
        .options(
            selectinload(Cart.restaurant),
            selectinload(Cart.items).selectinload(CartItem.menu_item),
        )
        .where(Cart.user_id == user_id)
    )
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


def add_item_to_cart(
    db: Session,
    payload: AddCartItemRequest,
    *,
    authenticated_user_id: str | None = None,
) -> CartResponse:
    """Add a menu item to the authenticated user's cart with single-restaurant and open checks."""
    effective_user_id = (authenticated_user_id or payload.user_id or "").strip()
    if not effective_user_id:
        raise ValidationDomainError("user_id must not be empty.")
    if payload.user_id is not None and authenticated_user_id is not None:
        if payload.user_id.strip() != authenticated_user_id.strip():
            raise ForbiddenError("Supplied user_id does not match authenticated user.")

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

    cart = _load_cart_by_user(db, effective_user_id)
    if cart is None:
        cart = Cart(user_id=effective_user_id, restaurant_id=menu_item.restaurant_id)
        db.add(cart)
        db.flush()
    else:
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

    existing_item = next(
        (item for item in cart.items if item.menu_item_id == menu_item.id),
        None,
    )
    authoritative_price = _to_money(menu_item.price)

    if existing_item is not None:
        new_qty = existing_item.quantity + payload.quantity
        if new_qty > MAX_ITEM_QUANTITY:
            raise ValidationDomainError(
                f"Maximum quantity per item is {MAX_ITEM_QUANTITY}."
            )
        existing_item.quantity = new_qty
        existing_item.unit_price = float(authoritative_price)
    else:
        new_item = CartItem(
            cart_id=cart.id,
            menu_item_id=menu_item.id,
            quantity=payload.quantity,
            unit_price=float(authoritative_price),
        )
        db.add(new_item)

    db.commit()
    db.expire_all()
    refreshed_cart = _load_cart_by_user(db, effective_user_id)
    return _build_cart_response(refreshed_cart, effective_user_id)


def update_cart_item(
    db: Session,
    cart_item_id: int,
    payload: UpdateCartItemRequest,
    *,
    authenticated_user_id: str | None = None,
) -> CartResponse:
    """Update the quantity of an existing cart item belonging to the authenticated user."""
    effective_user_id = (authenticated_user_id or payload.user_id or "").strip()
    if not effective_user_id:
        raise ValidationDomainError("user_id must not be empty.")
    if payload.user_id is not None and authenticated_user_id is not None:
        if payload.user_id.strip() != authenticated_user_id.strip():
            raise ForbiddenError("Supplied user_id does not match authenticated user.")

    cart_item = db.scalar(
        select(CartItem)
        .options(
            selectinload(CartItem.cart),
            selectinload(CartItem.menu_item).selectinload(MenuItem.restaurant),
        )
        .where(CartItem.id == cart_item_id)
    )
    if cart_item is None:
        raise NotFoundError(f"Cart item with id {cart_item_id} was not found.")

    if cart_item.cart.user_id != effective_user_id:
        raise ForbiddenError("Cart item does not belong to the requesting user.")

    _assert_restaurant_open(cart_item.menu_item.restaurant)

    if not cart_item.menu_item.is_available:
        raise ConflictError(f"Menu item '{cart_item.menu_item.name}' is currently unavailable.")

    cart_item.quantity = payload.quantity
    cart_item.unit_price = float(_to_money(cart_item.menu_item.price))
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
    cart = _load_cart_by_user(db, cleaned_user_id)
    if cart is not None:
        cart.items.clear()
        cart.restaurant_id = None
        db.commit()
        db.expire_all()
    return _build_cart_response(_load_cart_by_user(db, cleaned_user_id), cleaned_user_id)
