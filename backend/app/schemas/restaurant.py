"""Pydantic schemas for restaurants and menu items."""

from pydantic import BaseModel, ConfigDict


class MenuItemResponse(BaseModel):
    """Serialized menu item representation."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    restaurant_id: int
    name: str
    description: str
    category: str
    price: float
    is_vegetarian: bool
    is_available: bool


class RestaurantResponse(BaseModel):
    """Serialized restaurant summary representation."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str
    cuisine_type: str
    location: str
    rating: float
    delivery_time: int
    is_available: bool


class RestaurantDetailResponse(RestaurantResponse):
    """Restaurant details including its menu items."""

    menu_items: list[MenuItemResponse] = []


class FoodSearchMatchResponse(BaseModel):
    """Single menu item search hit paired with its parent restaurant metadata."""

    restaurant: RestaurantResponse
    item: MenuItemResponse
    relevance_score: float


class FoodSearchResponse(BaseModel):
    """Structured response for food-item relevance search."""

    query: str
    count: int
    results: list[FoodSearchMatchResponse]
