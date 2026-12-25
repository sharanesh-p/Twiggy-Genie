# Twiggy Genie — Deployment Guide

## 1. Deployment Architecture Overview

Twiggy Genie is deployed as three independent services backed by a persistent managed PostgreSQL database on Render (Blueprint `exs-dcl4b2jncjis73ep88jg`, Oregon):

1. **Genie Web Application (`frontend/`)** — Static React 19 + Vite 6 SPA served over HTTPS at https://twiggy-genie-web.onrender.com/.
2. **Twiggy Commerce Backend (`backend/`)** — FastAPI REST & AI orchestration service served over HTTPS at https://twiggy-genie-backend-zmq0.onrender.com.
3. **Twiggy MCP Server (`mcp_server/`)** — Official Python MCP SDK (`mcp>=2.0.0`) server exposing **8 canonical JWT-authenticated ordering tools** via Streamable HTTP (`/mcp`) at https://twiggy-genie-mcp-nk7m.onrender.com/mcp.
4. **Managed PostgreSQL Database (`twiggy-genie-db`)** — PostgreSQL 18 persistent relational storage for users, restaurants, menus, carts, parent checkouts, orders, chat sessions, and allergy acknowledgements.

> **Important Database Rule:** Never deploy SQLite onto an ephemeral container filesystem without a persistent volume—container restarts will wipe user, cart, and order history. Use managed PostgreSQL (`DATABASE_URL`) in production.

## 2. Hosting Requirements

A Render Blueprint is provided in [`render.yaml`](render.yaml), alongside container definitions in [`backend/Dockerfile`](backend/Dockerfile) and [`mcp_server/Dockerfile`](mcp_server/Dockerfile).

> **Note:** Do not blindly run Render Blueprint Sync against the live services without reviewing environment overrides and Render-assigned hostname suffixes (`-zmq0`, `-nk7m`).

## 3. Environment Variables

Configure these variables in your hosting dashboard (never commit `.env` or real keys to Git):

### Backend (`twiggy-genie-backend`)
| Variable | Production Value / Example | Notes |
| :--- | :--- | :--- |
| `PYTHON_VERSION` | `3.12.4` | Pin explicitly to match local tested runtime and MCP service |
| `APP_ENV` | `production` | Enables fail-fast `JWT_SECRET_KEY` check and HSTS |
| `APP_DEBUG` | `false` | Must stay `false` in production |
| `LOG_LEVEL` | `INFO` | Logging verbosity |
| `DATABASE_URL` | Managed PostgreSQL URL *(secret)* | `postgres://` / `postgresql://` normalized to `postgresql+psycopg://` |
| `JWT_SECRET_KEY` | *(secret)* | Required in production; startup fails fast if missing/placeholder |
| `MCP_SERVER_URL` | `https://twiggy-genie-mcp-nk7m.onrender.com/mcp` | Public HTTPS Streamable HTTP URL of the MCP server |
| `MCP_CLIENT_TIMEOUT` | `45.0` | Timeout (seconds) for MCP calls (handles cold starts) |
| `CORS_ORIGINS` | `https://twiggy-genie-web.onrender.com` | Exact HTTPS frontend origin (no trailing slash) |
| `LLM_PROVIDER` | `gemini` | Active LLM provider (`gemini` or `openai_compatible`) |
| `LLM_API_KEY` | *(secret)* | Server-side API key; never exposed to frontend |
| `LLM_MODEL` | `gemini-3.5-flash-lite` | Active production Gemini model |
| `LLM_TEMPERATURE` | `0.2` | Sampling temperature (`0.0`–`2.0`) |
| `LLM_TIMEOUT` | `120.0` | Timeout (seconds) for LLM generation calls |

### MCP Server (`twiggy-genie-mcp`)
| Variable | Production Value / Example | Notes |
| :--- | :--- | :--- |
| `PYTHON_VERSION` | `3.12.4` | Pinned Python runtime |
| `MCP_HOST` | `0.0.0.0` | Listen interface |
| `PORT` / `MCP_PORT` | Injected `$PORT` (or `8001`) | `MCPSettings` reads `PORT` automatically |
| `MCP_PATH` | `/mcp` | Streamable HTTP mount path |
| `BACKEND_BASE_URL` | `https://twiggy-genie-backend-zmq0.onrender.com` | HTTPS URL of the Commerce Backend |
| `MCP_REQUEST_TIMEOUT` | `45.0` | Timeout (seconds) for backend REST calls |
| `LOG_LEVEL` | `INFO` | Logging verbosity |

