"""Screen access: one map, enforced by the API, consistent with every endpoint's own role check."""

from apps.security import access
from apps.security.authentication import ASSIGNABLE_ROLES, role_allowed


def test_sales_audit_access_uses_finance_it_and_sales_auditor_roles():
    assert set(ASSIGNABLE_ROLES) == {"finance", "it", "analyst"}
    assert set(access.ROLE_LABELS[key] for key in ASSIGNABLE_ROLES) == {
        "Finance",
        "IT Admin",
        "Sales Auditor",
    }
    assert "internal_auditor" not in access.ROLES
    assert "internal_auditor" not in ASSIGNABLE_ROLES
    assert access.ROLE_LABELS["admin"] == "Administrator"


def test_every_role_can_always_reach_its_chrome_and_nothing_extra():
    for role in access.ROLES:
        assert (
            access.api_allowed(role, "/api/me")[0]
            and access.api_allowed(role, "/api/batch/status")[0]
        )
    assert [s["key"] for s in access.screens_for("viewer") if s["allowed"]] == [
        "my-preferences",
        "guided-tasks",
        "settings",
        "settings-access",
    ]
    assert {s["key"] for s in access.screens_for("it") if s["allowed"]} >= {
        "settings-retention",
        "settings-integrations",
        "settings-destinations",
    }
    assert "settings-retention" not in {
        s["key"] for s in access.screens_for("finance") if s["allowed"]
    }
    assert all(s["allowed"] for s in access.screens_for("admin"))
    assert "auditor" not in access.ROLES
    assert not any(s["allowed"] for s in access.screens_for("auditor"))
    assert "store_manager" not in access.ROLES and "store_staff" not in access.ROLES
    assert not any(s["allowed"] for s in access.screens_for("store_manager"))
    assert not any(s["allowed"] for s in access.screens_for("store_staff"))


def test_api_is_closed_to_roles_without_the_screen():
    for path in (
        "/api/cases",
        "/api/cases/abc/evidence",
        "/api/audit/page",
        "/api/exports/batches",
        "/api/transactions",
        "/api/store-days",
    ):
        assert not access.api_allowed("viewer", path)[0], path
    assert not access.api_allowed("store_manager", "/api/store-days/S1/2026-10-01")[0]
    assert (
        not access.api_allowed("it", "/api/cases/abc")[0]
        and access.api_allowed("it", "/api/action-center/cases")[0]
    )  # Command Center queues
    assert (
        not access.api_allowed("finance", "/api/ingest/stats")[0]
        and access.api_allowed("finance", "/api/ingest/profiles")[0]
    )
    assert not access.api_allowed("analyst", "/api/exports/batches")[0]
    assert access.api_allowed("admin", "/api/cases")[0]
    assert "Cases" in access.api_allowed("viewer", "/api/cases")[1]


def test_the_longest_prefix_wins_and_unowned_paths_are_left_to_their_endpoint():
    assert access.api_allowed("finance", "/api/exports/destinations")[0]
    assert (
        access.api_allowed("viewer", "/api/seed")[0]
        and access.api_allowed("viewer", "/api/chat")[0]
    )  # unowned: endpoint decides


def test_retired_store_roles_are_not_granted_any_api_permissions():
    for role in ("store_manager", "store_staff"):
        assert not role_allowed(role, ("finance", "it"), "GET", "/api/store-days")
        assert not role_allowed(role, ("finance", "it"), "POST", "/api/cash-controls")


def test_sales_auditor_can_do_audit_work_but_not_finance_close_approval():
    role = "analyst"
    store_days = next(screen for screen in access.SCREENS if screen.key == "store-days")

    assert access.can_open(role, store_days)
    assert role_allowed(role, ("it", "analyst"), "POST", "/api/store-days")
    assert role_allowed(
        role, ("analyst", "finance"), "POST", "/api/transactions/tx-1/comments"
    )
    assert not role_allowed(
        role, ("finance",), "POST", "/api/store-days/S1/2026-10-01/close"
    )


def test_sales_auditors_can_propose_corrections_but_not_review_them():
    assert role_allowed("analyst", ("analyst", "finance", "it"), "POST", "/api/transaction-adjustments")
    assert role_allowed(
        "analyst", ("analyst", "finance", "it"), "POST", "/api/transaction-adjustments/items/search"
    )
    assert not role_allowed("analyst", ("finance",), "POST", "/api/transaction-adjustments/abc/approve")
    assert not role_allowed("analyst", ("finance",), "POST", "/api/transaction-adjustments/abc/reject")


def test_screen_registry_is_well_formed():
    keys = [s.key for s in access.SCREENS]
    assert len(keys) == len(set(keys)) and len({s.path for s in access.SCREENS}) == len(
        access.SCREENS
    )
    assert all(
        set(s.roles) <= set(access.ROLES) - {"admin"} or s.roles == access.EVERYONE
        for s in access.SCREENS
    )


