"""Deterministic local order lifecycle and status simulator (no external delivery partner)."""

from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.models.entities import Order, OrderItem, OrderStatus, OrderStatusHistory

LIFECYCLE_SEQUENCE: tuple[OrderStatus, ...] = (
    OrderStatus.PLACED,
    OrderStatus.ACCEPTED,
    OrderStatus.PREPARING,
    OrderStatus.OUT_FOR_DELIVERY,
    OrderStatus.DELIVERED,
)

NEXT_STATUS: dict[OrderStatus, OrderStatus] = {
    LIFECYCLE_SEQUENCE[i]: LIFECYCLE_SEQUENCE[i + 1]
    for i in range(len(LIFECYCLE_SEQUENCE) - 1)
}

CANCELLABLE_STATUSES: frozenset[OrderStatus] = frozenset(
    {OrderStatus.PLACED, OrderStatus.ACCEPTED}
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class OrderStatusSimulator:
    """Deterministic, local order-status simulator supporting injectable clock and intervals."""

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] | None = None,
        interval_seconds: int | None = None,
    ) -> None:
        self._clock = clock or _utc_now
        self.interval_seconds = (
            interval_seconds
            if interval_seconds is not None
            else get_settings().order_status_interval_seconds
        )

    def _load_owned_order(self, db: Session, order_id: int, user_id: str) -> Order:
        order = db.scalar(
            select(Order)
            .options(
                selectinload(Order.restaurant),
                selectinload(Order.checkout),
                selectinload(Order.items).selectinload(OrderItem.menu_item),
                selectinload(Order.status_history),
            )
            .where(Order.id == order_id)
        )
        if order is None:
            raise NotFoundError(f"Order with id {order_id} was not found.")
        if order.user_id != user_id.strip():
            raise ForbiddenError("Order does not belong to the requesting user.")
        return order

    def advance_status(
        self,
        db: Session,
        order_id: int,
        user_id: str,
        *,
        target_status: OrderStatus | None = None,
        note: str | None = None,
    ) -> Order:
        """Advance an order exactly one step along PLACED->ACCEPTED->PREPARING->OUT_FOR_DELIVERY->DELIVERED."""
        order = self._load_owned_order(db, order_id, user_id)
        current = order.order_status

        if current in {OrderStatus.DELIVERED, OrderStatus.CANCELLED}:
            raise ConflictError(f"Order in terminal status '{current.value}' cannot transition further.")

        expected_next = NEXT_STATUS.get(current)
        if expected_next is None:
            raise ConflictError(f"No valid forward transition from status '{current.value}'.")

        next_status = target_status or expected_next
        if next_status == OrderStatus.CANCELLED:
            return self.cancel(db, order_id, user_id, note=note)
        if next_status != expected_next:
            raise ConflictError(
                f"Invalid status transition from '{current.value}' to '{next_status.value}'. "
                f"Expected '{expected_next.value}'."
            )

        now = _ensure_utc(self._clock())
        order.order_status = next_status
        order.status_updated_at = now
        db.add(
            OrderStatusHistory(
                order_id=order.id,
                status=next_status,
                previous_status=current,
                note=note or f"Simulated transition {current.value} -> {next_status.value}",
                transitioned_at=now,
            )
        )
        db.commit()
        return self._load_owned_order(db, order.id, user_id)

    def sync_order_by_elapsed_time(
        self,
        db: Session,
        order_id: int,
        user_id: str,
    ) -> Order:
        """Persist deterministic forward transitions based on elapsed clock time since created_at."""
        order = self._load_owned_order(db, order_id, user_id)
        if order.order_status in {OrderStatus.DELIVERED, OrderStatus.CANCELLED}:
            return order
        if self.interval_seconds <= 0:
            return order

        now = _ensure_utc(self._clock())
        created = _ensure_utc(order.created_at)
        elapsed_seconds = max(0.0, (now - created).total_seconds())
        target_index = min(
            len(LIFECYCLE_SEQUENCE) - 1,
            int(elapsed_seconds // self.interval_seconds),
        )
        current_index = LIFECYCLE_SEQUENCE.index(order.order_status)

        while current_index < target_index:
            prev_status = LIFECYCLE_SEQUENCE[current_index]
            next_index = current_index + 1
            next_status = LIFECYCLE_SEQUENCE[next_index]
            scheduled_ts = created + timedelta(seconds=next_index * self.interval_seconds)
            step_ts = scheduled_ts if scheduled_ts <= now else now
            order.order_status = next_status
            order.status_updated_at = step_ts
            db.add(
                OrderStatusHistory(
                    order_id=order.id,
                    status=next_status,
                    previous_status=prev_status,
                    note="Deterministic elapsed-time simulation",
                    transitioned_at=step_ts,
                )
            )
            current_index = next_index

        if db.new or db.dirty:
            db.commit()
            return self._load_owned_order(db, order.id, user_id)
        return order

    def cancel(
        self,
        db: Session,
        order_id: int,
        user_id: str,
        *,
        note: str | None = None,
    ) -> Order:
        """Cancel an order only when in PLACED or ACCEPTED status."""
        order = self._load_owned_order(db, order_id, user_id)
        current = order.order_status
        if current not in CANCELLABLE_STATUSES:
            raise ConflictError(
                f"Orders in status '{current.value}' cannot be cancelled. "
                "Cancellation is allowed only in PLACED or ACCEPTED status."
            )

        now = _ensure_utc(self._clock())
        order.order_status = OrderStatus.CANCELLED
        order.status_updated_at = now
        db.add(
            OrderStatusHistory(
                order_id=order.id,
                status=OrderStatus.CANCELLED,
                previous_status=current,
                note=note or "Cancelled by customer",
                transitioned_at=now,
            )
        )
        db.commit()
        return self._load_owned_order(db, order.id, user_id)
