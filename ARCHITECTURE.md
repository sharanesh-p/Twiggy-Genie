> **Current production baseline (verified 25 December 2026):** Twiggy Genie is deployed at https://twiggy-genie-web.onrender.com, with the FastAPI backend at https://twiggy-genie-backend-zmq0.onrender.com and the Streamable HTTP MCP endpoint at https://twiggy-genie-mcp-nk7m.onrender.com/mcp. The deployed MCP server exposes **8 canonical tools** and the backend reports Gemini configured with MCP connected. Production smoke testing verified service health and security headers; authenticated production mutations, payment, and restaurant fulfillment were intentionally not exercised. See [DEPLOYMENT.md](DEPLOYMENT.md) for current status and verification boundaries.

# Twiggy Genie — System Architecture

## 1. Architectural Overview

**Twiggy Genie** is designed as a modular three-tier platform separating commerce domain logic, MCP tool exposure, and conversational user experience:

1. **Genie Web Application (`frontend/`)**: React.js client providing both natural-language chat ordering and interactive UI views (restaurants, menus, cart, and order status).
2. **Twiggy Commerce Backend (`backend/`)**: FastAPI service acting as the source of truth for commerce state, REST APIs, database persistence, and server-side LLM + MCP client orchestration.
3. **Twiggy MCP Server (`mcp_server/`)**: Official Python MCP SDK server exposing commerce capabilities as standardized MCP tools over **Streamable HTTP**.

```mermaid
flowchart LR
    U["User"] --> FE["Genie Web Application (React.js)"]
    FE <-->|"REST API"| BE["Twiggy Commerce Backend (FastAPI)"]
    BE <-->|"Configurable LLM API"| LLM["LLM Provider"]
    BE <-->|"MCP Streamable HTTP"| MCP["Twiggy MCP Server (Python MCP SDK)"]
    MCP <-->|"Internal REST API"| BE
    BE <-->|"SQLAlchemy ORM"| DB[("SQLite (Dev) / PostgreSQL (Prod)")]
```

## 2. Component Responsibilities

### 2.1 Genie Web Application (`frontend/`)
- Built with React 19, Vite 6, and React Router (`frontend/src/`).
- Provides four views: **Genie Chat** (`/`), **Discover Restaurants** (`/restaurants`), **Cart** (`/cart`), and **My Orders** (`/orders`), plus a responsive sidebar/mobile drawer with live service health status (`GET /api/chat/health`).
- Renders inline `RestaurantCard` and `MenuItemCard` grids directly from `tool_calls[].result` payloads returned by `POST /api/chat`, and renders `OrderConfirmationCard` calling `POST /api/chat/confirm` whenever `requires_confirmation=true`.
- Stores only a prototype `user_id` and `session_id` in browser storage (`localStorage`/`sessionStorage`); never holds LLM API keys or MCP credentials.

### 2.2 Twiggy Commerce Backend (`backend/`)
- **REST API Layer**: Exposes endpoints for restaurants, menus, carts, orders, health checks, and conversational AI (`/api/chat`, `/api/chat/confirm`, `/api/chat/health`, `/api/chat/sessions/{session_id}`).
- **Business Logic & Validation**: Enforces pricing calculations, cart state consistency, and order ownership/snapshot persistence.
- **AI & MCP Orchestration (Stage 4)**:
  - `MCPClient` (`backend/app/services/mcp_client.py`) connects to `MCP_SERVER_URL` over Streamable HTTP using the official Python MCP SDK (`mcp==2.4.0`), dynamically discovering the 9 MCP tools and their JSON schemas.
  - `BaseLLMProvider` (`backend/app/services/llm_provider.py`) provides pluggable implementations for `OpenAICompatibleLLMProvider` (`openai` SDK) and `GeminiLLMProvider` (`google-genai` SDK), validating `LLM_API_KEY` and `LLM_MODEL` before execution.
  - `ChatOrchestrator` (`backend/app/services/chat_orchestrator.py`) runs multi-step tool-calling loops, enforces `session.user_id` on all user-scoped tool calls, preserves provider-native function-call metadata (such as Gemini `thought_signature`s) in-turn, and gates `place_order` behind a deterministic cart-fingerprint + delivery-address confirmation check.
  - `DatabaseConversationStore` (`backend/app/services/conversation_store.py`) persists sessions, bounded message history (up to `CHAT_HISTORY_LIMIT`), and pending order confirmation metadata in SQLite/PostgreSQL (`chat_sessions` and `chat_messages` tables) without storing API keys, provider secrets, or Gemini `thought_signature`s.
