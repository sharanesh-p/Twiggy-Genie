"""Service functions for authenticated, concurrency-safe shopping cart management.

Concurrency strategy:
- Database enforces UNIQUE(user_id) on carts and UNIQUE(cart_id, menu_item_id) on cart_items.
- On PostgreSQL, cart and cart-item lookups use SELECT ... FOR UPDATE row locks inside the
  request transaction.
- On SQLite, connections enable PRAGMA busy_timeout=5000 and writers serialize cleanly.
- Quantity increments use an atomic conditional SQL UPDATE (quantity = quantity + delta WHERE
  quantity + delta <= MAX_ITEM_QUANTITY) instead of unsafe Python read-then-write math,
  preventing lost updates and duplicate cart_items rows under concurrent requests.
"""

from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationDomainError,
)
from app.models.entities import Cart, CartItem, MenuItem, Restaurant
from app.schemas.cart import (
    AddCartItemRequest,
    CartItemResponse,
    CartResponse,
    CartRestaurantGroupResponse,
    UpdateCartItemRequest,
)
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
    validate_confirmed_allergen_token,
)

MAX_ITEM_QUANTITY = 50


def _to_money(value: Decimal | float | int | str) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _is_postgresql(db: Session) -> bool:
    return db.bind is not None and db.bind.dialect.name == "postgresql"


def _assert_restaurant_open(restaurant: Restaurant) -> None:
    """Enforce closed-restaurant rejection using both is_open and is_available."""
    if not restaurant.is_open or not restaurant.is_available:
        raise ConflictError(f"Restaurant '{restaurant.name}' is currently closed/unavailable.")


def _load_cart_by_user(db: Session, user_id: str, *, for_update: bool = False) -> Cart | None:
    stmt = (
        select(Cart)
        .options(
            selectinload(Cart.restaurant),
            selectinload(Cart.items)
            .selectinload(CartItem.menu_item)
            .selectinload(MenuItem.restaurant),
        )
        .where(Cart.user_id == user_id)
        .execution_options(populate_existing=True)
    )
    if for_update and _is_postgresql(db):
        stmt = stmt.with_for_update()
    return db.scalar(stmt)


def _build_cart_response(cart: Cart | None, user_id: str) -> CartResponse:
    if cart is None or not cart.items:
        return CartResponse(
            id=cart.id if cart is not None else None,
            user_id=user_id,
            restaurant_id=None,
            restaurant_name=None,
            restaurant_count=0,
            is_multi_restaurant=False,
            items=[],
            restaurant_groups=[],
            item_count=0,
            subtotal_amount=0.0,
            delivery_fee=0.0,
            tax_amount=0.0,
            total_amount=0.0,
        )

    item_responses: list[CartItemResponse] = []
    groups_map: dict[int, dict] = {}
    total_dec = Decimal("0.00")
    item_count = 0

    for item in cart.items:
        menu_item = item.menu_item
        rest = menu_item.restaurant
        unit_price_dec = _to_money(menu_item.price)
        subtotal_dec = _to_money(unit_price_dec * item.quantity)
        total_dec = _to_money(total_dec + subtotal_dec)
        item_count += item.quantity
        serialized = CartItemResponse(
            id=item.id,
            menu_item_id=item.menu_item_id,
            restaurant_id=menu_item.restaurant_id,
            restaurant_name=rest.name if rest is not None else "",
            item_name=menu_item.name,
            is_vegetarian=menu_item.veg_type == "veg",
            veg_type=menu_item.veg_type,
            quantity=item.quantity,
            unit_price=float(unit_price_dec),
            subtotal=float(subtotal_dec),
            allergens=list(menu_item.allergens or []),
            allergens_verified=bool(getattr(menu_item, "allergens_verified", False)),
            image_url=resolve_dish_image_url(
                menu_item.dataset_id,
                menu_item.name,
                menu_item.image_url,
            ),
        )
        item_responses.append(serialized)
        g = groups_map.get(menu_item.restaurant_id)
        if g is None:
            g = {
                "restaurant": rest,
                "items": [],
                "item_count": 0,
                "subtotal_dec": Decimal("0.00"),
            }
            groups_map[menu_item.restaurant_id] = g
        g["items"].append(serialized)
        g["item_count"] += item.quantity
        g["subtotal_dec"] = _to_money(g["subtotal_dec"] + subtotal_dec)

    restaurant_groups: list[CartRestaurantGroupResponse] = []
    for rid in sorted(groups_map.keys()):
        g = groups_map[rid]
        rest = g["restaurant"]
        group_sub = float(g["subtotal_dec"])
        restaurant_groups.append(
            CartRestaurantGroupResponse(
                restaurant_id=rid,
                restaurant_name=rest.name if rest is not None else f"Restaurant #{rid}",
                cuisine_type=(rest.cuisine_type or rest.cuisine) if rest is not None else None,
                location=(rest.location or rest.city) if rest is not None else None,
                is_open=bool(rest.is_open) if rest is not None else True,
                is_available=bool(rest.is_available) if rest is not None else True,
                image_url=(
                    resolve_restaurant_image_url(
                        rest.dataset_id,
                        rest.image_url,
                        cuisine=rest.cuisine_type or rest.cuisine,
                    )
                    if rest is not None
                    else None
                ),
                items=g["items"],
                item_count=g["item_count"],
                subtotal_amount=group_sub,
                delivery_fee=0.0,
                tax_amount=0.0,
                total_amount=group_sub,
            )
        )

    restaurant_count = len(restaurant_groups)
    single_group = restaurant_groups[0] if restaurant_count == 1 else None

    return CartResponse(
        id=cart.id,
        user_id=cart.user_id,
        restaurant_id=single_group.restaurant_id if single_group is not None else None,
        restaurant_name=single_group.restaurant_name if single_group is not None else None,
        restaurant_count=restaurant_count,
        is_multi_restaurant=restaurant_count > 1,
        items=item_responses,
        restaurant_groups=restaurant_groups,
        item_count=item_count,
        subtotal_amount=float(total_dec),
        delivery_fee=0.0,
        tax_amount=0.0,
        total_amount=float(total_dec),
    )


