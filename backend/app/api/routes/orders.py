"""Authenticated order preview, confirmation-gated placement, tracking, and lifecycle endpoints."""

from fastapi import APIRouter, Depends, Path, Query, status
from sqlalchemy.orm import Session

from app.api.dependencies.auth import get_current_user
from app.core.exceptions import ForbiddenError
from app.database.session import get_db
from app.models.entities import User
from app.schemas.common import ErrorResponse
from app.schemas.order import (
    CancelOrderRequest,
    CheckoutResponse,
    CreateOrderRequest,
    OrderPreviewRequest,
    OrderPreviewResponse,
    OrderResponse,
)
from app.services import order_service, safety_service

router = APIRouter(prefix="/orders", tags=["Orders"])


@router.post(
    "/preview",
    response_model=OrderPreviewResponse,
    summary="Preview order and generate confirmation_id",
    description=(
        "Validate the authenticated user's live cart against open-restaurant and DB pricing rules, "
        "estimate approximate delivery ETA, and issue a single-use expiring confirmation_id."
    ),
    responses={
        400: {"model": ErrorResponse, "description": "Cart is empty or invalid"},
        401: {"model": ErrorResponse, "description": "Unauthorized"},
        409: {"model": ErrorResponse, "description": "Closed restaurant or unavailable dish"},
    },
)
def preview_order(
    payload: OrderPreviewRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderPreviewResponse:
    safety_context = safety_service.build_safety_context(current_user)
    return order_service.preview_order(
        db=db,
        user_id=current_user.user_id,
        payload=payload,
        safety_context=safety_context,
    )


@router.post(
    "/preview/{confirmation_id}/confirm-high-value",
    response_model=OrderPreviewResponse,
    summary="Confirm high-value order preview (step 1 of 2)",
    description=(
        "Record the required first explicit confirmation for an order exceeding ₹2,000 and "
        "return a high_value_confirmation_token bound to that exact preview, user, and cart state."
    ),
    responses={
        401: {"model": ErrorResponse, "description": "Unauthorized"},
        403: {"model": ErrorResponse, "description": "Confirmation belongs to another user"},
        404: {"model": ErrorResponse, "description": "Invalid confirmation_id"},
        409: {"model": ErrorResponse, "description": "Expired/reused confirmation or changed cart"},
    },
)
def confirm_high_value_preview(
    confirmation_id: str = Path(..., min_length=8, max_length=100, description="Preview confirmation_id"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderPreviewResponse:
    safety_context = safety_service.build_safety_context(current_user)
    return order_service.confirm_high_value_preview(
        db=db,
        user_id=current_user.user_id,
        confirmation_id=confirmation_id,
        safety_context=safety_context,
    )


@router.post(
    "",
    response_model=OrderResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Place order with confirmation_id",
    description=(
        "Place an order from the authenticated user's cart using a valid, single-use, unexpired "
        "confirmation_id obtained from POST /api/orders/preview. Revalidates open restaurant, "
        "dish availability, DB prices, and cart fingerprint atomically."
    ),
    responses={
        400: {"model": ErrorResponse, "description": "Invalid cart or payload"},
        401: {"model": ErrorResponse, "description": "Unauthorized"},
        403: {"model": ErrorResponse, "description": "Confirmation belongs to another user"},
        404: {"model": ErrorResponse, "description": "Invalid confirmation_id"},
        409: {"model": ErrorResponse, "description": "Expired/reused confirmation, changed cart, or closed restaurant"},
    },
)
def create_order(
    payload: CreateOrderRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderResponse:
    safety_context = safety_service.build_safety_context(current_user)
    return order_service.create_order_from_preview(
        db=db,
        user_id=current_user.user_id,
        payload=payload,
        safety_context=safety_context,
    )


@router.get(
    "/me",
    response_model=list[OrderResponse],
    summary="List authenticated user's orders",
    responses={401: {"model": ErrorResponse, "description": "Unauthorized"}},
)
@router.get(
    "",
    response_model=list[OrderResponse],
    summary="List authenticated user's orders",
    responses={401: {"model": ErrorResponse, "description": "Unauthorized"}},
)
def list_my_orders(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[OrderResponse]:
    return order_service.list_user_orders(db=db, user_id=current_user.user_id)


@router.get(
    "/checkouts/{checkout_ref}",
    response_model=CheckoutResponse,
    summary="Get parent checkout with all restaurant orders",
    description="Retrieve a multi-restaurant checkout summary and all child restaurant orders owned by the user.",
    responses={
        401: {"model": ErrorResponse, "description": "Unauthorized"},
        403: {"model": ErrorResponse, "description": "Checkout belongs to another user"},
        404: {"model": ErrorResponse, "description": "Checkout not found"},
    },
)
def get_checkout(
    checkout_ref: str = Path(..., min_length=4, max_length=100, description="Checkout reference ID"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CheckoutResponse:
    return order_service.get_checkout(db=db, checkout_ref=checkout_ref, user_id=current_user.user_id)


@router.get(
    "/user/{user_id}",
    response_model=list[OrderResponse],
    summary="List user orders (owner only)",
    description="Retrieve order history for user_id after enforcing equality with the JWT subject.",
    responses={
        401: {"model": ErrorResponse, "description": "Unauthorized"},
        403: {"model": ErrorResponse, "description": "Forbidden"},
    },
)
def list_user_orders(
    user_id: str = Path(..., min_length=1, max_length=100, description="User identifier (must match JWT)"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[OrderResponse]:
    if user_id.strip() != current_user.user_id:
        raise ForbiddenError("You do not have permission to view another user's orders.")
    return order_service.list_user_orders(db=db, user_id=current_user.user_id)


@router.get(
    "/{order_id}",
    response_model=OrderResponse,
    summary="Get order details",
    description="Retrieve full details, item snapshots, and lifecycle history for an owned order.",
    responses={
        401: {"model": ErrorResponse, "description": "Unauthorized"},
        403: {"model": ErrorResponse, "description": "Order belongs to a different user"},
        404: {"model": ErrorResponse, "description": "Order not found"},
    },
)
def get_order(
    order_id: int = Path(..., gt=0, description="Unique order ID"),
    user_id: str | None = Query(
        default=None,
        max_length=100,
        description="Deprecated optional field; must match JWT subject if provided",
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderResponse:
    if user_id is not None and user_id.strip() != current_user.user_id:
        raise ForbiddenError("Supplied user_id does not match authenticated user.")
    return order_service.get_order(db=db, order_id=order_id, user_id=current_user.user_id)


@router.post(
    "/{order_id}/cancel",
    response_model=OrderResponse,
    summary="Cancel an eligible order",
    description="Cancel an owned order only when in PLACED or ACCEPTED status.",
    responses={
        401: {"model": ErrorResponse, "description": "Unauthorized"},
        403: {"model": ErrorResponse, "description": "Forbidden"},
        404: {"model": ErrorResponse, "description": "Order not found"},
        409: {"model": ErrorResponse, "description": "Order cannot be cancelled in its current status"},
    },
)
def cancel_order(
    payload: CancelOrderRequest | None = None,
    order_id: int = Path(..., gt=0, description="Unique order ID"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderResponse:
    req = payload or CancelOrderRequest()
    return order_service.cancel_order(
        db=db,
        order_id=order_id,
        user_id=current_user.user_id,
        note=req.note,
    )
