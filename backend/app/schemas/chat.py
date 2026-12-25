"""Pydantic schemas for conversational AI chat, confirmation, health, and session history."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


def _clean_non_empty(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must not be empty or whitespace")
    return cleaned


class ChatRequest(BaseModel):
    """Natural-language message request to the Twiggy Genie assistant."""

    user_id: str | None = Field(
        default=None,
        max_length=100,
        description="Deprecated optional field; must match authenticated JWT subject if provided",
    )
    message: str = Field(..., min_length=1, max_length=2000, description="User natural-language message")
    session_id: str | None = Field(default=None, max_length=100, description="Optional conversation session ID")
    delivery_address: str | None = Field(
        default=None,
        max_length=300,
        description="Optional delivery address associated with this request",
    )
    confirm_order: bool = Field(
        default=False,
        description="Optional explicit confirmation flag when confirming a pending order",
    )

    @field_validator("user_id")
    @classmethod
    def check_user_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("message")
    @classmethod
    def check_message(cls, value: str) -> str:
        return _clean_non_empty(value, "message")

    @field_validator("session_id")
    @classmethod
    def check_session_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("delivery_address")
    @classmethod
    def check_delivery_address(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class ToolExecutionRecord(BaseModel):
    """Audit summary of an MCP tool call executed during a chat turn."""

    tool_name: str
    arguments: dict[str, Any]
    is_error: bool = False
    blocked_for_confirmation: bool = False
    result: dict[str, Any] | None = None


class PendingOrderItemSummary(BaseModel):
    """Summary of an item awaiting explicit order confirmation."""

    menu_item_id: int
    restaurant_id: int | None = None
    restaurant_name: str | None = None
    item_name: str
    quantity: int
    unit_price: float
    subtotal: float


class PendingOrderSummary(BaseModel):
    """Summary of a pending order awaiting explicit user confirmation."""

    confirmation_token: str
    restaurant_id: int | None
    restaurant_name: str | None
    restaurant_count: int = 1
    is_multi_restaurant: bool = False
    items: list[PendingOrderItemSummary]
    restaurant_groups: list[dict[str, Any]] = Field(default_factory=list)
    item_count: int
    total_amount: float
    delivery_address: str | None = None


class PendingAllergyWarning(BaseModel):
    """Backend-owned allergy warning awaiting explicit user confirmation in the UI."""

    code: str = "allergy_acknowledgement_required"
    requires_allergy_acknowledgement: bool = True
    acknowledgement_token: str
    menu_item_id: int
    item_name: str
    quantity: int
    matched_allergens: list[str] = []
    allergens_verified: bool = True
    purpose: str = "cart_add"
    message: str
    expires_at: str | None = None


class ChatResponse(BaseModel):
    """Response returned by the conversational AI endpoint."""

    session_id: str
    user_id: str
    reply: str
    tool_calls: list[ToolExecutionRecord] = []
    requires_confirmation: bool = False
    pending_order: PendingOrderSummary | None = None
    pending_allergy_warning: PendingAllergyWarning | None = None
    order: dict[str, Any] | None = None


class ConfirmOrderRequest(BaseModel):
    """Explicit confirmation or cancellation request for a pending order."""

    session_id: str = Field(..., min_length=1, max_length=100, description="Conversation session ID")
    user_id: str | None = Field(
        default=None,
        max_length=100,
        description="Deprecated optional field; must match authenticated JWT subject if provided",
    )
    confirm: bool = Field(..., description="True to confirm and place the order; False to cancel confirmation")
    delivery_address: str | None = Field(
        default=None,
        max_length=300,
        description="Delivery address (required if not already captured)",
    )

    @field_validator("session_id")
    @classmethod
    def check_session_id(cls, value: str) -> str:
        return _clean_non_empty(value, "session_id")

    @field_validator("user_id")
    @classmethod
    def check_user_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("delivery_address")
    @classmethod
    def check_address(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class ConfirmOrderResponse(BaseModel):
    """Response returned after explicit order confirmation or cancellation."""

    session_id: str
    user_id: str
    confirmed: bool
    reply: str
    order: dict[str, Any] | None = None
    requires_confirmation: bool = False
    pending_order: PendingOrderSummary | None = None


class ChatHealthResponse(BaseModel):
    """Health status for AI orchestration, LLM config, and MCP connectivity."""

    status: Literal["ok", "degraded"]
    llm_configured: bool
    llm_provider: str
    llm_model: str | None = None
    llm_error: str | None = None
    mcp_connected: bool
    mcp_server_url: str
    discovered_tools: list[str] = []
    mcp_error: str | None = None


class SessionMessageRecord(BaseModel):
    """Serialized conversation message stored in a session."""

    role: Literal["user", "assistant"]
    content: str
    timestamp: datetime


class SessionHistoryResponse(BaseModel):
    """Conversation history and pending confirmation state for a user session."""

    session_id: str
    user_id: str
    messages: list[SessionMessageRecord]
    requires_confirmation: bool = False
    pending_order: PendingOrderSummary | None = None
