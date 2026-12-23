"""Conversational AI orchestration service connecting LLM tool calling with Twiggy MCP tools."""

from collections.abc import Callable
import hashlib
import json
import logging
import re
from typing import Any
import uuid

from app.core.config import Settings
from app.core.exceptions import ValidationDomainError
from app.schemas.chat import (
    ChatRequest,
    ChatResponse,
    ConfirmOrderRequest,
    ConfirmOrderResponse,
    PendingOrderItemSummary,
    PendingOrderSummary,
    SessionHistoryResponse,
    SessionMessageRecord,
    ToolExecutionRecord,
)
from app.services.conversation_store import (
    ConversationSession,
    DatabaseConversationStore,
    PendingOrderConfirmation,
)
from app.services.llm_provider import BaseLLMProvider, LLMMessage
from app.services.mcp_client import MCPClient, MCPToolDefinition

logger = logging.getLogger(__name__)

_USER_SCOPED_TOOLS = {
    "add_to_cart",
    "get_cart",
    "update_cart_item",
    "remove_cart_item",
    "place_order",
    "get_order_status",
    "get_user_orders",
}
_CART_MUTATING_TOOLS = {"add_to_cart", "update_cart_item", "remove_cart_item"}

_CONFIRM_KEYWORDS = re.compile(
    r"\b(confirm|confirmed|yes|proceed|go ahead|place it|approve|approved|submit order)\b",
    re.IGNORECASE,
)
_BLOCKING_MODIFIER_KEYWORDS = re.compile(
    r"\b(cancel|no|don't|do not|stop|change|add|remove|update|instead|wait|edit|menu)\b",
    re.IGNORECASE,
)


