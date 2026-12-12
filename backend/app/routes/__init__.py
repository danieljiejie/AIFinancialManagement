from fastapi import APIRouter

from app.routes.auth import router as auth_router
from app.routes.cashflow import router as cashflow_router
from app.routes.trading import router as trading_router

v1_router = APIRouter(prefix="/v1")
v1_router.include_router(auth_router)
v1_router.include_router(cashflow_router)
v1_router.include_router(trading_router)

__all__ = ["v1_router"]
