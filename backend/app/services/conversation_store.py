"""In-memory session store for prototype conversation history and pending order confirmations.

Note: Conversation history is stored in process memory (`InMemoryConversationStore`) for this
prototype stage and resets on server restart. Sessions are strictly isolated by `user_id`.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal
import uuid

from app.core.exceptions import ForbiddenError, NotFoundError


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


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


class InMemoryConversationStore:
    """Prototype in-memory session storage with user ownership enforcement and bounded history."""

    def __init__(self, max_history: int = 20) -> None:
        self._sessions: dict[str, ConversationSession] = {}
        self.max_history = max(2, max_history)

    def get_or_create_session(
        self,
        session_id: str | None,
        user_id: str,
    ) -> ConversationSession:
        """Return an existing owned session or initialize a new session."""
        cleaned_user_id = user_id.strip()
        if not session_id:
            new_id = f"sess_{uuid.uuid4().hex[:12]}"
            session = ConversationSession(session_id=new_id, user_id=cleaned_user_id)
            self._sessions[new_id] = session
            return session

        existing = self._sessions.get(session_id)
        if existing is None:
            session = ConversationSession(session_id=session_id, user_id=cleaned_user_id)
            self._sessions[session_id] = session
            return session

        if existing.user_id != cleaned_user_id:
            raise ForbiddenError("Conversation session belongs to a different user.")

        return existing

    def get_session(self, session_id: str, user_id: str) -> ConversationSession:
        """Retrieve an existing session after verifying user ownership."""
        session = self._sessions.get(session_id)
        if session is None:
            raise NotFoundError(f"Conversation session '{session_id}' was not found.")
        if session.user_id != user_id.strip():
            raise ForbiddenError("Conversation session belongs to a different user.")
        return session

    def append_message(
        self,
        session: ConversationSession,
        role: Literal["user", "assistant"],
        content: str,
    ) -> None:
        """Append a message and trim oldest entries beyond max_history."""
        session.messages.append(ConversationMessage(role=role, content=content))
        if len(session.messages) > self.max_history:
            session.messages = session.messages[-self.max_history :]
        session.updated_at = _utc_now()

    def clear(self) -> None:
        """Remove all stored sessions (useful for isolated testing)."""
        self._sessions.clear()
