"""Persistent database-backed conversation store for chat history and pending confirmations."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal
import uuid

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload, sessionmaker

from app.core.exceptions import ForbiddenError, NotFoundError
from app.models.entities import ChatMessage, ChatSession


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@dataclass(frozen=True)
class ConversationMessage:
    """Single user or assistant turn stored in session history."""

    role: Literal["user", "assistant"]
    content: str
    timestamp: datetime = field(default_factory=_utc_now)


@dataclass
class PendingOrderConfirmation:
    """State tracking an order summary awaiting explicit user approval."""

    confirmation_token: str
    cart_fingerprint: str
    cart_snapshot: dict[str, Any]
    delivery_address: str | None = None
    created_at: datetime = field(default_factory=_utc_now)


@dataclass
class ConversationSession:
    """Session state bound to a single user_id."""

    session_id: str
    user_id: str
    messages: list[ConversationMessage] = field(default_factory=list)
    pending_confirmation: PendingOrderConfirmation | None = None
    created_at: datetime = field(default_factory=_utc_now)
    updated_at: datetime = field(default_factory=_utc_now)


class DatabaseConversationStore:
    """SQLAlchemy-backed conversation store preserving history and confirmations across restarts."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        max_history: int = 20,
    ) -> None:
        self._session_factory = session_factory
        self.max_history = max(2, max_history)

    @staticmethod
    def _to_domain(row: ChatSession) -> ConversationSession:
        pending: PendingOrderConfirmation | None = None
        if (
            row.pending_confirmation_token
            and row.pending_cart_fingerprint
            and row.pending_cart_snapshot is not None
        ):
            pending = PendingOrderConfirmation(
                confirmation_token=row.pending_confirmation_token,
                cart_fingerprint=row.pending_cart_fingerprint,
                cart_snapshot=dict(row.pending_cart_snapshot),
                delivery_address=row.pending_delivery_address,
                created_at=_ensure_utc(row.pending_created_at) or _utc_now(),
            )

        messages = [
            ConversationMessage(
                role="user" if msg.role == "user" else "assistant",
                content=msg.content,
                timestamp=_ensure_utc(msg.created_at) or _utc_now(),
            )
            for msg in row.messages
        ]

        return ConversationSession(
            session_id=row.session_id,
            user_id=row.user_id,
            messages=messages,
            pending_confirmation=pending,
            created_at=_ensure_utc(row.created_at) or _utc_now(),
            updated_at=_ensure_utc(row.updated_at) or _utc_now(),
        )

    def _load_row(self, db: Session, session_id: str) -> ChatSession | None:
        stmt = (
            select(ChatSession)
            .options(selectinload(ChatSession.messages))
            .where(ChatSession.session_id == session_id)
        )
        return db.scalar(stmt)

    def get_or_create_session(
        self,
        session_id: str | None,
        user_id: str,
    ) -> ConversationSession:
        """Return an existing owned session or persist a new session."""
        cleaned_user_id = user_id.strip()
        target_id = session_id or f"sess_{uuid.uuid4().hex[:12]}"

        with self._session_factory() as db:
            existing = self._load_row(db, target_id)
            if existing is not None:
                if existing.user_id != cleaned_user_id:
                    raise ForbiddenError("Conversation session belongs to a different user.")
                return self._to_domain(existing)

            now = _utc_now()
            created = ChatSession(
                session_id=target_id,
                user_id=cleaned_user_id,
                created_at=now,
                updated_at=now,
            )
            db.add(created)
            db.commit()
            db.refresh(created)
            reloaded = self._load_row(db, target_id)
            assert reloaded is not None
            return self._to_domain(reloaded)

    def get_session(self, session_id: str, user_id: str) -> ConversationSession:
        """Retrieve an existing session after verifying user ownership."""
        cleaned_user_id = user_id.strip()
        with self._session_factory() as db:
            existing = self._load_row(db, session_id)
            if existing is None:
                raise NotFoundError(f"Conversation session '{session_id}' was not found.")
            if existing.user_id != cleaned_user_id:
                raise ForbiddenError("Conversation session belongs to a different user.")
            return self._to_domain(existing)

    def set_pending_confirmation(
        self,
        session: ConversationSession,
        pending: PendingOrderConfirmation | None,
    ) -> None:
        """Persist or clear pending order confirmation metadata on the session."""
        session.pending_confirmation = pending
        with self._session_factory() as db:
            row = db.scalar(
                select(ChatSession).where(ChatSession.session_id == session.session_id)
            )
            if row is None:
                return
            if pending is None:
                row.pending_confirmation_token = None
                row.pending_cart_fingerprint = None
                row.pending_cart_snapshot = None
                row.pending_delivery_address = None
                row.pending_created_at = None
            else:
                row.pending_confirmation_token = pending.confirmation_token
                row.pending_cart_fingerprint = pending.cart_fingerprint
                row.pending_cart_snapshot = dict(pending.cart_snapshot)
                row.pending_delivery_address = pending.delivery_address
                row.pending_created_at = pending.created_at
            row.updated_at = _utc_now()
            db.commit()
        session.updated_at = _utc_now()

    def append_message(
        self,
        session: ConversationSession,
        role: Literal["user", "assistant"],
        content: str,
    ) -> None:
        """Persist a message and trim oldest entries beyond max_history."""
        now = _utc_now()
        with self._session_factory() as db:
            row = db.scalar(
                select(ChatSession).where(ChatSession.session_id == session.session_id)
            )
            if row is None:
                raise NotFoundError(
                    f"Conversation session '{session.session_id}' was not found."
                )

            db.add(
                ChatMessage(
                    chat_session_id=row.id,
                    role=role,
                    content=content,
                    created_at=now,
                )
            )
            row.updated_at = now
            db.flush()

            message_ids = list(
                db.scalars(
                    select(ChatMessage.id)
                    .where(ChatMessage.chat_session_id == row.id)
                    .order_by(ChatMessage.id.asc())
                ).all()
            )
            excess = len(message_ids) - self.max_history
            if excess > 0:
                ids_to_delete = message_ids[:excess]
                db.execute(delete(ChatMessage).where(ChatMessage.id.in_(ids_to_delete)))

            db.commit()

        session.messages.append(ConversationMessage(role=role, content=content, timestamp=now))
        if len(session.messages) > self.max_history:
            session.messages = session.messages[-self.max_history :]
        session.updated_at = now

    def clear(self) -> None:
        """Remove all stored sessions (useful for isolated testing)."""
        with self._session_factory() as db:
            db.execute(delete(ChatSession))
            db.commit()
