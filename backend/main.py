"""FastAPI application composition root."""

import os

from apps.audit.routes import list_recent_events as list_audit_events
from apps.request_body import RequestBodyLimitMiddleware
from apps.router_registry import register_routes
from apps.system.lifecycle import lifespan
from apps.system.routes import connector_action, list_connectors
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(
    title="Sales Audit Studio API",
    version="1.0.0",
    description="Agentic Financial Exception Management for Retail Commerce",
    lifespan=lifespan,
)

cors_origins_env = os.getenv(
    "CORS_ORIGINS",
    "http://localhost:3000,http://localhost:3001,http://127.0.0.1:3000,http://127.0.0.1:3001",
)
cors_origins = [origin.strip() for origin in cors_origins_env.split(",") if origin.strip()]

register_routes(app)
app.add_middleware(RequestBodyLimitMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=[
        "X-Total-Count",
        "X-Has-More",
        "X-Report-Truncated",
        "X-Input-Records",
        "X-Output-Records",
    ],
)

# Keep legacy handler imports available while implementations live with their features.
__all__ = [
    "connector_action",
    "list_audit_events",
    "list_connectors",
]