def _all_routes():
    """Every APIRoute, including those inside included routers (newer FastAPI wraps them)."""
    import main

    for route in main.app.routes:
        inner = getattr(route, "original_router", None)
        for r in inner.routes if inner is not None else [route]:
            if hasattr(r, "dependant"):
                yield r


def _endpoint_roles():
    """(method, path) -> roles declared with require_role, read from the real FastAPI routes."""
    out = {}
    for route in _all_routes():
        for dep in route.dependant.dependencies:
            roles = getattr(dep.call, "roles", None)
            if roles:
                for m in route.methods:
                    out[(m, route.path)] = roles
    return out


def test_the_route_walk_actually_sees_the_api():
    declared = _endpoint_roles()
    assert len(declared) > 60  # a walk that finds nothing would pass every check below
    assert declared[("GET", "/api/exports/batches")] == ("finance", "it")
    assert declared[("GET", "/api/exports/destinations")] == ("finance", "it")
    assert declared[("POST", "/api/exports/run")] == ("it",)
    assert ("GET", "/api/transactions") in declared and ("GET", "/api/store-days") in declared
    assert declared[("GET", "/api/ingest/stats")] == ("analyst", "it")


def test_sales_auditors_and_it_open_store_days_and_read_only_roles_do_not():
    roles = _endpoint_roles()[("POST", "/api/store-days")]
    for role in ("admin", "it", "analyst"):
        assert role_allowed(role, roles, "POST", "/api/store-days"), role
    for role in ("finance", "viewer", "store_manager", "store_staff"):
        assert not role_allowed(role, roles, "POST", "/api/store-days"), role


def test_reconciliation_policy_promotion_is_finance_applied_and_it_previewable():
    declared = _endpoint_roles()
    export_path = "/api/reconciliation/policy/package"
    preview_path = f"{export_path}/preview"
    apply_path = f"{export_path}/apply"
    assert role_allowed("it", declared[("GET", export_path)], "GET", export_path)
    assert role_allowed("it", declared[("POST", preview_path)], "POST", preview_path)
    assert role_allowed("finance", declared[("POST", preview_path)], "POST", preview_path)
    assert role_allowed("finance", declared[("POST", apply_path)], "POST", apply_path)
    assert not role_allowed("it", declared[("POST", apply_path)], "POST", apply_path)
    assert not role_allowed("viewer", declared[("POST", apply_path)], "POST", apply_path)


def test_a_screen_never_shows_to_a_role_whose_own_data_calls_would_be_refused():
    """If a role may open a screen, the GET endpoints behind it that carry their own role check must let that role in.
    Otherwise the screen would open and then fail to load."""
    declared = _endpoint_roles()
    problems = []
    # Optional panels that are deliberately narrower than their screen: the page hides or tolerates the 403.
    gated_panels = {
        "/api/vouchers/transactions/{transaction_id}/context",  # voucher evidence on transaction detail
        "/api/vouchers/policy-package",  # policy promotion is IT/admin only
        "/api/system-options/package",
        "/api/action-center/assignees",  # assignment options are available to Sales Auditors
        "/api/cases/{case_id}/shopify-duplicates/candidates",  # optional Finance/Auditor review panel
        "/api/cases/{case_id}/shopify-revisions",  # optional Shopify revision evidence panel
        "/api/periods/readiness",  # Finance-only preview; IT can view periods but cannot close them
    }
    for s in access.SCREENS:
        for (method, path), roles in declared.items():
            if method != "GET" or not any(path == p or path.startswith(p + "/") for p in s.apis):
                continue
            owners = access._owners(path.replace("{", "x").replace("}", "x"))
            if s not in owners or path in gated_panels:
                continue  # a longer prefix belongs to another screen, or the panel is role-gated on purpose
            for role in access.ROLES:
                if access.can_open(role, s) and not role_allowed(role, roles, "GET", path):
                    problems.append(f"{role} may open '{s.label}' but GET {path} requires {roles}")
    assert not problems, "\n".join(problems)


def test_checked_pairs_are_not_empty():
    declared = _endpoint_roles()
    pairs = [
        (s.key, p)
        for s in access.SCREENS
        for (m, p) in declared
        if m == "GET"
        and any(p == x or p.startswith(x + "/") for x in s.all_apis)
        and s in access._owners(p.replace("{", "x").replace("}", "x"))
    ]
    assert len(pairs) > 20, pairs


# ---- the enforcement point itself --------------------------------------------------------------------------------
def _call(monkeypatch, role, path, method="GET"):
    import asyncio
    import json

    from fastapi import HTTPException
    from starlette.requests import Request
    from starlette.responses import PlainTextResponse

    from apps.security import middleware

    async def fake_user(request, authorization=None):
        if role is None:
            raise HTTPException(status_code=401, detail="Sign in")
        return {"user": "t@x", "role": role, "real_role": role}

    monkeypatch.setattr(middleware, "current_user", fake_user)
    request = Request(
        {
            "type": "http",
            "method": method,
            "path": path,
            "headers": [],
            "query_string": b"",
            "scheme": "http",
            "server": ("t", 80),
            "client": ("c", 1),
        }
    )
    reached = []

    async def call_next(_):
        reached.append(True)
        return PlainTextResponse("ok")

    response = asyncio.run(middleware.ontology_authentication(request, call_next))
    return (
        response.status_code,
        bool(reached),
        (json.loads(response.body)["detail"] if response.status_code != 200 else None),
    )


