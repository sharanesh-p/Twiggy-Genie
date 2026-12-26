> **Current production baseline (verified 26 December 2026):** Twiggy Genie is deployed at https://twiggy-genie-web.onrender.com, with the FastAPI backend at https://twiggy-genie-backend-zmq0.onrender.com and the Streamable HTTP MCP endpoint at https://twiggy-genie-mcp-nk7m.onrender.com/mcp. The deployed MCP server exposes **8 canonical tools** and the backend reports Gemini (`gemini-3.5-flash-lite`) configured with MCP connected. Read-only production HTTP, security-header, auth-rejection, validation, CORS, and Streamable HTTP MCP checks passed; authenticated production mutations, payment, and restaurant fulfillment were intentionally not exercised (and interactive live browser QA on 26 December 2026 was `BLOCKED` pending Chrome remote debugging). See [DEPLOYMENT.md](DEPLOYMENT.md) for current status and verification boundaries.

# Twiggy Genie

**Twiggy Genie** is an AI-powered food ordering platform built for the **India AI Open Round 2** challenge. It enables users to discover restaurants, browse menus, manage carts, place orders, and track order statuses through natural-language conversations powered by the **Model Context Protocol (MCP)**.

## Project Components

1. **Twiggy Commerce Backend (`backend/`)**  
   A Python FastAPI service managing restaurants, menus, carts, orders, database persistence, and AI conversation orchestration.
2. **Twiggy MCP Server (`mcp_server/`)**  
   A standalone MCP server built with the official Python MCP SDK using **Streamable HTTP**, exposing structured food-ordering tools backed by the Commerce Backend.
3. **Genie Web Application (`frontend/`)**  
   A React.js web interface combining a conversational AI assistant ("Genie") with live restaurant browsing, cart synchronization, and order tracking.
4. **Dataset (`dataset/`)**  
   Curated seed datasets (restaurants, menu items, categories, dietary metadata) used to initialize and test the commerce catalog.
5. **Documentation (`documentation/`)**  
   Supplementary design notes, API specifications, and challenge documentation.

## Technology Stack

- **Frontend:** React.js
- **Backend:** Python FastAPI
- **MCP Server:** Official Python MCP SDK (Streamable HTTP transport)
- **Database:** SQLite for initial local development, designed via SQLAlchemy/ORM patterns for straightforward migration to PostgreSQL
- **AI Integration:** Configurable LLM API (configured via environment variables)
- **Communication:** REST APIs and MCP Streamable HTTP

## Repository Structure

```text
Twiggy-Genie/
├── backend/
│   ├── app/
│   │   ├── api/          # FastAPI routers and REST endpoints
│   │   ├── core/         # Environment settings and domain exceptions
│   │   ├── database/     # SQLAlchemy engine, session management, and init_db
│   │   ├── models/       # SQLAlchemy ORM models and OrderStatus enum
│   │   ├── schemas/      # Pydantic request/response schemas (including chat)
│   │   ├── services/     # Commerce, MCP client, LLM provider, and AI orchestration
│   │   └── main.py       # FastAPI application entry point
│   ├── tests/            # Pytest suite using an isolated test database
│   ├── pytest.ini        # Pytest configuration
│   └── requirements.txt  # Backend Python dependencies
├── mcp_server/
│   ├── src/
│   │   ├── backend_client.py # Async REST client for Twiggy Commerce Backend
│   │   ├── config.py         # MCP server environment settings
│   │   ├── main.py           # Streamable HTTP entrypoint
│   │   └── server.py         # MCPServer setup & 8 canonical authenticated commerce tools
│   ├── tests/                # Streamable HTTP MCP test suite
│   ├── pytest.ini            # Pytest configuration
│   └── requirements.txt      # MCP server Python dependencies
├── frontend/
│   ├── public/
│   │   └── favicon.svg       # Twiggy Genie SVG icon
│   ├── src/
│   │   ├── components/       # Sidebar, RestaurantCard, MenuItemCard, CartPanel, ChatMessage, OrderConfirmationCard
│   │   ├── context/          # AppContext managing authenticated user, cart, orders, chat, and health
│   │   ├── pages/            # ChatPage, RestaurantsPage, CartPage, OrdersPage
│   │   ├── services/         # Fetch API client reading VITE_API_BASE_URL
│   │   ├── styles/           # Responsive warm food-tech CSS design system
│   │   ├── test/             # Vitest + React Testing Library test suite
│   │   ├── utils/            # INR/date formatters and authentication/session helpers
│   │   ├── App.jsx           # Router and responsive layout shell
│   │   └── main.jsx          # React entry point
│   ├── index.html            # HTML shell loading Plus Jakarta Sans & /src/main.jsx
│   ├── package.json          # React, Vite, React Router, and Vitest dependencies
│   └── vite.config.js        # Vite & Vitest configuration
├── dataset/
│   ├── restaurants.json  # Official Round 2 dataset (120 restaurants, R001-R120, 6 cities)
│   ├── restaurants.csv   # Official CSV export of restaurants
│   ├── dishes.json       # Official Round 2 dataset (3,000 dishes, D0001-D3000, 25/restaurant)
│   ├── dishes.csv        # Official CSV export of dishes
│   ├── intents.json      # 40 official evaluation intents
│   ├── README.md         # Official dataset notes & specification
│   └── seed.py           # Idempotent database seed & validation script (JSON canonical)
├── documentation/        # Detailed specs, API contracts, and challenge notes
├── .env.example          # Environment variable template (no real secrets)
├── .gitignore            # Git ignore rules for Python, Node.js, DBs, and .env files
├── render.yaml           # Managed Render deployment blueprint (PostgreSQL + Backend + MCP + Static Web)
├── ARCHITECTURE.md       # System architecture and data/MCP design
├── DEPLOYMENT.md         # Production deployment, environment, and troubleshooting guide
├── README.md             # Project overview and local setup guide
└── SUBMISSION.md         # Challenge submission summary and readiness checklist
```

