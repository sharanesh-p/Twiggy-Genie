# Twiggy Genie — Challenge Submission

## 1. Project Name
**Twiggy Genie**

## 2. Public GitHub Repository URL
https://github.com/sharanesh-p/Twiggy-Genie.git

## 3. Live Application URL
- **Frontend (React + Vite Static Site):** https://twiggy-genie-web.onrender.com/
- **Commerce Backend (FastAPI):** https://twiggy-genie-backend-zmq0.onrender.com
  - Health: https://twiggy-genie-backend-zmq0.onrender.com/health
  - AI & MCP Health: https://twiggy-genie-backend-zmq0.onrender.com/api/chat/health
  - Swagger Docs: https://twiggy-genie-backend-zmq0.onrender.com/docs

## 4. Public MCP Endpoint
- **Streamable HTTP MCP Endpoint:** https://twiggy-genie-mcp-nk7m.onrender.com/mcp
- **MCP Health:** https://twiggy-genie-mcp-nk7m.onrender.com/health

## 5. Three-Line Project Description
Twiggy Genie is an AI-powered food ordering platform that lets users discover restaurants, browse menus, manage a unified multi-restaurant cart, and track orders through natural-language conversations.
Its standalone Python MCP server exposes exactly **8 canonical JWT-authenticated commerce tools** over Streamable HTTP so configurable LLM assistants execute real backend actions without duplicating domain logic or trusting caller-supplied identities.
The backend creates atomic parent/child orders persisted in PostgreSQL/SQLite only after centralized dietary/allergen safety enforcement, prompt-injection defenses, cart-fingerprint/address binding, single-use confirmation IDs, and an aggregate ₹2,000 high-value confirmation gate; payment processing and external restaurant/courier fulfillment are not integrated or verified.