- **Persistence Layer**: Uses SQLAlchemy ORM with SQLite for local development and PostgreSQL-compatible types/queries for smooth migration via `DATABASE_URL`.

### 2.3 Twiggy MCP Server (`mcp_server/`)
- Built with the official Python MCP SDK v2 (`mcp.server.mcpserver.MCPServer`, `mcp>=2.0.0`) using **Streamable HTTP** transport at `/mcp`.
- Communicates with the Twiggy Commerce Backend over REST via `TwiggyBackendClient` (`httpx.AsyncClient`), ensuring all cart, pricing, availability, and ownership business rules remain centralized in the backend.
- Exposes 9 schema-validated MCP tools:
  - **Discovery & Menu**: `search_restaurants`, `get_restaurant_menu`
  - **Cart Management**: `add_to_cart`, `get_cart`, `update_cart_item`, `remove_cart_item`
  - **Order Lifecycle**: `place_order`, `get_order_status`, `get_user_orders`
- Translates backend 4xx domain errors into MCP `ToolError` (`is_error=True`) responses without leaking internal tracebacks or credentials.

### 2.4 Dataset (`dataset/`)
- Houses the official AccioJob India AI Open Round 2 dataset (`restaurants.json`, `restaurants.csv`, `dishes.json`, `dishes.csv`, `intents.json`, `README.md`) unmodified, with JSON as the canonical database seed source (`120` restaurants `R001`–`R120` across `6` cities, `3,000` dishes `D0001`–`D3000` with `25` per restaurant, and `40` sample intents).
- `dataset/seed.py` validates counts and `restaurant_id` referential integrity and idempotently upserts records via unique `dataset_id` keys.

### 2.5 Documentation (`documentation/`)
- Houses supplementary technical documentation such as REST API contracts, MCP tool specifications, and evaluation/demo notes.

## 3. Data Model (SQLite → PostgreSQL)

To ensure portability from SQLite to PostgreSQL:
- Rely on standard SQLAlchemy 2.0 ORM types (`Numeric(10, 2, asdecimal=False)`, `DateTime(timezone=True)`, `SqlEnum(..., native_enum=False)`) and enable `PRAGMA foreign_keys=ON` for SQLite connections.
- Implemented commerce, chat, and migration entities (`backend/app/models/entities.py`, `backend/app/database/migrations.py`):
  - `restaurants`: `id` (integer surrogate PK), `dataset_id` (unique indexed `'R001'`..`'R120'`), `name` (unique), `city` (indexed), `cuisine` (indexed), `cuisine_type`, `description`, `location`, `latitude`, `longitude`, `rating`, `opening_hours`, `is_open` (indexed), `price_band`, `delivery_time` (nullable), `is_available`
  - `menu_items`: `id` (integer surrogate PK), `dataset_id` (unique indexed `'D0001'`..`'D3000'`), `restaurant_id` (FK -> `restaurants.id`), `name` (indexed; non-unique `(restaurant_id, name)` index `ix_menu_items_restaurant_name`), `description` (nullable), `category` (nullable), `veg_type` (`'veg'` | `'egg'` | `'nonveg'`, indexed), `jain_friendly` (indexed), `spice_level`, `allergens` (JSON array), `price`, `prep_minutes`, `rating`, `is_vegetarian` (`veg_type == 'veg'`), `is_available`
  - `carts`: `id`, `user_id` (unique session/user identifier), `restaurant_id` (nullable FK), `created_at`
  - `cart_items`: `id`, `cart_id` (FK), `menu_item_id` (FK), `quantity` (`> 0`), `unit_price`
  - `orders`: `id`, `user_id`, `restaurant_id` (FK), `total_amount`, `order_status` (`PLACED`, `CONFIRMED`, `PREPARING`, `OUT_FOR_DELIVERY`, `DELIVERED`, `CANCELLED`), `delivery_address`, `created_at`
  - `order_items`: `id`, `order_id` (FK), `menu_item_id` (FK), `item_name` (snapshot), `quantity` (`> 0`), `unit_price` (snapshot)
  - `chat_sessions`: `id`, `session_id` (unique), `user_id`, `created_at`, `updated_at`, `pending_confirmation_token`, `pending_cart_fingerprint`, `pending_cart_snapshot` (JSON), `pending_delivery_address`, `pending_created_at`
  - `chat_messages`: `id`, `chat_session_id` (FK -> `chat_sessions.id`), `role` (`'user'` or `'assistant'`), `content`, `created_at`
  - `schema_migrations`: `version` (PK), `description`, `applied_at`

