"""Pydantic schemas for order preview, confirmation-gated placement, tracking, and lifecycle."""

from datetime import datetime

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models.entities import OrderStatus


class OrderPreviewRequest(BaseModel):
    """Payload to generate a single-use expiring order confirmation preview."""

    delivery_address: str = Field(..., min_length=5, max_length=300, description="Delivery street address")
    origin_lat: float | None = Field(default=None, ge=-90, le=90, description="Optional customer latitude")
    origin_lng: float | None = Field(default=None, ge=-180, le=180, description="Optional customer longitude")

    @field_validator("delivery_address")
    @classmethod
    def check_delivery_address(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 5:
            raise ValueError("delivery_address must contain at least 5 non-whitespace characters")
        return cleaned

    @model_validator(mode="after")
    def check_coordinates_pair(self) -> "OrderPreviewRequest":
        if (self.origin_lat is None) != (self.origin_lng is None):
            raise ValueError("origin_lat and origin_lng must both be provided together.")
        return self


class OrderPreviewItemResponse(BaseModel):
    """Item snapshot inside an order preview."""

    menu_item_id: int
    dataset_id: str | None = None
    restaurant_id: int | None = None
    restaurant_name: str | None = None
    item_name: str
    quantity: int
    unit_price: float
    subtotal: float
    image_url: str | None = None


class OrderPreviewRestaurantGroupResponse(BaseModel):
    """Per-restaurant breakdown inside a multi-restaurant checkout preview."""

    restaurant_id: int
    restaurant_name: str
    image_url: str | None = None
    items: list[OrderPreviewItemResponse]
    item_count: int
    subtotal_amount: float
    delivery_fee: float = 0.0
    tax_amount: float = 0.0
    total_amount: float
    distance_km: float | None = None
    prep_minutes: int | None = None
    travel_minutes: int | None = None
    estimated_eta_minutes: int | None = None
    eta_source: str = "unavailable"
    eta_is_approximate: bool = True


class OrderPreviewResponse(BaseModel):
    """Expiring confirmation payload returned by order preview."""

    confirmation_id: str
    user_id: str
    restaurant_id: int
    restaurant_name: str
    restaurant_count: int = 1
    is_multi_restaurant: bool = False
    items: list[OrderPreviewItemResponse]
    restaurant_groups: list[OrderPreviewRestaurantGroupResponse] = Field(default_factory=list)
    item_count: int
    subtotal_amount: float = 0.0
    delivery_fee: float = 0.0
    tax_amount: float = 0.0
    total_amount: float
    delivery_address: str
    cart_fingerprint: str
    created_at: datetime
    expires_at: datetime
    distance_km: float | None = None
    prep_minutes: int | None = None
    travel_minutes: int | None = None
    estimated_eta_minutes: int | None = None
    eta_source: str = "unavailable"
    eta_is_approximate: bool = True
    high_value_confirmation_required: bool = False
    high_value_confirmed: bool = False
    high_value_confirmation_token: str | None = None


class CreateOrderRequest(BaseModel):
    """Payload to place an order using a valid single-use confirmation_id from preview_order."""

    confirmation_id: str = Field(
        ...,
        min_length=8,
        max_length=100,
        description="Single-use confirmation ID obtained from POST /api/orders/preview",
    )
    user_id: str | None = Field(
        default=None,
        max_length=100,
        description="Deprecated optional field; must match authenticated JWT subject if provided",
    )
    delivery_address: str | None = Field(
        default=None,
        max_length=300,
        description="Optional address confirmation (defaults to preview delivery_address)",
    )
    high_value_confirmation_token: str | None = Field(
        default=None,
        max_length=120,
        description=(
            "Additional explicit confirmation token issued by "
            "POST /api/orders/preview/{confirmation_id}/confirm-high-value "
            "when total_amount exceeds ₹2,000"
        ),
    )

    @field_validator("confirmation_id")
    @classmethod
    def check_confirmation_id(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 8:
            raise ValueError("confirmation_id is required and must be valid.")
        return cleaned

    @field_validator("user_id")
    @classmethod
    def check_user_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("user_id must not be empty or whitespace")
        return cleaned

    @field_validator("delivery_address")
    @classmethod
    def check_delivery_address(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) < 5:
            raise ValueError("delivery_address must contain at least 5 non-whitespace characters")
        return cleaned


class OrderStatusEventResponse(BaseModel):
    """Single timestamped transition in an order's lifecycle."""

    status: OrderStatus
    previous_status: OrderStatus | None = None
    note: str | None = None
    transitioned_at: datetime


class AdvanceOrderStatusRequest(BaseModel):
    """Optional target status or note for deterministic order-status simulation."""

    target_status: OrderStatus | None = None
    note: str | None = Field(default=None, max_length=255)


class CancelOrderRequest(BaseModel):
    """Optional reason when cancelling an eligible order."""

    note: str | None = Field(default=None, max_length=255)


class OrderItemResponse(BaseModel):
    """Serialized snapshot of a single item in an order."""

    id: int
    menu_item_id: int
    item_name: str
    quantity: int
    unit_price: float
    subtotal: float
    image_url: str | None = None


class OrderResponse(BaseModel):
    """Serialized order details including lifecycle status history."""

    id: int
    user_id: str
    restaurant_id: int
    restaurant_name: str
    checkout_id: int | None = None
    checkout_ref: str | None = None
    subtotal_amount: float | None = None
    delivery_fee: float = 0.0
    tax_amount: float = 0.0
    total_amount: float
    order_status: OrderStatus
    delivery_address: str
    created_at: datetime
    status_updated_at: datetime | None = None
    items: list[OrderItemResponse]
    status_history: list[OrderStatusEventResponse] = []
    created_orders: list["OrderResponse"] | None = None


class CheckoutResponse(BaseModel):
    """Parent checkout summary grouping all restaurant orders created atomically together."""

    id: int
    checkout_ref: str
    user_id: str
    delivery_address: str
    subtotal_amount: float
    delivery_fee: float = 0.0
    tax_amount: float = 0.0
    total_amount: float
    created_at: datetime
    orders: list[OrderResponse]
