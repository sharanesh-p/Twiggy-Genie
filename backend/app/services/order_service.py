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
    Checkout,
    MenuItem,
    Order,
    OrderItem,
    OrderPreview,
    OrderStatus,
    OrderStatusHistory,
    Restaurant,
)
from app.schemas.order import (
    CheckoutResponse,
    CreateOrderRequest,
    OrderItemResponse,
    OrderPreviewItemResponse,
    OrderPreviewRequest,
    OrderPreviewResponse,
    OrderPreviewRestaurantGroupResponse,
    OrderResponse,
    OrderStatusEventResponse,
)
from app.services.eta_service import compute_city_centers, estimate_delivery_eta
from app.services.order_simulator import OrderStatusSimulator
from app.services.preference_catalog import resolve_dish_image_url, resolve_restaurant_image_url
from app.services.safety_service import (
    SafetyRejectionReason,
    TrustedSafetyContext,
    assert_dish_safe,
    compute_cart_state_fingerprint,
    derive_cart_restaurant_id,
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


def _compute_cart_fingerprint(restaurant_id: int | None, items: list[dict]) -> str:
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


def _build_order_response(
    order: Order,
    *,
    created_orders: list[OrderResponse] | None = None,
) -> OrderResponse:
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
    total_float = float(_to_money(order.total_amount))
    return OrderResponse(
        id=order.id,
        user_id=order.user_id,
        restaurant_id=order.restaurant_id,
        restaurant_name=order.restaurant.name,
        checkout_id=order.checkout_id,
        checkout_ref=order.checkout.checkout_ref if order.checkout is not None else None,
        subtotal_amount=total_float,
        delivery_fee=0.0,
        tax_amount=0.0,
        total_amount=total_float,
        order_status=order.order_status,
        delivery_address=order.delivery_address,
        created_at=order.created_at,
        status_updated_at=order.status_updated_at or order.created_at,
        items=item_responses,
        status_history=history_responses,
        created_orders=created_orders,
    )


def _group_snapshot_items(
    cart_items: list[CartItem],
    snapshot_items: list[dict],
) -> list[dict]:
    """Group validated snapshot items by restaurant_id sorted ascending."""
    rest_by_id: dict[int, Restaurant] = {}
    for ci in cart_items:
        rest_by_id[ci.menu_item.restaurant_id] = ci.menu_item.restaurant

    grouped: dict[int, dict] = {}
    for snap in snapshot_items:
        rid = int(snap["restaurant_id"])
        g = grouped.get(rid)
        if g is None:
            rest = rest_by_id[rid]
            g = {
                "restaurant": rest,
                "restaurant_id": rid,
                "restaurant_name": rest.name,
                "items": [],
                "item_count": 0,
                "subtotal_dec": Decimal("0.00"),
                "max_prep": 0,
            }
            grouped[rid] = g
        g["items"].append(snap)
        g["item_count"] += int(snap["quantity"])
        g["subtotal_dec"] = _to_money(g["subtotal_dec"] + _to_money(snap["subtotal"]))
        prep = int(snap.get("_prep_minutes") or 0)
        if prep > g["max_prep"]:
            g["max_prep"] = prep

    return [grouped[rid] for rid in sorted(grouped.keys())]


def _validate_live_cart(
    db: Session,
    user_id: str,
    *,
    lock_cart: bool = False,
    lock_user: bool = False,
    rollback_before_allergy_raise: bool = False,
    safety_context: TrustedSafetyContext | None = None,
) -> tuple[Cart, list[dict], Decimal, int, list[dict]]:
    """Validate EVERY restaurant group and item in the unified cart atomically."""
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
            selectinload(Cart.items)
            .selectinload(CartItem.menu_item)
            .selectinload(MenuItem.restaurant),
        )
        .where(Cart.user_id == user_id)
    )
    if lock_cart:
        cart_stmt = cart_stmt.execution_options(populate_existing=True)

    cart = db.scalar(cart_stmt)
    if cart is None or not cart.items:
        raise ValidationDomainError("Cannot preview or place an order because the cart is empty.")

    total_dec = Decimal("0.00")
    max_prep = 0
    snapshot_items: list[dict] = []
    live_fp_rid = derive_cart_restaurant_id(ci.menu_item.restaurant_id for ci in cart.items)
    live_fp = compute_cart_state_fingerprint(
        live_fp_rid,
        [(ci.menu_item_id, ci.quantity, ci.menu_item.price) for ci in cart.items],
    )

    # Validate EVERY restaurant group before accepting any item
    seen_restaurants: dict[int, Restaurant] = {}
    for cart_item in cart.items:
        menu_item = cart_item.menu_item
        rest = menu_item.restaurant
        if rest is None:
            raise ValidationDomainError(f"Menu item '{menu_item.name}' is missing its restaurant.")
        seen_restaurants[rest.id] = rest

    for rest_id in sorted(seen_restaurants.keys()):
        rest = seen_restaurants[rest_id]
        if not rest.is_open or not rest.is_available:
            raise ConflictError(
                f"Restaurant '{rest.name}' is currently closed/unavailable."
            )

    for cart_item in cart.items:
        menu_item = cart_item.menu_item
        rest = menu_item.restaurant
        if not menu_item.is_available:
            raise ConflictError(f"Menu item '{menu_item.name}' is currently unavailable.")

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
        item_prep = int(menu_item.prep_minutes) if menu_item.prep_minutes is not None else 0
        if item_prep > max_prep:
            max_prep = item_prep

        snapshot_items.append(
            {
                "menu_item_id": menu_item.id,
                "dataset_id": menu_item.dataset_id,
                "restaurant_id": rest.id,
                "restaurant_name": rest.name,
                "item_name": menu_item.name,
                "quantity": cart_item.quantity,
                "unit_price": float(unit_price_dec),
                "subtotal": float(subtotal_dec),
                "_prep_minutes": item_prep,
                "image_url": resolve_dish_image_url(
                    menu_item.dataset_id,
                    menu_item.name,
                    menu_item.image_url,
                ),
            }
        )

    groups = _group_snapshot_items(list(cart.items), snapshot_items)
    return cart, snapshot_items, total_dec, max_prep, groups


