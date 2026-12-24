"""Top-level API router aggregating all /api domain routes."""

from fastapi import APIRouter

from app.api.routes import auth, cart, chat, orders, preferences, restaurants

api_router = APIRouter(prefix="/api")
api_router.include_router(auth.router)
api_router.include_router(preferences.router)
api_router.include_router(restaurants.router)
api_router.include_router(cart.router)
api_router.include_router(orders.router)
api_router.include_router(chat.router)
