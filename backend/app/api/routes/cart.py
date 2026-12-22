"""Shopping cart REST endpoints."""

from fastapi import APIRouter, Depends, Path, Query, status
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.schemas.cart import AddCartItemRequest, CartResponse, UpdateCartItemRequest
from app.schemas.common import ErrorResponse
from app.services import cart_service

router = APIRouter(prefix="/cart", tags=["Cart"])


@router.post(
    "/items",
    response_model=CartResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add item to cart",
    description=(
        "Add a menu item to a user's cart. Enforces single-restaurant carts, "
        "positive quantities, item/restaurant availability, and backend price calculation."
    ),
    responses={
        404: {"model": ErrorResponse, "description": "Menu item not found"},
        409: {"model": ErrorResponse, "description": "Unavailable item/restaurant or mixed-restaurant cart conflict"},
    },
)
def add_cart_item(
    payload: AddCartItemRequest,
    db: Session = Depends(get_db),
) -> CartResponse:
    return cart_service.add_item_to_cart(db=db, payload=payload)


@router.get(
    "/{user_id}",
    response_model=CartResponse,
    summary="View user cart",
    description="Retrieve the active shopping cart and backend-computed totals for a user/session.",
)
def get_cart(
    user_id: str = Path(..., min_length=1, max_length=100, description="User or session identifier"),
    db: Session = Depends(get_db),
) -> CartResponse:
    return cart_service.get_cart(db=db, user_id=user_id)


@router.patch(
    "/items/{cart_item_id}",
    response_model=CartResponse,
    summary="Update cart item quantity",
    description="Update the quantity of a cart item after verifying cart ownership and availability.",
    responses={
        403: {"model": ErrorResponse, "description": "Cart item belongs to a different user"},
        404: {"model": ErrorResponse, "description": "Cart item not found"},
        409: {"model": ErrorResponse, "description": "Item or restaurant is unavailable"},
    },
)
def update_cart_item(
    payload: UpdateCartItemRequest,
    cart_item_id: int = Path(..., gt=0, description="Cart item ID"),
    db: Session = Depends(get_db),
) -> CartResponse:
    return cart_service.update_cart_item(
        db=db,
        cart_item_id=cart_item_id,
        payload=payload,
    )


@router.delete(
    "/items/{cart_item_id}",
    response_model=CartResponse,
    summary="Remove cart item",
    description="Remove an item from the user's cart after verifying ownership.",
    responses={
        403: {"model": ErrorResponse, "description": "Cart item belongs to a different user"},
        404: {"model": ErrorResponse, "description": "Cart item not found"},
    },
)
def remove_cart_item(
    cart_item_id: int = Path(..., gt=0, description="Cart item ID"),
    user_id: str = Query(..., min_length=1, max_length=100, description="Requesting user/session identifier"),
    db: Session = Depends(get_db),
) -> CartResponse:
    return cart_service.remove_cart_item(
        db=db,
        cart_item_id=cart_item_id,
        user_id=user_id,
    )