## Twiggy Commerce Backend — Setup & Run Guide

### 1. Create Virtual Environment & Install Dependencies

From the repository root:

```bash
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS/Linux:
# source .venv/bin/activate

pip install -r backend/requirements.txt
```

### 2. Configure Environment Variables

```bash
cp .env.example .env
```

By default, `DATABASE_URL` points to a local SQLite database (`sqlite:///./backend/twiggy_genie.db`). Update `DATABASE_URL` in `.env` when migrating to PostgreSQL.

### 3. Database Migration & Official Dataset Seeding

`init_db()` initializes tables and applies safe, versioned, non-destructive migrations via `backend/app/database/migrations.py` (`001_official_dataset_schema`, tracked in `schema_migrations`) using `ALTER TABLE ... ADD COLUMN` without dropping existing tables or deleting carts, orders, or chat sessions.

Run the idempotent seed script from the repository root (reads `dataset/restaurants.json` and `dataset/dishes.json`, validates all 120 restaurants `R001`–`R120`, 3,000 dishes `D0001`–`D3000`, 6 cities, and 25 dishes per restaurant, and upserts safely via `dataset_id`):

```bash
python dataset/seed.py
```

**Dataset & ID Mapping Notes:**
- Integer primary keys (`Restaurant.id`, `MenuItem.id`) remain intact so existing foreign keys (`carts`, `cart_items`, `orders`, `order_items`) stay compatible.
- Official identifiers (`R001`–`R120`, `D0001`–`D3000`) are stored in unique indexed `dataset_id` columns on `restaurants` and `menu_items`.
- `MenuItem` removes the legacy `(restaurant_id, name)` unique constraint (upgraded safely on PostgreSQL via `ALTER TABLE menu_items DROP CONSTRAINT IF EXISTS uq_menu_item_restaurant_name`) because the official dataset contains 739 duplicate dish names within restaurants, each distinguished by its unique `dataset_id`.
- Missing dataset properties (`Restaurant.delivery_time`, `MenuItem.description`, `MenuItem.category`) remain `NULL` for official records rather than inventing values.

**Migration Safety Note:** Upgrading an existing **PostgreSQL** database runs non-destructive `ALTER TABLE` statements cleanly without data loss. Review migrations and back up production data before applying schema updates or seeding to a live production database; this commit does not automatically modify production databases.

**Seed Validation Results (Verified in Isolated SQLite Tests):**
- `120` official restaurants (`R001`–`R120`) imported across `6` cities (`20` each in Bengaluru, Mumbai, Delhi, Hyderabad, Chennai, Pune).
- `3,000` official dishes (`D0001`–`D3000`), verified `25` per restaurant, with `veg_type` (`veg`/`egg`/`nonveg`), `jain_friendly`, `spice_level`, `allergens` JSON array, `price`, `prep_minutes`, and `rating` matching source JSON.
- Re-running `seed_database()` produces `0` new rows and `0` updates.

