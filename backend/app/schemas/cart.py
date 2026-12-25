"""Pydantic schemas for authenticated cart requests and responses."""

from pydantic import BaseModel, Field, field_validator


def _validate_optional_user_id(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("user_id must not be empty or whitespace")
    return cleaned


class AddCartItemRequest(BaseModel):
    """Payload to add a menu item to the authenticated user's cart."""

    user_id: str | None = Field(
        default=None,
        max_length=100,
        description="Deprecated optional field; must match authenticated JWT subject if provided",
    )
    menu_item_id: int = Field(..., gt=0, description="ID of the menu item to add")
    quantity: int = Field(..., gt=0, le=50, description="Item quantity (1 to 50)")
    restaurant_id: int | None = Field(
        default=None,
        gt=0,
        description="Optional restaurant ID validated against the menu item owner",
    )
    allergy_acknowledgement_token: str | None = Field(
        default=None,
        max_length=120,
        description="User-confirmed token issued after acknowledging a verified allergen warning",
    )

    @field_validator("user_id")
    @classmethod
    def check_user_id(cls, value: str | None) -> str | None:
        return _validate_optional_user_id(value)


class UpdateCartItemRequest(BaseModel):
    """Payload to update an existing cart item's quantity."""

    user_id: str | None = Field(
        default=None,
        max_length=100,
        description="Deprecated optional field; must match authenticated JWT subject if provided",
    )
    quantity: int = Field(..., gt=0, le=50, description="Updated item quantity (1 to 50)")
    allergy_acknowledgement_token: str | None = Field(
        default=None,
        max_length=120,
        description="User-confirmed token issued after acknowledging a verified allergen warning",
    )

    @field_validator("user_id")
    @classmethod
    def check_user_id(cls, value: str | None) -> str | None:
        return _validate_optional_user_id(value)


class AllergyAcknowledgementConfirmResponse(BaseModel):
    """Response confirming explicit account-holder acknowledgement of an allergen warning."""

    acknowledgement_token: str
    menu_item_id: int
    item_name: str
    quantity: int
    matched_allergens: list[str]
    purpose: str
    acknowledged: bool = True
    expires_at: str


class CartItemResponse(BaseModel):
    """Serialized cart line item with backend-computed Decimal-safe subtotal."""

    id: int
    menu_item_id: int
    restaurant_id: int | None = None
    restaurant_name: str | None = None
    item_name: str
    is_vegetarian: bool
    veg_type: str = "veg"
    quantity: int
    unit_price: float
    subtotal: float
    allergens: list[str] = Field(default_factory=list)
    allergens_verified: bool = True
    image_url: str | None = None


class CartRestaurantGroupResponse(BaseModel):
    """Restaurant-scoped group inside the unified customer cart."""

    restaurant_id: int
    restaurant_name: str
    cuisine_type: str | None = None
    location: str | None = None
    is_open: bool = True
    is_available: bool = True
    image_url: str | None = None
    items: list[CartItemResponse]
    item_count: int
    subtotal_amount: float
    delivery_fee: float = 0.0
    tax_amount: float = 0.0
    total_amount: float


class CartResponse(BaseModel):
    """Serialized unified shopping cart (supporting single or multiple restaurants)."""

    id: int | None
    user_id: str
    restaurant_id: int | None
    restaurant_name: str | None
    restaurant_count: int = 0
    is_multi_restaurant: bool = False
    items: list[CartItemResponse]
    restaurant_groups: list[CartRestaurantGroupResponse] = Field(default_factory=list)
    item_count: int
    subtotal_amount: float = 0.0
    delivery_fee: float = 0.0
    tax_amount: float = 0.0
    total_amount: float
