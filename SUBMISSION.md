# Twiggy Genie — Challenge Submission

## 1. Project Name
**Twiggy Genie**

## 2. Public GitHub Repository URL
https://github.com/sharanesh-p/Twiggy-Genie.git

## 3. Live Application URL
https://twiggy-genie-web.onrender.com

## 4. Public MCP Endpoint
https://twiggy-genie-mcp-nk7m.onrender.com/mcp

## 5. Three-Line Project Description
Twiggy Genie is an AI-powered food ordering platform that lets users discover restaurants, browse menus, manage carts, and track orders through natural-language conversations.
Its Model Context Protocol (MCP) server exposes 8 authenticated, schema-validated commerce tools over Streamable HTTP so configurable LLM assistants can execute real backend actions without duplicating domain logic.
The backend supports order creation only after a server-enforced cart-fingerprint, delivery-address, and explicit-confirmation gate; payment processing and external restaurant/courier fulfillment are not integrated or verified.

## 6. Main Features
- Natural-language food ordering powered by dynamic MCP tool discovery and execution.
- 8 canonical MCP tools (`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`).
- Commerce REST APIs with multi-restaurant cart grouping and atomic parent checkout / child-order creation, availability checks, backend-calculated pricing, and immutable order item snapshots.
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
The React SPA (`frontend/`) communicates exclusively with the FastAPI Commerce Backend (`backend/`) over REST/HTTPS. The backend manages database persistence, commerce rules, database-backed conversation history, and AI orchestration, connecting as an MCP client over Streamable HTTP to the standalone Python MCP Server (`mcp_server/`), which invokes backend REST endpoints so commerce rules remain centralized.

## 9. Testing Results
- **Backend & AI Orchestration (`backend/` `pytest`):** 251 passed, 7 skipped (isolated SQLite DBs; mocked `ScriptedLLMProvider` for AI tests + real Streamable HTTP MCP execution).
- **MCP Server (`mcp_server/` `pytest`):** 8 passed, 0 failed (real Streamable HTTP `ClientSession` against FastAPI backend + isolated SQLite DB).
- **Frontend (`frontend/` `npm test` & `npm run build`):** 56 passed, 0 failed in Vitest (mocked `/api/chat` and `/api/chat/confirm`); Vite production bundle built cleanly.
- **Production browser smoke test:** Chrome 159 checked the deployed frontend at desktop (`1440x900`), tablet (`768x1024`), and mobile (`390x844`) viewports. Five screenshots were captured; public routes returned HTTP 200, protected routes redirected signed-out visitors to `/login`, with zero console errors, failed HTTP requests, or viewport overflow. Authenticated production UI journeys were not tested.
- **Live Gemini evaluation (isolated test database):** 25 official intents were executed with the real Gemini provider and real Streamable HTTP MCP integration: 13 PASS, 1 ERROR, 11 REQUIRES_REVIEW, and 15 NOT_RUN; strict pass rate 52%. This is an engineering evaluation result, not an official competition score. The error was a transient MCP failure; unresolved review cases include known dataset coverage gaps. This run is not a substitute for authenticated production ordering verification.

## 10. Known Limitations
- **Authenticated identity:** Customer REST routes and all 8 canonical MCP tools use verified JWT Bearer authentication. The production read-only smoke audit confirmed unauthenticated and malformed-token probes were rejected; it did not exercise an authenticated production mutation.
- **Conversation persistence:** Conversation state is stored through the database-backed conversation store; verify configured database durability and retention separately.
- **Order Lifecycle Scope:** The application creates and tracks internal order records with simulated status transitions. No third-party payment gateway or external restaurant/courier fulfillment integration is included or verified. Checkout totals/fees are backend-calculated; do not represent them as payment captures or tax invoices.
- **Deployment & Live LLM:** The web application, backend, and MCP service are deployed on Render. Backend chat health reported Gemini configured and MCP connected on 25 December 2026. Production order creation, payment, and restaurant fulfillment were not verified.

## 11. Final Submission Checklist
- [x] Modular repository (`backend/`, `mcp_server/`, `frontend/`, `dataset/`, `documentation/`)
- [x] No hardcoded secrets, `.env`, or `.db` files committed
- [x] Backend regression: 251 passed, 7 PostgreSQL-specific tests skipped because `TEST_POSTGRES_URL` was not set
- [x] MCP regression: 8 passed
- [x] Frontend regression: 56 passed; Vite production build passed
- [x] `README.md`, `ARCHITECTURE.md`, `DEPLOYMENT.md`, and `SUBMISSION.md` refreshed against the production baseline
- [ ] Review and correct legacy `render.yaml` hostnames/configuration before any future Blueprint sync
- [x] Deploy frontend, backend, and MCP services and publish live URLs
- [x] Verify production health endpoints, security headers, MCP tool discovery, and read-only auth rejection
- [x] Verify safe isolated cart/checkout journey through explicit-confirmation boundary
- [ ] Complete competition submission and 20-minute AI walkthrough
- [ ] Plan PostgreSQL backup/migration before Render Free database expiry (21 January 2027)

> **Submission evidence boundary:** Production health and read-only checks are verified. The safe end-to-end test ran against isolated test infrastructure and deliberately stopped before order creation. Do not claim payment processing or restaurant fulfillment is implemented/verified unless separately demonstrated.