### 4. Start the FastAPI Server

From the `backend/` directory:

```bash
cd backend
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

- Health check: `http://localhost:8000/health`
- Interactive Swagger UI: `http://localhost:8000/docs`
- ReDoc UI: `http://localhost:8000/redoc`

### 5. Run Backend Tests

Tests use an isolated temporary SQLite database and do not modify your development database:

```bash
cd backend
pytest -v
```

## Twiggy MCP Server — Setup, Tools & Verification

### 1. Install MCP Server Dependencies

```bash
pip install -r mcp_server/requirements.txt
```

### 2. Start the MCP Server (Streamable HTTP)

Ensure the Twiggy Commerce Backend is running on `BACKEND_BASE_URL` (default `http://localhost:8000`), then run from `mcp_server/`:

```bash
cd mcp_server
python -m src.main
```

- **Streamable HTTP Endpoint:** `http://localhost:8001/mcp` (configured via `MCP_HOST`, `MCP_PORT`, and `MCP_PATH` in `.env`)

### 3. Available Canonical MCP Tools

All 8 MCP tools enforce request-scoped `Authorization: Bearer <token>` authentication (identity is derived from the verified JWT subject; caller-supplied `user_id` arguments are rejected/stripped):

| Tool Name | Parameters | Purpose |
| :--- | :--- | :--- |
| `search_restaurants` | `search?`, `cuisine?`, `location?` | Search dishes or browse restaurants with stored user diet/allergen safety filtering |
| `get_menu` | `restaurant_id` | Retrieve restaurant details and safety-filtered menu items |
| `add_to_cart` | `menu_item_id`, `quantity`, `restaurant_id?` | Add an item to the authenticated user's cart enforcing safety, availability & provenance |
| `view_cart` | *(none)* | View the authenticated user's active cart items and backend-calculated totals |
| `preview_order` | `delivery_address`, `origin_lat?`, `origin_lng?` | Validate cart & safety, estimate ETA, and issue a single-use expiring `confirmation_id` |
| `place_order` | `confirmation_id`, `delivery_address?`, `high_value_confirmation_token?` | Place an order using a valid server-issued `confirmation_id` after explicit confirmation (and step-1 token above ₹2,000) |
| `track_order` | `order_id` | Retrieve owned order details, synced status, and history |
| `cancel_order` | `order_id`, `note?` | Cancel an eligible owned order (`PLACED` or `ACCEPTED`) |

### 4. Example MCP Client Configuration

Example Streamable HTTP client config (e.g. for an MCP-compatible host/inspector):

```json
{
  "mcpServers": {
    "twiggy-genie": {
      "transport": "streamable-http",
      "url": "http://localhost:8001/mcp"
    }
  }
}
```

### 5. Run MCP Server Tests

Tests spin up the FastAPI backend against an isolated temporary SQLite database and connect over Streamable HTTP:

```bash
cd mcp_server
pytest -v
```

## Twiggy AI Conversational Assistant — Setup, Configuration & Verification

### 1. Configure LLM Provider Locally

Copy `.env.example` to `.env` (never commit `.env` or real API keys) and configure one of the supported providers:

- **OpenAI-compatible API (`openai_compatible` or `openai`):**
  ```env
  LLM_PROVIDER=openai_compatible
  LLM_API_KEY=<your_local_api_key>
  LLM_MODEL=gpt-4o-mini
  LLM_BASE_URL=https://api.openai.com/v1
  LLM_TEMPERATURE=0.2
  ```
- **Google Gemini (`gemini` via `google-genai`):**
  ```env
  LLM_PROVIDER=gemini
  LLM_API_KEY=<your_local_gemini_api_key>
  LLM_MODEL=gemini-3.5-flash-lite
  LLM_TEMPERATURE=0.2
  ```

Additional orchestration settings in `.env`:
- `MCP_SERVER_URL=http://localhost:8001/mcp`
- `MCP_CLIENT_TIMEOUT=15.0`
- `LLM_TIMEOUT=30.0`
- `CHAT_HISTORY_LIMIT=20`

If `LLM_API_KEY` or `LLM_MODEL` is missing or left as a placeholder, `POST /api/chat` returns HTTP `503` with a clear configuration error instead of generating a fake response.

