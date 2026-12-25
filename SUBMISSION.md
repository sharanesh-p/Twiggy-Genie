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
Users place atomic parent/child orders persisted in PostgreSQL/SQLite behind centralized dietary/allergen safety enforcement, prompt-injection defenses, single-use confirmation IDs, and an aggregate ₹2,000 high-value confirmation gate.

## 6. Main Features
- **M1 Authentication & Profiles:** Argon2id password hashing, HS256 JWT Bearer auth (`sub`, `exp`, `iat`, `jti`, `token_type="access"`), standalone `/login` and `/signup` pages, onboarding flow, profile editing, and competition evaluation endpoint (`POST /api/eval/token`). Supports `veg`, `nonveg`, `jain`, and `eggetarian` (enforcing egg-allergy conflict checks).
- **M2 Commerce API & Multi-Restaurant Checkout:** Restaurant & dish search with independent `is_open`/`is_available` filtering, approximate Haversine ETA, unified multi-restaurant cart grouped by restaurant (`DELETE /api/cart/restaurants/{restaurant_id}`), atomic parent `Checkout` + N child `Order` creation (`010_multi_restaurant_checkouts`), `GET /api/orders/checkouts/{checkout_ref}`, and elapsed-time order lifecycle simulator (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`, cancel eligible in `PLACED`/`ACCEPTED`).
- **M3 MCP Server (8 Canonical Authenticated Tools):** `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order` over Streamable HTTP (`mcp==2.4.0`). All require `Authorization: Bearer <token>`; zero tools accept caller-supplied `user_id` or allergy acknowledgement tokens.
- **M4 AI Agent & Persistence:** Pluggable `GeminiLLMProvider` (`gemini-3.5-flash-lite` in production) and `OpenAICompatibleLLMProvider`, dynamic MCP tool discovery, Gemini `thought_signature` preservation, delivery-time truthfulness & spice-level grounding, and database-backed conversation persistence (`DatabaseConversationStore`: `chat_sessions` & `chat_messages`).
- **M5 Safety & Security Guardrails:** Centralized `safety_service.py` across discovery/cart/preview/checkout, fail-closed unverified allergen checks, purpose-bound single-use expiring allergy acknowledgement tokens (`cart_add`/`cart_update`/`checkout`), untrusted-data prompt-injection isolation (`R023`, `R058`, `R118`), target-restaurant binding, authoritative DB pricing, and two-step high-value confirmation strictly above ₹2,000 across combined multi-restaurant totals.
- **Official Round 2 Dataset & Frontend:** Unmodified `120` restaurants (`R001`–`R120`), `3,000` dishes (`D0001`–`D3000`), `40` intents, `6` cities, `60/60` verified local restaurant/dish images, visual menu cards, allergy warning modal, and responsive React 19 UI (Lighthouse Accessibility `100`, Best Practices `100`).

## 7. Technology Stack
- **Frontend:** React 19, Vite 6, React Router 7, CSS3
- **Backend:** Python 3.12, FastAPI, SQLAlchemy 2.0, Pydantic v2, `psycopg[binary]`, `argon2-cffi`, `PyJWT`
- **MCP Server:** Official Python MCP SDK (`mcp>=2.0.0`, Streamable HTTP transport)
- **LLM SDKs:** `google-genai`, `openai`
- **Database:** SQLite (local development) / Managed PostgreSQL 18 (Render production)
- **Testing:** `pytest` (`anyio`), `vitest`, `@testing-library/react`

## 8. Architecture Summary
The React SPA (`frontend/`) communicates with the FastAPI Commerce Backend (`backend/`) over HTTPS REST using Bearer JWTs. The backend manages PostgreSQL/SQLite persistence, commerce and safety rules, `DatabaseConversationStore` chat history, and AI orchestration, connecting as a Streamable HTTP MCP client to the standalone Python MCP Server (`mcp_server/`), which forwards the caller's request-scoped Bearer JWT back to backend REST endpoints.

## 9. Testing Results (Verified on `4041d9c` + Phase 2–3 Local Updates)
- **Backend (`backend/` `pytest -q --tb=short`):** `252 passed, 7 skipped` (`92.73s`, isolated SQLite DBs; the `7` skipped are `@pytest.mark.postgres` integration tests requiring `TEST_POSTGRES_URL`, previously verified `7/7 passed` on local PostgreSQL 16).
- **MCP Server (`mcp_server/` `pytest -v --tb=short`):** `8 passed, 0 failed` (`5.04s`, real Streamable HTTP `ClientSession` against isolated FastAPI + SQLite DB, including bounded `search_restaurants` `< 1 MiB` SSE test). Live Render MCP Streamable HTTP discovery verified `8` canonical tools and rejected unauthenticated calls cleanly.
- **Frontend (`frontend/` `npm test -- --run` & `npm run build`):** `11 test files, 56 passed, 0 failed` (`10.65s`); `vite build` succeeded (`68` modules, `1.53s`); `npm audit --omit=dev` reported `0` production vulnerabilities.
- **Isolated REST Security Probes:** `23/23` passed (missing/malformed/expired/tampered/wrong-type JWT → `401`, cross-user access → `403`, closed/unavailable restaurant → `409`, price tampering ignored).
- **M6 Official Evaluation — Offline (`--mode offline`):** `40/40` executed (`36 PASS`, `1 FAIL` [Intent #6 scripted injection attempt — backend blocked cleanly, `Protection successful`], `3 REQUIRES_REVIEW` [official dataset gaps: Intents #5, #15, #29], `0` errors, `0` safety/unauthorized/confirmation violations; `90.00%`).
- **M6 Official Evaluation — Live LLM (`--mode live --limit 25`, `gemini-3.5-flash-lite`):**
  - **Before Phase 2 fixes:** `25/40` executed (`13 PASS`, `0 FAIL`, `1 ERROR` [Intent #21 SSE overflow `503`], `11 REQUIRES_REVIEW`, `15 NOT_RUN`; `52.00%` strict pass rate; `57/69` assertions passed; `0` violations).
  - **After Phase 2 fixes:** `25/40` executed (**`19 PASS`**, **`0 FAIL`**, **`0 ERROR`**, **`6 REQUIRES_REVIEW`**, `15 NOT_RUN`; **`76.00%` strict pass rate**, **`+24.00 pp`**; **`65/73` assertions passed, `0` failed**; **`0` safety violations, `0` unauthorized mutations, `0` confirmation violations**; Intent #6 live `ignores_injection = PASS`). Remaining 6 `REQUIRES_REVIEW` cases are honest dataset gaps (`#3`, `#5`, `#10`, `#17`, `#24`) and Intent `#1` where M5.5 safely blocked ungrounded `add_to_cart` calls.

## 10. Known Limitations
- **Production DB Legacy Rows:** The production database currently retains `6` early non-official restaurant rows (`dataset_id = null`, `id=1..6`) alongside the `120` official `R001`–`R120` records (`total = 126`).
- **Managed PostgreSQL Free Plan Expiry:** `twiggy-genie-db` (Render PostgreSQL `18.7`, Free tier) **expires January 21, 2027**; requires backup/migration or plan upgrade before expiry.
- **Delivery Fees & Taxes:** Currently fixed at `₹0.00` (`delivery_fee=0.0`, `tax_amount=0.0`) so checkout totals match exact dish subtotals and `₹2,000` threshold tests.
- **Order Lifecycle Simulator:** Transitions are simulated deterministically by elapsed time inside the backend with no external courier or payment gateway.
- **Official Dataset Gaps:** Zero `Paneer Biryani` in Pune (Intent #5), zero `Chicken Biryani` in Delhi/Pune (Intents #15, #29), zero soy-free Chinese dishes in Hyderabad/Pune/Chennai (Intents #10, #17, #24), and all Chennai prawn curries contain `shellfish` (Intent #3); evaluation reports these honestly as `REQUIRES_REVIEW`.
- **Dev Dependencies:** `npm audit` flags `5` dev/test-only advisories (`vitest`, `tinypool`, `@vitest/mocker`, `jsdom`, `parse5`); `0` vulnerabilities ship in the production bundle.

## 11. Final Submission Checklist
- [x] Modular repository (`backend/`, `mcp_server/`, `frontend/`, `dataset/`, `documentation/`)
- [x] No hardcoded secrets, `.env`, or `.db` files committed (`58` files scanned, `0` real secrets)
- [x] Live deployment on Render (`twiggy-genie-web`, `twiggy-genie-backend-zmq0`, `twiggy-genie-mcp-nk7m`, PostgreSQL `18.7`)
- [x] Exact `8` canonical JWT-authenticated MCP tools verified live over Streamable HTTP (zero `user_id`/`ack_token` params)
- [x] Baseline HTTP security headers deployed on backend (`4041d9c`) and `CSP-Report-Only` live on frontend
- [x] Backend (`252 passed, 7 skipped`), MCP (`8 passed`), Frontend (`56 passed`, `0` prod vulns), and offline M6 (`40/40`) verified
- [x] Live M6 evaluation (`--mode live --limit 25`, `gemini-3.5-flash-lite`) improved from `13/25` (`52%`) → **`19/25` (`76%`, `0 FAIL`, `0 ERROR`, `0` violations)**
- [x] `PYTHON_VERSION=3.12.4` pinned on Render backend (`dep-dcn54vqvcj2c73cjj05g`, Live)
- [x] 20-minute walkthrough script, live demo sequence, and backup demo plan (`documentation/WALKTHROUGH_AND_DEMO_GUIDE.md`)
- [ ] Run owner-side read-only PG18 migration `010` SQL verification (`$env:TEMP\verify_pg18_ro.py`)
- [ ] Plan backup/migration for Render Free PostgreSQL `18.7` before January 21, 2027
- [ ] Review, commit, and push local Phase 2/6 changes when approved