def get_cart(db: Session, user_id: str) -> CartResponse:
    """Return the active cart for the authenticated user."""
    cleaned_user_id = user_id.strip()
    cart = _load_cart_by_user(db, cleaned_user_id)
    return _build_cart_response(cart, cleaned_user_id)


def _atomic_increment_cart_item(
    db: Session,
    cart_id: int,
    menu_item_id: int,
    delta: int,
    authoritative_price: float,
) -> bool:
    """Atomically increment quantity if row exists and stays <= MAX_ITEM_QUANTITY.

    Returns True if incremented, False if row does not exist.
    Raises ValidationDomainError if row exists but increment would exceed MAX_ITEM_QUANTITY.
    """
    upd_stmt = (
        update(CartItem)
        .where(
            CartItem.cart_id == cart_id,
            CartItem.menu_item_id == menu_item_id,
            CartItem.quantity + delta <= MAX_ITEM_QUANTITY,
        )
        .values(
            quantity=CartItem.quantity + delta,
            unit_price=authoritative_price,
        )
    )
    res = db.execute(upd_stmt)
    if res.rowcount == 1:
        return True

    exists = db.scalar(
        select(CartItem.id).where(
            CartItem.cart_id == cart_id,
            CartItem.menu_item_id == menu_item_id,
        )
    )
    if exists is not None:
        raise ValidationDomainError(f"Maximum quantity per item is {MAX_ITEM_QUANTITY}.")
    return False