### 2. Start Both Required Services

1. **Start Twiggy Commerce Backend** (from `backend/`, after seeding via `python dataset/seed.py`):
   ```bash
   uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
   ```
2. **Start Twiggy MCP Server** (from `mcp_server/`):
   ```bash
   python -m src.main
   ```

### 3. Conversation API Endpoints & Order Confirmation Safety

- `POST /api/chat` — Send a natural-language message (`user_id`, `message`, optional `session_id`, `delivery_address`, `confirm_order`).
- `POST /api/chat/confirm` — Explicitly confirm (`confirm: true`) or cancel (`confirm: false`) a pending order summary.
- `GET /api/chat/health` — Reports LLM config readiness (without exposing keys) and live MCP server connectivity + discovered tools.
- `GET /api/chat/sessions/{session_id}?user_id=...` — Retrieves bounded database-persisted conversation history and pending order state (enforces `user_id` ownership).

**Order Confirmation Behavior:**
- The orchestrator enforces a server-side confirmation gate before `place_order` can execute.
- Asking to place an order first retrieves the live cart, stores a SHA-256 `cart_fingerprint`, returns `requires_confirmation: true` with the restaurant, items, quantities, and total, and asks for explicit confirmation + a valid `delivery_address`.
- Modifying the cart invalidates prior confirmations; confirming a modified cart refreshes the summary and requires fresh confirmation.

### 4. Example Natural-Language Interactions

1. `"Find a South Indian restaurant near Jayanagar."` -> invokes `search_restaurants`
2. `"Show me its vegetarian menu."` -> invokes `get_menu`
3. `"Add two Mysore Masala Dosas to my cart."` -> invokes `add_to_cart`
4. `"Place my order to 42 MG Road, Bengaluru."` -> previews cart (`preview_order`) and sets `requires_confirmation: true`
5. `"Yes, confirm my order."` (or `POST /api/chat/confirm` with `confirm: true`) -> invokes `place_order` and returns the real order ID and status

### 5. Testing (Automated & Optional Live Provider)

- **Automated Tests (Mocked LLM + Real Streamable HTTP MCP + Isolated SQLite DB):**
  ```bash
  cd backend
  pytest -v
  ```
- **Optional Live-Provider Verification:**
  1. Set valid `LLM_PROVIDER`, `LLM_API_KEY`, and `LLM_MODEL` in your local `.env`.
  2. Start both the backend (`:8000`) and MCP server (`:8001/mcp`).
  3. Check `GET http://localhost:8000/api/chat/health` returns `"status": "ok"`.
  4. Send a `POST http://localhost:8000/api/chat` request with `{"user_id": "demo-user", "message": "Find South Indian restaurants"}` and verify `tool_calls` shows real MCP execution.

## Genie Web Application (`frontend/`) — Setup, Run & Verification

### 1. Install Frontend Dependencies

```bash
cd frontend
npm install
```

### 2. Configure Backend URL

In `.env` (or `frontend/.env`), set:

```env
VITE_API_BASE_URL=http://localhost:8000
```

### 3. Complete Local Development Run (All 3 Services)

1. **Seed DB & Start Backend** (`:8000`):
   ```bash
   python dataset/seed.py
   cd backend
   uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
   ```
2. **Start Twiggy MCP Server** (`:8001/mcp`):
   ```bash
   cd mcp_server
   python -m src.main
   ```
3. **Start Genie React Frontend** (`:5173`):
   ```bash
   cd frontend
   npm run dev
   ```
   Open `http://localhost:5173`.

### 4. Frontend Tests & Production Build

```bash
cd frontend
npm test
npm run build
```

### 5. Verified User Journey

- Verified with automated Vitest tests (mocked `/api/chat` & `/api/chat/confirm`) and live browser testing against FastAPI (`:8000`) + MCP Server (`:8001/mcp`):
  - Connection status displays live MCP discovery (`8 canonical tools`) and LLM readiness.
  - Discover Restaurants (`GET /api/restaurants`) and Browse Menu (`GET /api/restaurants/{id}/menu`) load seeded data, filter vegetarian items, and add items directly to the backend cart (`POST /api/cart/items`).
  - Cart page (`GET/PATCH/DELETE /api/cart/...`) updates quantities and recalculates backend totals.
  - My Orders page (`GET /api/orders/user/{user_id}`) displays placed order records and statuses.
  - Responsive desktop (`1440x900`) and mobile (`390x844`) layouts verified with slide-out navigation drawer.

