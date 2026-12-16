import asyncio

from apps.controls.rules.register_event_routes import list_register_event_rules
from integrations.ontology.audit_controls import RegisterEventRule


def test_list_register_event_rules_exposes_approved_ontology_configuration(install_controls):
    install_controls(
        register_event_rules=[
            RegisterEventRule(
                id="NSA-NOSALE-OUTLET",
                name="Outlet No Sale review threshold",
                event_type="no_sale",
                error_code="NOSALE_EXCESS",
                balance_level="Register",
                comparison="GT",
                threshold=7,
                location_traits=("Outlet",),
                start_date="2026-01-01",
                execution_order=20,
                owner="Sales Audit",
            )
        ]
    )

    rules = asyncio.run(list_register_event_rules({"role": "analyst"}))

    assert rules == [
        {
            "id": "NSA-NOSALE-OUTLET",
            "name": "Outlet No Sale review threshold",
            "event_type": "no_sale",
            "error_code": "NOSALE_EXCESS",
            "balance_level": "Register",
            "comparison": "GT",
            "threshold": 7,
            "description": None,
            "location_traits": ["Outlet"],
            "start_date": "2026-01-01",
            "end_date": None,
            "execution_order": 20,
            "owner": "Sales Audit",
            "revision": 1,
            "enabled": True,
            "status": "Active",
            "source": "ontology",
            "ontology_release": 1,
            "ontology_release_version": None,
            "submitted_by": None,
            "submitted_at": None,
            "approved_by": None,
            "approved_at": None,
            "updated_by": None,
            "updated_at": None,
        }
    ]