def add_item_to_cart(
    db: Session,
    payload: AddCartItemRequest,
    *,
    authenticated_user_id: str | None = None,
    safety_context: TrustedSafetyContext | None = None,
) -> CartResponse:
    """Add a menu item to the authenticated user's cart safely under concurrent calls."""
    effective_user_id = (authenticated_user_id or payload.user_id or "").strip()
    if not effective_user_id:
        raise ValidationDomainError("user_id must not be empty.")
    if payload.user_id is not None and authenticated_user_id is not None:
        if payload.user_id.strip() != authenticated_user_id.strip():
            raise ForbiddenError("Supplied user_id does not match authenticated user.")

    trusted_context = load_trusted_safety_context(
        db,
        effective_user_id,
        provided_context=safety_context,
    )

    for attempt in range(3):
        menu_item = db.scalar(
            select(MenuItem)
            .options(selectinload(MenuItem.restaurant))
            .where(MenuItem.id == payload.menu_item_id)
        )
        if menu_item is None:
            raise NotFoundError(f"Menu item with id {payload.menu_item_id} was not found.")

        if payload.restaurant_id is not None and payload.restaurant_id != menu_item.restaurant_id:
            raise ConflictError(
                f"Menu item {menu_item.id} does not belong to restaurant {payload.restaurant_id}."
            )

        _assert_restaurant_open(menu_item.restaurant)

        if not menu_item.is_available:
            raise ConflictError(f"Menu item '{menu_item.name}' is currently unavailable.")

        safety_decision = evaluate_menu_item_safety(trusted_context, menu_item)
        if not safety_decision.safe and safety_decision.reason != SafetyRejectionReason.ALLERGEN_MATCH:
            assert_dish_safe(trusted_context, menu_item)

        authoritative_price = float(_to_money(menu_item.price))

        try:
            cart = _load_cart_by_user(db, effective_user_id, for_update=True)
            current_cart_items = (
                [(ci.menu_item_id, ci.quantity, ci.menu_item.price) for ci in cart.items]
                if cart is not None and cart.items
                else []
            )
            current_fp = compute_cart_state_fingerprint(
                derive_cart_restaurant_id(
                    ci.menu_item.restaurant_id for ci in (cart.items if cart is not None else [])
                ),
                current_cart_items,
            )

            existing_qty = 0
            if cart is not None:
                for existing_item in cart.items:
                    if existing_item.menu_item_id == menu_item.id:
                        existing_qty = existing_item.quantity
                        continue
                    ex_decision = evaluate_menu_item_safety(trusted_context, existing_item.menu_item)
                    if not ex_decision.safe:
                        if ex_decision.reason == SafetyRejectionReason.ALLERGEN_MATCH and has_valid_allergen_acknowledgement(
                            db,
                            user_id=effective_user_id,
                            menu_item_id=existing_item.menu_item_id,
                            quantity=existing_item.quantity,
                            matched_allergens=ex_decision.matched_allergens,
                            cart_fingerprint=current_fp,
                        ):
                            continue
                        assert_dish_safe(
                            trusted_context,
                            existing_item.menu_item,
                            cart_conflict=True,
                        )

            resulting_qty = existing_qty + payload.quantity
            if resulting_qty > MAX_ITEM_QUANTITY:
                raise ValidationDomainError(f"Maximum quantity per item is {MAX_ITEM_QUANTITY}.")

            ack_to_consume = None
            if not safety_decision.safe and safety_decision.reason == SafetyRejectionReason.ALLERGEN_MATCH:
                if payload.allergy_acknowledgement_token:
                    ack_to_consume = validate_confirmed_allergen_token(
                        db,
                        token=payload.allergy_acknowledgement_token,
                        user_id=effective_user_id,
                        menu_item_id=menu_item.id,
                        quantity=resulting_qty,
                        matched_allergens=safety_decision.matched_allergens,
                        cart_fingerprint=current_fp,
                        expected_purpose="cart_add",
                    )
                else:
                    raise_allergy_acknowledgement_required(
                        db,
                        user_id=effective_user_id,
                        menu_item=menu_item,
                        quantity=resulting_qty,
                        matched_allergens=safety_decision.matched_allergens,
                        cart_fingerprint=current_fp,
                        purpose="cart_add",
                    )

            if cart is None:
                cart = Cart(user_id=effective_user_id, restaurant_id=menu_item.restaurant_id)
                db.add(cart)
                db.flush()
            else:
                cart.restaurant_id = menu_item.restaurant_id

            incremented = _atomic_increment_cart_item(
                db=db,
                cart_id=cart.id,
                menu_item_id=menu_item.id,
                delta=payload.quantity,
                authoritative_price=authoritative_price,
            )
            if not incremented:
                db.add(
                    CartItem(
                        cart_id=cart.id,
                        menu_item_id=menu_item.id,
                        quantity=payload.quantity,
                        unit_price=authoritative_price,
                    )
                )

            db.flush()
            post_rows = db.execute(
                select(
                    CartItem.menu_item_id,
                    CartItem.quantity,
                    MenuItem.price,
                    MenuItem.restaurant_id,
                )
                .join(MenuItem, CartItem.menu_item_id == MenuItem.id)
                .where(CartItem.cart_id == cart.id)
            ).all()
            cart.restaurant_id = derive_cart_restaurant_id(rid for _mid, _qty, _p, rid in post_rows)
            if ack_to_consume is not None:
                from datetime import datetime, timezone

                post_fp = compute_cart_state_fingerprint(
                    cart.restaurant_id,
                    [(int(mid), int(qty), price) for mid, qty, price, _rid in post_rows],
                )
                ack_to_consume.cart_fingerprint = post_fp
                ack_to_consume.used_at = datetime.now(timezone.utc)

            db.commit()
            db.expire_all()
            refreshed_cart = _load_cart_by_user(db, effective_user_id)
            return _build_cart_response(refreshed_cart, effective_user_id)
        except IntegrityError:
            db.rollback()
            if attempt == 2:
                raise ConflictError("Concurrent cart update conflict. Please retry.")

    refreshed_cart = _load_cart_by_user(db, effective_user_id)
    return _build_cart_response(refreshed_cart, effective_user_id)


