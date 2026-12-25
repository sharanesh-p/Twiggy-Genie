# Twiggy Genie — Deployment Guide

## 1. Deployment Architecture Overview

Twiggy Genie is deployed as three independent services backed by a persistent managed PostgreSQL database:

1. **Genie Web Application (`frontend/`)** — Static React + Vite SPA served over HTTPS.
2. **Twiggy Commerce Backend (`backend/`)** — FastAPI REST & AI orchestration service served over HTTPS.
3. **Twiggy MCP Server (`mcp_server/`)** — Official Python MCP SDK (`mcp==2.4.0`) server exposing 8 canonical ordering tools via Streamable HTTP (`/mcp`) over HTTPS.
4. **Managed PostgreSQL Database** — Persistent relational storage for restaurants, menus, carts, and orders.

> **Important Database Rule:** Never deploy SQLite onto an ephemeral container filesystem (such as Render, Railway, Cloud Run, or serverless platforms) without a persistent volume—container restarts will wipe cart and order history. Use managed PostgreSQL (`DATABASE_URL`) in production.

## 2. Hosting Requirements

Container definitions are provided in [`backend/Dockerfile`](backend/Dockerfile) and [`mcp_server/Dockerfile`](mcp_server/Dockerfile). The checked-in `render.yaml` is a legacy Blueprint snapshot and is **not currently authoritative for the live Render services**; its historical hostnames and configuration must be reviewed and corrected before any Blueprint sync. Do not sync it as-is.

Required accounts & credentials before deploying:
- A cloud hosting account (e.g., Render, Railway, or Google Cloud Run) supporting Python web services, static sites, and managed PostgreSQL.
- An LLM provider API key and model name (e.g., OpenAI, Gemini, or any OpenAI-compatible provider).
- GitHub repository access connected to the hosting platform.

## 3. Environment Variables

Configure these variables in your hosting dashboard (never commit `.env` or real keys to Git):

### Backend (`twiggy-genie-backend`)
| Variable | Production Example | Notes |
| :--- | :--- | :--- |
| `APP_ENV` | `production` | Runtime environment label |
| `APP_DEBUG` | `false` | Must stay `false` in production |
| `LOG_LEVEL` | `INFO` | Logging verbosity |
| `DATABASE_URL` | Managed PostgreSQL URL | `postgres://` / `postgresql://` URLs are automatically normalized to `postgresql+psycopg://` |
| `MCP_SERVER_URL` | `https://twiggy-genie-mcp-nk7m.onrender.com/mcp` | Public HTTPS URL of the deployed MCP server |
| `CORS_ORIGINS` | `https://twiggy-genie-web.onrender.com` | Comma-separated allowed HTTPS frontend origins |
| `LLM_PROVIDER` | `openai_compatible` or `gemini` | Active LLM provider implementation |
| `LLM_API_KEY` | *(secret)* | Server-side API key; never exposed to frontend |
| `LLM_MODEL` | `gpt-4o-mini` or `gemini-3.5-flash-lite` | Model identifier for the chosen provider |
| `LLM_BASE_URL` | `https://api.openai.com/v1` | Required for custom OpenAI-compatible endpoints |
| `LLM_TEMPERATURE` | `0.2` | Sampling temperature (`0.0`–`2.0`) |

### MCP Server (`twiggy-genie-mcp`)
| Variable | Production Example | Notes |
| :--- | :--- | :--- |
| `MCP_HOST` | `0.0.0.0` | Listen interface |
| `PORT` / `MCP_PORT` | Injected `$PORT` (or `8001`) | `MCPSettings` reads `PORT` automatically |
| `MCP_PATH` | `/mcp` | Streamable HTTP mount path |
| `BACKEND_BASE_URL` | `https://twiggy-genie-backend-zmq0.onrender.com` | HTTPS URL of the Commerce Backend |

### Frontend (`twiggy-genie-web`)
| Variable | Production Example | Notes |
| :--- | :--- | :--- |
| `VITE_API_BASE_URL` | `https://twiggy-genie-backend-zmq0.onrender.com` | Baked into the Vite production bundle at build time; must use HTTPS |

## 4. Database Setup & Seeding

1. Provision a Managed PostgreSQL database and attach its `DATABASE_URL` to the backend service.
2. Run the idempotent seed script on boot (already configured in `render.yaml` and `backend/Dockerfile`):
   ```bash
   PYTHONPATH=backend python dataset/seed.py
   ```
   Running `seed.py` repeatedly creates missing catalog rows without duplicating existing restaurants or menu items.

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

1. Copy `.env.example` to `.env` and add your local `LLM_API_KEY` and `LLM_MODEL`.
2. Seed local SQLite DB: `python dataset/seed.py`
3. Start Backend: `cd backend && uvicorn app.main:app --reload --host 0.0.0.0 --port 8000`
4. Start MCP Server: `cd mcp_server && python -m src.main`
5. Start Frontend: `cd frontend && npm run dev`

## 7. Health Checks

- **Backend Health:** `GET https://twiggy-genie-backend-zmq0.onrender.com/health` -> `{"status": "ok", ...}`
- **AI & MCP Connectivity:** `GET https://twiggy-genie-backend-zmq0.onrender.com/api/chat/health` -> verifies LLM configuration and live MCP tool discovery (`8` tools) without exposing keys.
- **MCP Server Health:** `GET https://twiggy-genie-mcp-nk7m.onrender.com/health` -> `{"status": "ok", "transport": "streamable-http", ...}`

## 8. Common Deployment Errors

- **`503 LLM_API_KEY is missing or still set to a placeholder`:** Set a real `LLM_API_KEY` and `LLM_MODEL` in the backend service environment variables.
- **CORS blocked in browser:** Ensure `CORS_ORIGINS` on the backend matches the exact `https://` origin of the deployed frontend (no trailing slash).
- **`VITE_API_BASE_URL is not configured` or Mixed Content error:** Set `VITE_API_BASE_URL` to the `https://` backend URL *before* running `npm run build` on the frontend.
- **MCP Server unreachable (`503`):** Verify `MCP_SERVER_URL` on the backend includes `/mcp` and `BACKEND_BASE_URL` on the MCP server points to the backend URL.
- **Data lost on restart:** Ensure `DATABASE_URL` points to Managed PostgreSQL rather than container-local SQLite.

## 9. Deployment Status

- **Live Web Application:** https://twiggy-genie-web.onrender.com
- **Live Backend:** https://twiggy-genie-backend-zmq0.onrender.com
- **Live MCP Streamable HTTP Endpoint:** https://twiggy-genie-mcp-nk7m.onrender.com/mcp
- **Backend deployment verified:** Render deployment `dep-dcn54vqvcj2c73cjj05g`, commit `4041d9c`, status `Live` (25 December 2026).
- **Service verification:** Frontend routes tested returned HTTP 200; backend `/health` and `/api/chat/health` returned HTTP 200; chat health reported Gemini configured, MCP connected, and 8 tools; MCP `/health` returned HTTP 200.
- **Production verification boundary:** Read-only production smoke tests passed. Authenticated production ordering mutations, real payment, and restaurant fulfillment were not executed. The isolated end-to-end suite verified cart and checkout preview through the confirmation boundary without creating an order.
- **Database lifecycle:** The current Render Free PostgreSQL instance is scheduled to expire on **21 January 2027**. Plan migration/backup before expiry; do not assume ongoing persistence beyond that date.