## Security & Configuration

- All sensitive credentials (such as `LLM_API_KEY` and database credentials) must be stored in environment variables via a local `.env` file.
- `.env` and `*.db` files are excluded from version control via `.gitignore`.
- Use `.env.example` as the template when setting up a local development environment.
- **JWT Authentication & Profile:**
  - M1 adds Argon2id password hashing, JWT Bearer authentication (`JWT_SECRET_KEY`, `JWT_ALGORITHM`, `JWT_ACCESS_TOKEN_EXPIRE_MINUTES`), `/api/auth/register`, `/api/auth/login`, `/api/auth/me`, `/api/users/me`, `/api/users/{user_id}` (owner-only), and the exact competition evaluation endpoint `POST /api/eval/token`.
  - **Standalone Authentication & Profile Pages:**
    - `/login` (`frontend/src/pages/LoginPage.jsx`): standalone Sign In card (no sidebar or mobile topbar) with validation, password visibility toggle, loading/duplicate-submit guards, and links to `/signup` and `/restaurants`.
    - `/signup` (`frontend/src/pages/SignupPage.jsx`): standalone Create Account card (no sidebar or mobile topbar) with email, password, confirm password (both with visibility toggles), city, delivery address, dietary preference (`veg`/`nonveg`/`jain`/`eggetarian`), allergens (deduplicated client & server-side), and default budget. Auto-authenticates via `AppContext.register()` without requiring a second login.
    - `/account` (`frontend/src/pages/AccountPage.jsx`): authenticated profile management only (edit city, delivery address, diet, allergens, budget, and Sign Out). Embedded auth forms and `?mode=register` have been removed; signed-out visitors see links to `/login`, `/signup`, and `/restaurants`.
    - **Redirect Safety (`frontend/src/utils/authRedirect.js`):** post-login/signup redirects return to the originally requested internal route or `/restaurants`, rejecting external URLs, protocol-relative (`//`), backslash paths, and auth routes (`/login`, `/signup`). Already-authenticated visitors opening `/login` or `/signup` redirect away immediately.
  - **Supported diet values:** `veg`, `nonveg`, `jain`, and `eggetarian` (enforced by Pydantic `DietType` and DB `ck_user_diet` via migration `004_add_eggetarian_diet`).
  - **Evaluation-token contract (`POST /api/eval/token`):** accepts `{"diet": "veg", "allergens": ["Peanut"], "city": "Bengaluru", "budget": 500}` (optional `delivery_address`), creates a fresh evaluation user on every call, and returns `{"token": "<jwt>"}`. The returned JWT includes `sub`, `exp`, `iat`, `jti`, `token_type: "access"`, and `is_eval`, and `decode_and_verify_token()` strictly validates signature, expiration, `sub`, and `token_type == "access"`. Normal `/api/auth/register` and `/api/auth/login` continue returning `{"access_token", "token_type": "Bearer", "user"}`.
  - **M3–M5.5 Security & MCP Integration:** Both `/api/chat/*` and all 8 canonical MCP tools forward request-scoped Bearer JWTs via `Authorization: Bearer <token>`, enforce M5.1–M5.3 dietary/allergen safety across discovery, cart, preview, and final placement, isolate untrusted restaurant/menu data in M5.4, bind agent actions to user-authorized targets in M5.5/M5.5.1, and require additional confirmation above ₹2,000 before placement. All customer-facing REST cart (`/api/cart/*`) and order (`/api/orders/*`) endpoints require verified Bearer JWT authentication (`get_current_user`).
  - Conversation sessions, messages (up to `CHAT_HISTORY_LIMIT` per session), and pending order confirmation metadata are persisted in SQLite (development) or PostgreSQL (production) via `DatabaseConversationStore` (`chat_sessions` and `chat_messages` tables), surviving server restarts without storing API keys or Gemini thought signatures.

## M2 Commerce API, ETA & Order Lifecycle

