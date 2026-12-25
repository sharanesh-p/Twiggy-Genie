"""Service functions for order previews, confirmation-gated placement, snapshots, and tracking."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json
import secrets

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.attributes import flag_modified

from app.core.config import get_settings
from app.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationDomainError,
)
from app.models.entities import (
    Cart,
    CartItem,
    MenuItem,
    Order,
    OrderItem,
    OrderPreview,
    OrderStatus,
    OrderStatusHistory,
)
from app.schemas.order import (
    CreateOrderRequest,
    OrderItemResponse,
    OrderPreviewItemResponse,
    OrderPreviewRequest,
    OrderPreviewResponse,
    OrderResponse,
    OrderStatusEventResponse,
)
from app.services.eta_service import compute_city_centers, estimate_delivery_eta
from app.services.order_simulator import OrderStatusSimulator
from app.services.preference_catalog import resolve_dish_image_url
from app.services.safety_service import (
    SafetyRejectionReason,
    TrustedSafetyContext,
    assert_dish_safe,
    compute_cart_state_fingerprint,
    evaluate_menu_item_safety,
    has_valid_allergen_acknowledgement,
    load_trusted_safety_context,
    raise_allergy_acknowledgement_required,
)


def _to_money(value: Decimal | float | int | str) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


HIGH_VALUE_ORDER_THRESHOLD = Decimal("2000.00")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _compute_cart_fingerprint(restaurant_id: int, items: list[dict]) -> str:
    canonical = {
        "restaurant_id": restaurant_id,
        "items": sorted(
            [
                {
                    "menu_item_id": i["menu_item_id"],
                    "quantity": i["quantity"],
                    "unit_price": f"{Decimal(str(i['unit_price'])):.2f}",
                }
                for i in items
            ],
            key=lambda x: x["menu_item_id"],
        ),
    }
    raw = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _build_order_response(order: Order) -> OrderResponse:
    item_responses = [
        OrderItemResponse(
            id=item.id,
            menu_item_id=item.menu_item_id,
            item_name=item.item_name,
            quantity=item.quantity,
            unit_price=float(_to_money(item.unit_price)),
            subtotal=float(_to_money(_to_money(item.unit_price) * item.quantity)),
            image_url=resolve_dish_image_url(
                item.menu_item.dataset_id if item.menu_item else None,
                item.item_name,
                item.menu_item.image_url if item.menu_item else None,
            ),
        )
        for item in order.items
    ]
    history_responses = [
        OrderStatusEventResponse(
            status=ev.status,
            previous_status=ev.previous_status,
            note=ev.note,
            transitioned_at=ev.transitioned_at,
        )
        for ev in (order.status_history or [])
    ]
    return OrderResponse(
        id=order.id,
        user_id=order.user_id,
        restaurant_id=order.restaurant_id,
        restaurant_name=order.restaurant.name,
        total_amount=float(_to_money(order.total_amount)),
        order_status=order.order_status,
        delivery_address=order.delivery_address,
        created_at=order.created_at,
        status_updated_at=order.status_updated_at or order.created_at,
        items=item_responses,
        status_history=history_responses,
    )


def _validate_live_cart(
    db: Session,
    user_id: str,
    *,
    lock_cart: bool = False,
    lock_user: bool = False,
    rollback_before_allergy_raise: bool = False,
    safety_context: TrustedSafetyContext | None = None,
) -> tuple[Cart, list[dict], Decimal, int]:
    """Load and validate cart, enforcing open restaurant, safety policy, availability, and DB pricing."""
    trusted_context = load_trusted_safety_context(
        db,
        user_id,
        for_update=lock_user,
        provided_context=safety_context,
    )

    if lock_cart and db.bind is not None and db.bind.dialect.name == "postgresql":
        # Serialize concurrent checkouts for the same user (including distinct confirmation_ids).
        db.scalar(select(Cart.id).where(Cart.user_id == user_id).with_for_update())

    cart_stmt = (
        select(Cart)
        .options(
            selectinload(Cart.restaurant),
            selectinload(Cart.items).selectinload(CartItem.menu_item),
        )
        .where(Cart.user_id == user_id)
    )
    if lock_cart:
        cart_stmt = cart_stmt.execution_options(populate_existing=True)

    cart = db.scalar(cart_stmt)
    if cart is None or not cart.items:
        raise ValidationDomainError("Cannot preview or place an order because the cart is empty.")
    if cart.restaurant is None:
        raise ValidationDomainError("Cart is missing an associated restaurant.")
    if not cart.restaurant.is_open or not cart.restaurant.is_available:
        raise ConflictError(
            f"Restaurant '{cart.restaurant.name}' is currently closed/unavailable."
        )

    total_dec = Decimal("0.00")
    max_prep = 0
    snapshot_items: list[dict] = []
    live_fp = compute_cart_state_fingerprint(
        cart.restaurant_id,
        [(ci.menu_item_id, ci.quantity, ci.menu_item.price) for ci in cart.items],
    )

    for cart_item in cart.items:
        menu_item = cart_item.menu_item
        if not menu_item.is_available:
            raise ConflictError(f"Menu item '{menu_item.name}' is currently unavailable.")
        if menu_item.restaurant_id != cart.restaurant_id:
            raise ConflictError("All order items must belong to the same restaurant.")

        decision = evaluate_menu_item_safety(trusted_context, menu_item)
        if not decision.safe:
            if decision.reason == SafetyRejectionReason.ALLERGEN_MATCH:
                if not has_valid_allergen_acknowledgement(
                    db,
                    user_id=user_id,
                    menu_item_id=menu_item.id,
                    quantity=cart_item.quantity,
                    matched_allergens=decision.matched_allergens,
                    cart_fingerprint=live_fp,
                ):
                    target_item_id = menu_item.id
                    target_qty = cart_item.quantity
                    target_allergens = tuple(decision.matched_allergens)
                    target_cart_item_id = cart_item.id
                    if rollback_before_allergy_raise:
                        # Roll back any in-flight preview claim BEFORE persisting the ack challenge
                        db.rollback()
                        menu_item = db.get(MenuItem, target_item_id)
                        assert menu_item is not None
                    raise_allergy_acknowledgement_required(
                        db,
                        user_id=user_id,
                        menu_item=menu_item,
                        quantity=target_qty,
                        matched_allergens=target_allergens,
                        cart_fingerprint=live_fp,
                        purpose="checkout",
                        cart_item_id=target_cart_item_id,
                    )
            else:
                assert_dish_safe(trusted_context, menu_item)

        unit_price_dec = _to_money(menu_item.price)
        subtotal_dec = _to_money(unit_price_dec * cart_item.quantity)
        total_dec = _to_money(total_dec + subtotal_dec)
        if menu_item.prep_minutes is not None and menu_item.prep_minutes > max_prep:
            max_prep = int(menu_item.prep_minutes)

        snapshot_items.append(
            {
                "menu_item_id": menu_item.id,
                "dataset_id": menu_item.dataset_id,
                "item_name": menu_item.name,
                "quantity": cart_item.quantity,
                "unit_price": float(unit_price_dec),
                "subtotal": float(subtotal_dec),
                "image_url": resolve_dish_image_url(
                    menu_item.dataset_id,
                    menu_item.name,
                    menu_item.image_url,
                ),
            }
        )

    return cart, snapshot_items, total_dec, max_prep


def preview_order(
    db: Session,
    user_id: str,
    payload: OrderPreviewRequest,
    *,
    now: datetime | None = None,
    safety_context: TrustedSafetyContext | None = None,
) -> OrderPreviewResponse:
    """Create a single-use expiring order confirmation preview bound to user and cart snapshot."""
    cleaned_user_id = user_id.strip()
    if not cleaned_user_id:
        raise ValidationDomainError("user_id must not be empty.")

    cart, snapshot_items, total_dec, max_prep = _validate_live_cart(
        db,
        cleaned_user_id,
        safety_context=safety_context,
    )
    assert cart.restaurant is not None

    fingerprint = _compute_cart_fingerprint(cart.restaurant_id, snapshot_items)
    current_time = _ensure_utc(now or _utc_now())
    expires_at = current_time + timedelta(
        minutes=get_settings().order_confirmation_expire_minutes
    )
    confirmation_id = f"conf_{secrets.token_urlsafe(24)}"

    city_centers = compute_city_centers(db)
    prep_for_eta = (
        max_prep
        if max_prep > 0
        else (cart.restaurant.delivery_time if cart.restaurant.delivery_time is not None else 0)
    )
    eta = estimate_delivery_eta(
        cart.restaurant,
        prep_minutes=prep_for_eta,
        origin_lat=payload.origin_lat,
        origin_lng=payload.origin_lng,
        city_centers=city_centers,
    )

    item_count = sum(i["quantity"] for i in snapshot_items)
    high_value_required = total_dec > HIGH_VALUE_ORDER_THRESHOLD
    cart_snapshot = {
        "restaurant_id": cart.restaurant_id,
        "restaurant_name": cart.restaurant.name,
        "items": snapshot_items,
        "item_count": item_count,
        "total_amount": float(total_dec),
        "_high_value_required": high_value_required,
        "_high_value_confirmed": False,
    }

    preview = OrderPreview(
        confirmation_id=confirmation_id,
        user_id=cleaned_user_id,
        restaurant_id=cart.restaurant_id,
        cart_fingerprint=fingerprint,
        cart_snapshot=cart_snapshot,
        delivery_address=payload.delivery_address,
        total_amount=float(total_dec),
        created_at=current_time,
        expires_at=expires_at,
    )
    db.add(preview)
    db.commit()
    db.refresh(preview)

    return OrderPreviewResponse(
        confirmation_id=preview.confirmation_id,
        user_id=preview.user_id,
        restaurant_id=preview.restaurant_id,
        restaurant_name=cart.restaurant.name,
        items=[OrderPreviewItemResponse(**i) for i in snapshot_items],
        item_count=item_count,
        total_amount=float(total_dec),
        delivery_address=preview.delivery_address,
        cart_fingerprint=fingerprint,
        created_at=preview.created_at,
        expires_at=preview.expires_at,
        distance_km=eta.distance_km,
        prep_minutes=eta.prep_minutes if max_prep > 0 else None,
        travel_minutes=eta.travel_minutes,
        estimated_eta_minutes=eta.estimated_eta_minutes,
        eta_source=eta.eta_source,
        eta_is_approximate=eta.is_approximate,
        high_value_confirmation_required=high_value_required,
        high_value_confirmed=False,
        high_value_confirmation_token=None,
    )


def confirm_high_value_preview(
    db: Session,
    user_id: str,
    confirmation_id: str,
    *,
    now: datetime | None = None,
    safety_context: TrustedSafetyContext | None = None,
) -> OrderPreviewResponse:
    """Record the required first explicit confirmation for a high-value order (> ₹2,000).

    Issues a single-preview-bound high_value_confirmation_token that must accompany
    POST /api/orders along with confirmation_id.
    """
    cleaned_user_id = user_id.strip()
    if not cleaned_user_id:
        raise ValidationDomainError("user_id must not be empty.")
    cleaned_conf_id = confirmation_id.strip()
    if not cleaned_conf_id:
        raise ValidationDomainError("confirmation_id must not be empty.")

    load_trusted_safety_context(db, cleaned_user_id, provided_context=safety_context)
    current_time = _ensure_utc(now or _utc_now())

    stmt = select(OrderPreview).where(OrderPreview.confirmation_id == cleaned_conf_id)
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    preview = db.scalar(stmt)
    if preview is None:
        raise NotFoundError("Invalid confirmation_id. Please run order preview first.")
    if preview.user_id != cleaned_user_id:
        raise ForbiddenError("This confirmation_id belongs to a different user.")
    if preview.used_at is not None or preview.order_id is not None:
        raise ConflictError("This confirmation_id has already been used to place an order.")
    if current_time > _ensure_utc(preview.expires_at):
        raise ConflictError("This confirmation_id has expired. Please preview your order again.")

    cart, snapshot_items, total_dec, max_prep = _validate_live_cart(
        db,
        cleaned_user_id,
        lock_cart=True,
        lock_user=True,
        safety_context=safety_context,
    )
    assert cart.restaurant is not None

    live_fingerprint = _compute_cart_fingerprint(cart.restaurant_id, snapshot_items)
    if live_fingerprint != preview.cart_fingerprint:
        raise ConflictError(
            "Cart has changed since preview was generated. Please preview your order again."
        )

    is_high_value = total_dec > HIGH_VALUE_ORDER_THRESHOLD
    hv_token: str | None = None
    updated_snapshot = dict(preview.cart_snapshot or {})
    if is_high_value:
        hv_token = f"hv_{secrets.token_urlsafe(18)}"
        updated_snapshot["_high_value_required"] = True
        updated_snapshot["_high_value_confirmed"] = True
        updated_snapshot["_high_value_confirmed_at"] = current_time.isoformat()
        updated_snapshot["_high_value_token"] = hv_token
        preview.cart_snapshot = updated_snapshot
        flag_modified(preview, "cart_snapshot")
        db.commit()
        db.refresh(preview)

    item_count = sum(i["quantity"] for i in snapshot_items)
    return OrderPreviewResponse(
        confirmation_id=preview.confirmation_id,
        user_id=preview.user_id,
        restaurant_id=preview.restaurant_id,
        restaurant_name=cart.restaurant.name,
        items=[OrderPreviewItemResponse(**i) for i in snapshot_items],
        item_count=item_count,
        total_amount=float(total_dec),
        delivery_address=preview.delivery_address,
        cart_fingerprint=preview.cart_fingerprint,
        created_at=preview.created_at,
        expires_at=preview.expires_at,
        prep_minutes=max_prep if max_prep > 0 else None,
        high_value_confirmation_required=is_high_value,
        high_value_confirmed=is_high_value,
        high_value_confirmation_token=hv_token,
    )


def create_order_from_preview(
    db: Session,
    user_id: str,
    payload: CreateOrderRequest,
    *,
    now: datetime | None = None,
    safety_context: TrustedSafetyContext | None = None,
) -> OrderResponse:
    """Place an order atomically using a single-use, unexpired, address-bound confirmation_id.

    Concurrency model:
    - Claims OrderPreview via an atomic conditional UPDATE (plus FOR UPDATE row lock on
      PostgreSQL) as the first write statement of the transaction so two simultaneous
      requests cannot both claim the same confirmation_id.
    - Rolls back the claim immediately if any subsequent validation or persistence step fails.
    - Binds preview.order_id (UNIQUE) and clears the cart in the same atomic transaction.
    """
    cleaned_user_id = user_id.strip()
    if not cleaned_user_id:
        raise ValidationDomainError("user_id must not be empty.")
    if payload.user_id is not None and payload.user_id.strip() != cleaned_user_id:
        raise ForbiddenError("Supplied user_id does not match authenticated user.")

    # Fail closed immediately if user safety profile cannot be verified;
    # _validate_live_cart also re-reads and locks inside the placement transaction.
    load_trusted_safety_context(db, cleaned_user_id, provided_context=safety_context)

    current_time = _ensure_utc(now or _utc_now())

    if db.bind is not None and db.bind.dialect.name == "postgresql":
        db.scalar(
            select(OrderPreview)
            .where(OrderPreview.confirmation_id == payload.confirmation_id)
            .with_for_update()
        )

    claim_stmt = (
        update(OrderPreview)
        .where(
            OrderPreview.confirmation_id == payload.confirmation_id,
            OrderPreview.user_id == cleaned_user_id,
            OrderPreview.used_at.is_(None),
            OrderPreview.order_id.is_(None),
            OrderPreview.expires_at >= current_time,
        )
        .values(used_at=current_time)
    )
    claim_result = db.execute(claim_stmt)
    if claim_result.rowcount != 1:
        # Determine exact rejection reason without leaving an uncommitted write
        preview = db.scalar(
            select(OrderPreview).where(OrderPreview.confirmation_id == payload.confirmation_id)
        )
        db.rollback()
        if preview is None:
            raise NotFoundError("Invalid confirmation_id. Please run order preview first.")
        if preview.user_id != cleaned_user_id:
            raise ForbiddenError("This confirmation_id belongs to a different user.")
        if preview.used_at is not None or preview.order_id is not None:
            raise ConflictError("This confirmation_id has already been used to place an order.")
        if current_time > _ensure_utc(preview.expires_at):
            raise ConflictError("This confirmation_id has expired. Please preview your order again.")
        raise ConflictError("Unable to claim confirmation_id. Please preview your order again.")

    preview = db.scalar(
        select(OrderPreview).where(OrderPreview.confirmation_id == payload.confirmation_id)
    )
    assert preview is not None

    try:
        # Strict delivery-address binding: client must re-preview when address changes
        if payload.delivery_address is not None:
            if payload.delivery_address.strip() != preview.delivery_address.strip():
                raise ConflictError(
                    "Delivery address differs from preview. Please generate a new order preview "
                    "for the updated delivery address."
                )
        delivery_address = preview.delivery_address

        cart, snapshot_items, total_dec, _max_prep = _validate_live_cart(
            db,
            cleaned_user_id,
            lock_cart=True,
            lock_user=True,
            rollback_before_allergy_raise=True,
            safety_context=safety_context,
        )
        live_fingerprint = _compute_cart_fingerprint(cart.restaurant_id, snapshot_items)
        if live_fingerprint != preview.cart_fingerprint:
            raise ConflictError(
                "Cart has changed since preview was generated. Please preview your order again."
            )

        if total_dec > HIGH_VALUE_ORDER_THRESHOLD:
            snap = preview.cart_snapshot or {}
            expected_hv_token = snap.get("_high_value_token")
            supplied_hv_token = (payload.high_value_confirmation_token or "").strip()
            if (
                snap.get("_high_value_confirmed") is not True
                or not expected_hv_token
                or not supplied_hv_token
                or not secrets.compare_digest(supplied_hv_token, str(expected_hv_token))
            ):
                raise ConflictError(
                    "High-value order above ₹2,000 requires an additional explicit confirmation "
                    "before placement."
                )

        order_items_to_create = [
            OrderItem(
                menu_item_id=item["menu_item_id"],
                item_name=item["item_name"],
                quantity=item["quantity"],
                unit_price=item["unit_price"],
            )
            for item in snapshot_items
        ]

        order = Order(
            user_id=cleaned_user_id,
            restaurant_id=cart.restaurant_id,
            total_amount=float(total_dec),
            order_status=OrderStatus.PLACED,
            delivery_address=delivery_address,
            created_at=current_time,
            status_updated_at=current_time,
            items=order_items_to_create,
            status_history=[
                OrderStatusHistory(
                    status=OrderStatus.PLACED,
                    previous_status=None,
                    note="Order placed with verified confirmation",
                    transitioned_at=current_time,
                )
            ],
        )
        db.add(order)
        db.flush()

        # Bind confirmation record atomically so retries cannot duplicate orders
        preview.order_id = order.id

        # Clear cart only after order and snapshots succeed
        cart.items.clear()
        cart.restaurant_id = None
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("This confirmation_id has already been consumed.") from exc
    except Exception:
        db.rollback()
        raise

    created_order = db.scalar(
        select(Order)
        .options(
            selectinload(Order.restaurant),
            selectinload(Order.items).selectinload(OrderItem.menu_item),
            selectinload(Order.status_history),
        )
        .where(Order.id == order.id)
    )
    assert created_order is not None
    return _build_order_response(created_order)


def create_order(db: Session, payload: CreateOrderRequest) -> OrderResponse:
    """Delegate order creation through the mandatory preview-confirmation path."""
    if not payload.user_id:
        raise ValidationDomainError("user_id must not be empty.")
    return create_order_from_preview(db=db, user_id=payload.user_id, payload=payload)


def get_order(
    db: Session,
    order_id: int,
    user_id: str,
    *,
    simulator: OrderStatusSimulator | None = None,
) -> OrderResponse:
    """Retrieve an owned order after synchronizing deterministic elapsed-time status transitions."""
    cleaned_user_id = user_id.strip()
    if not cleaned_user_id:
        raise ValidationDomainError("user_id must not be empty.")

    sim = simulator or OrderStatusSimulator()
    order = sim.sync_order_by_elapsed_time(db, order_id, cleaned_user_id)
    return _build_order_response(order)


def list_user_orders(
    db: Session,
    user_id: str,
    *,
    simulator: OrderStatusSimulator | None = None,
) -> list[OrderResponse]:
    """List owned orders newest first after synchronizing eligible elapsed-time transitions."""
    cleaned_user_id = user_id.strip()
    sim = simulator or OrderStatusSimulator()
    order_ids = list(
        db.scalars(
            select(Order.id)
            .where(Order.user_id == cleaned_user_id)
            .order_by(Order.created_at.desc(), Order.id.desc())
        ).all()
    )
    synced_orders = [sim.sync_order_by_elapsed_time(db, oid, cleaned_user_id) for oid in order_ids]
    return [_build_order_response(order) for order in synced_orders]


def advance_order_status(
    db: Session,
    order_id: int,
    user_id: str,
    *,
    target_status: OrderStatus | None = None,
    note: str | None = None,
    simulator: OrderStatusSimulator | None = None,
) -> OrderResponse:
    sim = simulator or OrderStatusSimulator()
    updated = sim.advance_status(
        db=db,
        order_id=order_id,
        user_id=user_id,
        target_status=target_status,
        note=note,
    )
    return _build_order_response(updated)


def cancel_order(
    db: Session,
    order_id: int,
    user_id: str,
    *,
    note: str | None = None,
    simulator: OrderStatusSimulator | None = None,
) -> OrderResponse:
    sim = simulator or OrderStatusSimulator()
    updated = sim.cancel(db=db, order_id=order_id, user_id=user_id, note=note)
    return _build_order_response(updated)
