"""Conversational AI, confirmation, health, and session history REST endpoints."""

from fastapi import APIRouter, Depends, Path, Query
from sqlalchemy.orm import Session  # noqa: F401

from app.core.config import Settings, get_settings
from app.core.exceptions import ConfigurationError
from app.schemas.chat import (
    ChatHealthResponse,
    ChatRequest,
    ChatResponse,
    ConfirmOrderRequest,
    ConfirmOrderResponse,
    SessionHistoryResponse,
)
from app.schemas.common import ErrorResponse
from app.services.chat_orchestrator import ChatOrchestrator
from app.services.conversation_store import InMemoryConversationStore
from app.services.llm_provider import create_llm_provider, validate_llm_configuration
from app.services.mcp_client import MCPClient

router = APIRouter(prefix="/chat", tags=["Chat & AI Assistant"])

_conversation_store: InMemoryConversationStore | None = None


def get_conversation_store(
    settings: Settings = Depends(get_settings),
) -> InMemoryConversationStore:
    """Return singleton in-memory conversation store configured with CHAT_HISTORY_LIMIT."""
    global _conversation_store
    if _conversation_store is None:
        _conversation_store = InMemoryConversationStore(
            max_history=settings.chat_history_limit
        )
    return _conversation_store


def get_mcp_client(settings: Settings = Depends(get_settings)) -> MCPClient:
    """Dependency returning an MCPClient pointing at MCP_SERVER_URL."""
    return MCPClient(
        server_url=settings.mcp_server_url,
        timeout=settings.mcp_client_timeout,
    )


def get_chat_orchestrator(
    settings: Settings = Depends(get_settings),
    mcp_client: MCPClient = Depends(get_mcp_client),
    store: InMemoryConversationStore = Depends(get_conversation_store),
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
        "Dynamically discovers and invokes Twiggy MCP tools and enforces explicit "
        "order confirmation before placing orders."
    ),
    responses={
        403: {"model": ErrorResponse, "description": "Session belongs to another user"},
        503: {"model": ErrorResponse, "description": "LLM not configured or MCP server unavailable"},
    },
)
async def chat_with_genie(
    payload: ChatRequest,
    orchestrator: ChatOrchestrator = Depends(get_chat_orchestrator),
) -> ChatResponse:
    return await orchestrator.handle_chat(payload)


@router.post(
    "/confirm",
    response_model=ConfirmOrderResponse,
    summary="Confirm or cancel a pending order",
    description=(
        "Explicitly approve or cancel a pending order summary. Validates that the live cart "
        "has not changed since confirmation was requested and requires a valid delivery address."
    ),
    responses={
        400: {"model": ErrorResponse, "description": "Missing pending order, empty cart, or invalid address"},
        403: {"model": ErrorResponse, "description": "Session belongs to another user"},
        404: {"model": ErrorResponse, "description": "Session not found"},
        503: {"model": ErrorResponse, "description": "MCP server unavailable"},
    },
)
async def confirm_order(
    payload: ConfirmOrderRequest,
    orchestrator: ChatOrchestrator = Depends(get_chat_orchestrator),
) -> ConfirmOrderResponse:
    return await orchestrator.confirm_pending_order(payload)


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
        403: {"model": ErrorResponse, "description": "Session belongs to another user"},
        404: {"model": ErrorResponse, "description": "Session not found"},
    },
)
def get_chat_session_history(
    session_id: str = Path(..., min_length=1, max_length=100, description="Conversation session ID"),
    user_id: str = Query(..., min_length=1, max_length=100, description="Requesting user ID"),
    orchestrator: ChatOrchestrator = Depends(get_chat_orchestrator),
) -> SessionHistoryResponse:
    return orchestrator.get_session_history(session_id=session_id, user_id=user_id)