def test_middleware_refuses_signed_in_roles_that_lack_the_screen(monkeypatch):
    status, reached, detail = _call(monkeypatch, "viewer", "/api/cases")
    assert status == 403 and not reached and "Viewer" in detail and "Cases" in detail
    assert _call(monkeypatch, "store_manager", "/api/store-days")[0] == 403
    assert _call(monkeypatch, "it", "/api/cases/abc/evidence")[0] == 403
    assert _call(monkeypatch, "analyst", "/api/exports/destinations")[0] == 403


def test_middleware_lets_the_right_roles_through_and_keeps_auth_rules(monkeypatch):
    for role, path in (
        ("finance", "/api/cases"),
        ("admin", "/api/exports/batches"),
        ("analyst", "/api/store-days"),
        ("it", "/api/connectors"),
        ("viewer", "/api/me"),
        ("viewer", "/api/batch/status"),
        ("analyst", "/api/seed"),
    ):
        status, reached, _ = _call(monkeypatch, role, path)
        assert status == 200 and reached, (role, path)
    assert _call(monkeypatch, None, "/api/cases")[0] == 401  # authentication still comes first
    assert _call(monkeypatch, None, "/api/health")[0] == 200  # health stays public
    assert _call(monkeypatch, None, "/api/ingest/shopify/webhook", "POST")[0] == 200
    assert _call(monkeypatch, None, "/api/ingest/shopify/webhook/extra", "POST")[0] == 401


def test_screens_are_grouped_for_the_menu_in_the_agreed_order():
    groups: dict[str, list[str]] = {}
    for screen in access.SCREENS:
        groups.setdefault(screen.group, []).append(screen.label)

    assert list(groups) == [
        "Your Account",
        "Workspace",
        "Store Day Audit",
        "Cash & Banking",
        "Investigate & Correct",
        "Reports",
        "Data & Integrations",
        "Diagnostics",
        "Configuration",
        "Agents",
    ]
    # Imports (once called Data Pipeline) and Exports sit together; Foundation Data is a Store Day Audit screen.
    assert groups["Data & Integrations"] == ["Imports", "Exports"]
    assert groups["Cash & Banking"] == ["Cash Office", "ACH Maintenance"]
    assert "Data Pipeline" not in {s.label for s in access.SCREENS}
    assert "Foundation Data" in groups["Store Day Audit"]
    assert groups["Diagnostics"] == ["System Health"]
    # Every view of the audit event stream lives on one screen.
    assert "Audit & Activity" in groups["Investigate & Correct"]
    assert not {"Agent Activity", "Audit activity", "Audit integrity", "Data feeds"} & {
        s.label for s in access.SCREENS
    }


def test_diagnostics_are_for_it_finance_and_admin_only():
    for role in ("it", "finance", "admin"):
        keys = {s["key"] for s in access.screens_for(role) if s["allowed"]}
        assert {"diagnostics-health", "audit"} <= keys, role
    for role in ("analyst", "viewer", "store_manager", "store_staff"):
        keys = {s["key"] for s in access.screens_for(role) if s["allowed"]}
        assert not any(key.startswith("diagnostics-") for key in keys), role
        assert not access.api_allowed(role, "/api/diagnostics/health")[0], role


def test_the_imports_screen_keeps_its_api_access_after_the_rename():
    assert access.api_allowed("it", "/api/ingest/profiles")[0]
    assert {s.path for s in access.SCREENS} >= {"/imports", "/exports"}
    assert "/pipeline" not in {s.path for s in access.SCREENS}


def test_retired_store_roles_are_not_authorized_by_shared_route_grants():
    shared = ("finance", "it")
    for role in ("store_manager", "store_staff"):
        assert not role_allowed(role, shared, "GET", "/api/transactions")
        assert not role_allowed(role, shared, "GET", "/api/store-days/S1/2026-10-01")
        assert not role_allowed(role, shared, "POST", "/api/cash-controls")


def test_sales_audit_roles_do_not_get_a_general_ledger_screen():
    screen_roles = {s.key: s.roles for s in access.SCREENS}
    assert "ledger-view" not in screen_roles
    assert "/ledger" not in {screen.path for screen in access.SCREENS}


def test_a_sales_auditor_can_read_the_default_chain_for_a_new_correction():
    path = "/api/system-options/default-chain"
    assert access.api_allowed("analyst", path)[0]
    assert access.api_allowed("it", path)[0]  # Settings still reads and changes it
    assert not access.api_allowed("analyst", "/api/system-options/automatic-store-day-close")[0]