def compute_cart_fingerprint(cart: dict[str, Any]) -> str:
    """Compute a deterministic fingerprint of a cart's restaurant, items, and total."""
    normalized_items = sorted(
        [
            {
                "menu_item_id": item.get("menu_item_id"),
                "quantity": item.get("quantity"),
                "unit_price": round(float(item.get("unit_price", 0.0)), 2),
            }
            for item in cart.get("items", [])
        ],
        key=lambda x: int(x["menu_item_id"] or 0),
    )
    payload = {
        "restaurant_id": cart.get("restaurant_id"),
        "items": normalized_items,
        "total_amount": round(float(cart.get("total_amount", 0.0)), 2),
    }
    raw = json.dumps(payload, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def build_pending_order_summary(pending: PendingOrderConfirmation) -> PendingOrderSummary:
    """Convert internal pending confirmation state into a response schema."""
    cart = pending.cart_snapshot
    items = [
        PendingOrderItemSummary(
            menu_item_id=item["menu_item_id"],
            item_name=item["item_name"],
            quantity=item["quantity"],
            unit_price=round(float(item["unit_price"]), 2),
            subtotal=round(float(item["subtotal"]), 2),
        )
        for item in cart.get("items", [])
    ]
    return PendingOrderSummary(
        confirmation_token=pending.confirmation_token,
        restaurant_id=cart.get("restaurant_id"),
        restaurant_name=cart.get("restaurant_name"),
        items=items,
        item_count=int(cart.get("item_count", 0)),
        total_amount=round(float(cart.get("total_amount", 0.0)), 2),
        delivery_address=pending.delivery_address,
    )


def _is_explicit_text_confirmation(message: str) -> bool:
    return bool(_CONFIRM_KEYWORDS.search(message)) and not bool(
        _BLOCKING_MODIFIER_KEYWORDS.search(message)
    )


def _build_system_prompt(user_id: str, pending: PendingOrderConfirmation | None) -> str:
    base = (
        "You are Twiggy Genie, an AI food-ordering assistant.\n"
        f"The current authenticated session user_id is '{user_id}'.\n"
        "Strict rules:\n"
        "1. Always use the available MCP tools to discover restaurants, browse menus, inspect/modify "
        "carts, place orders, and check order statuses. Never invent restaurant names, dish names, "
        "prices, availability, cart totals, or order IDs.\n"
        "2. When the user searches for a specific dish or food item (for example 'fried noodles', "
        "'fried rice', 'chicken momos', 'vegetarian pizza'), pass that exact dish query as the "
        "`search` parameter to `search_restaurants(search=...)`. Do NOT call `search_restaurants({})` "
        "with an empty search to dump unrelated restaurants when a specific food item was requested.\n"
        "3. Present only the matching items and restaurants actually returned by the tools. Never "
        "recommend unrelated substitutes (for instance, never suggest fried rice when the user asked "
        "for fried noodles). If no matching items exist, clearly say so and suggest trying a different dish.\n"
        "4. Always ground your answers strictly in actual tool outputs, distinguishing restaurant "
        "availability from individual item stock availability. If a tool returns an error or an "
        "item/restaurant is unavailable, explain that clearly to the user.\n"
        "5. Never call `place_order` unless the user has seen the cart summary (restaurant, items, "
        "quantities, total) and explicitly confirmed the order with a valid delivery address.\n"
        "6. If the user asks to place an order and confirmation has not been given yet, inspect the "
        "cart first (or call `place_order` if appropriate so the server confirmation gate can "
        "produce the verified summary), present the summary clearly, and ask for explicit "
        "confirmation plus delivery address if missing."
    )
    if pending is not None:
        base += (
            "\n\nPending Order Confirmation Context:\n"
            f"- Restaurant: {pending.cart_snapshot.get('restaurant_name')}\n"
            f"- Total Amount: {pending.cart_snapshot.get('total_amount')}\n"
            f"- Delivery Address: {pending.delivery_address or 'NOT PROVIDED YET'}\n"
            "If the user explicitly confirms and a valid delivery address is available, "
            "call `place_order` with that delivery_address."
        )
    return base


class ChatOrchestrator:
    """Orchestrates multi-turn natural-language ordering across LLM and MCP tools."""

    def __init__(
        self,
        *,
        settings: Settings,
        mcp_client: MCPClient,
        conversation_store: DatabaseConversationStore,
        llm_provider_factory: Callable[[Settings], BaseLLMProvider],
        max_tool_iterations: int = 8,
    ) -> None:
        self.settings = settings
        self.mcp_client = mcp_client
        self.store = conversation_store
        self.llm_provider_factory = llm_provider_factory
        self.max_tool_iterations = max_tool_iterations

    async def _fetch_live_cart(self, user_id: str) -> dict[str, Any]:
        cart_result = await self.mcp_client.call_tool("get_cart", {"user_id": user_id})
        if cart_result.is_error:
            raise ValidationDomainError(
                cart_result.data.get("error", "Unable to retrieve user cart.")
            )
        return dict(cart_result.data.get("cart", {}))

    async def handle_chat(self, request: ChatRequest) -> ChatResponse:
        """Process a natural-language user message through LLM + MCP tool execution."""
        # Validate LLM configuration first so missing API keys fail cleanly before tool work
        llm_provider = self.llm_provider_factory(self.settings)

        # Discover live MCP tools dynamically via Streamable HTTP
        discovered_tools: list[MCPToolDefinition] = await self.mcp_client.list_tools()
        discovered_names = {tool.name for tool in discovered_tools}

        session = self.store.get_or_create_session(request.session_id, request.user_id)

        if request.delivery_address and session.pending_confirmation is not None:
            session.pending_confirmation.delivery_address = request.delivery_address
            self.store.set_pending_confirmation(session, session.pending_confirmation)

        # Determine whether this turn carries explicit user approval for a pending order
        confirmed_fingerprint_for_turn: str | None = None
        if session.pending_confirmation is not None and (
            request.confirm_order or _is_explicit_text_confirmation(request.message)
        ):
            confirmed_fingerprint_for_turn = session.pending_confirmation.cart_fingerprint

        # Build LLM context from session history + current user message
        llm_messages: list[LLMMessage] = [
            LLMMessage(
                role="system",
                content=_build_system_prompt(session.user_id, session.pending_confirmation),
            )
        ]
        for past in session.messages:
            llm_messages.append(LLMMessage(role=past.role, content=past.content))
        llm_messages.append(LLMMessage(role="user", content=request.message))

        executed_tools: list[ToolExecutionRecord] = []
        placed_order: dict[str, Any] | None = None
        requires_confirmation = False
        final_reply: str | None = None

        for _ in range(self.max_tool_iterations):
            llm_response = await llm_provider.generate(llm_messages, discovered_tools)

            if not llm_response.tool_calls:
                final_reply = llm_response.text or "I could not generate a response."
                break

            llm_messages.append(
                LLMMessage(
                    role="assistant",
                    content=llm_response.text,
                    tool_calls=llm_response.tool_calls,
                    provider_content=llm_response.provider_content,
                )
            )

            for tc in llm_response.tool_calls:
                tool_args = dict(tc.arguments)
                if tc.name in _USER_SCOPED_TOOLS:
                    # Enforce session owner user_id; prevent cross-user prompt injection
                    tool_args["user_id"] = session.user_id

                if tc.name not in discovered_names:
                    error_payload = {"error": f"Tool '{tc.name}' is not available on the MCP server."}
                    executed_tools.append(
                        ToolExecutionRecord(tool_name=tc.name, arguments=tool_args, is_error=True)
                    )
                    llm_messages.append(
                        LLMMessage(
                            role="tool",
                            tool_call_id=tc.id,
                            name=tc.name,
                            content=json.dumps(error_payload),
                        )
                    )
                    continue

                if tc.name == "place_order":
                    gate_result = await self._handle_place_order_gate(
                        session=session,
                        tool_args=tool_args,
                        request_address=request.delivery_address,
                        confirmed_fingerprint_for_turn=confirmed_fingerprint_for_turn,
                    )
                    if gate_result["blocked"]:
                        requires_confirmation = True
                        executed_tools.append(
                            ToolExecutionRecord(
                                tool_name=tc.name,
                                arguments=tool_args,
                                is_error=False,
                                blocked_for_confirmation=True,
                            )
                        )
                        llm_messages.append(
                            LLMMessage(
                                role="tool",
                                tool_call_id=tc.id,
                                name=tc.name,
                                content=json.dumps(gate_result["payload"]),
                            )
                        )
                        continue
                    tool_args["delivery_address"] = gate_result["delivery_address"]

                mcp_result = await self.mcp_client.call_tool(tc.name, tool_args)
                executed_tools.append(
                    ToolExecutionRecord(
                        tool_name=tc.name,
                        arguments=tool_args,
                        is_error=mcp_result.is_error,
                        result=mcp_result.data,
                    )
                )

                # Any cart mutation invalidates prior order confirmations
                if tc.name in _CART_MUTATING_TOOLS and not mcp_result.is_error:
                    self.store.set_pending_confirmation(session, None)
                    confirmed_fingerprint_for_turn = None
                    requires_confirmation = False

                if tc.name == "place_order" and not mcp_result.is_error:
                    placed_order = mcp_result.data.get("order")
                    self.store.set_pending_confirmation(session, None)
                    confirmed_fingerprint_for_turn = None
                    requires_confirmation = False

                llm_messages.append(
                    LLMMessage(
                        role="tool",
                        tool_call_id=tc.id,
                        name=tc.name,
                        content=json.dumps(mcp_result.data),
                    )
                )
        else:
            final_reply = (
                "I reached the maximum number of tool steps for this request. "
                "Please review your current cart or rephrase your next step."
            )

        self.store.append_message(session, "user", request.message)
        self.store.append_message(session, "assistant", final_reply)

        pending_summary = (
            build_pending_order_summary(session.pending_confirmation)
            if session.pending_confirmation is not None
            else None
        )
        return ChatResponse(
            session_id=session.session_id,
            user_id=session.user_id,
            reply=final_reply,
            tool_calls=executed_tools,
            requires_confirmation=requires_confirmation or (session.pending_confirmation is not None),
            pending_order=pending_summary,
            order=placed_order,
        )

    async def _handle_place_order_gate(
        self,
        *,
        session: ConversationSession,
        tool_args: dict[str, Any],
        request_address: str | None,
        confirmed_fingerprint_for_turn: str | None,
    ) -> dict[str, Any]:
        """Enforce explicit confirmation, live cart fingerprint match, and delivery address."""
        live_cart = await self._fetch_live_cart(session.user_id)
        if not live_cart.get("items"):
            return {
                "blocked": True,
                "payload": {
                    "confirmation_required": False,
                    "error": "Your cart is currently empty. Add items before placing an order.",
                },
            }

        current_fingerprint = compute_cart_fingerprint(live_cart)
        candidate_address = (
            str(tool_args.get("delivery_address") or "").strip()
            or request_address
            or (
                session.pending_confirmation.delivery_address
                if session.pending_confirmation
                else None
            )
        )
        if candidate_address and len(candidate_address.strip()) < 5:
            candidate_address = None

        is_confirmed = (
            confirmed_fingerprint_for_turn is not None
            and confirmed_fingerprint_for_turn == current_fingerprint
            and candidate_address is not None
        )
        if is_confirmed:
            return {
                "blocked": False,
                "delivery_address": candidate_address.strip(),
            }

        # Store or refresh pending confirmation so the user must explicitly approve this exact cart
        pending = PendingOrderConfirmation(
            confirmation_token=f"conf_{uuid.uuid4().hex[:10]}",
            cart_fingerprint=current_fingerprint,
            cart_snapshot=live_cart,
            delivery_address=candidate_address,
        )
        self.store.set_pending_confirmation(session, pending)

        reason = (
            "A valid delivery address (at least 5 characters) and explicit confirmation are required before placing the order."
            if not candidate_address
            else "Explicit user confirmation is required before placing the order."
        )
        return {
            "blocked": True,
            "payload": {
                "confirmation_required": True,
                "message": (
                    f"{reason} Summarize the restaurant, items, quantities, total_amount, "
                    "and ask the user to confirm."
                ),
                "cart": live_cart,
                "delivery_address": candidate_address,
                "confirmation_token": session.pending_confirmation.confirmation_token,
            },
        }

    async def confirm_pending_order(
        self,
        request: ConfirmOrderRequest,
    ) -> ConfirmOrderResponse:
        """Explicitly confirm or cancel a pending order without allowing stale cart execution."""
        session = self.store.get_session(request.session_id, request.user_id)
        pending = session.pending_confirmation

        if not request.confirm:
            self.store.set_pending_confirmation(session, None)
            reply = "Order confirmation cancelled. Your cart remains unchanged."
            self.store.append_message(session, "assistant", reply)
            return ConfirmOrderResponse(
                session_id=session.session_id,
                user_id=session.user_id,
                confirmed=False,
                reply=reply,
            )

        if pending is None:
            raise ValidationDomainError(
                "There is no pending order awaiting confirmation in this session."
            )

        live_cart = await self._fetch_live_cart(session.user_id)
        if not live_cart.get("items"):
            self.store.set_pending_confirmation(session, None)
            raise ValidationDomainError("Cannot confirm order because the cart is now empty.")

        current_fingerprint = compute_cart_fingerprint(live_cart)
        if current_fingerprint != pending.cart_fingerprint:
            # Cart changed since confirmation was requested — require fresh approval
            refreshed = PendingOrderConfirmation(
                confirmation_token=f"conf_{uuid.uuid4().hex[:10]}",
                cart_fingerprint=current_fingerprint,
                cart_snapshot=live_cart,
                delivery_address=request.delivery_address or pending.delivery_address,
            )
            self.store.set_pending_confirmation(session, refreshed)
            reply = (
                "Your cart changed after the previous confirmation prompt. "
                "Please review the updated cart summary and confirm again."
            )
            self.store.append_message(session, "assistant", reply)
            return ConfirmOrderResponse(
                session_id=session.session_id,
                user_id=session.user_id,
                confirmed=False,
                reply=reply,
                requires_confirmation=True,
                pending_order=build_pending_order_summary(refreshed),
            )

        delivery_address = (request.delivery_address or pending.delivery_address or "").strip()
        if len(delivery_address) < 5:
            raise ValidationDomainError(
                "A valid delivery_address (at least 5 characters) is required to place the order."
            )

        mcp_result = await self.mcp_client.call_tool(
            "place_order",
            {"user_id": session.user_id, "delivery_address": delivery_address},
        )
        if mcp_result.is_error:
            raise ValidationDomainError(
                mcp_result.data.get("error", "Order placement failed.")
            )

        order = mcp_result.data.get("order") or {}
        self.store.set_pending_confirmation(session, None)
        reply = (
            f"Order #{order.get('id')} has been placed with status {order.get('order_status')} "
            f"(Total: ₹{order.get('total_amount')})."
        )
        self.store.append_message(session, "assistant", reply)
        return ConfirmOrderResponse(
            session_id=session.session_id,
            user_id=session.user_id,
            confirmed=True,
            reply=reply,
            order=order,
            requires_confirmation=False,
            pending_order=None,
        )

    def get_session_history(self, session_id: str, user_id: str) -> SessionHistoryResponse:
        """Return conversation messages and pending confirmation state for an owned session."""
        session = self.store.get_session(session_id, user_id)
        pending_summary = (
            build_pending_order_summary(session.pending_confirmation)
            if session.pending_confirmation is not None
            else None
        )
        return SessionHistoryResponse(
            session_id=session.session_id,
            user_id=session.user_id,
            messages=[
                SessionMessageRecord(
                    role=msg.role,
                    content=msg.content,
                    timestamp=msg.timestamp,
                )
                for msg in session.messages
            ],
            requires_confirmation=session.pending_confirmation is not None,
            pending_order=pending_summary,
        )