def _serialize_preview_group(
    group: dict,
    *,
    origin_lat: float | None,
    origin_lng: float | None,
    city_centers: dict | None,
) -> tuple[OrderPreviewRestaurantGroupResponse, dict]:
    rest = group["restaurant"]
    max_prep = group["max_prep"]
    prep_for_eta = (
        max_prep
        if max_prep > 0
        else (rest.delivery_time if rest.delivery_time is not None else 0)
    )
    eta = estimate_delivery_eta(
        rest,
        prep_minutes=prep_for_eta,
        origin_lat=origin_lat,
        origin_lng=origin_lng,
        city_centers=city_centers,
    )
    clean_items = [
        {k: v for k, v in item.items() if k != "_prep_minutes"}
        for item in group["items"]
    ]
    sub_float = float(group["subtotal_dec"])
    resp_model = OrderPreviewRestaurantGroupResponse(
        restaurant_id=group["restaurant_id"],
        restaurant_name=group["restaurant_name"],
        image_url=resolve_restaurant_image_url(
            rest.dataset_id,
            rest.image_url,
            cuisine=rest.cuisine_type or rest.cuisine,
        ),
        items=[OrderPreviewItemResponse(**i) for i in clean_items],
        item_count=group["item_count"],
        subtotal_amount=sub_float,
        delivery_fee=0.0,
        tax_amount=0.0,
        total_amount=sub_float,
        distance_km=eta.distance_km,
        prep_minutes=eta.prep_minutes if max_prep > 0 else None,
        travel_minutes=eta.travel_minutes,
        estimated_eta_minutes=eta.estimated_eta_minutes,
        eta_source=eta.eta_source,
        eta_is_approximate=eta.is_approximate,
    )
    return resp_model, resp_model.model_dump(mode="json")


