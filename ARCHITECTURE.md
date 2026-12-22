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
- Renders the conversational interface where users issue natural-language requests (e.g., *"Find spicy paneer dishes under ₹300 and add 2 to my cart"*).
- Displays structured results returned by the backend (restaurant cards, menu items, live cart totals, and order tracking timelines).
- Communicates only with the Twiggy Commerce Backend over REST; never holds LLM API keys.

### 2.2 Twiggy Commerce Backend (`backend/`)
- **REST API Layer**: Exposes endpoints for restaurants, menus, carts, orders, health checks, and chat sessions.
- **Business Logic & Validation**: Enforces pricing calculations (item totals, taxes, delivery fees), cart state consistency, and valid order state transitions.
- **AI & MCP Orchestration**: Receives user chat messages, invokes the configured LLM with available MCP tool schemas, executes tool calls against the MCP server over Streamable HTTP, and returns grounded responses plus updated state.
- **Persistence Layer**: Uses SQLAlchemy ORM with SQLite for local development and PostgreSQL-compatible types/queries for smooth migration via `DATABASE_URL`.

### 2.3 Twiggy MCP Server (`mcp_server/`)
- Built with the official Python MCP SDK using **Streamable HTTP** transport.
- Exposes atomic, schema-validated tools mapped to Twiggy Commerce Backend operations:
  - **Discovery**: `search_restaurants`, `get_restaurant_menu`
  - **Cart Management**: `get_cart`, `add_to_cart`, `update_cart_item`, `remove_from_cart`, `clear_cart`
  - **Order Lifecycle**: `place_order`, `track_order`, `list_orders`
- Decouples AI tool contracts from core database models so external MCP clients can also interact with Twiggy Genie cleanly.

### 2.4 Dataset (`dataset/`)
- Stores structured seed data (restaurants, cuisines, menu items, dietary tags, pricing, preparation times) loaded during development and testing.

### 2.5 Documentation (`documentation/`)
- Houses supplementary technical documentation such as REST API contracts, MCP tool specifications, and evaluation/demo notes.

## 3. Data Model (SQLite → PostgreSQL)

To ensure portability from SQLite to PostgreSQL:
- Rely on standard SQLAlchemy 2.0 ORM types (`Numeric(10, 2, asdecimal=False)`, `DateTime(timezone=True)`, `SqlEnum(..., native_enum=False)`) and enable `PRAGMA foreign_keys=ON` for SQLite connections.
- Implemented Stage 2 core entities (`backend/app/models/entities.py`):
  - `restaurants`: `id`, `name` (unique), `description`, `cuisine_type`, `location`, `rating`, `delivery_time`, `is_available`
  - `menu_items`: `id`, `restaurant_id` (FK), `name`, `description`, `category`, `price`, `is_vegetarian`, `is_available`
  - `carts`: `id`, `user_id` (unique session/user identifier), `restaurant_id` (nullable FK), `created_at`
  - `cart_items`: `id`, `cart_id` (FK), `menu_item_id` (FK), `quantity` (`> 0`), `unit_price`
  - `orders`: `id`, `user_id`, `restaurant_id` (FK), `total_amount`, `order_status` (`PLACED`, `CONFIRMED`, `PREPARING`, `OUT_FOR_DELIVERY`, `DELIVERED`, `CANCELLED`), `delivery_address`, `created_at`
  - `order_items`: `id`, `order_id` (FK), `menu_item_id` (FK), `item_name` (snapshot), `quantity` (`> 0`), `unit_price` (snapshot)

### Initial Scope & Known Limitations
- **Session-based User Identity:** Stage 2 uses a lightweight `user_id` string (user/session identifier) without JWT/OAuth authentication. Ownership checks verify that `cart_item.cart.user_id` and `order.user_id` match the requesting `user_id`, which assumes trusted client/MCP session IDs until authentication is added if required later.
- **No Tax/Delivery Fee or Payment Gateway Yet:** `total_amount` currently equals the sum of backend-calculated item subtotals (`unit_price * quantity`), and orders start in `PLACED` status without simulated background status progression or payment processing.

## 4. Security & Reliability Design

- **Credential Isolation**: API keys and database URLs are injected solely via environment variables (`.env`, templated by `.env.example`).
- **Input Validation**: Strict Pydantic schemas on backend endpoints and typed parameter schemas on MCP tools.
- **Error Handling**: Structured HTTP error responses and graceful MCP tool error propagation so the assistant never fabricates order or cart state.
