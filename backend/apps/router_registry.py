"""Application route composition for backend feature modules."""

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from integrations.ontology.audit_controls import AuditRulesUnavailable


ROUTERS = (
)


def register_routes(app: FastAPI) -> None:
    """Attach every feature router and the shared API security middleware."""
    for router in ROUTERS:
        app.include_router(router)

    @app.exception_handler(AuditRulesUnavailable)
    async def audit_rules_unavailable(_request, exc: AuditRulesUnavailable):
        """Keep the audit closed when approved rules or their required data are unavailable."""
        return JSONResponse(
            status_code=503,
            content={"detail": f"Sales Audit configuration is unavailable: {exc}"},
        )
