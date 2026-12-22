"""Top-level API router aggregating all /api domain routes."""

from fastapi import APIRouter

from app.api.routes import cart, orders, restaurants

api_router = APIRouter(prefix="/api")
api_router.include_router(restaurants.router)
api_router.include_router(cart.router)
api_router.include_router(orders.router)
