"""Restaurant discovery and menu REST endpoints."""

from fastapi import APIRouter, Depends, Path, Query
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.schemas.common import ErrorResponse
from app.schemas.restaurant import (
    FoodSearchMatchResponse,
    FoodSearchResponse,
    MenuItemResponse,
    RestaurantDetailResponse,
    RestaurantResponse,
)
from app.services import restaurant_service

router = APIRouter(prefix="/restaurants", tags=["Restaurants"])


@router.get(
    "",
    response_model=list[RestaurantResponse],
    summary="List restaurants",
    description="Retrieve available or all restaurants with optional cuisine, location, and text search filters.",
)
def list_restaurants(
    cuisine: str | None = Query(default=None, description="Filter by cuisine type (case-insensitive)"),
    location: str | None = Query(default=None, description="Filter by location/neighborhood"),
    is_available: bool | None = Query(default=None, description="Filter by availability status"),
    search: str | None = Query(default=None, description="Search restaurant name, cuisine, or description"),
    db: Session = Depends(get_db),
) -> list[RestaurantResponse]:
    restaurants = restaurant_service.list_restaurants(
        db=db,
        cuisine=cuisine,
        location=location,
        is_available=is_available,
        search=search,
    )
    return [RestaurantResponse.model_validate(r) for r in restaurants]


@router.get(
    "/food-search",
    response_model=FoodSearchResponse,
    summary="Search menu items by food query",
    description=(
        "Search menu items across all restaurants by dish name, ingredients, or dietary "
        "preference. Results are sorted with available restaurants and in-stock items first."
    ),
)
def search_food_items(
    query: str = Query(..., min_length=1, max_length=150, description="Dish or food item search query"),
    cuisine: str | None = Query(default=None, description="Optional cuisine filter"),
    location: str | None = Query(default=None, description="Optional location filter"),
    is_vegetarian: bool | None = Query(default=None, description="Optional vegetarian filter"),
    db: Session = Depends(get_db),
) -> FoodSearchResponse:
    matches = restaurant_service.search_food_items(
        db=db,
        query=query,
        cuisine=cuisine,
        location=location,
        is_vegetarian=is_vegetarian,
    )
    results = [
        FoodSearchMatchResponse(
            restaurant=RestaurantResponse.model_validate(m.restaurant),
            item=MenuItemResponse.model_validate(m.item),
            relevance_score=m.relevance_score,
        )
        for m in matches
    ]
    return FoodSearchResponse(
        query=query.strip(),
        count=len(results),
        results=results,
    )


@router.get(
    "/{restaurant_id}",
    response_model=RestaurantDetailResponse,
    summary="Get restaurant details",
    description="Retrieve full restaurant details including its menu items by restaurant ID.",
    responses={404: {"model": ErrorResponse, "description": "Restaurant not found"}},
)
def get_restaurant(
    restaurant_id: int = Path(..., gt=0, description="Unique restaurant ID"),
    db: Session = Depends(get_db),
) -> RestaurantDetailResponse:
    restaurant = restaurant_service.get_restaurant(db=db, restaurant_id=restaurant_id)
    return RestaurantDetailResponse.model_validate(restaurant)


@router.get(
    "/{restaurant_id}/menu",
    response_model=list[MenuItemResponse],
    summary="Get restaurant menu",
    description="Retrieve menu items for a restaurant with optional category, vegetarian, and availability filters.",
    responses={404: {"model": ErrorResponse, "description": "Restaurant not found"}},
)
def get_restaurant_menu(
    restaurant_id: int = Path(..., gt=0, description="Unique restaurant ID"),
    category: str | None = Query(default=None, description="Filter by menu category"),
    is_vegetarian: bool | None = Query(default=None, description="Filter vegetarian/non-vegetarian items"),
    is_available: bool | None = Query(default=None, description="Filter by item availability"),
    db: Session = Depends(get_db),
) -> list[MenuItemResponse]:
    items = restaurant_service.get_restaurant_menu(
        db=db,
        restaurant_id=restaurant_id,
        category=category,
        is_vegetarian=is_vegetarian,
        is_available=is_available,
    )
    return [MenuItemResponse.model_validate(item) for item in items]