### ID Preservation & Non-Destructive Schema Migration
- **Surrogate PK + Stable Dataset ID Mapping:** Integer `id` primary keys remain unchanged so existing `Cart`, `CartItem`, `Order`, and `OrderItem` foreign keys are never disrupted, while `dataset_id` preserves exact external identifiers (`R001`–`R120`, `D0001`–`D3000`) with unique indexes.
- **Versioned Migrations (`backend/app/database/migrations.py`):** `init_db()` runs `apply_migrations()` after `Base.metadata.create_all()`. Migration `001_official_dataset_schema` inspects existing columns, runs non-destructive `ALTER TABLE ... ADD COLUMN` statements, creates indexes, and on PostgreSQL drops the legacy `uq_menu_item_restaurant_name` unique constraint and `NOT NULL` requirements on `restaurants.delivery_time`, `menu_items.description`, and `menu_items.category`. Migration `002_sqlite_remove_legacy_constraints` performs a safe transactional SQLite table rebuild when upgrading legacy Stage 6 SQLite schemas. Migration `003_user_auth_profiles` creates the `users` table, migration `004_add_eggetarian_diet` updates `ck_user_diet` (`veg`, `nonveg`, `jain`, `eggetarian`), migration `005_m2_order_lifecycle_and_previews` (using `SERIAL PRIMARY KEY` on PostgreSQL and `INTEGER PRIMARY KEY` on SQLite) adds `order_previews`, `order_status_history`, `orders.status_updated_at`, and maps legacy `CONFIRMED` order rows to `ACCEPTED`, and migration `006_m2_hardening_constraints` ensures unique indexes on `order_previews.order_id`, `carts.user_id`, and `cart_items(cart_id, menu_item_id)`.

### Initial Scope & Known Limitations
- **M1/M2 Auth & Remaining M3 MCP Integration Dependency:** Customer-facing REST endpoints (`/api/cart/*`, `/api/orders/*`, `/api/users/*`, `/api/auth/me`) strictly require verified JWT Bearer tokens via `get_current_user` (`sub`, `exp`, and `token_type == "access"`). Carts enforce `SELECT ... FOR UPDATE` on PostgreSQL, `PRAGMA busy_timeout=5000` on SQLite, atomic SQL quantity increments, and unique constraints. Checkout uses atomic conditional `OrderPreview` claiming with rollback on failure, strict delivery-address binding, and `UNIQUE(order_id)`. Tracking reads (`GET /api/orders/*`) automatically synchronize elapsed-time status transitions (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`) with no customer-facing manual advance endpoint. The existing `/api/chat/*` orchestration and 9 MCP tools still lack JWT Bearer forwarding and the `preview_order` MCP tool (**explicit M3 dependency**); REST endpoints are intentionally **not** weakened with unauthenticated bypasses.
- **ETA Estimation & Local Simulator:** Delivery ETAs are approximate (`prep_minutes + ceil(haversine_km / speed_kmh * 60)`) using restaurant coordinates and optional origin coordinates (or deterministic dataset city-centre mean). Order status transitions are driven locally by `OrderStatusSimulator` with no external delivery partner or payment gateway.

## 4. Security & Reliability Design

- **Credential Isolation**: API keys and database URLs are injected solely via environment variables (`.env`, templated by `.env.example`).
- **Input Validation**: Strict Pydantic schemas on backend endpoints and typed parameter schemas on MCP tools.
- **Error Handling**: Structured HTTP error responses, a catch-all HTTP 500 handler in `backend/app/main.py` (`APP_DEBUG=false`), and graceful MCP tool error propagation so internal stack traces and credentials are never leaked.
- **Production Database & CORS**: `normalize_database_url` converts `postgres://` / `postgresql://` URLs to `postgresql+psycopg://` for managed PostgreSQL deployments, and CORS credentials are disabled if wildcard origins are used. See [`DEPLOYMENT.md`](DEPLOYMENT.md) for the production hosting architecture.
- **Standalone Auth Routing & Redirect Safety**: `/login` (`LoginPage.jsx`) and `/signup` (`SignupPage.jsx`) sit outside `MainAppLayout` (no sidebar or mobile topbar), while `/account` (`AccountPage.jsx`) serves authenticated profile management only (no embedded forms, obsolete `?mode=register` removed). Shared validation, allergen deduplication, and safe internal redirect resolution live in `frontend/src/utils/authRedirect.js`.
- **PostgreSQL Verification Harness (`backend/tests/test_postgres_integration.py`)**: Isolated `@pytest.mark.postgres` suite driven by `TEST_POSTGRES_URL` and `backend/scripts/run_postgres_tests.py`, enforcing strict host/name guards against production databases. Execution status: **blocked locally / unverified** because no Docker daemon or local PostgreSQL binary is installed on the development machine.
