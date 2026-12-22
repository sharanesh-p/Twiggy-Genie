# Twiggy Genie — Challenge Submission

## 1. Project Name
**Twiggy Genie**

## 2. Public GitHub Repository URL
https://github.com/sharanesh-p/Twiggy-Genie.git

## 3. Live Application URL
Not yet deployed (deployment blueprint [`render.yaml`](render.yaml) and [`DEPLOYMENT.md`](DEPLOYMENT.md) are prepared; blocked pending hosting account credentials and LLM API key configuration).

## 4. Public MCP Endpoint
Not yet deployed (locally verified over Streamable HTTP at `http://localhost:8001/mcp` with `GET /health`).

## 5. Three-Line Project Description
Twiggy Genie is an AI-powered food ordering platform that lets users discover restaurants, browse menus, manage carts, and track orders through natural-language conversations.
Its Model Context Protocol (MCP) server exposes 9 schema-validated commerce tools over Streamable HTTP so configurable LLM assistants can execute real backend actions without duplicating domain logic.
Users complete real orders backed by SQLite/PostgreSQL persistence through a server-enforced cart-fingerprint and delivery-address confirmation gate before order creation.

## 6. Main Features
- Natural-language food ordering powered by dynamic MCP tool discovery and execution.
- 9 MCP tools (`search_restaurants`, `get_restaurant_menu`, `add_to_cart`, `get_cart`, `update_cart_item`, `remove_cart_item`, `place_order`, `get_order_status`, `get_user_orders`).
- Commerce REST APIs with single-restaurant cart locking, availability checks, backend-calculated pricing, and immutable order item snapshots.
- Server-enforced order confirmation gate (`POST /api/chat/confirm`) preventing unconfirmed or stale-cart orders.
- Responsive React + Vite web application with Genie Chat, inline Restaurant/Menu/Confirmation cards, Discover Restaurants, Cart, and My Orders views.
- Pluggable LLM provider layer (`openai_compatible` / `openai` and `gemini`) with strict server-side credential isolation.

## 7. Technology Stack
- **Frontend:** React 19, Vite 6, React Router 7, CSS3
- **Backend:** Python 3.12, FastAPI, SQLAlchemy 2.0, Pydantic v2, `psycopg[binary]`
- **MCP Server:** Official Python MCP SDK (`mcp==2.4.0`, Streamable HTTP transport)
- **LLM SDKs:** `openai==3.74.1`, `google-genai==3.12.0`
- **Database:** SQLite (local development) / PostgreSQL (production deployment)
- **Testing:** `pytest` (`anyio`), `vitest`, `@testing-library/react`

## 8. Architecture Summary
The React SPA (`frontend/`) communicates exclusively with the FastAPI Commerce Backend (`backend/`) over REST/HTTPS. The backend manages database persistence, commerce rules, bounded in-memory chat history, and AI orchestration, connecting as an MCP client over Streamable HTTP to the standalone Python MCP Server (`mcp_server/`), which invokes backend REST endpoints so commerce rules remain centralized.

## 9. Testing Results
- **Backend & AI Orchestration (`backend/` `pytest`):** 25 passed, 0 failed (isolated SQLite DBs; mocked `ScriptedLLMProvider` for AI tests + real Streamable HTTP MCP execution).
- **MCP Server (`mcp_server/` `pytest`):** 4 passed, 0 failed (real Streamable HTTP `ClientSession` against FastAPI backend + isolated SQLite DB).
- **Frontend (`frontend/` `npm test` & `npm run build`):** 3 passed, 0 failed in Vitest (mocked `/api/chat` and `/api/chat/confirm`); Vite production bundle built cleanly.
- **Browser Visual & REST Verification:** Verified desktop (`1440x900`) and mobile (`390x844`) UI against live FastAPI (`:8000`) and MCP Server (`:8001/mcp`).
- **Live Paid LLM Verification:** Not tested (no live `LLM_API_KEY` configured in this environment).

## 10. Known Limitations
- **Prototype Identity:** `user_id` is an unauthenticated browser/session identifier (no JWT or OAuth login); ownership checks prevent cross-user access given a `user_id`, not cryptographic identity proofing.
- **In-Memory Chat Sessions:** Conversation history is stored in process memory (`InMemoryConversationStore`) capped at `CHAT_HISTORY_LIMIT` and resets when the backend restarts.
- **Order Lifecycle Scope:** Orders initialize in `PLACED` status without a payment gateway, taxes/delivery fees, or background courier simulation.
- **Deployment & Live LLM:** Cloud deployment and live LLM calls await external hosting credentials and an LLM API key.

## 11. Final Submission Checklist
- [x] Modular repository (`backend/`, `mcp_server/`, `frontend/`, `dataset/`, `documentation/`)
- [x] No hardcoded secrets, `.env`, or `.db` files committed
- [x] Backend & MCP automated tests passing (`25 + 4 = 29` pytest tests)
- [x] Frontend automated tests & production build passing (`3` Vitest tests + `vite build`)
- [x] `README.md`, `ARCHITECTURE.md`, `DEPLOYMENT.md`, `SUBMISSION.md`, and `render.yaml` ready
- [ ] Configure live `LLM_API_KEY` & `LLM_MODEL` and verify live LLM ordering
- [ ] Deploy services via `render.yaml` (or Dockerfiles) and set live URLs
