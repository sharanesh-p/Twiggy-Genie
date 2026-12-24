"""Conversational AI, confirmation, health, and session history REST endpoints."""

from fastapi import APIRouter, Depends, Path, Query
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.api.dependencies.auth import get_current_user
from app.core.config import Settings, get_settings
from app.core.exceptions import ConfigurationError, ForbiddenError, UnauthorizedError
from app.database.session import SessionLocal, get_db
from app.models.entities import User
from app.schemas.chat import (
    ChatHealthResponse,
    ChatRequest,
    ChatResponse,
    ConfirmOrderRequest,
    ConfirmOrderResponse,
    SessionHistoryResponse,
)
from app.schemas.common import ErrorResponse
from app.services import order_service
from app.services.chat_orchestrator import ChatOrchestrator
from app.services.conversation_store import DatabaseConversationStore
from app.services.llm_provider import create_llm_provider, validate_llm_configuration
from app.services.mcp_client import MCPClient

router = APIRouter(prefix="/chat", tags=["Chat & AI Assistant"])
_bearer_scheme = HTTPBearer(auto_error=False)


def _extract_raw_bearer(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> str:
    """Return the validated Bearer JWT string for request-scoped MCP forwarding."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthorizedError("Authentication required. Provide a Bearer token.")
    return credentials.credentials


def get_conversation_store(
    settings: Settings = Depends(get_settings),
) -> DatabaseConversationStore:
    """Return a database-backed conversation store configured with CHAT_HISTORY_LIMIT."""
    return DatabaseConversationStore(
        session_factory=SessionLocal,
        max_history=settings.chat_history_limit,
    )


def get_mcp_client(settings: Settings = Depends(get_settings)) -> MCPClient:
    """Dependency returning an MCPClient pointing at MCP_SERVER_URL."""
    return MCPClient(
        server_url=settings.mcp_server_url,
        timeout=settings.mcp_client_timeout,
    )


def get_chat_orchestrator(
    settings: Settings = Depends(get_settings),
    mcp_client: MCPClient = Depends(get_mcp_client),
    store: DatabaseConversationStore = Depends(get_conversation_store),
) -> ChatOrchestrator:
    """Dependency building the ChatOrchestrator for a request."""
    return ChatOrchestrator(
        settings=settings,
        mcp_client=mcp_client,
        conversation_store=store,
        llm_provider_factory=create_llm_provider,
    )


@router.post(
    "",
    response_model=ChatResponse,
    summary="Send a natural-language chat message",
    description=(
        "Send a natural-language food-ordering request to Twiggy Genie. "
        "Dynamically discovers and invokes Twiggy MCP tools with request-scoped Bearer "
        "authentication and enforces preview + explicit confirmation before placing orders."
    ),
    responses={
        401: {"model": ErrorResponse, "description": "Unauthorized"},
        403: {"model": ErrorResponse, "description": "Session belongs to another user or user_id mismatch"},
        503: {"model": ErrorResponse, "description": "LLM not configured or MCP server unavailable"},
    },
)
async def chat_with_genie(
    payload: ChatRequest,
    current_user: User = Depends(get_current_user),
    auth_token: str = Depends(_extract_raw_bearer),
    db: Session = Depends(get_db),
    orchestrator: ChatOrchestrator = Depends(get_chat_orchestrator),
) -> ChatResponse:
    if payload.user_id is not None and payload.user_id.strip() != current_user.user_id:
        raise ForbiddenError("Supplied user_id does not match authenticated user.")

    recent_orders = [
        {
            "id": o.id,
            "restaurant_name": o.restaurant_name,
            "order_status": str(o.order_status.value if hasattr(o.order_status, "value") else o.order_status),
            "total_amount": o.total_amount,
        }
        for o in order_service.list_user_orders(db=db, user_id=current_user.user_id)[:3]
    ]
    user_context = {
        "full_name": current_user.full_name,
        "diet": current_user.diet,
        "allergens": list(current_user.allergens or []),
        "food_preferences": list(current_user.food_preferences or []),
        "city": current_user.city,
        "delivery_address": current_user.delivery_address,
        "default_budget": current_user.default_budget,
        "recent_orders": recent_orders,
    }
    return await orchestrator.handle_chat(
        payload,
        authenticated_user_id=current_user.user_id,
        auth_token=auth_token,
        user_context=user_context,
    )


@router.post(
    "/confirm",
    response_model=ConfirmOrderResponse,
    summary="Confirm or cancel a pending order",
    description=(
        "Explicitly approve or cancel a pending order summary. Validates that the live cart "
        "has not changed since preview was generated and forwards the real confirmation_id to MCP."
    ),
    responses={
        400: {"model": ErrorResponse, "description": "Missing pending order, empty cart, or invalid address"},
        401: {"model": ErrorResponse, "description": "Unauthorized"},
        403: {"model": ErrorResponse, "description": "Session belongs to another user or user_id mismatch"},
        404: {"model": ErrorResponse, "description": "Session not found"},
        503: {"model": ErrorResponse, "description": "MCP server unavailable"},
    },
)
async def confirm_order(
    payload: ConfirmOrderRequest,
    current_user: User = Depends(get_current_user),
    auth_token: str = Depends(_extract_raw_bearer),
    orchestrator: ChatOrchestrator = Depends(get_chat_orchestrator),
) -> ConfirmOrderResponse:
    if payload.user_id is not None and payload.user_id.strip() != current_user.user_id:
        raise ForbiddenError("Supplied user_id does not match authenticated user.")
    return await orchestrator.confirm_pending_order(
        payload,
        authenticated_user_id=current_user.user_id,
        auth_token=auth_token,
    )


@router.get(
    "/health",
    response_model=ChatHealthResponse,
    summary="Check AI orchestration and MCP connectivity",
    description="Report LLM configuration status (without exposing keys) and live MCP server connectivity.",
)
async def chat_health(
    settings: Settings = Depends(get_settings),
    mcp_client: MCPClient = Depends(get_mcp_client),
) -> ChatHealthResponse:
    llm_configured = True
    llm_error: str | None = None
    llm_model: str | None = settings.llm_model.strip() or None
    try:
        cfg = validate_llm_configuration(settings)
        llm_model = cfg["model"]
    except ConfigurationError as exc:
        llm_configured = False
        llm_error = exc.message

    mcp_status = await mcp_client.check_health()
    overall_status = "ok" if (llm_configured and mcp_status["connected"]) else "degraded"

    return ChatHealthResponse(
        status=overall_status,
        llm_configured=llm_configured,
        llm_provider=settings.llm_provider,
        llm_model=llm_model,
        llm_error=llm_error,
        mcp_connected=mcp_status["connected"],
        mcp_server_url=mcp_status["server_url"],
        discovered_tools=mcp_status["tools"],
        mcp_error=mcp_status["error"],
    )


@router.get(
    "/sessions/{session_id}",
    response_model=SessionHistoryResponse,
    summary="Retrieve conversation history",
    description="Retrieve stored conversation turns and pending order state for an owned session.",
    responses={
        401: {"model": ErrorResponse, "description": "Unauthorized"},
        403: {"model": ErrorResponse, "description": "Session belongs to another user or user_id mismatch"},
        404: {"model": ErrorResponse, "description": "Session not found"},
    },
)
def get_chat_session_history(
    session_id: str = Path(..., min_length=1, max_length=100, description="Conversation session ID"),
    user_id: str | None = Query(
        default=None,
        max_length=100,
        description="Deprecated optional field; must match authenticated JWT subject if provided",
    ),
    current_user: User = Depends(get_current_user),
    orchestrator: ChatOrchestrator = Depends(get_chat_orchestrator),
) -> SessionHistoryResponse:
    if user_id is not None and user_id.strip() != current_user.user_id:
        raise ForbiddenError("Supplied user_id does not match authenticated user.")
    return orchestrator.get_session_history(
        session_id=session_id,
        user_id=current_user.user_id,
    )
