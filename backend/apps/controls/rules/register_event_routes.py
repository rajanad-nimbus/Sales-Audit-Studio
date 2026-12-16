"""Register-event count audit rules, read from the approved Ontology Studio release."""

from fastapi import APIRouter, Depends

from apps.controls.rules.ontology_view import controls, register_event_rule_view
from apps.security.authentication import require_role

router = APIRouter(prefix="/api/register-event-audit-rules", tags=["Register event audit rules"])
READERS = ("finance", "it", "analyst", "admin")


@router.get("")
async def list_register_event_rules(_: dict = Depends(require_role(*READERS))):
    current = controls()
    return [
        register_event_rule_view(rule, current.release_id, current.release_version)
        for rule in current.register_event_rules
    ]