def update_cart_item(
    db: Session,
    cart_item_id: int,
    payload: UpdateCartItemRequest,
    *,
    authenticated_user_id: str | None = None,
    safety_context: TrustedSafetyContext | None = None,
) -> CartResponse:
    """Update the quantity of an existing cart item belonging to the authenticated user."""
    effective_user_id = (authenticated_user_id or payload.user_id or "").strip()
    if not effective_user_id:
        raise ValidationDomainError("user_id must not be empty.")
    if payload.user_id is not None and authenticated_user_id is not None:
        if payload.user_id.strip() != authenticated_user_id.strip():
            raise ForbiddenError("Supplied user_id does not match authenticated user.")

    trusted_context = load_trusted_safety_context(
        db,
        effective_user_id,
        provided_context=safety_context,
    )

    # Global lock order: User -> Cart -> CartItem -> AllergyAcknowledgement
    target_cart_id = db.scalar(select(CartItem.cart_id).where(CartItem.id == cart_item_id))
    if target_cart_id is None:
        raise NotFoundError(f"Cart item with id {cart_item_id} was not found.")

    if _is_postgresql(db):
        db.scalar(select(Cart.id).where(Cart.id == target_cart_id).with_for_update())

    stmt = (
        select(CartItem)
        .options(
            selectinload(CartItem.cart)
            .selectinload(Cart.items)
            .selectinload(CartItem.menu_item),
            selectinload(CartItem.menu_item).selectinload(MenuItem.restaurant),
        )
        .where(CartItem.id == cart_item_id)
        .execution_options(populate_existing=True)
    )
    if _is_postgresql(db):
        stmt = stmt.with_for_update()

    cart_item = db.scalar(stmt)
    if cart_item is None:
        raise NotFoundError(f"Cart item with id {cart_item_id} was not found.")

    if cart_item.cart.user_id != effective_user_id:
        raise ForbiddenError("Cart item does not belong to the requesting user.")

    _assert_restaurant_open(cart_item.menu_item.restaurant)

    if not cart_item.menu_item.is_available:
        raise ConflictError(f"Menu item '{cart_item.menu_item.name}' is currently unavailable.")

    current_fp = compute_cart_state_fingerprint(
        derive_cart_restaurant_id(ci.menu_item.restaurant_id for ci in cart_item.cart.items),
        [(ci.menu_item_id, ci.quantity, ci.menu_item.price) for ci in cart_item.cart.items],
    )

    safety_decision = evaluate_menu_item_safety(trusted_context, cart_item.menu_item)
    ack_to_consume = None
    if not safety_decision.safe:
        if safety_decision.reason == SafetyRejectionReason.ALLERGEN_MATCH:
            if payload.allergy_acknowledgement_token:
                ack_to_consume = validate_confirmed_allergen_token(
                    db,
                    token=payload.allergy_acknowledgement_token,
                    user_id=effective_user_id,
                    menu_item_id=cart_item.menu_item_id,
                    quantity=payload.quantity,
                    matched_allergens=safety_decision.matched_allergens,
                    cart_fingerprint=current_fp,
                    expected_purpose="cart_update",
                )
            else:
                raise_allergy_acknowledgement_required(
                    db,
                    user_id=effective_user_id,
                    menu_item=cart_item.menu_item,
                    quantity=payload.quantity,
                    matched_allergens=safety_decision.matched_allergens,
                    cart_fingerprint=current_fp,
                    purpose="cart_update",
                    cart_item_id=cart_item.id,
                )
        else:
            assert_dish_safe(trusted_context, cart_item.menu_item)

    for sibling_item in cart_item.cart.items:
        if sibling_item.id != cart_item.id:
            sib_decision = evaluate_menu_item_safety(trusted_context, sibling_item.menu_item)
            if not sib_decision.safe:
                if sib_decision.reason == SafetyRejectionReason.ALLERGEN_MATCH and has_valid_allergen_acknowledgement(
                    db,
                    user_id=effective_user_id,
                    menu_item_id=sibling_item.menu_item_id,
                    quantity=sibling_item.quantity,
                    matched_allergens=sib_decision.matched_allergens,
                    cart_fingerprint=current_fp,
                ):
                    continue
                assert_dish_safe(
                    trusted_context,
                    sibling_item.menu_item,
                    cart_conflict=True,
                )

    db.execute(
        update(CartItem)
        .where(CartItem.id == cart_item_id)
        .values(
            quantity=payload.quantity,
            unit_price=float(_to_money(cart_item.menu_item.price)),
        )
    )
    db.flush()
    post_rows = db.execute(
        select(
            CartItem.menu_item_id,
            CartItem.quantity,
            MenuItem.price,
            MenuItem.restaurant_id,
        )
        .join(MenuItem, CartItem.menu_item_id == MenuItem.id)
        .where(CartItem.cart_id == cart_item.cart_id)
    ).all()
    cart_item.cart.restaurant_id = derive_cart_restaurant_id(rid for _mid, _qty, _p, rid in post_rows)
    if ack_to_consume is not None:
        from datetime import datetime, timezone

        post_fp = compute_cart_state_fingerprint(
            cart_item.cart.restaurant_id,
            [(int(mid), int(qty), price) for mid, qty, price, _rid in post_rows],
        )
        ack_to_consume.cart_fingerprint = post_fp
        ack_to_consume.used_at = datetime.now(timezone.utc)
    db.commit()
    db.expire_all()

    refreshed_cart = _load_cart_by_user(db, effective_user_id)
    return _build_cart_response(refreshed_cart, effective_user_id)


