"""Pydantic schemas for order creation, retrieval, and history."""

from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.models.entities import OrderStatus


class CreateOrderRequest(BaseModel):
    """Payload to place an order from a user's active cart."""

    user_id: str = Field(..., min_length=1, max_length=100, description="User or session identifier")
    delivery_address: str = Field(..., min_length=5, max_length=300, description="Delivery street address")

    @field_validator("user_id")
    @classmethod
    def check_user_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("user_id must not be empty or whitespace")
        return cleaned

    @field_validator("delivery_address")
    @classmethod
    def check_delivery_address(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 5:
            raise ValueError("delivery_address must contain at least 5 non-whitespace characters")
        return cleaned


class OrderItemResponse(BaseModel):
    """Serialized snapshot of a single item in an order."""

    id: int
    menu_item_id: int
    item_name: str
    quantity: int
    unit_price: float
    subtotal: float


class OrderResponse(BaseModel):
    """Serialized order details."""

    id: int
    user_id: str
    restaurant_id: int
    restaurant_name: str
    total_amount: float
    order_status: OrderStatus
    delivery_address: str
    created_at: datetime
    items: list[OrderItemResponse]
