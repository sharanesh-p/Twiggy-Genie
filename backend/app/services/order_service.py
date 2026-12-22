"""Service functions for order placement, snapshots, and order history."""

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationDomainError,
)
from app.models.entities import Cart, CartItem, Order, OrderItem, OrderStatus
from app.schemas.order import CreateOrderRequest, OrderItemResponse, OrderResponse


def _build_order_response(order: Order) -> OrderResponse:
    item_responses = [
        OrderItemResponse(
            id=item.id,
            menu_item_id=item.menu_item_id,
            item_name=item.item_name,
            quantity=item.quantity,
            unit_price=round(float(item.unit_price), 2),
            subtotal=round(float(item.unit_price) * item.quantity, 2),
        )
        for item in order.items
    ]
    return OrderResponse(
        id=order.id,
        user_id=order.user_id,
        restaurant_id=order.restaurant_id,
        restaurant_name=order.restaurant.name,
        total_amount=round(float(order.total_amount), 2),
        order_status=order.order_status,
        delivery_address=order.delivery_address,
        created_at=order.created_at,
        items=item_responses,
    )


def create_order(db: Session, payload: CreateOrderRequest) -> OrderResponse:
    """Create an order from the user's cart, snapshot items/prices, and clear the cart."""
    cart = db.scalar(
        select(Cart)
        .options(
            selectinload(Cart.restaurant),
            selectinload(Cart.items).selectinload(CartItem.menu_item),
        )
        .where(Cart.user_id == payload.user_id)
    )
    if cart is None or not cart.items:
        raise ValidationDomainError("Cannot place an order because the cart is empty.")

    if cart.user_id != payload.user_id:
        raise ForbiddenError("Cart does not belong to the requesting user.")

    if cart.restaurant is None:
        raise ValidationDomainError("Cart is missing an associated restaurant.")

    if not cart.restaurant.is_available:
        raise ConflictError(
            f"Restaurant '{cart.restaurant.name}' is currently unavailable."
        )

    total_amount = 0.0
    order_items_to_create: list[OrderItem] = []

    for cart_item in cart.items:
        menu_item = cart_item.menu_item
        if not menu_item.is_available:
            raise ConflictError(
                f"Menu item '{menu_item.name}' is currently unavailable."
            )
        if menu_item.restaurant_id != cart.restaurant_id:
            raise ConflictError("All order items must belong to the same restaurant.")

        unit_price = round(float(menu_item.price), 2)
        total_amount = round(total_amount + (unit_price * cart_item.quantity), 2)
        order_items_to_create.append(
            OrderItem(
                menu_item_id=menu_item.id,
                item_name=menu_item.name,
                quantity=cart_item.quantity,
                unit_price=unit_price,
            )
        )

    order = Order(
        user_id=payload.user_id,
        restaurant_id=cart.restaurant_id,
        total_amount=total_amount,
        order_status=OrderStatus.PLACED,
        delivery_address=payload.delivery_address,
        items=order_items_to_create,
    )
    db.add(order)
    db.flush()

    # Clear the cart only after the order and its item snapshots are persisted
    cart.items.clear()
    cart.restaurant_id = None
    db.commit()

    created_order = db.scalar(
        select(Order)
        .options(selectinload(Order.restaurant), selectinload(Order.items))
        .where(Order.id == order.id)
    )
    assert created_order is not None
    return _build_order_response(created_order)


def get_order(db: Session, order_id: int, user_id: str) -> OrderResponse:
    """Retrieve details for a specific order after enforcing mandatory user ownership."""
    cleaned_user_id = user_id.strip()
    if not cleaned_user_id:
        raise ValidationDomainError("user_id must not be empty.")

    order = db.scalar(
        select(Order)
        .options(selectinload(Order.restaurant), selectinload(Order.items))
        .where(Order.id == order_id)
    )
    if order is None:
        raise NotFoundError(f"Order with id {order_id} was not found.")

    if order.user_id != cleaned_user_id:
        raise ForbiddenError("Order does not belong to the requesting user.")

    return _build_order_response(order)


def list_user_orders(db: Session, user_id: str) -> list[OrderResponse]:
    """List all orders placed by a user/session ordered newest first."""
    cleaned_user_id = user_id.strip()
    orders = db.scalars(
        select(Order)
        .options(selectinload(Order.restaurant), selectinload(Order.items))
        .where(Order.user_id == cleaned_user_id)
        .order_by(Order.created_at.desc(), Order.id.desc())
    ).all()
    return [_build_order_response(order) for order in orders]