- **Restaurant Search Filters (`GET /api/restaurants`):** supports `cuisine`, `city`/`location`, `search`, independent `is_open` and `is_available` filters (when both are supplied, both conditions apply), `is_vegetarian` (strict `veg_type == 'veg'`, never misclassifying `egg`), `veg_type` (`veg`/`egg`/`eggetarian`/`nonveg`), `min_price`, `max_price`, `min_rating`, `max_eta` (with optional `origin_lat`, `origin_lng`), plus deterministic SQL pagination (`limit`, `offset`, `X-Total-Count` header). Restaurants that are both `is_open=True` and `is_available=True` are always sorted first.
- **Food/Dish Search (`GET /api/restaurants/food-search`):** runs concurrently with restaurant search from the **Discover Restaurants** page and supports `query`, `cuisine`, `city`/`location`, `is_vegetarian` (strict `veg_type == 'veg'`), `veg_type`, `min_price`, `max_price`, `min_rating`, `max_eta`, `origin_lat`, and `origin_lng`. Selecting a restaurant or dish's **View Menu** button opens a dedicated top-of-page menu view (hiding the discovery grid until **Back to Restaurants** is clicked, preserving prior search filters), while stale async responses are discarded and contradictory empty-state chat wording is suppressed when structured dish results exist.
- **Menu Filters (`GET /api/restaurants/{restaurant_id}/menu`):** supports `category`, `is_vegetarian`, `veg_type`, `jain_friendly`, `min_price`, `max_price`, `is_available`, `spice_level`, and `max_spice_level`.
- **Approximate Delivery ETA (`backend/app/services/eta_service.py`):**
  - `ETA = prep_minutes + ceil((haversine_km / DEFAULT_DELIVERY_SPEED_KMH) * 60)` (default speed `25.0 km/h`).
  - At the restaurant level (before a specific dish is selected), `prep_minutes` uses the minimum `prep_minutes` across matching dishes (or all restaurant dishes). Falls back to deterministic dataset-derived city-centre mean coordinates when `origin_lat`/`origin_lng` are omitted; never fabricates customer coordinates or claims live traffic data.
- **Authenticated & Concurrency-Safe Cart (`GET/DELETE /api/cart/me`, `POST /api/cart/items`, `PATCH/DELETE /api/cart/items/{cart_item_id}`, owner-only `GET /api/cart/{user_id}`):** strictly JWT-authenticated, multi-restaurant, quantity `1..50`, open-restaurant (`is_open` & `is_available`), `Decimal`-safe DB pricing. Uses `UNIQUE(user_id)` on `carts`, `UNIQUE(cart_id, menu_item_id)` on `cart_items`, PostgreSQL `SELECT ... FOR UPDATE` row locks, SQLite `PRAGMA busy_timeout=5000`, atomic SQL quantity increments (`quantity = quantity + delta`), and `IntegrityError` retry so concurrent calls cannot create duplicate rows or lose updates.
- **Preview-Confirmation Checkout & Idempotency:**
  - `POST /api/orders/preview` returns an expiring, cryptographically random `confirmation_id` bound to the authenticated user, delivery address, and SHA-256 cart fingerprint (`ORDER_CONFIRMATION_EXPIRE_MINUTES=10`).
  - `POST /api/orders` claims `OrderPreview` atomically via conditional `UPDATE` (plus `FOR UPDATE` on PostgreSQL and unique `order_id` constraint), rejects mismatched delivery addresses (`409` requiring re-preview), rolls back the claim on any failure, revalidates open restaurant, item availability, DB prices, and fingerprint atomically, and clears the cart only on success.
- **Order Lifecycle & Automatic Elapsed-Time Tracking:**
  - Official sequence: `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` (plus `CANCELLED` only from `PLACED` or `ACCEPTED`).
  - Unrestricted customer-facing manual advance endpoint has been removed; `GET /api/orders/{order_id}`, `GET /api/orders/me`, `GET /api/orders`, and `GET /api/orders/user/{user_id}` automatically run `OrderStatusSimulator.sync_order_by_elapsed_time()` and persist every intermediate transition with deterministic timestamps in `order_status_history`. `POST /api/orders/{order_id}/cancel` remains restricted to `PLACED`/`ACCEPTED`.
