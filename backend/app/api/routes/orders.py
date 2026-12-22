"""Order placement and tracking REST endpoints."""

from fastapi import APIRouter, Depends, Path, Query, status
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.schemas.common import ErrorResponse
from app.schemas.order import CreateOrderRequest, OrderResponse
from app.services import order_service

router = APIRouter(prefix="/orders", tags=["Orders"])


@router.post(
    "",
    response_model=OrderResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create order from cart",
    description=(
        "Place an order from the user's active cart. Preserves item name and unit price snapshots, "
        "calculates totals on the backend, and clears the cart upon success."
    ),
    responses={
        400: {"model": ErrorResponse, "description": "Cart is empty or invalid"},
        409: {"model": ErrorResponse, "description": "Restaurant or menu item is unavailable"},
    },
)
def create_order(
    payload: CreateOrderRequest,
    db: Session = Depends(get_db),
) -> OrderResponse:
    return order_service.create_order(db=db, payload=payload)


@router.get(
    "/user/{user_id}",
    response_model=list[OrderResponse],
    summary="List user orders",
    description="Retrieve order history for a user/session ordered from newest to oldest.",
)
def list_user_orders(
    user_id: str = Path(..., min_length=1, max_length=100, description="User or session identifier"),
    db: Session = Depends(get_db),
) -> list[OrderResponse]:
    return order_service.list_user_orders(db=db, user_id=user_id)


@router.get(
    "/{order_id}",
    response_model=OrderResponse,
    summary="Get order details",
    description="Retrieve full details and status for a specific order after verifying user ownership.",
    responses={
        403: {"model": ErrorResponse, "description": "Order belongs to a different user"},
        404: {"model": ErrorResponse, "description": "Order not found"},
    },
)
def get_order(
    order_id: int = Path(..., gt=0, description="Unique order ID"),
    user_id: str = Query(..., min_length=1, max_length=100, description="Requesting user/session identifier"),
    db: Session = Depends(get_db),
) -> OrderResponse:
    return order_service.get_order(db=db, order_id=order_id, user_id=user_id)
