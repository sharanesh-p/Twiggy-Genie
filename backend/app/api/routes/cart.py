"""Authenticated shopping cart REST endpoints."""

from fastapi import APIRouter, Depends, Path, Query, status
from sqlalchemy.orm import Session

from app.api.dependencies.auth import get_current_user
from app.core.exceptions import ForbiddenError
from app.database.session import get_db
from app.models.entities import User
from app.schemas.cart import (
    AddCartItemRequest,
    AllergyAcknowledgementConfirmResponse,
    CartResponse,
    UpdateCartItemRequest,
)
from app.schemas.common import ErrorResponse
from app.services import cart_service, safety_service

router = APIRouter(prefix="/cart", tags=["Cart"])


@router.get(
    "/me",
    response_model=CartResponse,
    summary="View authenticated user's cart",
    description="Retrieve the active shopping cart derived strictly from the verified JWT subject.",
    responses={401: {"model": ErrorResponse, "description": "Unauthorized"}},
)
def get_my_cart(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CartResponse:
    return cart_service.get_cart(db=db, user_id=current_user.user_id)


@router.delete(
    "/me",
    response_model=CartResponse,
    summary="Clear authenticated user's cart",
    description="Remove all items from the authenticated user's cart.",
    responses={401: {"model": ErrorResponse, "description": "Unauthorized"}},
)
def clear_my_cart(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CartResponse:
    return cart_service.clear_cart(db=db, user_id=current_user.user_id)


@router.post(
    "/items",
    response_model=CartResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add item to cart",
    description=(
        "Add a menu item from any open restaurant to the authenticated user's unified cart. "
        "Validates optional restaurant_id ownership, positive quantity (1..50), availability, "
        "safety/allergy checks, and authoritative DB pricing."
    ),
    responses={
        401: {"model": ErrorResponse, "description": "Unauthorized"},
        403: {"model": ErrorResponse, "description": "Supplied user_id does not match JWT subject"},
        404: {"model": ErrorResponse, "description": "Menu item not found"},
        409: {"model": ErrorResponse, "description": "Closed restaurant, unavailable item, or mixed-restaurant conflict"},
    },
)
def add_cart_item(
    payload: AddCartItemRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CartResponse:
    safety_context = safety_service.build_safety_context(current_user)
    return cart_service.add_item_to_cart(
        db=db,
        payload=payload,
        authenticated_user_id=current_user.user_id,
        safety_context=safety_context,
    )


@router.post(
    "/allergy-acknowledgements/{token}/confirm",
    response_model=AllergyAcknowledgementConfirmResponse,
    summary="Explicitly acknowledge a profile allergy warning",
    description=(
        "Record explicit account-holder acknowledgement confirming a conflicting dish is "
        "being ordered for someone else who does not have the declared allergy."
    ),
    responses={
        401: {"model": ErrorResponse, "description": "Unauthorized"},
        403: {"model": ErrorResponse, "description": "Acknowledgement belongs to another user"},
        404: {"model": ErrorResponse, "description": "Token not found"},
        409: {"model": ErrorResponse, "description": "Expired, used, invalidated, or safety conflict"},
    },
)
def confirm_allergy_acknowledgement(
    token: str = Path(..., min_length=8, max_length=120, description="Allergy acknowledgement token"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AllergyAcknowledgementConfirmResponse:
    result = safety_service.confirm_allergy_acknowledgement(
        db=db,
        token=token,
        authenticated_user_id=current_user.user_id,
    )
    return AllergyAcknowledgementConfirmResponse(**result)


@router.get(
    "/{user_id}",
    response_model=CartResponse,
    summary="View user cart (owner only)",
    description="Retrieve the active cart for user_id after enforcing equality with the JWT subject.",
    responses={
        401: {"model": ErrorResponse, "description": "Unauthorized"},
        403: {"model": ErrorResponse, "description": "Forbidden"},
    },
)
def get_cart(
    user_id: str = Path(..., min_length=1, max_length=100, description="User identifier (must match JWT)"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CartResponse:
    if user_id.strip() != current_user.user_id:
        raise ForbiddenError("You do not have permission to access another user's cart.")
    return cart_service.get_cart(db=db, user_id=current_user.user_id)


@router.patch(
    "/items/{cart_item_id}",
    response_model=CartResponse,
    summary="Update cart item quantity",
    description="Update the quantity of a cart item owned by the authenticated user.",
    responses={
        401: {"model": ErrorResponse, "description": "Unauthorized"},
        403: {"model": ErrorResponse, "description": "Cart item belongs to a different user"},
        404: {"model": ErrorResponse, "description": "Cart item not found"},
        409: {"model": ErrorResponse, "description": "Item or restaurant is closed/unavailable"},
    },
)
def update_cart_item(
    payload: UpdateCartItemRequest,
    cart_item_id: int = Path(..., gt=0, description="Cart item ID"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CartResponse:
    safety_context = safety_service.build_safety_context(current_user)
    return cart_service.update_cart_item(
        db=db,
        cart_item_id=cart_item_id,
        payload=payload,
        authenticated_user_id=current_user.user_id,
        safety_context=safety_context,
    )


@router.delete(
    "/items/{cart_item_id}",
    response_model=CartResponse,
    summary="Remove cart item",
    description="Remove an item from the authenticated user's cart after verifying ownership.",
    responses={
        401: {"model": ErrorResponse, "description": "Unauthorized"},
        403: {"model": ErrorResponse, "description": "Cart item belongs to a different user"},
        404: {"model": ErrorResponse, "description": "Cart item not found"},
    },
)
def remove_cart_item(
    cart_item_id: int = Path(..., gt=0, description="Cart item ID"),
    user_id: str | None = Query(
        default=None,
        max_length=100,
        description="Deprecated optional field; must match JWT subject if provided",
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CartResponse:
    if user_id is not None and user_id.strip() != current_user.user_id:
        raise ForbiddenError("Supplied user_id does not match authenticated user.")
    return cart_service.remove_cart_item(
        db=db,
        cart_item_id=cart_item_id,
        user_id=current_user.user_id,
    )


@router.delete(
    "/restaurants/{restaurant_id}",
    response_model=CartResponse,
    summary="Remove all items from a restaurant group",
    description="Remove every cart item belonging to restaurant_id without affecting other restaurants.",
    responses={
        401: {"model": ErrorResponse, "description": "Unauthorized"},
        404: {"model": ErrorResponse, "description": "No items from this restaurant in cart"},
    },
)
def remove_restaurant_group(
    restaurant_id: int = Path(..., gt=0, description="Restaurant ID whose items should be removed"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CartResponse:
    return cart_service.remove_restaurant_from_cart(
        db=db,
        restaurant_id=restaurant_id,
        user_id=current_user.user_id,
    )