def preview_order(
    db: Session,
    user_id: str,
    payload: OrderPreviewRequest,
    *,
    now: datetime | None = None,
    safety_context: TrustedSafetyContext | None = None,
) -> OrderPreviewResponse:
    """Create a single-use expiring order confirmation preview bound to user and multi-restaurant cart."""
    cleaned_user_id = user_id.strip()
    if not cleaned_user_id:
        raise ValidationDomainError("user_id must not be empty.")

    cart, snapshot_items, total_dec, max_prep, groups = _validate_live_cart(
        db,
        cleaned_user_id,
        safety_context=safety_context,
    )
    clean_snapshot_items = [
        {k: v for k, v in item.items() if k != "_prep_minutes"}
        for item in snapshot_items
    ]
    fp_rid = derive_cart_restaurant_id(g["restaurant_id"] for g in groups)
    fingerprint = _compute_cart_fingerprint(fp_rid, clean_snapshot_items)
    primary_restaurant_id = groups[0]["restaurant_id"]
    primary_restaurant_name = (
        groups[0]["restaurant_name"]
        if len(groups) == 1
        else f"{len(groups)} restaurants"
    )
    current_time = _ensure_utc(now or _utc_now())
    expires_at = current_time + timedelta(
        minutes=get_settings().order_confirmation_expire_minutes
    )
    confirmation_id = f"conf_{secrets.token_urlsafe(24)}"

    city_centers = compute_city_centers(db)
    group_models: list[OrderPreviewRestaurantGroupResponse] = []
    group_dicts: list[dict] = []
    for g in groups:
        model, as_dict = _serialize_preview_group(
            g,
            origin_lat=payload.origin_lat,
            origin_lng=payload.origin_lng,
            city_centers=city_centers,
        )
        group_models.append(model)
        group_dicts.append(as_dict)

    # Top-level ETA: exact group ETA for single-restaurant; longest ETA for multi-restaurant
    eta_candidates = [gm for gm in group_models if gm.estimated_eta_minutes is not None]
    top_eta_group = (
        max(eta_candidates, key=lambda gm: gm.estimated_eta_minutes or 0)
        if eta_candidates
        else group_models[0]
    )

    item_count = sum(i["quantity"] for i in clean_snapshot_items)
    high_value_required = total_dec > HIGH_VALUE_ORDER_THRESHOLD
    cart_snapshot = {
        "restaurant_id": fp_rid,
        "restaurant_name": primary_restaurant_name,
        "restaurant_count": len(groups),
        "is_multi_restaurant": len(groups) > 1,
        "items": clean_snapshot_items,
        "restaurant_groups": group_dicts,
        "item_count": item_count,
        "subtotal_amount": float(total_dec),
        "delivery_fee": 0.0,
        "tax_amount": 0.0,
        "total_amount": float(total_dec),
        "_high_value_required": high_value_required,
        "_high_value_confirmed": False,
    }

    preview = OrderPreview(
        confirmation_id=confirmation_id,
        user_id=cleaned_user_id,
        restaurant_id=primary_restaurant_id,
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
        restaurant_id=primary_restaurant_id,
        restaurant_name=primary_restaurant_name,
        restaurant_count=len(groups),
        is_multi_restaurant=len(groups) > 1,
        items=[OrderPreviewItemResponse(**i) for i in clean_snapshot_items],
        restaurant_groups=group_models,
        item_count=item_count,
        subtotal_amount=float(total_dec),
        delivery_fee=0.0,
        tax_amount=0.0,
        total_amount=float(total_dec),
        delivery_address=preview.delivery_address,
        cart_fingerprint=fingerprint,
        created_at=preview.created_at,
        expires_at=preview.expires_at,
        distance_km=top_eta_group.distance_km if len(groups) == 1 else None,
        prep_minutes=top_eta_group.prep_minutes if max_prep > 0 else None,
        travel_minutes=top_eta_group.travel_minutes if len(groups) == 1 else None,
        estimated_eta_minutes=top_eta_group.estimated_eta_minutes,
        eta_source=top_eta_group.eta_source,
        eta_is_approximate=top_eta_group.eta_is_approximate,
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
    """Record the required first explicit confirmation for an aggregate checkout above ₹2,000."""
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

    _cart, snapshot_items, total_dec, max_prep, groups = _validate_live_cart(
        db,
        cleaned_user_id,
        lock_cart=True,
        lock_user=True,
        safety_context=safety_context,
    )
    clean_snapshot_items = [
        {k: v for k, v in item.items() if k != "_prep_minutes"}
        for item in snapshot_items
    ]
    fp_rid = derive_cart_restaurant_id(g["restaurant_id"] for g in groups)
    live_fingerprint = _compute_cart_fingerprint(fp_rid, clean_snapshot_items)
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

    primary_restaurant_name = (
        groups[0]["restaurant_name"]
        if len(groups) == 1
        else f"{len(groups)} restaurants"
    )
    city_centers = compute_city_centers(db)
    group_models = [
        _serialize_preview_group(g, origin_lat=None, origin_lng=None, city_centers=city_centers)[0]
        for g in groups
    ]
    item_count = sum(i["quantity"] for i in clean_snapshot_items)
    return OrderPreviewResponse(
        confirmation_id=preview.confirmation_id,
        user_id=preview.user_id,
        restaurant_id=groups[0]["restaurant_id"],
        restaurant_name=primary_restaurant_name,
        restaurant_count=len(groups),
        is_multi_restaurant=len(groups) > 1,
        items=[OrderPreviewItemResponse(**i) for i in clean_snapshot_items],
        restaurant_groups=group_models,
        item_count=item_count,
        subtotal_amount=float(total_dec),
        delivery_fee=0.0,
        tax_amount=0.0,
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

        cart, snapshot_items, total_dec, _max_prep, groups = _validate_live_cart(
            db,
            cleaned_user_id,
            lock_cart=True,
            lock_user=True,
            rollback_before_allergy_raise=True,
            safety_context=safety_context,
        )
        clean_snapshot_items = [
            {k: v for k, v in item.items() if k != "_prep_minutes"}
            for item in snapshot_items
        ]
        fp_rid = derive_cart_restaurant_id(g["restaurant_id"] for g in groups)
        live_fingerprint = _compute_cart_fingerprint(fp_rid, clean_snapshot_items)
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

        # Atomic parent Checkout + 1..N child restaurant Orders in one transaction
        checkout_ref = f"chk_{secrets.token_urlsafe(12)}"
        checkout = Checkout(
            checkout_ref=checkout_ref,
            user_id=cleaned_user_id,
            delivery_address=delivery_address,
            subtotal_amount=float(total_dec),
            delivery_fee=0.0,
            tax_amount=0.0,
            total_amount=float(total_dec),
            confirmation_id=preview.confirmation_id,
            created_at=current_time,
        )
        db.add(checkout)
        db.flush()

        created_order_rows: list[Order] = []
        for g in groups:
            order_items_to_create = [
                OrderItem(
                    menu_item_id=item["menu_item_id"],
                    item_name=item["item_name"],
                    quantity=item["quantity"],
                    unit_price=item["unit_price"],
                )
                for item in g["items"]
            ]
            order = Order(
                user_id=cleaned_user_id,
                restaurant_id=g["restaurant_id"],
                checkout_id=checkout.id,
                total_amount=float(g["subtotal_dec"]),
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
            created_order_rows.append(order)

        db.flush()
        created_order_ids = [o.id for o in created_order_rows]

        # Bind confirmation record atomically so retries cannot duplicate orders
        preview.order_id = created_order_ids[0]
        updated_snap = dict(preview.cart_snapshot or {})
        updated_snap["_created_order_ids"] = created_order_ids
        updated_snap["_checkout_ref"] = checkout.checkout_ref
        preview.cart_snapshot = updated_snap
        flag_modified(preview, "cart_snapshot")

        # Clear cart only after parent checkout and all child restaurant orders succeed
        cart.items.clear()
        cart.restaurant_id = None
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("This confirmation_id has already been consumed.") from exc
    except Exception:
        db.rollback()
        raise

    hydrated_orders = list(
        db.scalars(
            select(Order)
            .options(
                selectinload(Order.restaurant),
                selectinload(Order.checkout),
                selectinload(Order.items).selectinload(OrderItem.menu_item),
                selectinload(Order.status_history),
            )
            .where(Order.id.in_(created_order_ids))
            .order_by(Order.id.asc())
        ).all()
    )
    assert hydrated_orders
    serialized_all = [_build_order_response(o) for o in hydrated_orders]
    return _build_order_response(
        hydrated_orders[0],
        created_orders=serialized_all if len(serialized_all) > 1 else None,
    )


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


def get_checkout(
    db: Session,
    checkout_ref: str,
    user_id: str,
    *,
    simulator: OrderStatusSimulator | None = None,
) -> CheckoutResponse:
    """Return an owned parent checkout and all its child restaurant orders."""
    cleaned_user_id = user_id.strip()
    cleaned_ref = checkout_ref.strip()
    if not cleaned_user_id:
        raise ValidationDomainError("user_id must not be empty.")
    checkout = db.scalar(
        select(Checkout)
        .options(
            selectinload(Checkout.orders).selectinload(Order.restaurant),
            selectinload(Checkout.orders).selectinload(Order.checkout),
            selectinload(Checkout.orders).selectinload(Order.items).selectinload(OrderItem.menu_item),
            selectinload(Checkout.orders).selectinload(Order.status_history),
        )
        .where(Checkout.checkout_ref == cleaned_ref)
    )
    if checkout is None:
        raise NotFoundError(f"Checkout '{cleaned_ref}' was not found.")
    if checkout.user_id != cleaned_user_id:
        raise ForbiddenError("You do not have permission to view another user's checkout.")

    sim = simulator or OrderStatusSimulator()
    synced = [sim.sync_order_by_elapsed_time(db, o.id, cleaned_user_id) for o in checkout.orders]
    return CheckoutResponse(
        id=checkout.id,
        checkout_ref=checkout.checkout_ref,
        user_id=checkout.user_id,
        delivery_address=checkout.delivery_address,
        subtotal_amount=float(_to_money(checkout.subtotal_amount)),
        delivery_fee=float(_to_money(checkout.delivery_fee)),
        tax_amount=float(_to_money(checkout.tax_amount)),
        total_amount=float(_to_money(checkout.total_amount)),
        created_at=checkout.created_at,
        orders=[_build_order_response(o) for o in synced],
    )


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