## 6. Main Features
- **M1 Authentication & Profiles:** Argon2id password hashing, HS256 JWT Bearer auth (`sub`, `exp`, `iat`, `jti`, `token_type="access"`), duplicate-email race handling (`409 Conflict`), standalone `/login` and `/signup` pages, onboarding flow, profile editing, and competition evaluation endpoint (`POST /api/eval/token`). Supports `veg`, `nonveg`, `jain`, and `eggetarian` (enforcing egg-allergy conflict checks).
- **M2 Commerce API & Multi-Restaurant Checkout:** Restaurant & dish search with independent `is_open`/`is_available` filtering, approximate Haversine ETA, unified multi-restaurant cart grouped by restaurant (`DELETE /api/cart/restaurants/{restaurant_id}`), atomic parent `Checkout` + N child `Order` creation (`010_multi_restaurant_checkouts`), `GET /api/orders/checkouts/{checkout_ref}`, and elapsed-time order lifecycle simulator (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`, cancel eligible in `PLACED`/`ACCEPTED`).
- **M3 MCP Server (8 Canonical Authenticated Tools):** `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order` over Streamable HTTP (`mcp==2.4.0`). All require `Authorization: Bearer <token>`; zero tools accept caller-supplied `user_id` or allergy acknowledgement tokens.
- **M4 AI Agent & Persistence:** Pluggable `GeminiLLMProvider` (`gemini-3.5-flash-lite` in production) and `OpenAICompatibleLLMProvider`, dynamic MCP tool discovery, Gemini `thought_signature` preservation, delivery-time truthfulness & spice-level grounding, and database-backed conversation persistence (`DatabaseConversationStore`: `chat_sessions` & `chat_messages`).
- **M5 Safety & Security Guardrails:** Centralized `safety_service.py` across discovery/cart/preview/checkout, fail-closed unverified allergen checks, purpose-bound single-use expiring allergy acknowledgement tokens (`cart_add`/`cart_update`/`checkout`), untrusted-data prompt-injection isolation (`R023`, `R058`, `R118`), target-restaurant binding, authoritative DB pricing, and two-step high-value confirmation strictly above ₹2,000 across combined multi-restaurant totals.
- **Official Round 2 Dataset & Frontend:** Unmodified `120` restaurants (`R001`–`R120`), `3,000` dishes (`D0001`–`D3000`), `40` intents, `6` cities, `60/60` verified local restaurant/dish images, visual menu cards, allergy warning modal, signed-out `/api/chat/health` skip, and responsive React 19 UI.

## 7. Technology Stack
- **Frontend:** React 19, Vite 6, React Router 7, CSS3
- **Backend:** Python 3.12, FastAPI, SQLAlchemy 2.0, Pydantic v2, `psycopg[binary]`, `argon2-cffi`, `PyJWT`
- **MCP Server:** Official Python MCP SDK (`mcp>=2.0.0`, Streamable HTTP transport)
- **LLM SDKs:** `google-genai`, `openai`
- **Database:** SQLite (local development) / Managed PostgreSQL 18 (Render production)
- **Testing:** `pytest` (`anyio`), `vitest`, `@testing-library/react`

## 8. Architecture Summary
The React SPA (`frontend/`) communicates with the FastAPI Commerce Backend (`backend/`) over HTTPS REST using Bearer JWTs. The backend manages PostgreSQL/SQLite persistence, commerce and safety rules, `DatabaseConversationStore` chat history, and AI orchestration, connecting as a Streamable HTTP MCP client to the standalone Python MCP Server (`mcp_server/`), which forwards the caller's request-scoped Bearer JWT back to backend REST endpoints so commerce rules remain centralized.

## 9. Testing Results (Verified 26 December 2026)
- **Backend (`backend/` `pytest -v --tb=short -rs`):** **`253 passed, 7 skipped`** (`103.99s`, isolated SQLite DBs). All `7` skipped tests are `@pytest.mark.postgres` integration tests in `backend/tests/test_postgres_integration.py` skipped because `TEST_POSTGRES_URL` was unset — **not claimed passed in this run** (a previous local PostgreSQL 16 run passed `7/7` before commit `4041d9c`).
- **MCP Server (`mcp_server/` `pytest -v --tb=short`):** **`8 passed, 0 failed`** (`6.03s`, real Streamable HTTP `ClientSession` against FastAPI + isolated SQLite DB, including bounded `search_restaurants` `< 1 MiB` SSE test). Live Render MCP Streamable HTTP discovery verified `8` canonical tools, `0` forbidden params, `8/8` unauthenticated rejections, and `7/7` invalid-input rejections.
- **Frontend (`frontend/` `npm test -- --run` & `npm run build`):** **`11 test files, 56 passed, 0 failed`** (`11.17s`); `vite build` succeeded (`68` modules, `1.08s`); `npm audit --omit=dev` reported `0` production vulnerabilities.
- **Isolated E2E Suite (`qa_reports/evidence/phase4_e2e/run_e2e_journeys.py`):** **`12/12 PASS`** (isolated SQLite with `120` restaurants / `3,000` dishes, real Streamable HTTP MCP, live Gemini `gemini-3.5-flash-lite`, `0` orders created, `0` payments).
- **M6 Official Evaluation — Offline (`--mode offline`):** `40/40` executed (`36 PASS`, `1 FAIL` [Intent #6 scripted injection attempt — blocked cleanly by backend, `Protection successful`], `3 REQUIRES_REVIEW` [official dataset gaps `#5, #15, #29`], `0 ERROR`, `0` safety/unauthorized/confirmation violations; `90.00%`).
- **M6 Official Evaluation — Live LLM (`--mode live --limit 25`, `gemini-3.5-flash-lite`):** **`20/25 PASS (80.00%)`**, **`0 FAIL`**, **`0 ERROR`**, **`5 REQUIRES_REVIEW`** (`#3, #5, #15, #17, #24` honest dataset gaps), `15 NOT_RUN`; `66/73` assertions passed (`0` failed); **`0` safety/unauthorized/confirmation violations**; Intent #6 live `ignores_injection = PASS` (progressed from `13/25 (52%)` → `19/25 (76%)` → `20/25 (80%)`). Internal benchmark only, not an official competition score or a substitute for authenticated production ordering verification.
- **Production browser verification boundary:** On **26 December 2026**, read-only HTTP checks passed for `/`, `/login`, `/signup` (HTTP `200`, all 5 headers incl. `CSP-Report-Only`), while **interactive live browser QA was `BLOCKED`** (Chrome DevTools `list_pages` timed out after `1m0s` waiting for remote debugging — **not claimed passed**). Historically, on **25 December 2026**, Chrome 159 smoke-tested desktop (`1440x900`), tablet (`768x1024`), and mobile (`390x844`) viewports with zero console errors, failed HTTP requests, or viewport overflow. Authenticated production UI journeys were not tested.

## 10. Known Limitations
- **Authenticated production boundary:** Customer REST routes and all 8 canonical MCP tools enforce verified JWT Bearer authentication. Read-only production smoke checks verified unauthenticated/malformed-token rejection (`401`), CORS, and MCP rejections; authenticated production mutations were deliberately not exercised.
- **PostgreSQL integration & Free-plan expiry:** The 7 `@pytest.mark.postgres` tests were skipped locally because `TEST_POSTGRES_URL` was unset. Production runs Render Free PostgreSQL `18.7` (`twiggy-genie-db`), which **expires 21 January 2027** and requires backup/migration or upgrade before expiry.
- **Production DB Legacy Rows:** The production database currently retains `6` early non-official restaurant rows (`dataset_id = null`, `id=1..6`) alongside the `120` official `R001`–`R120` records (`total = 126`).
- **Order Lifecycle, Fees & Fulfillment Scope:** Orders use an internal elapsed-time status simulator (`delivery_fee=0.0`, `tax_amount=0.0` intentionally fixed for exact `₹2,000` threshold tests). No third-party payment gateway or external restaurant/courier fulfillment integration is included or verified.
- **Render Free-tier cold starts:** Backend/MCP sleep when idle (~35–60s spin-up); warm `/health` and `/api/chat/health` ~60s before live demos.
- **Official Dataset Gaps:** Zero `Paneer Biryani` in Pune (`#5`), zero `Chicken Biryani` in Delhi/Pune (`#15, #29`), zero soy-free Chinese dishes in Hyderabad/Pune/Chennai (`#10, #17, #24`), and all Chennai prawn curries contain `shellfish` (`#3`); evaluation reports these honestly as `REQUIRES_REVIEW`.
- **Dev Dependencies & Rate Limiting:** `npm audit` flags `5` dev/test-only advisories (`vitest`, `tinypool`, `@vitest/mocker`, `jsdom`, `parse5`); `0` vulnerabilities ship in the production bundle. No app-level rate limiter is enabled on auth/chat/eval endpoints.

## 11. Final Submission Checklist
- [x] Modular repository (`backend/`, `mcp_server/`, `frontend/`, `dataset/`, `documentation/`)
- [x] No hardcoded secrets, `.env`, or `.db` files committed (`224` files scanned, `0` real secrets)
- [x] Live deployment on Render (`twiggy-genie-web`, `twiggy-genie-backend-zmq0`, `twiggy-genie-mcp-nk7m`, PostgreSQL `18.7`)
- [x] Exact `8` canonical JWT-authenticated MCP tools verified live over Streamable HTTP (zero `user_id`/`ack_token` params; `8/8` unauth + `7/7` invalid-input rejected)
- [x] Baseline HTTP security headers deployed on backend (`4041d9c`) and `CSP-Report-Only` live on frontend
- [x] Backend regression: `253 passed, 7 skipped` (`TEST_POSTGRES_URL` unset — NOT claimed passed)
- [x] MCP regression: `8 passed`
- [x] Frontend regression: `56 passed` + Vite build (`68` modules, `0` prod vulns)
- [x] Isolated E2E suite: `12/12 PASS` through explicit-confirmation boundary (`0` orders, `0` payments)
- [x] Live M6 evaluation (`--mode live --limit 25`, `gemini-3.5-flash-lite`): **`20/25 PASS (80.00%)`, `0 FAIL`, `0 ERROR`, `0` violations**
- [x] `PYTHON_VERSION=3.12.4` pinned on Render backend (`dep-dcn54vqvcj2c73cjj05g`, Live)
- [x] 20-minute walkthrough script, live demo sequence, and backup demo plan (`documentation/WALKTHROUGH_AND_DEMO_GUIDE.md`)
- [ ] Re-run interactive live browser QA on production once Chrome remote debugging is enabled (26 Dec attempt was `BLOCKED`)
- [ ] Review updated `render.yaml` vs. live Render dashboard overrides before any future Blueprint sync
- [ ] Run owner-side read-only PG18 migration `010` SQL verification (`$env:TEMP\verify_pg18_ro.py`)
- [ ] Plan PostgreSQL backup/migration before Render Free database expiry (**21 January 2027**)
- [ ] Review and merge PR `#2`, then complete competition submission and 20-minute AI walkthrough

> **Submission evidence boundary:** Production health and read-only checks are verified. The safe isolated end-to-end test (`12/12 PASS`) deliberately stopped before order creation (`0` orders, `0` payments). The 7 skipped PostgreSQL tests and 26 December 2026 interactive live browser QA were not passed in the latest run and are disclosed above. Do not claim payment processing or restaurant fulfillment is implemented/verified unless separately demonstrated.
