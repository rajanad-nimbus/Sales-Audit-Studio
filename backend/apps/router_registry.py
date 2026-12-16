"""Application route composition for backend feature modules."""

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from integrations.ontology.audit_controls import AuditRulesUnavailable

from apps.admin.routes import router as admin_router
from apps.agents.action_center import router as action_router
from apps.agents.approval_routes import router as approval_policy_router
from apps.agents.case_pack_routes import router as case_pack_router
from apps.agents.judgment_routes import router as judgment_router
from apps.agents.observability_routes import router as observability_router
from apps.agents.prompt_routes import router as prompt_router
from apps.agents.routes import router as agent_router
from apps.assistant.routes import router as assistant_router
from apps.audit.error_routes import router as audit_error_router
from apps.audit.routes import router as audit_router
from apps.cases.routes import router as cases_router
from apps.cash.ach_routes import router as ach_router
from apps.cash.bank_routes import router as bank_store_router
from apps.cash.routes import router as cash_router
from apps.command_center.routes import router as command_center_router
from apps.controls.foundation.routes import router as foundation_router
from apps.controls.foundation.tender_packages import router as tender_package_router
from apps.controls.foundation.tenders import router as tender_router
from apps.controls.rules.packages import router as rule_package_router
from apps.controls.rules.register_event_routes import router as register_event_rules_router
from apps.controls.rules.routes import router as rules_router
from apps.controls.rules.transaction_routes import router as transaction_rules_router
from apps.corrections.routes import router as corrections_router
from apps.development.routes import router as development_router
from apps.diagnostics.routes import router as diagnostics_router
from apps.exports.routes import router as exports_router
from apps.ingest.routes import router as ingest_router
from apps.ingest.rpm_promotions import router as rpm_promotions_router
from apps.ingest.shopify.routes import router as shopify_router
from apps.jobs.routes import router as audit_job_router
from apps.ontology.routes import router as ontology_router
from apps.operations.batch_routes import router as batch_router
from apps.operations.routes import router as operations_router
from apps.reports.routes import router as reports_router
from apps.security.middleware import ontology_authentication
from apps.security.routes import router as security_router
from apps.store_days.closures import closure_router
from apps.store_days.io_log import router as store_day_io_log_router
from apps.store_days.periods import router as period_router
from apps.store_days.routes import router as store_day_router
from apps.store_days.sequence_gap_routes import router as sequence_gap_router
from apps.store_days.tolerance_packages import router as tolerance_package_router
from apps.store_days.total_history import router as total_history_router
from apps.store_days.variance_routes import explanation_router, tolerance_router
from apps.system.routes import router as system_router
from apps.totals.misc_summary import router as misc_totals_router
from apps.totals.routes import router as totals_router
from apps.totals.saimpadj_imports import router as saimpadj_router
from apps.transactions.item_summary import router as item_summary_router
from apps.transactions.register_event_routes import router as register_event_router
from apps.transactions.register_summary import router as register_summary_router
from apps.transactions.routes import router as transactions_router
from apps.transactions.tender_summary import router as tender_summary_router
from apps.vouchers.routes import router as voucher_router
from apps.vouchers.savo_imports import router as voucher_savo_router

ROUTERS = (
    approval_policy_router,
    judgment_router,
    prompt_router,
    observability_router,
    case_pack_router,
    ingest_router,
    rpm_promotions_router,
    action_router,
    batch_router,
    audit_router,
    audit_error_router,
    development_router,
    diagnostics_router,
    exports_router,
    store_day_router,
    audit_job_router,
    store_day_io_log_router,
    sequence_gap_router,
    total_history_router,
    closure_router,
    explanation_router,
    period_router,
    tolerance_package_router,
    tolerance_router,
    foundation_router,
    tender_package_router,
    tender_router,
    cash_router,
    ach_router,
    bank_store_router,
    voucher_router,
    voucher_savo_router,
    reports_router,
    cases_router,
    command_center_router,
    corrections_router,
    transactions_router,
    item_summary_router,
    tender_summary_router,
    register_event_router,
    register_summary_router,
    totals_router,
    saimpadj_router,
    misc_totals_router,
    rule_package_router,
    rules_router,
    register_event_rules_router,
    transaction_rules_router,
    operations_router,
    shopify_router,
    agent_router,
    assistant_router,
    ontology_router,
    security_router,
    admin_router,
    system_router,
)


def register_routes(app: FastAPI) -> None:
    """Attach every feature router and the shared API security middleware."""
    for router in ROUTERS:
        app.include_router(router)
    app.middleware("http")(ontology_authentication)

    @app.exception_handler(AuditRulesUnavailable)
    async def audit_rules_unavailable(_request, exc: AuditRulesUnavailable):
        """Keep the audit closed when approved rules or their required data are unavailable."""
        return JSONResponse(
            status_code=503,
            content={"detail": f"Sales Audit configuration is unavailable: {exc}"},
        )