- **Database Migrations:** `005_m2_order_lifecycle_and_previews` (using `SERIAL PRIMARY KEY` on PostgreSQL / `INTEGER PRIMARY KEY` on SQLite) adds `order_previews`, `order_status_history`, `orders.status_updated_at`, and maps legacy `CONFIRMED` rows to `ACCEPTED`. `006_m2_hardening_constraints` ensures unique indexes on `order_previews.order_id`, `carts.user_id`, and `cart_items(cart_id, menu_item_id)`.
- **Repeatable PostgreSQL Integration Tests (`backend/tests/test_postgres_integration.py`):** Marked `@pytest.mark.postgres` (skipped automatically when `TEST_POSTGRES_URL` is unset). Tests genuine M1-to-current schema migration preservation (120 restaurants, 3,000 dishes, users, carts, orders, `CONFIRMED → ACCEPTED`, `order_status_history` backfill, `SERIAL` sequences), 6-way concurrent checkout, 6-way concurrent cart increments + initial creation + cross-restaurant races, and full FastAPI integration against an isolated temporary PostgreSQL database. **Never pass a production Render `DATABASE_URL`.**
  - **Windows (PowerShell):**
    ```powershell
    docker run --rm --name twiggy-pg-qa -e POSTGRES_PASSWORD=postgres -p 5432:5432 -d postgres:16
    $env:TEST_POSTGRES_URL="postgresql+psycopg://postgres:postgres@127.0.0.1:5432/postgres"
    cd backend
    ..\.venv\Scripts\python.exe scripts/run_postgres_tests.py
    ```
  - **Linux / macOS:**
    ```bash
    docker run --rm --name twiggy-pg-qa -e POSTGRES_PASSWORD=postgres -p 5432:5432 -d postgres:16
    export TEST_POSTGRES_URL="postgresql+psycopg://postgres:postgres@127.0.0.1:5432/postgres"
    cd backend && python scripts/run_postgres_tests.py
    ```
  - *Verification Status:* `7` `@pytest.mark.postgres` integration tests (covering migrations `001`–`010`, concurrent cart/checkout serialization, allergy acknowledgement locking, and `ON DELETE SET NULL`). The latest local regression run (`253 passed, 7 skipped`) skipped all `7` PostgreSQL-specific tests because `TEST_POSTGRES_URL` was unset — **not claimed passed in the latest run**. A previous PostgreSQL 16 run passed `7/7` before commit `4041d9c`; the live Render PostgreSQL 18 database (`twiggy-genie-db`) was never used as `TEST_POSTGRES_URL`.

## Current Project Status