def remove_cart_item(db: Session, cart_item_id: int, user_id: str) -> CartResponse:
    """Remove an item from the authenticated user's cart and clear restaurant lock if empty."""
    cleaned_user_id = user_id.strip()
    target_cart_id = db.scalar(select(CartItem.cart_id).where(CartItem.id == cart_item_id))
    if target_cart_id is None:
        raise NotFoundError(f"Cart item with id {cart_item_id} was not found.")

    # Serialize parent cart mutation before deleting item (matches global lock order)
    if _is_postgresql(db):
        db.scalar(select(Cart.id).where(Cart.id == target_cart_id).with_for_update())

    cart_item = db.scalar(
        select(CartItem)
        .options(selectinload(CartItem.cart))
        .where(CartItem.id == cart_item_id)
        .execution_options(populate_existing=True)
    )
    if cart_item is None:
        raise NotFoundError(f"Cart item with id {cart_item_id} was not found.")

    if cart_item.cart.user_id != cleaned_user_id:
        raise ForbiddenError("Cart item does not belong to the requesting user.")

    cart_id = cart_item.cart_id
    db.delete(cart_item)
    db.flush()

    remaining_rids = db.execute(
        select(MenuItem.restaurant_id)
        .join(CartItem, CartItem.menu_item_id == MenuItem.id)
        .where(CartItem.cart_id == cart_id)
    ).scalars().all()
    cart = db.get(Cart, cart_id)
    if cart is not None:
        cart.restaurant_id = derive_cart_restaurant_id(remaining_rids)

    db.commit()
    db.expire_all()

    refreshed_cart = _load_cart_by_user(db, cleaned_user_id)
    return _build_cart_response(refreshed_cart, cleaned_user_id)


def remove_restaurant_from_cart(db: Session, restaurant_id: int, user_id: str) -> CartResponse:
    """Remove all items belonging to one restaurant without affecting other restaurants in the cart."""
    cleaned_user_id = user_id.strip()
    cart = _load_cart_by_user(db, cleaned_user_id, for_update=True)
    if cart is None or not cart.items:
        raise NotFoundError(f"No items from restaurant {restaurant_id} were found in your cart.")

    matching = [ci for ci in cart.items if ci.menu_item.restaurant_id == restaurant_id]
    if not matching:
        raise NotFoundError(f"No items from restaurant {restaurant_id} were found in your cart.")

    for ci in matching:
        db.delete(ci)
    db.flush()

    remaining_rids = db.execute(
        select(MenuItem.restaurant_id)
        .join(CartItem, CartItem.menu_item_id == MenuItem.id)
        .where(CartItem.cart_id == cart.id)
    ).scalars().all()
    cart.restaurant_id = derive_cart_restaurant_id(remaining_rids)
    db.commit()
    db.expire_all()

    refreshed_cart = _load_cart_by_user(db, cleaned_user_id)
    return _build_cart_response(refreshed_cart, cleaned_user_id)


def clear_cart(db: Session, user_id: str) -> CartResponse:
    """Clear all items and restaurant lock from the authenticated user's cart."""
    cleaned_user_id = user_id.strip()
    cart = _load_cart_by_user(db, cleaned_user_id, for_update=True)
    if cart is not None:
        cart.items.clear()
        cart.restaurant_id = None
        db.commit()
        db.expire_all()
    return _build_cart_response(_load_cart_by_user(db, cleaned_user_id), cleaned_user_id)
