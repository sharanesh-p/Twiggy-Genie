# Twiggy Genie — System Architecture

## 1. Architectural Overview

**Twiggy Genie** is a modular three-tier platform separating commerce domain logic, authenticated MCP tool exposure, and conversational user experience:

1. **Genie Web Application (`frontend/`)**: React 19 + Vite 6 SPA providing onboarding-first authentication, restaurant/dish discovery, visual menu cards, unified multi-restaurant cart, order tracking, and Genie Chat.
2. **Twiggy Commerce Backend (`backend/`)**: FastAPI service acting as the single source of truth for authentication, dietary/allergen safety, pricing, multi-restaurant checkout, database persistence, and server-side LLM + MCP orchestration.
3. **Twiggy MCP Server (`mcp_server/`)**: Standalone official Python MCP SDK (`mcp>=2.0.0`) server exposing **8 canonical JWT-authenticated tools** over **Streamable HTTP** (`/mcp`).

```mermaid
flowchart LR
    U["User"] --> FE["Genie Web App (React 19 / Vite)"]
    FE <-->|"HTTPS REST + Bearer JWT"| BE["Twiggy Commerce Backend (FastAPI)"]
    BE <-->|"Gemini / OpenAI-compatible SDK"| LLM["LLM Provider"]
    BE <-->|"MCP Streamable HTTP + Bearer JWT"| MCP["Twiggy MCP Server (8 tools)"]
    MCP <-->|"Internal REST + Bearer JWT"| BE
    BE <-->|"SQLAlchemy 2.0 ORM"| DB[("SQLite (Dev) / PostgreSQL 18 (Prod)")]
```

## 2. Component Responsibilities

### 2.1 Genie Web Application (`frontend/`)
- Built with React 19, Vite 6, and React Router 7 (`frontend/src/`).
- Standalone auth routes outside `MainAppLayout`: `/login` (`LoginPage.jsx`) and `/signup` (`SignupPage.jsx`), redirecting safely via `frontend/src/utils/authRedirect.js`.
- Authenticated application routes: `/` (onboarding-first redirect to `/login` when signed out, `/restaurants` once onboarded), `/onboarding`, `/restaurants` (discovery + dedicated top-of-page menu view), `/chat` (Genie Chat with visual cards, allergy warning modal, and `OrderConfirmationCard`), `/cart` (unified multi-restaurant cart grouped by restaurant), `/orders` (parent checkout & independent child-order tracking/cancellation), and `/account` (profile management).
- Stores the Bearer JWT in `localStorage` (`frontend/src/services/api.js`); never holds LLM API keys or MCP credentials.

### 2.2 Twiggy Commerce Backend (`backend/`)
- **Authentication (`auth_service.py`, `dependencies/auth.py`):** Argon2id password hashing (`argon2-cffi`), HS256 JWT tokens (`sub`, `exp`, `iat`, `jti`, `token_type="access"`, `is_eval`), fail-fast `resolved_jwt_secret()` in production lifespan, and competition evaluation endpoint `POST /api/eval/token`.
- **Centralized Safety (`safety_service.py`, `agent_security.py`):**
  - Enforces `veg`, `nonveg`, `jain`, `eggetarian`, and dataset allergens (`dairy`, `egg`, `gluten`, `peanut`, `shellfish`, `soy`, `tree_nut`) across discovery, cart, preview, and placement.
  - Fails closed on unknown/unverified allergen metadata and enforces egg-allergy vs. `eggetarian` conflict checks.
  - Supports explicit purpose-bound (`cart_add`, `cart_update`, `checkout`), user-bound, cart-fingerprint-bound, expiring, single-use allergy acknowledgement tokens.
  - Wraps untrusted restaurant/menu/tool outputs against prompt injection (`R023`, `R058`, `R118`), validates canonical 8-tool allowlist, binds user intent to target restaurants/dishes, enforces delivery-time truthfulness and spice-level grounding (`STATIC_SYSTEM_PROMPT` rules 1–17).
