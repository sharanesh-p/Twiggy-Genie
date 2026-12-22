"""Pydantic schemas for cart requests and responses."""

from pydantic import BaseModel, Field, field_validator


def _validate_non_empty_user_id(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("user_id must not be empty or whitespace")
    return cleaned


class AddCartItemRequest(BaseModel):
    """Payload to add a menu item to a user's cart."""

    user_id: str = Field(..., min_length=1, max_length=100, description="User or session identifier")
    menu_item_id: int = Field(..., gt=0, description="ID of the menu item to add")
    quantity: int = Field(..., gt=0, le=50, description="Item quantity (must be greater than 0)")

    @field_validator("user_id")
    @classmethod
    def check_user_id(cls, value: str) -> str:
        return _validate_non_empty_user_id(value)


class UpdateCartItemRequest(BaseModel):
    """Payload to update an existing cart item's quantity."""

    user_id: str = Field(..., min_length=1, max_length=100, description="User or session identifier")
    quantity: int = Field(..., gt=0, le=50, description="Updated item quantity (must be greater than 0)")

    @field_validator("user_id")
    @classmethod
    def check_user_id(cls, value: str) -> str:
        return _validate_non_empty_user_id(value)


class CartItemResponse(BaseModel):
    """Serialized cart line item with backend-computed subtotal."""

    id: int
    menu_item_id: int
    item_name: str
    is_vegetarian: bool
    quantity: int
    unit_price: float
    subtotal: float


class CartResponse(BaseModel):
    """Serialized shopping cart for a user/session."""

    id: int | None
    user_id: str
    restaurant_id: int | None
    restaurant_name: str | None
    items: list[CartItemResponse]
    item_count: int
    total_amount: float
