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
│   │   ├── schemas/      # Pydantic request/response schemas
│   │   ├── services/     # Commerce business logic (restaurants, cart, orders)
│   │   └── main.py       # FastAPI application entry point
│   ├── tests/            # Pytest suite using an isolated test database
│   ├── pytest.ini        # Pytest configuration
│   └── requirements.txt  # Backend Python dependencies
├── mcp_server/
│   ├── src/
│   │   ├── backend_client.py # Async REST client for Twiggy Commerce Backend
│   │   ├── config.py         # MCP server environment settings
│   │   ├── main.py           # Streamable HTTP entrypoint
│   │   └── server.py         # MCPServer setup & 9 commerce tools
│   ├── tests/                # Streamable HTTP MCP test suite
│   ├── pytest.ini            # Pytest configuration
│   └── requirements.txt      # MCP server Python dependencies
├── frontend/
│   └── src/              # React.js application source code (upcoming)
├── dataset/
│   ├── restaurants.json  # Sample catalog (6 restaurants, 8-9 menu items each)
│   └── seed.py           # Idempotent database seed script
├── documentation/        # Detailed specs, API contracts, and challenge notes
├── .env.example          # Environment variable template (no real secrets)
├── .gitignore            # Git ignore rules for Python, Node.js, DBs, and .env files
├── ARCHITECTURE.md       # System architecture and data/MCP design
└── README.md             # Project overview and setup guide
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

### 3. Seed the Database

Run the idempotent seed script from the repository root (safe to run multiple times without creating duplicate records):

```bash
python dataset/seed.py
```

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

### 3. Available MCP Tools

| Tool Name | Parameters | Purpose |
| :--- | :--- | :--- |
| `search_restaurants` | `search?`, `cuisine?`, `location?` | Search/list restaurants with IDs, ratings, delivery times, and availability |
| `get_restaurant_menu` | `restaurant_id` | Retrieve restaurant details and full menu items |
| `add_to_cart` | `user_id`, `restaurant_id`, `menu_item_id`, `quantity` | Add an item to the user's cart enforcing availability & single-restaurant rules |
| `get_cart` | `user_id` | View active cart items and backend-calculated totals |
| `update_cart_item` | `user_id`, `cart_item_id`, `quantity` | Update quantity of a cart item owned by `user_id` |
| `remove_cart_item` | `user_id`, `cart_item_id` | Remove an item from `user_id`'s cart |
| `place_order` | `user_id`, `delivery_address` | Place an order from the active cart with item/price snapshots |
| `get_order_status` | `order_id`, `user_id` | Retrieve order details & status (enforces `user_id` ownership) |
| `get_user_orders` | `user_id` | List order history for `user_id` |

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

## Security & Configuration

- All sensitive credentials (such as `LLM_API_KEY` and database credentials) must be stored in environment variables via a local `.env` file.
- `.env` and `*.db` files are excluded from version control via `.gitignore`.
- Use `.env.example` as the template when setting up a local development environment.
- **Prototype Identity Limitation:** `user_id` is currently a lightweight session/user string identifier without JWT or OAuth authentication. Ownership checks prevent accidental cross-user access across carts and orders, but `user_id` itself is caller-supplied and not cryptographically authenticated in this prototype stage.

## Current Project Status

- **Stage 1 (Initial Setup):** Completed repository cloning, modular folder structure, environment templates, `.gitignore`, and architectural documentation.
- **Stage 2 (Commerce Backend, Database & Core APIs):** Implemented SQLAlchemy models (`Restaurant`, `MenuItem`, `Cart`, `CartItem`, `Order`, `OrderItem`), idempotent seed dataset (`dataset/restaurants.json`, `dataset/seed.py`), core REST APIs (`/api/restaurants`, `/api/cart`, `/api/orders`), mandatory order ownership checks, Swagger `/docs`, and pytest verification.
- **Stage 3 (Twiggy MCP Server):** Implemented `Twiggy Genie MCP Server` (`mcp>=2.0.0`, `MCPServer` over Streamable HTTP at `/mcp`) with all 9 commerce tools, backend REST integration, and Streamable HTTP pytest verification.
- **Upcoming Stages:** AI Orchestration (LLM + MCP client) and Genie Web Application (React.js).
