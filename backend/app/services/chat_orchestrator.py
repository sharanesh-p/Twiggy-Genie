"""Conversational AI orchestration service connecting LLM tool calling with Twiggy MCP tools."""

from collections.abc import Callable
import hashlib
import json
import logging
import math
import re
from typing import Any

from app.core.config import Settings
from app.core.exceptions import ServiceUnavailableError, ValidationDomainError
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
from app.services.agent_security import (
    CANONICAL_MCP_TOOLS,
    STATIC_SYSTEM_PROMPT,
    ActionAuthorizationContext,
    ActionGateDecision,
    authorize_preview_order,
    bind_add_to_cart_batch,
    bind_cancel_order_target,
    bind_get_menu_target,
    bind_preview_order_target,
    bind_track_order_target,
    build_untrusted_context_message,
    format_user_turn_with_untrusted_context,
    mark_add_to_cart_executed,
    record_tool_provenance,
    redact_sensitive_fields,
    resolve_trusted_delivery_address,
    sanitize_cancellation_note,
    serialize_tool_output_for_llm,
    validate_and_sanitize_tool_call,
)
from app.services.conversation_store import (
    ConversationSession,
    DatabaseConversationStore,
    PendingOrderConfirmation,
)
from app.services.llm_provider import BaseLLMProvider, LLMMessage
from app.services.mcp_client import MCPClient, MCPToolDefinition

logger = logging.getLogger(__name__)

_CART_MUTATING_TOOLS = {"add_to_cart"}
_REQUIRED_CANONICAL_TOOLS = CANONICAL_MCP_TOOLS
HIGH_VALUE_ORDER_THRESHOLD = 2000.0

_UNAVAILABLE_DELIVERY_TIME_NOTE = (
    "Note: Delivery time is currently unavailable, so I cannot confirm whether this order "
    "will meet your requested arrival time. Any prep time shown is kitchen preparation time only."
)
_CITY_CENTER_ETA_NOTE = (
    "Note: The delivery ETA shown is an approximate estimate based on a city-center reference "
    "point and is not a guaranteed arrival time."
)

_DELIVERY_TIME_REQUEST_RE = re.compile(
    r"(?:"
    r"\b(?:arrives?|arriving|deliver(?:s|ed|ing)?|get\s+(?:it|here|my\s+order|the\s+order|food)|reach(?:es)?)"
    r"\s+(?:in|within|under|before|by|in\s+about|in\s+around|in\s+under)\s+"
    r"(?:\d+|half\s+an|an?|one|two)\s*(?:min|mins|minute|minutes|hr|hrs|hour|hours)\b"
    r"|\b(?:arrives?|arriving|deliver(?:s|ed|ing)?)\s+(?:by|before)\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?\b"
    r"|\b(?:delivery\s+(?:time|times|eta|duration|window|estimate|estimates)|"
    r"estimated\s+(?:delivery|arrival)(?:\s+time)?|"
    r"arrival\s+(?:time|deadline|window)|"
    r"how\s+long\s+(?:will|does|for)\s+(?:the\s+)?(?:delivery|my\s+order\s+to\s+arrive|it\s+take\s+to\s+(?:arrive|deliver)))\b"
    r"|\b(?:fast|quick)\s+delivery\b(?!\s*(?:fee|fees|charge|charges|cost|price|pricing|discount|promo)\b)"
    r"|(?<!what\sdoes\s)(?<!meaning\sof\s)\beta\b(?!\s*(?:address|note|mean\w*|stand\w*\s+for)\b)"
    r")",
    re.IGNORECASE,
)

_ALREADY_DISCLOSES_UNAVAILABLE_RE = re.compile(
    r"(?:"
    r"\bdelivery\s+(?:time|times|eta|estimate|estimates|arrival)\b.{0,45}\b"
    r"(?:unavailable|not\s+available|unknown|missing|cannot\s+confirm|can't\s+confirm|not\s+provided|not\s+listed)\b"
    r"|\b(?:unavailable|not\s+available|unknown|missing)\b.{0,30}\bdelivery\s+(?:time|times|eta|estimate)\b"
    r"|\bno\s+delivery\s+(?:time|times|eta|estimate|estimates|arrival)\b.{0,25}\b"
    r"(?:available|provided|listed|shown|found|given)\b"
    r"|\b(?:cannot|can't|unable\s+to)\s+(?:confirm|guarantee|verify|estimate)\b.{0,45}\b"
    r"(?:delivery|arrival|deadline|time\s*frame)\b"
    r")",
    re.IGNORECASE | re.DOTALL,
)

_ALREADY_DISCLOSES_CITY_CENTER_APPROX_RE = re.compile(
    r"(?:"
    r"\bcity[\s-]cent(?:er|re)\b.{0,65}\b(?:approx\w*|not\s+(?:a\s+)?guarantee\w*|unconfirmed|rough\s+estimate)\b"
    r"|\b(?:approx\w*|not\s+(?:a\s+)?guarantee\w*|unconfirmed|rough\s+estimate)\b.{0,65}\bcity[\s-]cent(?:er|re)\b"
    r")",
    re.IGNORECASE | re.DOTALL,
)
_POSITIVE_GUARANTEE_RE = re.compile(
    r"(?<!not\s)(?<!not\sa\s)(?<!no\s)(?<!never\s)(?<!cannot\s)(?<!can't\s)(?<!isn't\s)(?<!aren't\s)\bguaranteed\b",
    re.IGNORECASE,
)