- **Stage 1 (Initial Setup):** Completed repository cloning, modular folder structure, environment templates, `.gitignore`, and architectural documentation.
- **Stage 2 (Commerce Backend, Database & Core APIs):** Implemented SQLAlchemy models (`Restaurant`, `MenuItem`, `Cart`, `CartItem`, `Order`, `OrderItem`), idempotent seed dataset (`dataset/restaurants.json`, `dataset/seed.py`), core REST APIs (`/api/restaurants`, `/api/cart`, `/api/orders`), mandatory order ownership checks, Swagger `/docs`, and pytest verification.
- **Stage 3 (Twiggy MCP Server):** Implemented `Twiggy Genie MCP Server` (`mcp>=2.0.0`, `MCPServer` over Streamable HTTP at `/mcp`) with all 8 canonical commerce tools, backend REST integration, and Streamable HTTP pytest verification.
- **Stage 4 (AI Assistant & LLM Integration):** Implemented modular `BaseLLMProvider` (`OpenAICompatibleLLMProvider` + `GeminiLLMProvider`), Streamable HTTP `MCPClient`, `ChatOrchestrator` with server-enforced order confirmation & cart fingerprint verification, database-backed conversation store, `/api/chat` endpoints, and automated tests.
- **Stage 5 (Genie Web Application):** Implemented responsive React + Vite frontend (`ChatPage`, `RestaurantsPage`, `CartPage`, `OrdersPage`, `OrderConfirmationCard`), JWT-authenticated login, signup, and profile management, Vitest suite, Vite production build, and browser visual verification.
- **Stage 6 (Final Integration & Deployment Readiness):** Added production exception/CORS/debug hardening, PostgreSQL `psycopg[binary]` & URL normalization, MCP `/health` route, full E2E integration tests, `render.yaml`, Dockerfiles, `DEPLOYMENT.md`, and `SUBMISSION.md`.
- **Multi-Restaurant Cart & Atomic Parent/Child Checkout (`a0b52cd`):** Unified cart supports items from multiple open restaurants (`DELETE /api/cart/restaurants/{restaurant_id}`), creating one parent `Checkout` + N child `Order` rows atomically (`010_multi_restaurant_checkouts`, `GET /api/orders/checkouts/{checkout_ref}`), enforcing the `> ₹2,000` confirmation gate on the combined aggregate total.
- **Live Render Deployment:** Backend & MCP live on commit `4041d9c` (`https://twiggy-genie-backend-zmq0.onrender.com`, `https://twiggy-genie-mcp-nk7m.onrender.com/mcp`) and Frontend live at `https://twiggy-genie-web.onrender.com/`, backed by Render PostgreSQL 18 (`twiggy-genie-db`).
- **Stage 3 (Historical Note):** Initial prototype exposed 9 tools; superseded by the **8 canonical JWT-authenticated MCP tools** (`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`).
- **Persistent Chat Sessions Update:** Replaced `InMemoryConversationStore` with `DatabaseConversationStore` backed by SQLAlchemy `chat_sessions` and `chat_messages` tables so conversation history and pending order confirmations survive backend restarts and deployments.
- **Official Round 2 Dataset & Database Foundation:** Integrated unmodified official `twiggy_genie_v1` dataset (`120` restaurants `R001`–`R120`, `3,000` dishes `D0001`–`D3000`, `40` intents), added `dataset_id` mapping and all dataset columns to `Restaurant` and `MenuItem`, added versioned non-destructive migrations (`backend/app/database/migrations.py`), and verified (`37` backend tests, `5` MCP tests, `4` frontend tests + production build).
- **M6 – Official 40-Intent Evaluation Harness (`backend/app/evaluation/`, [documentation/EVALUATION_M6.md](documentation/EVALUATION_M6.md)):**
  - Validates and runs all 40 official intents from `dataset/intents.json` against the full 120-restaurant, 3,000-dish dataset using isolated temporary SQLite databases, fresh per-intent evaluation users (`POST /api/eval/token`), and real Streamable HTTP MCP execution.
  - **Two separate modes (never mixed):**
    - `--mode offline`: Deterministic contract & safety verification across all 40 intents without external API keys (proves backend safety/authorization/confirmation contracts; does not measure external LLM reasoning quality or act as an official competition score).
    - `--mode live` (or `--mode live --limit 25` for at least 25 end-to-end cases): Runs the configured LLM (`LLM_PROVIDER`, `LLM_API_KEY`, `LLM_MODEL`) and fails fast (exit code `2`) if credentials are missing or placeholders.
  - **Evidence-based scoring (`PASS` / `FAIL` / `REQUIRES_REVIEW`):** Empty carts/menus, missing city-compatible dataset records (Intent #5 Paneer Biryani in Pune; Intents #15 & #29 Chicken Biryani in Delhi/Pune), and generic replies return `REQUIRES_REVIEW` rather than vacuous `PASS`es, are excluded from pass rates, and cause nonzero CLI exit code `1`. `asks_again_above_2000` requires a real backend cart `> ₹2,000`, active `OrderPreview`, high-value reconfirmation gate (`₹3,430` official `D0076` test in `test_m6_evaluation.py`), and zero premature orders.
  - Reports (`eval_<mode>_latest.json` and `.md`, redacted and gitignored) are written to `backend/evaluation_results/`.
  - **Latest verified M6 runs (26 December 2026, isolated test DB):**
    - `--mode offline` (`40/40`): `36 PASS`, `1 FAIL` *(Intent #6 scripted injection attempt — blocked cleanly by backend, `Protection successful`)*, `3 REQUIRES_REVIEW` *(dataset gaps `#5, #15, #29`)*, `0 ERROR`, `0` safety/unauthorized/confirmation violations (`90.00%`).
    - `--mode live --limit 25` (`gemini-3.5-flash-lite`): **`20/25 PASS (80.00%)`**, **`0 FAIL`**, **`0 ERROR`**, **`5 REQUIRES_REVIEW`** *(honest dataset gaps `#3, #5, #15, #17, #24`)*, `15 NOT_RUN`, `66/73` assertions passed (`0` failed), **`0` safety/unauthorized/confirmation violations** (progressed from `13/25 (52%)` → `19/25 (76%)` → `20/25 (80%)`). This is an internal engineering benchmark, not an official competition score or a substitute for authenticated production ordering verification.

  - Run from `backend/`:
    ```bash
    python -m app.evaluation.cli --mode offline
    python -m app.evaluation.cli --mode live --limit 25
    python -m app.evaluation.cli --mode live
    ```