### Frontend (`twiggy-genie-web`)
| Variable | Production Value / Example | Notes |
| :--- | :--- | :--- |
| `VITE_API_BASE_URL` | `https://twiggy-genie-backend-zmq0.onrender.com` | Baked into Vite bundle at build time; must use HTTPS |

## 4. Database Setup, Migrations & Seeding

1. Provision Managed PostgreSQL and attach its `DATABASE_URL` to the backend service.
2. Backend lifespan runs `resolved_jwt_secret()` (fail-fast in production) and `init_db()`, which executes non-destructive versioned migrations `001`–`010` (including `010_multi_restaurant_checkouts`).
3. The idempotent seed script runs on boot (configured in `render.yaml` and `backend/Dockerfile`):
   ```bash
   PYTHONPATH=backend python dataset/seed.py
   ```

## 5. Service Deployment Commands

- **Backend:**
  - Build: `pip install -r backend/requirements.txt`
  - Start: `PYTHONPATH=backend python dataset/seed.py && cd backend && uvicorn app.main:app --host 0.0.0.0 --port $PORT`
- **MCP Server:**
  - Build: `pip install -r mcp_server/requirements.txt`
  - Start: `cd mcp_server && python -m src.main`
- **Frontend:**
  - Build: `cd frontend && npm ci && npm run build`
  - Publish Directory: `frontend/dist`
  - SPA Rewrite Rule: `/* -> /index.html`

## 6. Local Development Instructions

1. Copy `.env.example` to `.env` and add your local `LLM_API_KEY`, `LLM_MODEL`, and `JWT_SECRET_KEY`.
2. Seed local SQLite DB: `python dataset/seed.py`
3. Start Backend: `cd backend && uvicorn app.main:app --reload --host 0.0.0.0 --port 8000`
4. Start MCP Server: `cd mcp_server && python -m src.main`
5. Start Frontend: `cd frontend && npm run dev`

## 7. Health Checks

- **Backend Health:** `GET https://twiggy-genie-backend-zmq0.onrender.com/health` → `{"status": "ok", ...}`
- **AI & MCP Connectivity:** `GET https://twiggy-genie-backend-zmq0.onrender.com/api/chat/health` → verifies LLM configuration (`gemini-3.5-flash-lite`) and live MCP discovery (`8` canonical tools) without exposing keys.
- **MCP Server Health:** `GET https://twiggy-genie-mcp-nk7m.onrender.com/health` → `{"status": "ok", "service": "Twiggy Genie MCP Server", "transport": "streamable-http", "mcp_path": "/mcp"}`

## 8. Common Deployment Errors

- **`JWT_SECRET_KEY must be configured in production.`:** Set a strong random `JWT_SECRET_KEY` on the backend service.
- **`503 LLM_API_KEY is missing or still set to a placeholder`:** Set a real `LLM_API_KEY` and `LLM_MODEL` in backend env vars.
- **CORS blocked in browser:** Ensure `CORS_ORIGINS` matches the exact `https://` origin of the deployed frontend (no trailing slash).
- **`VITE_API_BASE_URL is not configured` or Mixed Content error:** Set `VITE_API_BASE_URL` *before* running `npm run build`.
- **MCP Server unreachable (`503`) / `TaskGroup` errors:** Verify `MCP_SERVER_URL` includes `/mcp`, `BACKEND_BASE_URL` uses the `-zmq0` backend host, and free-tier services are awake (`45s` timeouts configured).

## 9. Deployment Status (Live)

- **Live Frontend URL:** https://twiggy-genie-web.onrender.com/ (`srv-dcl4cbegekts73cb7u00`)
- **Live Backend URL:** https://twiggy-genie-backend-zmq0.onrender.com (`srv-dcl4ckmgekts73cb8vng`)
- **Live MCP Endpoint:** https://twiggy-genie-mcp-nk7m.onrender.com/mcp (`srv-dcl4cbegekts73cb7tvg`)
- **Database:** `twiggy-genie-db` (`dpg-dcl4cbmgekts73cb7uc0-a`, PostgreSQL 18, Oregon)
