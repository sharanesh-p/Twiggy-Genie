"""Service functions for cart management and backend price calculations."""

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.models.entities import Cart, CartItem, MenuItem
from app.schemas.cart import (
    AddCartItemRequest,
    CartItemResponse,
    CartResponse,
    UpdateCartItemRequest,
)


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
    total_amount = 0.0
    item_count = 0

    for item in cart.items:
        unit_price = round(float(item.unit_price), 2)
        subtotal = round(unit_price * item.quantity, 2)
        total_amount = round(total_amount + subtotal, 2)
        item_count += item.quantity
        item_responses.append(
            CartItemResponse(
                id=item.id,
                menu_item_id=item.menu_item_id,
                item_name=item.menu_item.name,
                is_vegetarian=item.menu_item.is_vegetarian,
                quantity=item.quantity,
                unit_price=unit_price,
                subtotal=subtotal,
            )
        )

    return CartResponse(
        id=cart.id,
        user_id=cart.user_id,
        restaurant_id=cart.restaurant_id,
        restaurant_name=cart.restaurant.name if cart.restaurant else None,
        items=item_responses,
        item_count=item_count,
        total_amount=total_amount,
    )


def get_cart(db: Session, user_id: str) -> CartResponse:
    """Return the active cart for a user/session."""
    cart = _load_cart_by_user(db, user_id.strip())
    return _build_cart_response(cart, user_id.strip())


def add_item_to_cart(db: Session, payload: AddCartItemRequest) -> CartResponse:
    """Add a menu item to the user's cart while enforcing single-restaurant and availability rules."""
    menu_item = db.scalar(
        select(MenuItem)
        .options(selectinload(MenuItem.restaurant))
        .where(MenuItem.id == payload.menu_item_id)
    )
    if menu_item is None:
        raise NotFoundError(f"Menu item with id {payload.menu_item_id} was not found.")

    if not menu_item.restaurant.is_available:
        raise ConflictError(
            f"Restaurant '{menu_item.restaurant.name}' is currently unavailable."
        )

    if not menu_item.is_available:
        raise ConflictError(
            f"Menu item '{menu_item.name}' is currently unavailable."
        )

    cart = _load_cart_by_user(db, payload.user_id)
    if cart is None:
        cart = Cart(user_id=payload.user_id, restaurant_id=menu_item.restaurant_id)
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
    authoritative_price = round(float(menu_item.price), 2)

    if existing_item is not None:
        existing_item.quantity += payload.quantity
        existing_item.unit_price = authoritative_price
    else:
        new_item = CartItem(
            cart_id=cart.id,
            menu_item_id=menu_item.id,
            quantity=payload.quantity,
            unit_price=authoritative_price,
        )
        db.add(new_item)

    db.commit()
    db.expire_all()
    refreshed_cart = _load_cart_by_user(db, payload.user_id)
    return _build_cart_response(refreshed_cart, payload.user_id)


def update_cart_item(
    db: Session,
    cart_item_id: int,
    payload: UpdateCartItemRequest,
) -> CartResponse:
    """Update the quantity of an existing cart item belonging to the requesting user."""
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

    if cart_item.cart.user_id != payload.user_id:
        raise ForbiddenError("Cart item does not belong to the requesting user.")

    if not cart_item.menu_item.restaurant.is_available:
        raise ConflictError(
            f"Restaurant '{cart_item.menu_item.restaurant.name}' is currently unavailable."
        )
    if not cart_item.menu_item.is_available:
        raise ConflictError(
            f"Menu item '{cart_item.menu_item.name}' is currently unavailable."
        )

    cart_item.quantity = payload.quantity
    cart_item.unit_price = round(float(cart_item.menu_item.price), 2)
    db.commit()
    db.expire_all()

    refreshed_cart = _load_cart_by_user(db, payload.user_id)
    return _build_cart_response(refreshed_cart, payload.user_id)


def remove_cart_item(db: Session, cart_item_id: int, user_id: str) -> CartResponse:
    """Remove an item from the requesting user's cart and clear restaurant lock if empty."""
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

    remaining_item = db.scalar(
        select(CartItem.id).where(CartItem.cart_id == cart_id)
    )
    if remaining_item is None:
        cart = db.get(Cart, cart_id)
        if cart is not None:
            cart.restaurant_id = None

    db.commit()
    db.expire_all()

    refreshed_cart = _load_cart_by_user(db, cleaned_user_id)
    return _build_cart_response(refreshed_cart, cleaned_user_id)