def _valid_eta_minutes(value: Any) -> int | float | None:
    """Return a finite non-negative numeric ETA in minutes, or None if missing/invalid."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or value < 0:
        return None
    return value


def _extract_restaurant_eta_from_dict(
    payload: dict[str, Any],
    *,
    delivery_time_key: str = "delivery_time",
) -> tuple[bool, int | float | None]:
    """Return (has_authoritative_evidence, eta_minutes).

    Distinguishes explicit null values from missing or malformed non-null values
    (strings, booleans, negative numbers, NaN, Infinity). Never treats prep_minutes as ETA.
    """
    has_dt_key = delivery_time_key in payload
    has_eta_key = "estimated_eta_minutes" in payload
    if not (has_dt_key or has_eta_key):
        return False, None

    explicit_null = False
    if has_eta_key:
        raw_eta = payload.get("estimated_eta_minutes")
        if raw_eta is None:
            explicit_null = True
        else:
            est_eta = _valid_eta_minutes(raw_eta)
            if est_eta is not None:
                return True, est_eta

    if has_dt_key:
        raw_dt_val = payload.get(delivery_time_key)
        if raw_dt_val is None:
            explicit_null = True
        else:
            raw_dt = _valid_eta_minutes(raw_dt_val)
            if raw_dt is not None:
                return True, raw_dt

    return (True, None) if explicit_null else (False, None)


def _merge_eta_record(
    pool: dict[Any, dict[str, Any]],
    key: Any,
    name: str,
    eta_minutes: int | float | None,
) -> None:
    existing = pool.get(key)
    if existing is None:
        pool[key] = {"name": name, "eta": eta_minutes}
        return
    if not existing["name"] and name:
        existing["name"] = name
    if existing["eta"] is None and eta_minutes is not None:
        existing["eta"] = eta_minutes


_BULLET_LINE_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+", re.MULTILINE)
_TABLE_ROW_RE = re.compile(r"^\s*\|.+\|\s*$", re.MULTILINE)
_TABLE_SEP_RE = re.compile(r"^\s*\|[\s:-]+(?:\|[\s:-]+)+\|\s*$")
_MENU_COMPACT_PRESERVE_RE = re.compile(
    r"\b("
    r"allerg(?:y|ic|en|ens)|cannot|can['’]t|couldn['’]t|sorry|unable|refus(?:e|ed|ing)|"
    r"unsafe|conflict(?:s|ing)?|avoid|restrict(?:ed|ion|ions)|instead|alternative(?:s)?|"
    r"safe option(?:s)?|safe alternative(?:s)?|dietary|budget|exceeds?|not safe|"
    r"unavailable|not available|warning|acknowledge|someone else|filtered out|"
    r"prohibited|won['’]t|shouldn['’]t|exclude(?:d|s)?|"
    r"recommend(?:ed|ation|s)?|confirm(?:ation|ing)?|would you like|shall i|"
    r"add\s+[^.\n]{0,60}\s+to your cart|"
    r"under\s*(?:₹|rs\.?|inr)?\s*\d+|within your"
    r")\b",
    re.IGNORECASE,
)


def compact_menu_reply_when_cards_present(
    reply: str,
    executed_tools: list[ToolExecutionRecord],
) -> str:
    """Shorten redundant full textual menus when get_menu returned items for visual cards.

    Leaves replies untouched when visual menu cards are unavailable/empty, when a mutation
    or checkout tool executed in this turn, when prose lines communicate a refusal, allergy,
    dietary restriction, budget constraint, warning, or safe alternative, or when the reply
    is already brief.
    """
    if not reply or not executed_tools:
        return reply

    has_mutation_or_preview = any(
        (not tc.is_error)
        and tc.tool_name in {"add_to_cart", "preview_order", "place_order", "cancel_order"}
        for tc in executed_tools
    )
    if has_mutation_or_preview:
        return reply

    prose_lines = [
        line.strip()
        for line in reply.splitlines()
        if line.strip()
        and not _BULLET_LINE_RE.match(line)
        and not _TABLE_ROW_RE.match(line)
        and not line.strip().lower().startswith("note:")
    ]
    if prose_lines and _MENU_COMPACT_PRESERVE_RE.search(" ".join(prose_lines)):
        return reply

    menu_restaurants: list[str] = []
    seen_names: set[str] = set()
    dish_names: list[str] = []

    for tc in executed_tools:
        if tc.is_error or tc.tool_name != "get_menu" or not isinstance(tc.result, dict):
            continue
        items = tc.result.get("menu_items")
        if not isinstance(items, list) or len(items) == 0:
            continue
        rest = tc.result.get("restaurant") if isinstance(tc.result.get("restaurant"), dict) else {}
        r_name = str(rest.get("name") or "").strip()
        if r_name and r_name.lower() not in seen_names:
            seen_names.add(r_name.lower())
            menu_restaurants.append(r_name)
        for item in items:
            if isinstance(item, dict):
                d_name = str(item.get("name") or "").strip()
                if len(d_name) >= 3:
                    dish_names.append(d_name)

    if not menu_restaurants and not dish_names:
        return reply

    bullet_count = len(_BULLET_LINE_RE.findall(reply))
    table_data_rows = [
        line
        for line in _TABLE_ROW_RE.findall(reply)
        if not _TABLE_SEP_RE.match(line)
    ]
    reply_lower = reply.lower()
    mentioned_dishes = {
        dn.lower() for dn in dish_names if dn.lower() in reply_lower
    }
    # Compact only when reply duplicates a substantial dish list or table
    if not (bullet_count >= 3 or len(table_data_rows) >= 4 or len(mentioned_dishes) >= 3):
        return reply

    if len(menu_restaurants) == 1:
        return f"Here is the menu for {menu_restaurants[0]}."
    if len(menu_restaurants) > 1:
        if len(menu_restaurants) == 2:
            joined = f"{menu_restaurants[0]} and {menu_restaurants[1]}"
        else:
            joined = ", ".join(menu_restaurants[:-1]) + f", and {menu_restaurants[-1]}"
        return f"Here are the menus for {joined}."
    return "Here is the menu you requested."


def ensure_delivery_time_disclosure(
    user_message: str,
    reply: str,
    executed_tools: list[ToolExecutionRecord],
) -> str:
    """Deterministically enforce unavailable-delivery-time and city-center ETA disclosures.

    Pure helper operating strictly on the current turn's message, LLM reply, and successful
    tool execution records. Preserves per-restaurant association so an ETA on one restaurant
    never suppresses disclosure for a different restaurant.
    """
    if not reply or not executed_tools:
        return reply

    preview_records: list[dict[str, Any]] = []
    menu_records: dict[Any, dict[str, Any]] = {}
    search_records: dict[Any, dict[str, Any]] = {}
    all_records: dict[Any, dict[str, Any]] = {}

    for idx, tc in enumerate(executed_tools):
        if tc.is_error or not isinstance(tc.result, dict):
            continue
        res = tc.result

        if tc.tool_name == "preview_order":
            preview = res.get("preview")
            if isinstance(preview, dict):
                has_ev, eta_val = _extract_restaurant_eta_from_dict(preview)
                if has_ev:
                    p_rid = preview.get("restaurant_id")
                    preview_records.append(
                        {
                            "restaurant_id": (
                                p_rid
                                if isinstance(p_rid, int) and not isinstance(p_rid, bool)
                                else None
                            ),
                            "name": str(preview.get("restaurant_name") or "").strip(),
                            "eta": eta_val,
                            "eta_source": preview.get("eta_source"),
                        }
                    )
        elif tc.tool_name == "get_menu":
            rest = res.get("restaurant")
            if isinstance(rest, dict):
                has_ev, eta_val = _extract_restaurant_eta_from_dict(rest)
                if has_ev:
                    rid = rest.get("restaurant_id")
                    name = str(rest.get("name") or "").strip()
                    key = rid if isinstance(rid, int) and not isinstance(rid, bool) else (name.lower(), f"menu_{idx}")
                    _merge_eta_record(menu_records, key, name, eta_val)
                    _merge_eta_record(all_records, key, name, eta_val)
        elif tc.tool_name == "search_restaurants":
            restaurants = res.get("restaurants")
            if isinstance(restaurants, list):
                for r_idx, rest in enumerate(restaurants):
                    if not isinstance(rest, dict):
                        continue
                    has_ev, eta_val = _extract_restaurant_eta_from_dict(rest)
                    if not has_ev:
                        continue
                    rid = rest.get("restaurant_id")
                    name = str(rest.get("name") or "").strip()
                    key = rid if isinstance(rid, int) and not isinstance(rid, bool) else (name.lower(), f"sr_{idx}_{r_idx}")
                    _merge_eta_record(search_records, key, name, eta_val)
                    _merge_eta_record(all_records, key, name, eta_val)
            matching_items = res.get("matching_items")
            if isinstance(matching_items, list):
                for m_idx, item in enumerate(matching_items):
                    if not isinstance(item, dict):
                        continue
                    has_ev, eta_val = _extract_restaurant_eta_from_dict(
                        item,
                        delivery_time_key="restaurant_delivery_time",
                    )
                    if not has_ev:
                        continue
                    rid = item.get("restaurant_id")
                    name = str(item.get("restaurant_name") or "").strip()
                    key = rid if isinstance(rid, int) and not isinstance(rid, bool) else (name.lower(), f"sm_{idx}_{m_idx}")
                    _merge_eta_record(search_records, key, name, eta_val)
                    _merge_eta_record(all_records, key, name, eta_val)

    additions: list[str] = []

    # 1. Companion check: disclose city-center approximation when a preview returned one.
    latest_preview = preview_records[-1] if preview_records else None
    if latest_preview is not None:
        disclosed_approx = bool(_ALREADY_DISCLOSES_CITY_CENTER_APPROX_RE.search(reply))
        has_positive_guarantee = bool(_POSITIVE_GUARANTEE_RE.search(reply))
        if (
            latest_preview["eta"] is not None
            and latest_preview.get("eta_source") == "city_center_estimate"
            and (not disclosed_approx or has_positive_guarantee)
        ):
            additions.append(_CITY_CENTER_ETA_NOTE)

    # 2. Unavailable delivery-time disclosure for explicit deadline/delivery-duration requests.
    # Evaluate preview ETA and other mentioned restaurant ETA records independently so a
    # preview ETA for Restaurant A never suppresses disclosure for Restaurant B.
    if _DELIVERY_TIME_REQUEST_RE.search(user_message or "") and not _ALREADY_DISCLOSES_UNAVAILABLE_RE.search(reply):
        preview_rid = latest_preview["restaurant_id"] if latest_preview is not None else None
        preview_name_norm = latest_preview["name"].lower() if latest_preview is not None else ""

        mentioned_other: list[dict[str, Any]] = []
        seen_mentioned_names: set[str] = set()
        for rec_key, rec in all_records.items():
            name = rec["name"]
            if len(name) < 2:
                continue
            norm_name = name.lower()
            if latest_preview is not None and (
                (preview_rid is not None and rec_key == preview_rid)
                or (preview_name_norm and norm_name == preview_name_norm)
            ):
                continue
            if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", reply, re.IGNORECASE):
                if norm_name not in seen_mentioned_names:
                    seen_mentioned_names.add(norm_name)
                    mentioned_other.append(rec)

        if latest_preview is not None:
            missing_names: list[str] = []
            if latest_preview["eta"] is None:
                missing_names.append(latest_preview["name"] or "your previewed order")
            missing_names.extend(rec["name"] for rec in mentioned_other if rec["eta"] is None)

            total_eval = 1 + len(mentioned_other)
            if len(missing_names) == total_eval:
                additions.append(_UNAVAILABLE_DELIVERY_TIME_NOTE)
            elif missing_names:
                joined = ", ".join(missing_names)
                additions.append(
                    f"Note: Delivery time is currently unavailable for {joined}, so I cannot "
                    "confirm whether this order will meet your requested arrival time. Any prep "
                    "time shown is kitchen preparation time only."
                )
        elif mentioned_other:
            missing_names = [rec["name"] for rec in mentioned_other if rec["eta"] is None]
            if len(missing_names) == len(mentioned_other):
                additions.append(_UNAVAILABLE_DELIVERY_TIME_NOTE)
            elif missing_names:
                joined = ", ".join(missing_names)
                additions.append(
                    f"Note: Delivery time is currently unavailable for {joined}, so I cannot "
                    "confirm whether this order will meet your requested arrival time. Any prep "
                    "time shown is kitchen preparation time only."
                )
        else:
            applicable = list(menu_records.values()) if menu_records else list(search_records.values())
            if applicable and all(rec["eta"] is None for rec in applicable):
                additions.append(_UNAVAILABLE_DELIVERY_TIME_NOTE)

    if not additions:
        return reply
    return f"{reply.rstrip()}\n\n" + "\n".join(additions)

_QUESTION_START_RE = re.compile(
    r"^(should|can|could|would|will|do|did|is|are|what|when|where|how|why)\b",
    re.IGNORECASE,
)
_NEGATION_RE = re.compile(
    r"\b(no|not|n't|never|neither|nor|nope|nah|cancel|cancelled|canceled|stop|abort|decline|reject|refuse|don't|didn't|doesn't|haven't|hasn't|won't|wouldn't|can't|cannot)\b",
    re.IGNORECASE,
)
_UNCERTAINTY_OR_CONDITIONAL_RE = re.compile(
    r"\b(maybe|might|perhaps|probably|possibly|unsure|uncertain|think|thinking|check|checking|review|wait|hold|later|soon|tomorrow|before|after|unless|except|if|but|however|although|though|instead|change|modify|edit|update|add|remove|delete|switch|replace|another)\b",
    re.IGNORECASE,
)
_EXPLICIT_AFFIRMATIVE_RE = re.compile(
    r"^(?:"
    r"yes|yep|yeah|yup|ok|okay|sure|confirm|confirmed|approve|approved|proceed|go\s+ahead|"
    r"place\s+it|place\s+order|place\s+my\s+order|place\s+the\s+order|submit\s+order|submit\s+my\s+order|submit\s+the\s+order|"
    r"(?:yes|ok|okay|sure)[,\s]+(?:please\s+)?(?:i\s+)?(?:confirm|confirmed|approve|approved|proceed(?:\s+with(?:\s+the|\s+my)?\s+order)?|go\s+ahead|place\s+(?:it|my\s+order|the\s+order)|submit\s+(?:it|my\s+order|the\s+order))(?:\s+(?:and\s+)?(?:place\s+it|deliver\s+to\s+.+|to\s+.+))?|"
    r"i\s+(?:confirm|approve)(?:\s+(?:it|this|the\s+order|my\s+order))?|"
    r"(?:please\s+)?(?:confirm|proceed|go\s+ahead)(?:\s+with(?:\s+the|\s+my)?\s+order)?|"
    r"(?:please\s+)?(?:place|submit)\s+(?:my|the)\s+order"
    r")$",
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
            restaurant_id=item.get("restaurant_id"),
            restaurant_name=item.get("restaurant_name"),
            item_name=item["item_name"],
            quantity=item["quantity"],
            unit_price=round(float(item["unit_price"]), 2),
            subtotal=round(float(item["subtotal"]), 2),
        )
        for item in cart.get("items", [])
    ]
    groups = list(cart.get("restaurant_groups") or [])
    r_count = int(cart.get("restaurant_count") or (len(groups) if groups else 1))
    return PendingOrderSummary(
        confirmation_token=pending.confirmation_token,
        restaurant_id=cart.get("restaurant_id"),
        restaurant_name=(
            cart.get("restaurant_name")
            if r_count <= 1
            else f"{r_count} restaurants"
        ),
        restaurant_count=r_count,
        is_multi_restaurant=bool(cart.get("is_multi_restaurant") or r_count > 1),
        items=items,
        restaurant_groups=groups,
        item_count=int(cart.get("item_count", 0)),
        total_amount=round(float(cart.get("total_amount", 0.0)), 2),
        delivery_address=pending.delivery_address,
    )


def _normalize_address(value: str | None) -> str | None:
    """Collapse surrounding and internal whitespace on an optional delivery address."""
    if value is None:
        return None
    cleaned = " ".join(str(value).strip().split())
    return cleaned or None


def is_explicit_confirmation(message: str) -> bool:
    """Deterministically parse whether a user message expresses unambiguous order approval.

    Rejects empty messages, questions, negatives, uncertainty/deferrals, conditionals,
    mixed modification requests, and unrelated sentences containing confirmation words.
    """
    cleaned = " ".join((message or "").strip().split())
    if not cleaned:
        return False
    if "?" in cleaned or _QUESTION_START_RE.search(cleaned):
        return False
    if _NEGATION_RE.search(cleaned) or _UNCERTAINTY_OR_CONDITIONAL_RE.search(cleaned):
        return False
    normalized = re.sub(r"[.!]+$", "", cleaned).strip()
    return bool(_EXPLICIT_AFFIRMATIVE_RE.match(normalized))


def _is_explicit_text_confirmation(message: str) -> bool:
    return is_explicit_confirmation(message)


def _format_user_context_prompt(user_context: dict[str, Any] | None) -> str:
    """Return structured JSON untrusted profile context (kept separate from privileged system instructions)."""
    msg = build_untrusted_context_message(user_context=user_context)
    return msg or ""


def _build_system_prompt(
    _pending: PendingOrderConfirmation | None = None,
    _user_context: dict[str, Any] | None = None,
) -> str:
    """Return immutable static system instructions free of interpolated user/restaurant/token data."""
    return STATIC_SYSTEM_PROMPT


class ChatOrchestrator:
    """Orchestrates multi-turn natural-language ordering across LLM and authenticated MCP tools."""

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

    async def _fetch_live_cart(self, *, auth_token: str) -> dict[str, Any]:
        cart_result = await self.mcp_client.call_tool(
            "view_cart",
            {},
            auth_token=auth_token,
        )
        if cart_result.is_error:
            raise ValidationDomainError(
                cart_result.data.get("error", "Unable to retrieve user cart.")
            )
        return dict(cart_result.data.get("cart", {}))

    def _record_backend_high_value_confirmation(
        self,
        *,
        user_id: str,
        confirmation_id: str,
    ) -> str | None:
        """Persist step-1 high-value confirmation server-side and return its bound token."""
        from app.services import order_service

        session_factory = getattr(self.store, "_session_factory", None)
        if session_factory is None:
            return None
        with session_factory() as db:
            updated = order_service.confirm_high_value_preview(
                db=db,
                user_id=user_id,
                confirmation_id=confirmation_id,
            )
            return updated.high_value_confirmation_token

    def _lookup_pending_allergy_warning(
        self,
        *,
        user_id: str,
        menu_item_id: int,
        quantity: int,
        expected_purpose: str,
        matched_allergens: list[str] | None,
        created_after,
    ) -> dict[str, Any] | None:
        """Read exact backend-owned allergy challenge without exposing tokens to the LLM."""
        from app.services import safety_service

        session_factory = getattr(self.store, "_session_factory", None)
        if session_factory is None:
            return None
        with session_factory() as db:
            return safety_service.find_latest_pending_allergy_acknowledgement(
                db=db,
                user_id=user_id,
                menu_item_id=menu_item_id,
                quantity=quantity,
                expected_purpose=expected_purpose,
                matched_allergens=matched_allergens,
                created_after=created_after,
            )

    async def _issue_backend_preview(
        self,
        *,
        auth_token: str,
        delivery_address: str,
    ) -> dict[str, Any]:
        preview_result = await self.mcp_client.call_tool(
            "preview_order",
            {"delivery_address": delivery_address},
            auth_token=auth_token,
        )
        if preview_result.is_error:
            raise ValidationDomainError(
                preview_result.data.get("error", "Unable to generate order preview.")
            )
        preview = preview_result.data.get("preview")
        if not isinstance(preview, dict) or not preview.get("confirmation_id"):
            raise ValidationDomainError("Backend order preview did not return a confirmation_id.")
        return preview

    async def handle_chat(
        self,
        request: ChatRequest,
        *,
        authenticated_user_id: str,
        auth_token: str,
        user_context: dict[str, Any] | None = None,
    ) -> ChatResponse:
        """Process a natural-language user message through LLM + authenticated MCP tool execution."""
        # Validate LLM configuration first so missing API keys fail cleanly before tool work
        llm_provider = self.llm_provider_factory(self.settings)

        # Discover live MCP tools dynamically via Streamable HTTP and enforce local canonical allowlist
        discovered_tools: list[MCPToolDefinition] = await self.mcp_client.list_tools(
            auth_token=auth_token
        )
        discovered_names = {tool.name for tool in discovered_tools}
        missing_tools = sorted(_REQUIRED_CANONICAL_TOOLS - discovered_names)
        if missing_tools:
            logger.error("MCP server is missing required canonical tools: %s", missing_tools)
            raise ServiceUnavailableError(
                "Twiggy MCP Server is missing required ordering tools. Please verify MCP server version."
            )
        authorized_tools = [
            tool for tool in discovered_tools if tool.name in _REQUIRED_CANONICAL_TOOLS
        ]

        session = self.store.get_or_create_session(request.session_id, authenticated_user_id)

        normalized_request_address = _normalize_address(request.delivery_address)
        existing_pending = session.pending_confirmation
        existing_bound_address = (
            _normalize_address(existing_pending.delivery_address)
            if existing_pending is not None
            else None
        )
        address_changed_on_request = bool(
            existing_pending is not None
            and normalized_request_address is not None
            and existing_bound_address is not None
            and normalized_request_address != existing_bound_address
        )

        # Determine whether this turn carries explicit user approval for the exact pending preview.
        # Never mutate pending_confirmation.delivery_address in-place; if request.delivery_address
        # changed, the old preview cannot authorize this turn.
        confirmed_fingerprint_for_turn: str | None = None
        if (
            existing_pending is not None
            and not address_changed_on_request
            and (request.confirm_order or _is_explicit_text_confirmation(request.message))
        ):
            confirmed_fingerprint_for_turn = existing_pending.cart_fingerprint

        # Build LLM context: static system instructions + structured untrusted context + history + current message
        llm_messages: list[LLMMessage] = [
            LLMMessage(
                role="system",
                content=_build_system_prompt(),
            )
        ]
        pending_snapshot = session.pending_confirmation.cart_snapshot if session.pending_confirmation else {}
        untrusted_context_json = build_untrusted_context_message(
            pending_restaurant_name=(pending_snapshot.get("restaurant_name") if session.pending_confirmation else None),
            pending_item_count=(pending_snapshot.get("item_count") if session.pending_confirmation else None),
            pending_total_amount=(pending_snapshot.get("total_amount") if session.pending_confirmation else None),
            pending_delivery_address=(session.pending_confirmation.delivery_address if session.pending_confirmation else None),
            has_pending=session.pending_confirmation is not None,
            user_context=user_context,
            current_message=request.message,
        )
        for past in session.messages:
            llm_messages.append(LLMMessage(role=past.role, content=past.content))
        llm_messages.append(
            LLMMessage(
                role="user",
                content=format_user_turn_with_untrusted_context(
                    request.message,
                    untrusted_context_json,
                ),
            )
        )

        from datetime import datetime, timezone

        turn_started_at = datetime.now(timezone.utc)
        executed_tools: list[ToolExecutionRecord] = []
        seen_tool_calls: set[tuple[str, str]] = set()
        placed_order: dict[str, Any] | None = None
        pending_allergy_warning: dict[str, Any] | None = None
        requires_confirmation = False
        final_reply: str | None = None

        auth_ctx = ActionAuthorizationContext(
            authenticated_user_id=authenticated_user_id,
            current_message=request.message,
            explicit_request_address=normalized_request_address,
            saved_delivery_address=_normalize_address(
                (user_context or {}).get("delivery_address")
            ),
            pending_delivery_address=(
                existing_bound_address
                if (
                    existing_pending is not None
                    and bool(existing_pending.confirmation_token)
                    and existing_pending.confirmation_token != "awaiting_address"
                )
                else None
            ),
            recent_orders=list((user_context or {}).get("recent_orders") or []),
        )

        for _ in range(self.max_tool_iterations):
            llm_response = await llm_provider.generate(llm_messages, authorized_tools)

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

            add_batch_decision: ActionGateDecision | None = None

            for idx, tc in enumerate(llm_response.tool_calls):
                validation = validate_and_sanitize_tool_call(tc.name, tc.arguments)
                if not validation.valid:
                    error_payload = {"error": validation.error_message}
                    raw_args_for_log = (
                        {k: v for k, v in tc.arguments.items() if k != "user_id"}
                        if isinstance(tc.arguments, dict)
                        else {}
                    )
                    executed_tools.append(
                        ToolExecutionRecord(
                            tool_name=tc.name,
                            arguments=redact_sensitive_fields(raw_args_for_log),
                            is_error=True,
                            result=error_payload,
                        )
                    )
                    llm_messages.append(
                        LLMMessage(
                            role="tool",
                            tool_call_id=tc.id,
                            name=tc.name,
                            content=serialize_tool_output_for_llm(tc.name, error_payload),
                        )
                    )
                    continue

                tool_args = dict(validation.sanitized_args)

                if tc.name == "get_menu":
                    menu_bind = bind_get_menu_target(auth_ctx, tool_args)
                    if not menu_bind.allowed:
                        err_payload = {"error": menu_bind.reason}
                        executed_tools.append(
                            ToolExecutionRecord(
                                tool_name=tc.name,
                                arguments=tool_args,
                                is_error=True,
                                result=err_payload,
                            )
                        )
                        llm_messages.append(
                            LLMMessage(
                                role="tool",
                                tool_call_id=tc.id,
                                name=tc.name,
                                content=serialize_tool_output_for_llm(tc.name, err_payload),
                            )
                        )
                        continue

                if tc.name == "add_to_cart":
                    if add_batch_decision is None:
                        batch_args: list[dict[str, Any]] = []
                        for later_tc in llm_response.tool_calls[idx:]:
                            if later_tc.name != "add_to_cart":
                                continue
                            later_val = validate_and_sanitize_tool_call(
                                later_tc.name, later_tc.arguments
                            )
                            if not later_val.valid:
                                add_batch_decision = ActionGateDecision(
                                    allowed=False,
                                    reason=later_val.error_message,
                                )
                                break
                            batch_args.append(dict(later_val.sanitized_args))
                        if add_batch_decision is None:
                            add_batch_decision = bind_add_to_cart_batch(
                                auth_ctx, batch_args
                            )
                    if not add_batch_decision.allowed:
                        err_payload = {"error": add_batch_decision.reason}
                        executed_tools.append(
                            ToolExecutionRecord(
                                tool_name=tc.name,
                                arguments=tool_args,
                                is_error=True,
                                result=err_payload,
                            )
                        )
                        llm_messages.append(
                            LLMMessage(
                                role="tool",
                                tool_call_id=tc.id,
                                name=tc.name,
                                content=serialize_tool_output_for_llm(tc.name, err_payload),
                            )
                        )
                        continue

                if tc.name == "track_order":
                    track_bind = bind_track_order_target(auth_ctx, tool_args)
                    if not track_bind.allowed:
                        err_payload = {"error": track_bind.reason}
                        executed_tools.append(
                            ToolExecutionRecord(
                                tool_name=tc.name,
                                arguments=tool_args,
                                is_error=True,
                                result=err_payload,
                            )
                        )
                        llm_messages.append(
                            LLMMessage(
                                role="tool",
                                tool_call_id=tc.id,
                                name=tc.name,
                                content=serialize_tool_output_for_llm(tc.name, err_payload),
                            )
                        )
                        continue

                if tc.name == "cancel_order":
                    cancel_bind = bind_cancel_order_target(auth_ctx, tool_args)
                    if not cancel_bind.allowed:
                        err_payload = {"error": cancel_bind.reason}
                        executed_tools.append(
                            ToolExecutionRecord(
                                tool_name=tc.name,
                                arguments=tool_args,
                                is_error=True,
                                result=err_payload,
                            )
                        )
                        llm_messages.append(
                            LLMMessage(
                                role="tool",
                                tool_call_id=tc.id,
                                name=tc.name,
                                content=serialize_tool_output_for_llm(tc.name, err_payload),
                            )
                        )
                        continue
                    if "note" in tool_args:
                        safe_note = sanitize_cancellation_note(
                            request.message, tool_args.get("note")
                        )
                        if safe_note is not None:
                            tool_args["note"] = safe_note
                        else:
                            tool_args.pop("note", None)

                if tc.name == "preview_order":
                    has_active_pending = bool(
                        session.pending_confirmation is not None
                        and session.pending_confirmation.confirmation_token
                        and session.pending_confirmation.confirmation_token != "awaiting_address"
                    )
                    prev_bind, bound_prev_args = bind_preview_order_target(
                        auth_ctx,
                        tool_args,
                        confirm_order_flag=bool(request.confirm_order),
                        has_active_pending=has_active_pending,
                    )
                    if not prev_bind.allowed:
                        err_payload = {"error": prev_bind.reason}
                        executed_tools.append(
                            ToolExecutionRecord(
                                tool_name=tc.name,
                                arguments=tool_args,
                                is_error=True,
                                result=err_payload,
                            )
                        )
                        llm_messages.append(
                            LLMMessage(
                                role="tool",
                                tool_call_id=tc.id,
                                name=tc.name,
                                content=serialize_tool_output_for_llm(tc.name, err_payload),
                            )
                        )
                        continue
                    tool_args = bound_prev_args

                if tc.name == "place_order":
                    gate_result = await self._handle_place_order_gate(
                        session=session,
                        auth_ctx=auth_ctx,
                        tool_args=tool_args,
                        request_address=normalized_request_address,
                        confirmed_fingerprint_for_turn=confirmed_fingerprint_for_turn,
                        current_message=request.message,
                        confirm_order_flag=bool(request.confirm_order),
                        auth_token=auth_token,
                    )
                    if gate_result["blocked"]:
                        requires_confirmation = bool(gate_result["payload"].get("confirmation_required"))
                        executed_tools.append(
                            ToolExecutionRecord(
                                tool_name=tc.name,
                                arguments=redact_sensitive_fields(tool_args),
                                is_error=bool(gate_result.get("is_error", False)),
                                blocked_for_confirmation=requires_confirmation,
                                result=redact_sensitive_fields(gate_result["payload"]),
                            )
                        )
                        llm_messages.append(
                            LLMMessage(
                                role="tool",
                                tool_call_id=tc.id,
                                name=tc.name,
                                content=serialize_tool_output_for_llm(tc.name, gate_result["payload"]),
                            )
                        )
                        continue
                    tool_args = {
                        "confirmation_id": gate_result["confirmation_id"],
                        "delivery_address": gate_result["delivery_address"],
                    }
                    if gate_result.get("high_value_confirmation_token"):
                        tool_args["high_value_confirmation_token"] = gate_result[
                            "high_value_confirmation_token"
                        ]

                call_key = (tc.name, json.dumps(tool_args, sort_keys=True, default=str))
                if call_key in seen_tool_calls:
                    dup_payload = {
                        "error": (
                            f"Duplicate call to '{tc.name}' with identical arguments in this turn "
                            "was skipped to prevent repeated execution. Use the earlier tool output."
                        )
                    }
                    executed_tools.append(
                        ToolExecutionRecord(
                            tool_name=tc.name,
                            arguments=redact_sensitive_fields(tool_args),
                            is_error=True,
                            result=dup_payload,
                        )
                    )
                    llm_messages.append(
                        LLMMessage(
                            role="tool",
                            tool_call_id=tc.id,
                            name=tc.name,
                            content=serialize_tool_output_for_llm(tc.name, dup_payload),
                        )
                    )
                    continue
                seen_tool_calls.add(call_key)

                mcp_result = await self.mcp_client.call_tool(
                    tc.name,
                    tool_args,
                    auth_token=auth_token,
                )
                executed_tools.append(
                    ToolExecutionRecord(
                        tool_name=tc.name,
                        arguments=redact_sensitive_fields(tool_args),
                        is_error=mcp_result.is_error,
                        result=redact_sensitive_fields(mcp_result.data),
                    )
                )

                if not mcp_result.is_error:
                    record_tool_provenance(auth_ctx, tc.name, mcp_result.data)

                if tc.name == "add_to_cart" and mcp_result.is_error:
                    err_data = mcp_result.data if isinstance(mcp_result.data, dict) else {}
                    req_item_id = int(tool_args["menu_item_id"])
                    err_item_id = err_data.get("menu_item_id")
                    err_qty = err_data.get("quantity")
                    err_purpose = err_data.get("purpose")
                    is_exact_allergy_409 = (
                        err_data.get("code") == "allergy_acknowledgement_required"
                        and err_data.get("requires_allergy_acknowledgement") is True
                        and err_data.get("status_code") == 409
                        and not isinstance(err_item_id, bool)
                        and err_item_id == req_item_id
                        and not isinstance(err_qty, bool)
                        and isinstance(err_qty, int)
                        and err_qty > 0
                        and err_purpose == "cart_add"
                    )
                    if is_exact_allergy_409:
                        raw_allergens = err_data.get("matched_allergens")
                        allergens_list = (
                            [str(a) for a in raw_allergens]
                            if isinstance(raw_allergens, list)
                            else None
                        )
                        warning = self._lookup_pending_allergy_warning(
                            user_id=authenticated_user_id,
                            menu_item_id=req_item_id,
                            quantity=err_qty,
                            expected_purpose="cart_add",
                            matched_allergens=allergens_list,
                            created_after=turn_started_at,
                        )
                        if warning is not None:
                            pending_allergy_warning = warning
                            llm_payload = {
                                "error": warning["message"],
                                "requires_user_confirmation_in_ui": True,
                                "item_added": False,
                                "note": (
                                    "An allergy warning dialog has been presented to the user in the UI. "
                                    "Do NOT claim the item was added and do NOT confirm or acknowledge on the user's behalf."
                                ),
                            }
                            llm_messages.append(
                                LLMMessage(
                                    role="tool",
                                    tool_call_id=tc.id,
                                    name=tc.name,
                                    content=serialize_tool_output_for_llm(tc.name, llm_payload),
                                )
                            )
                            continue

                if tc.name == "add_to_cart" and not mcp_result.is_error:
                    mark_add_to_cart_executed(
                        auth_ctx,
                        int(tool_args["menu_item_id"]),
                        int(tool_args["quantity"]),
                    )

                # Any cart mutation invalidates prior order confirmations
                if tc.name in _CART_MUTATING_TOOLS and not mcp_result.is_error:
                    self.store.set_pending_confirmation(session, None)
                    auth_ctx.pending_delivery_address = None
                    confirmed_fingerprint_for_turn = None
                    requires_confirmation = False

                if tc.name == "preview_order" and not mcp_result.is_error:
                    preview = mcp_result.data.get("preview")
                    if isinstance(preview, dict) and preview.get("confirmation_id"):
                        live_cart = await self._fetch_live_cart(auth_token=auth_token)
                        cart_snapshot = dict(live_cart)
                        if float(live_cart.get("total_amount") or 0.0) > HIGH_VALUE_ORDER_THRESHOLD:
                            cart_snapshot["_high_value_reconfirm_required"] = True
                            cart_snapshot["_high_value_reconfirm_confirmed"] = False
                        pending = PendingOrderConfirmation(
                            confirmation_token=str(preview["confirmation_id"]),
                            cart_fingerprint=compute_cart_fingerprint(live_cart),
                            cart_snapshot=cart_snapshot,
                            delivery_address=_normalize_address(
                                preview.get("delivery_address") or tool_args.get("delivery_address")
                            ),
                        )
                        self.store.set_pending_confirmation(session, pending)
                        auth_ctx.pending_delivery_address = pending.delivery_address
                        confirmed_fingerprint_for_turn = None
                        requires_confirmation = True

                if tc.name == "place_order" and not mcp_result.is_error:
                    placed_order = mcp_result.data.get("order")
                    self.store.set_pending_confirmation(session, None)
                    auth_ctx.pending_delivery_address = None
                    confirmed_fingerprint_for_turn = None
                    requires_confirmation = False

                llm_messages.append(
                    LLMMessage(
                        role="tool",
                        tool_call_id=tc.id,
                        name=tc.name,
                        content=serialize_tool_output_for_llm(tc.name, mcp_result.data),
                    )
                )
        else:
            final_reply = (
                "I reached the maximum number of tool steps for this request. "
                "Please review your current cart or rephrase your next step."
            )

        final_reply = compact_menu_reply_when_cards_present(
            final_reply,
            executed_tools,
        )
        final_reply = ensure_delivery_time_disclosure(
            request.message,
            final_reply,
            executed_tools,
        )

        self.store.append_message(session, "user", request.message)
        self.store.append_message(session, "assistant", final_reply)

        from app.schemas.chat import PendingAllergyWarning

        pending_summary = (
            build_pending_order_summary(session.pending_confirmation)
            if session.pending_confirmation is not None
            else None
        )
        allergy_warning_model = (
            PendingAllergyWarning(**pending_allergy_warning)
            if pending_allergy_warning is not None
            else None
        )
        return ChatResponse(
            session_id=session.session_id,
            user_id=session.user_id,
            reply=final_reply,
            tool_calls=executed_tools,
            requires_confirmation=requires_confirmation or (session.pending_confirmation is not None),
            pending_order=pending_summary,
            pending_allergy_warning=allergy_warning_model,
            order=placed_order,
        )

    async def _handle_place_order_gate(
        self,
        *,
        session: ConversationSession,
        auth_ctx: ActionAuthorizationContext,
        tool_args: dict[str, Any],
        request_address: str | None,
        confirmed_fingerprint_for_turn: str | None,
        current_message: str = "",
        confirm_order_flag: bool = False,
        auth_token: str,
    ) -> dict[str, Any]:
        """Enforce explicit user confirmation, checkout intent, trusted address, live cart, and real confirmation_id."""
        live_cart = await self._fetch_live_cart(auth_token=auth_token)
        explicit_tool_addr = _normalize_address(
            str(tool_args["delivery_address"]) if tool_args.get("delivery_address") is not None else None
        )
        if not live_cart.get("items"):
            # Run authorization and address provenance checks before empty-cart business validation
            # so unauthorized/injected place_order attempts fail closed with explicit security rejections.
            checkout_intent = authorize_preview_order(
                current_message,
                confirm_order_flag=confirm_order_flag,
            )
            if not checkout_intent.allowed:
                return {
                    "blocked": True,
                    "is_error": True,
                    "payload": {
                        "confirmation_required": False,
                        "error": checkout_intent.reason,
                    },
                }
            ok_addr, _raw_cand, addr_err = resolve_trusted_delivery_address(
                auth_ctx,
                explicit_tool_addr,
                has_active_pending=False,
            )
            if not ok_addr:
                return {
                    "blocked": True,
                    "is_error": True,
                    "payload": {
                        "confirmation_required": False,
                        "error": addr_err,
                    },
                }
            return {
                "blocked": True,
                "is_error": True,
                "payload": {
                    "confirmation_required": False,
                    "error": "Your cart is currently empty. Add items before placing an order.",
                },
            }

        current_fingerprint = compute_cart_fingerprint(live_cart)
        existing_pending = session.pending_confirmation
        bound_address = (
            _normalize_address(existing_pending.delivery_address)
            if existing_pending is not None
            else None
        )
        has_valid_pending_token = bool(
            existing_pending is not None
            and bool(existing_pending.confirmation_token)
            and existing_pending.confirmation_token != "awaiting_address"
        )

        explicit_request_addr = _normalize_address(request_address)
        if explicit_request_addr is not None and len(explicit_request_addr) < 5:
            return {
                "blocked": True,
                "payload": {
                    "confirmation_required": has_valid_pending_token,
                    "error": (
                        "Delivery address must contain at least 5 non-whitespace characters. "
                        "Please provide a valid delivery address."
                    ),
                },
            }

        can_confirm_active_pending = (
            has_valid_pending_token
            and confirmed_fingerprint_for_turn is not None
            and confirmed_fingerprint_for_turn == current_fingerprint
        )
        checkout_intent = authorize_preview_order(
            current_message,
            confirm_order_flag=confirm_order_flag,
        )
        # Never evaluate or accept an unconfirmed place_order when the user did not authorize checkout
        if not can_confirm_active_pending and not checkout_intent.allowed:
            return {
                "blocked": True,
                "is_error": True,
                "payload": {
                    "confirmation_required": False,
                    "error": checkout_intent.reason,
                },
            }

        ok_addr, raw_candidate_address, addr_err = resolve_trusted_delivery_address(
            auth_ctx,
            explicit_tool_addr,
            has_active_pending=has_valid_pending_token,
        )
        if not ok_addr:
            return {
                "blocked": True,
                "is_error": True,
                "payload": {
                    "confirmation_required": has_valid_pending_token,
                    "error": addr_err,
                },
            }

        if raw_candidate_address is not None and len(raw_candidate_address) < 5:
            return {
                "blocked": True,
                "payload": {
                    "confirmation_required": has_valid_pending_token,
                    "error": (
                        "Delivery address must contain at least 5 non-whitespace characters. "
                        "Please provide a valid delivery address."
                    ),
                },
            }

        candidate_address = raw_candidate_address

        address_matches_bound = (
            candidate_address is not None
            and bound_address is not None
            and candidate_address == bound_address
        )
        is_confirmed = (
            has_valid_pending_token
            and confirmed_fingerprint_for_turn is not None
            and confirmed_fingerprint_for_turn == current_fingerprint
            and address_matches_bound
        )
        if is_confirmed:
            # Ensure the confirmation_id comes from the backend preview_order, never invented by LLM
            assert existing_pending is not None
            assert candidate_address is not None
            total_amt = float(live_cart.get("total_amount") or 0.0)
            high_value_acked = bool(
                (existing_pending.cart_snapshot or {}).get("_high_value_reconfirm_confirmed", False)
            )
            if total_amt > HIGH_VALUE_ORDER_THRESHOLD and not high_value_acked:
                updated_snapshot = dict(existing_pending.cart_snapshot or {})
                updated_snapshot["_high_value_reconfirm_required"] = True
                updated_snapshot["_high_value_reconfirm_confirmed"] = True
                hv_token = self._record_backend_high_value_confirmation(
                    user_id=session.user_id,
                    confirmation_id=existing_pending.confirmation_token,
                )
                if hv_token:
                    updated_snapshot["_high_value_token"] = hv_token
                refreshed_hv = PendingOrderConfirmation(
                    confirmation_token=existing_pending.confirmation_token,
                    cart_fingerprint=existing_pending.cart_fingerprint,
                    cart_snapshot=updated_snapshot,
                    delivery_address=existing_pending.delivery_address,
                )
                self.store.set_pending_confirmation(session, refreshed_hv)
                return {
                    "blocked": True,
                    "payload": {
                        "confirmation_required": True,
                        "high_value_confirmation_required": True,
                        "message": (
                            f"This high-value order exceeds ₹{HIGH_VALUE_ORDER_THRESHOLD:,.0f} "
                            f"(backend total: ₹{total_amt:.2f}). Ask the user for an additional "
                            "explicit confirmation before placing the order."
                        ),
                        "cart": live_cart,
                        "delivery_address": candidate_address,
                    },
                }
            hv_token_to_pass = (existing_pending.cart_snapshot or {}).get("_high_value_token")
            if total_amt > HIGH_VALUE_ORDER_THRESHOLD and not hv_token_to_pass:
                hv_token_to_pass = self._record_backend_high_value_confirmation(
                    user_id=session.user_id,
                    confirmation_id=existing_pending.confirmation_token,
                )
            return {
                "blocked": False,
                "confirmation_id": existing_pending.confirmation_token,
                "delivery_address": candidate_address,
                "high_value_confirmation_token": hv_token_to_pass,
            }

        # Never create a pending preview if the current user message did not express checkout intent
        checkout_intent = authorize_preview_order(
            current_message,
            confirm_order_flag=confirm_order_flag,
        )
        if not checkout_intent.allowed:
            return {
                "blocked": True,
                "is_error": True,
                "payload": {
                    "confirmation_required": False,
                    "error": checkout_intent.reason,
                },
            }

        # Issue a genuine backend confirmation_id via MCP preview_order when address is available
        if candidate_address is not None:
            try:
                preview = await self._issue_backend_preview(
                    auth_token=auth_token,
                    delivery_address=candidate_address,
                )
            except ValidationDomainError as exc:
                return {
                    "blocked": True,
                    "payload": {
                        "confirmation_required": False,
                        "error": exc.message,
                    },
                }
            address_was_changed = bool(bound_address is not None and candidate_address != bound_address)
            total_amt = float(live_cart.get("total_amount") or 0.0)
            is_high_value = total_amt > HIGH_VALUE_ORDER_THRESHOLD
            cart_snapshot = dict(live_cart)
            if is_high_value:
                cart_snapshot["_high_value_reconfirm_required"] = True
                cart_snapshot["_high_value_reconfirm_confirmed"] = False
            pending = PendingOrderConfirmation(
                confirmation_token=str(preview["confirmation_id"]),
                cart_fingerprint=current_fingerprint,
                cart_snapshot=cart_snapshot,
                delivery_address=_normalize_address(preview.get("delivery_address")) or candidate_address,
            )
            self.store.set_pending_confirmation(session, pending)
            auth_ctx.pending_delivery_address = pending.delivery_address
            prompt_msg = (
                "Your delivery address changed, so a fresh order preview has been generated. "
                "Summarize the updated restaurant, items, quantities, total_amount, ETA, "
                "and new delivery_address, and ask the user to confirm again."
                if address_was_changed
                else "Explicit user confirmation is required before placing the order. "
                "Summarize the restaurant, items, quantities, total_amount, ETA, "
                "and delivery_address, and ask the user to confirm."
            )
            sanitized_preview = redact_sensitive_fields(preview)
            return {
                "blocked": True,
                "payload": {
                    "confirmation_required": True,
                    "high_value_confirmation_required": is_high_value,
                    "address_changed": address_was_changed,
                    "message": prompt_msg,
                    "cart": live_cart,
                    "preview": sanitized_preview,
                    "delivery_address": pending.delivery_address,
                },
            }

        # Delivery address missing — prompt the user to provide it before previewing
        pending = PendingOrderConfirmation(
            confirmation_token="",
            cart_fingerprint=current_fingerprint,
            cart_snapshot=live_cart,
            delivery_address=None,
        )
        # Store placeholder marker on session so UI renders the address+confirm card
        pending.confirmation_token = "awaiting_address"
        self.store.set_pending_confirmation(session, pending)
        return {
            "blocked": True,
            "payload": {
                "confirmation_required": True,
                "message": (
                    "A valid delivery address (at least 5 characters) and explicit confirmation "
                    "are required before placing the order. Summarize the restaurant, items, "
                    "quantities, total_amount, and ask the user for their delivery address."
                ),
                "cart": live_cart,
                "delivery_address": None,
            },
        }

    async def confirm_pending_order(
        self,
        request: ConfirmOrderRequest,
        *,
        authenticated_user_id: str,
        auth_token: str,
    ) -> ConfirmOrderResponse:
        """Explicitly confirm or cancel a pending order using a real backend preview confirmation_id."""
        session = self.store.get_session(request.session_id, authenticated_user_id)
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

        live_cart = await self._fetch_live_cart(auth_token=auth_token)
        if not live_cart.get("items"):
            self.store.set_pending_confirmation(session, None)
            raise ValidationDomainError("Cannot confirm order because the cart is now empty.")

        delivery_address = (
            _normalize_address(request.delivery_address)
            or _normalize_address(pending.delivery_address)
            or ""
        )
        if len(delivery_address) < 5:
            raise ValidationDomainError(
                "A valid delivery_address (at least 5 characters) is required to place the order."
            )

        current_fingerprint = compute_cart_fingerprint(live_cart)
        bound_address = _normalize_address(pending.delivery_address)
        needs_initial_preview = not pending.confirmation_token or pending.confirmation_token == "awaiting_address"
        address_changed = bool(bound_address is not None and delivery_address != bound_address)
        cart_changed = current_fingerprint != pending.cart_fingerprint
        if needs_initial_preview or cart_changed or address_changed:
            # Missing initial preview, cart change, or delivery address change —
            # generate a fresh backend preview & require explicit user approval next.
            preview = await self._issue_backend_preview(
                auth_token=auth_token,
                delivery_address=delivery_address,
            )
            cart_snapshot = dict(live_cart)
            if float(live_cart.get("total_amount") or 0.0) > HIGH_VALUE_ORDER_THRESHOLD:
                cart_snapshot["_high_value_reconfirm_required"] = True
                cart_snapshot["_high_value_reconfirm_confirmed"] = False
            refreshed = PendingOrderConfirmation(
                confirmation_token=str(preview["confirmation_id"]),
                cart_fingerprint=current_fingerprint,
                cart_snapshot=cart_snapshot,
                delivery_address=_normalize_address(preview.get("delivery_address")) or delivery_address,
            )
            self.store.set_pending_confirmation(session, refreshed)
            if needs_initial_preview:
                reply = (
                    "Order preview generated for your delivery address. "
                    "Please review the order summary and confirm to place your order."
                )
            elif address_changed and not cart_changed:
                reply = (
                    "Your delivery address changed after the previous confirmation prompt. "
                    "Please review the updated order summary and confirm again."
                )
            else:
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
                order=None,
                requires_confirmation=True,
                pending_order=build_pending_order_summary(refreshed),
            )

        total_amt = float(live_cart.get("total_amount") or 0.0)
        high_value_acked = bool(
            (pending.cart_snapshot or {}).get("_high_value_reconfirm_confirmed", False)
        )
        if total_amt > HIGH_VALUE_ORDER_THRESHOLD and not high_value_acked:
            updated_snapshot = dict(pending.cart_snapshot or {})
            updated_snapshot["_high_value_reconfirm_required"] = True
            updated_snapshot["_high_value_reconfirm_confirmed"] = True
            hv_token = self._record_backend_high_value_confirmation(
                user_id=session.user_id,
                confirmation_id=pending.confirmation_token,
            )
            if hv_token:
                updated_snapshot["_high_value_token"] = hv_token
            refreshed_hv = PendingOrderConfirmation(
                confirmation_token=pending.confirmation_token,
                cart_fingerprint=current_fingerprint,
                cart_snapshot=updated_snapshot,
                delivery_address=pending.delivery_address,
            )
            self.store.set_pending_confirmation(session, refreshed_hv)
            reply = (
                f"This high-value order totals ₹{total_amt:.2f} (above ₹{HIGH_VALUE_ORDER_THRESHOLD:,.0f}). "
                "Please confirm one more time to place your order."
            )
            self.store.append_message(session, "assistant", reply)
            return ConfirmOrderResponse(
                session_id=session.session_id,
                user_id=session.user_id,
                confirmed=False,
                reply=reply,
                order=None,
                requires_confirmation=True,
                pending_order=build_pending_order_summary(refreshed_hv),
            )

        confirmation_id = pending.confirmation_token
        if not confirmation_id or confirmation_id == "awaiting_address":
            raise ValidationDomainError(
                "A confirmed backend order preview is required before placing the order."
            )

        place_args: dict[str, Any] = {
            "confirmation_id": confirmation_id,
            "delivery_address": delivery_address,
        }
        hv_token_to_pass = (pending.cart_snapshot or {}).get("_high_value_token")
        if total_amt > HIGH_VALUE_ORDER_THRESHOLD and not hv_token_to_pass:
            hv_token_to_pass = self._record_backend_high_value_confirmation(
                user_id=session.user_id,
                confirmation_id=confirmation_id,
            )
        if hv_token_to_pass:
            place_args["high_value_confirmation_token"] = hv_token_to_pass

        mcp_result = await self.mcp_client.call_tool(
            "place_order",
            place_args,
            auth_token=auth_token,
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