- **Commerce & Multi-Restaurant Checkout (`cart_service.py`, `order_service.py`, `order_simulator.py`, `eta_service.py`):**
  - Unified cart supporting multiple open restaurants simultaneously with per-restaurant grouping and `DELETE /api/cart/restaurants/{restaurant_id}`.
  - Atomic parent `Checkout` + N child `Order` creation in a single DB transaction (`010_multi_restaurant_checkouts`); failure in any group rolls back all writes and preserves the cart.
  - High-value two-step confirmation strictly above `₹2,000` enforced on the **aggregate combined total** via `secrets.compare_digest`.
  - Concurrency safety via `UNIQUE` constraints, PostgreSQL `SELECT ... FOR UPDATE` row locks (`User → Cart → CartItem → AllergyAcknowledgement`), and SQLite `PRAGMA busy_timeout=5000`.
  - Deterministic elapsed-time order status simulator (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`, cancellation eligible in `PLACED`/`ACCEPTED`).
- **AI & MCP Orchestration (`mcp_client.py`, `llm_provider.py`, `chat_orchestrator.py`, `conversation_store.py`):**
  - `MCPClient` connects to `MCP_SERVER_URL` over Streamable HTTP and dynamically discovers the 8 canonical tools.
  - `GeminiLLMProvider` (`google-genai`) and `OpenAICompatibleLLMProvider` (`openai`) support pluggable models with bounded retries and lossless in-turn Gemini `thought_signature` preservation.
  - `DatabaseConversationStore` persists `chat_sessions`, bounded `chat_messages` (`CHAT_HISTORY_LIMIT`), and pending confirmation state in SQLite/PostgreSQL (never storing API keys or thought signatures).

### 2.3 Twiggy MCP Server (`mcp_server/`)
- Official Python MCP SDK v2 (`mcp>=2.0.0`) using **Streamable HTTP** transport at `/mcp`.
- Requires request-scoped `Authorization: Bearer <token>` on every tool invocation, forwarding it verbatim to the backend via `TwiggyBackendClient` (`httpx.AsyncClient`).
- Exposes **exactly 8 canonical tools** (zero tools accept caller-supplied `user_id` or allergy acknowledgement tokens):
  1. `search_restaurants` (`search?`, `cuisine?`, `location?`)
  2. `get_menu` (`restaurant_id`)
  3. `add_to_cart` (`menu_item_id`, `quantity`, `restaurant_id?`)
  4. `view_cart` *(no arguments)*
  5. `preview_order` (`delivery_address`, `origin_lat?`, `origin_lng?`)
  6. `place_order` (`confirmation_id`, `delivery_address?`, `high_value_confirmation_token?`)
  7. `track_order` (`order_id`)
  8. `cancel_order` (`order_id`, `note?`)
- Translates backend domain errors into structured MCP `ToolError` responses without leaking internal tracebacks or credentials.

### 2.4 Dataset (`dataset/`)
- Houses the unmodified official Round 2 dataset (`120` restaurants `R001`–`R120` across `6` cities, `3,000` dishes `D0001`–`D3000` with `25` per restaurant, `40` intents, and `image_manifest.json` mapping `60/60` verified local image assets).
- `dataset/seed.py` validates counts/integrity and idempotently upserts via `dataset_id`.

## 3. Data Model & Migrations (`SQLite → PostgreSQL`)

Implemented entities (`backend/app/models/entities.py`, versioned forward-only migrations `001`–`010` in `backend/app/database/migrations.py`):
- `users` (`003`, `004`, `007`): Argon2id hash, diet (`veg`/`nonveg`/`jain`/`eggetarian`), allergens, preferences, city, delivery address, default budget.
- `restaurants` (`001`, `007`): surrogate `id`, unique `dataset_id` (`R001`–`R120`), city, cuisine, description, coordinates, rating, independent `is_open` & `is_available`, `image_url`.
- `menu_items` (`001`, `002`, `007`, `008`): surrogate `id`, unique `dataset_id` (`D0001`–`D3000`), `veg_type`, `jain_friendly`, `spice_level`, `allergens` (JSON), `allergens_verified`, `price`, `prep_minutes`, `image_url`.
- `carts` & `cart_items` (`006`): `UNIQUE(user_id)`, `UNIQUE(cart_id, menu_item_id)`, multi-restaurant item rows.
- `checkouts` (`010_multi_restaurant_checkouts`): parent checkout record (`checkout_ref`, `user_id`, `delivery_address`, `subtotal_amount`, `delivery_fee`, `tax_amount`, `total_amount`, `confirmation_id`, `created_at`).
- `orders`, `order_items`, `order_status_history` (`005`, `010`): nullable `orders.checkout_id` FK (`REFERENCES checkouts(id) ON DELETE SET NULL` on PostgreSQL), indexed `ix_orders_checkout_id`.
- `order_previews` (`005`, `006`): single-use expiring `confirmation_id`, cart fingerprint, `UNIQUE(order_id)`, high-value token metadata.
- `allergy_acknowledgements` (`009`): single-use expiring purpose-bound (`cart_add`/`cart_update`/`checkout`) acknowledgements.
- `chat_sessions` & `chat_messages`: persistent conversation history and pending order confirmation metadata.
- `schema_migrations`: tracks applied migration versions non-destructively.

## 4. Security & Verification

- **HTTP Security:** CORS restricts origins to `CORS_ORIGINS` (credentials disabled on wildcard), catch-all HTTP 500 handler hides stack traces (`APP_DEBUG=false`), and baseline security headers middleware attaches `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, production `HSTS`, and JSON-route `CSP`.
- **PostgreSQL Integration Harness (`backend/tests/test_postgres_integration.py`):** `7` isolated `@pytest.mark.postgres` tests (including migrations `001`–`010`, concurrent checkout/cart updates, `009` allergy acknowledgement locking, and `010` `ON DELETE SET NULL`), guarded against non-local/production hosts.
