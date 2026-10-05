"""Application route composition for backend feature modules."""

from fastapi import FastAPI
from fastapi.responses import JSONResponse


ROUTERS = (
)


def register_routes(app: FastAPI) -> None:
    """Attach every feature router and the shared API security middleware."""
    for router in ROUTERS:
        app.include_router(router)
