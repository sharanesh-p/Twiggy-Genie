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
│   ├── app/              # FastAPI application modules (API, models, schemas, services)
│   └── tests/            # Backend unit and API integration tests
├── mcp_server/
│   ├── src/              # MCP server implementation and tool definitions
│   └── tests/            # MCP tool and transport tests
├── frontend/
│   └── src/              # React.js application source code
├── dataset/              # Restaurant & menu seed data files
├── documentation/        # Detailed specs, API contracts, and challenge notes
├── .env.example          # Environment variable template (no real secrets)
├── .gitignore            # Git ignore rules for Python, Node.js, DBs, and .env files
├── ARCHITECTURE.md       # System architecture and planned data/MCP design
└── README.md             # Project overview and setup guide
```

## Security & Configuration

- All sensitive credentials (such as `LLM_API_KEY` and database credentials) must be stored in environment variables via a local `.env` file.
- `.env` is excluded from version control via `.gitignore`.
- Use `.env.example` as the template when setting up a local development environment.

## Current Project Status

- **Stage 1 (Initial Setup):** Completed repository cloning, modular folder structure, environment templates, `.gitignore`, and architectural documentation.
- Application features are not implemented yet and will be built incrementally in subsequent stages.
