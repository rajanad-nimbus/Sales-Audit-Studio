"""Walk one store day through the running app over HTTP, on a real PostgreSQL database.

Usage (a disposable database only; it creates data):
    DATABASE_URL=postgresql+asyncpg://user:pass@localhost:5432/db backend/.venv/bin/python scripts/smoke_lifecycle_http.py

It applies the Alembic migrations, starts a stub identity and approved-rule server standing in for Ontology Studio, starts the
real app under uvicorn, and drives import, audit, total, closure, export and acknowledgement as
different roles. Unlike the unit tests it exercises real routing, authentication, role checks, middleware,
serialization and the migrated schema (triggers included).
"""

import json
import os
import asyncio
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))
from integrations.ontology.ontology_integration import RULE_CODES  # noqa: E402

STORE, DAY = "S1", "2026-10-01"
ROLES = {
    "it": "it.operator@example.test",
    "analyst": "sales.auditor@example.test",
    "finance": "finance.lead@example.test",
    "finance2": "finance.approver@example.test",
    "sales_audit_manager": "finance.lead@example.test",
    "viewer": "viewer@example.test",
    "admin": "admin.owner@example.test",
    "newhire": "new.hire@example.test",
    "store_manager": "manager.s1@example.test",
    "store_staff": "staff.s1@example.test",
}
# Stores Ontology Studio would assign to the store roles (everyone else is unscoped).
# What Ontology Studio itself calls each person: only its coarse roles exist there.
STUDIO_ROLE = {"newhire": "viewer", "admin": "admin"}
ASSIGNED = {"store_manager": ["S1"], "store_staff": ["S1"]}


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Identity(BaseHTTPRequestHandler):
    """Stands in for Ontology Studio: the bearer token names the person."""

    def do_GET(self):  # noqa: N802
        token = (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
        if self.path.startswith("/integration/"):
            if token != "smoke-test-key":
                self.send_response(401)
                self.end_headers()
                return
            rules = []
            if self.path.split("?", 1)[0].endswith("/business-rules"):
                rules = [{"ruleCode": code} for code in sorted(RULE_CODES)]
                rules += [
                    {
                        "ruleType": "audit_control",
                        "ruleCode": f"SMOKE-{name}",
                        "name": name,
                        "config": {"family": "policy_limit", "limit": name, "amount": amount},
                    }
                    for name, amount in (
                        ("autonomy_limit", "1000"),
                        ("timing_autonomy_limit", "250"),
                    )
                ]
            body = json.dumps(
                {
                    "ontology": {
                        "workspaceId": 1,
                        "releaseId": 1,
                        "approved": True,
                        "version": "smoke",
                        "contentHash": "smoke",
                        "releaseHash": "smoke",
                    },
                    "data": rules,
                    "pagination": {"nextCursor": None},
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return
        if token not in ROLES:
            self.send_response(401)
            self.end_headers()
            return
        role = STUDIO_ROLE.get(token) or ("finance" if token.startswith("finance") else token)
        user = {"id": token, "email": ROLES[token], "role": role}
        if token in ASSIGNED:
            user["stores"] = ASSIGNED[token]
        body = json.dumps({"user": user}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def sale(record_id: str, amount: str) -> dict:
    return {
        "source_record_id": record_id,
        "record_type": "Sale",
        "event_time": f"{DAY}T10:00:00Z",
        "store_id": STORE,
        "register_id": "R1",
        "tender_type": "Cash",
        "amount": amount,
        "currency": "USD",
        "lines": [
            {
                "item_code": "SKU-1",
                "description": "Shirt",
                "quantity": "1",
                "unit_price": amount,
                "gross_amount": amount,
                "tax_rate": "0",
                "tax_amount": "0",
            }
        ],
        "tenders": [{"tender_type": "Cash", "client_tender_code": "CASH", "amount": amount}],
    }


def cash_total_log() -> str:
    """Build a one-event synthetic RTLOG from the checked-in v14 fixture."""
    lines = (ROOT / "fixtures" / "rtlog" / "RTLOG_9753_20261119.DAT").read_text().splitlines()
    head = lines[0].replace("20261119", DAY.replace("-", "")).replace("9753      ", "S1        ")
    total = (
        lines[5]
        .replace("THEAD0000000006", "THEAD0000000002")
        .replace("20261119", DAY.replace("-", ""))
        .replace("P00000000000000200000", "P00000000000000300000")
    )
    tail = lines[6].replace("TTAIL0000000007", "TTAIL0000000003")
    return "\n".join((head, total, tail, "FTAIL00000000040000000002"))


def main() -> int:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url or "postgresql" not in database_url:
        print("Set DATABASE_URL to a disposable PostgreSQL database.", file=sys.stderr)
        return 2
    identity_port, app_port = free_port(), free_port()
    identity = HTTPServer(("127.0.0.1", identity_port), Identity)
    threading.Thread(target=identity.serve_forever, daemon=True).start()
    export_dir = tempfile.mkdtemp(prefix="zetsa-smoke-exports-")
    env = {
        **os.environ,
        "DATABASE_URL": database_url,
        "NIMBUS_ONTOLOGY_AUTH_URL": f"http://127.0.0.1:{identity_port}/me",
        "NIMBUS_ONTOLOGY_ROLE_MAP": (
            "admin:admin,owner:admin,finance:finance,it:it,analyst:analyst,"
            "sales_audit_manager:sales_audit_manager,auditor:auditor,"
            "store_manager:store_manager,store_staff:store_staff"
        ),
        "NIMBUS_ONTOLOGY_API_URL": f"http://127.0.0.1:{identity_port}/integration",
        "NIMBUS_ONTOLOGY_API_KEY": "smoke-test-key",
        "NIMBUS_EXPORT_DIR": export_dir,
    }
    venv_python = BACKEND / ".venv" / "bin" / "python"
    python = str(venv_python if venv_python.is_file() else Path(sys.executable))
    subprocess.run([python, "-m", "alembic", "upgrade", "head"], cwd=BACKEND, env=env, check=True)
    server = subprocess.Popen(
        [python, "-m", "uvicorn", "main:app", "--port", str(app_port), "--log-level", "warning"],
        cwd=BACKEND,
        env=env,
    )
    base = f"http://127.0.0.1:{app_port}"
    failures: list[str] = []

    def check(label: str, condition: bool, detail: object = "") -> None:
        print(("PASS " if condition else "FAIL ") + label + ("" if condition else f"  -> {detail}"))
        if not condition:
            failures.append(label)

    try:
        for _ in range(60):
            try:
                if httpx.get(f"{base}/api/health", timeout=2).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(1)
        else:
            print("The app did not start.", file=sys.stderr)
            return 1

        def call(role, method, path, **kwargs):
            headers = {"Authorization": f"Bearer {role}"} if role else {}
            return httpx.request(method, base + path, headers=headers, timeout=30, **kwargs)

        check("health is public", call(None, "GET", "/api/health").status_code == 200)
        check("no token is refused", call(None, "GET", "/api/me").status_code == 401)
        check("bad token is refused", call("nobody", "GET", "/api/me").status_code == 401)
        me = call("it", "GET", "/api/me")
        check(
            "identity maps to the IT role",
            me.status_code == 200 and me.json()["role"] == "it",
            me.text,
        )

        # The handover with Ontology Studio: Studio says who someone is; Nimbus gives them a business role.
        hire = call("newhire", "GET", "/api/me")
        check(
            "a new hire is a plain viewer at first",
            hire.status_code == 200
            and hire.json()["role"] == "viewer"
            and hire.json()["role_source"] == "identity",
            hire.text,
        )
        check(
            "and cannot open store days",
            call("newhire", "GET", "/api/store-days").status_code == 403,
        )
        assign = {
            "assignment_identifier": "newhire",
            "role": "finance",
            "reason": "Covers the finance desk",
        }
        check(
            "only an administrator can assign roles",
            call("it", "PUT", "/api/access/role-assignments", json=assign).status_code == 403,
        )
        check(
            "a role must carry a real reason",
            call(
                "admin", "PUT", "/api/access/role-assignments", json={**assign, "reason": "short"}
            ).status_code
            == 422,
        )
        check(
            "administrator cannot be assigned as a role",
            call(
                "admin", "PUT", "/api/access/role-assignments", json={**assign, "role": "admin"}
            ).status_code
            == 422,
        )
        ghost = call(
            "admin",
            "PUT",
            "/api/access/role-assignments",
            json={**assign, "assignment_identifier": "never-signed-in"},
        )
        check(
            "someone who never signed in cannot be assigned", ghost.status_code == 422, ghost.text
        )
        listed = call("admin", "GET", "/api/access/role-assignments", params={"q": "hire"})
        names = (
            [row["assignment_identifier"] for row in listed.json().get("items", [])]
            if listed.status_code == 200
            else []
        )
        check(
            "the new hire appears in the directory after signing in",
            names == ["newhire"],
            listed.text[:200],
        )
        granted = call("admin", "PUT", "/api/access/role-assignments", json=assign)
        check(
            "an administrator assigns the Finance role",
            granted.status_code == 200 and granted.json()["assigned_role"] == "finance",
            granted.text,
        )
        acting = call("newhire", "GET", "/api/me").json()
        check(
            "the new hire now acts as Finance, assigned here",
            (acting["role"], acting["role_source"], acting["real_role"])
            == ("finance", "assignment", "viewer"),
            acting,
        )
        check(
            "and can open store days", call("newhire", "GET", "/api/store-days").status_code == 200
        )
        check(
            "an administrator is never reassigned",
            call("admin", "GET", "/api/me").json()["role_source"] == "identity",
        )
        removed = call(
            "admin",
            "DELETE",
            "/api/access/role-assignments/newhire",
            params={"reason": "Moved to another team"},
        )
        check("removing the assignment succeeds", removed.status_code == 200, removed.text)
        check(
            "and the new hire is a viewer again",
            call("newhire", "GET", "/api/store-days").status_code == 403,
        )

        option = call(
            "it", "PUT", "/api/system-options/audit-after-import", json={"enabled": False}
        )
        check(
            "automatic audit disabled for manual lifecycle", option.status_code == 200, option.text
        )
        close_option = call(
            "it", "PUT", "/api/system-options/automatic-store-day-close", json={"enabled": False}
        )
        check(
            "automatic closure disabled for manual lifecycle",
            close_option.status_code == 200,
            close_option.text,
        )
        async def seed_stores():
            from database import async_session
            from apps.controls.foundation.models import FoundationReference

            async with async_session() as db:
                db.add_all(
                    FoundationReference(
                        id=f"smoke-store-{code}",
                        category="Store",
                        code=code,
                        name=f"Store {code}",
                        active=True,
                        attributes={},
                    )
                    for code in (STORE, "S2")
                )
                await db.commit()
            from database import engine

            await engine.dispose()

        asyncio.run(seed_stores())
        analyst_identity = call("analyst", "GET", "/api/me")
        check(
            "analyst identity is registered",
            analyst_identity.status_code == 200,
            analyst_identity.text,
        )
        # Seed persisted audit errors to exercise the override routes as real HTTP requests.
        async def seed_override_scenarios():
            from database import async_session
            from apps.cases.models import Case
            from apps.cases.models import Exception as ExceptionRow
            from apps.store_days.models import StoreDay
            from apps.totals.models import SalesAuditErrorDefinition

            definitions = [
                ("SMOKE_STORE", "Store"),
                ("SMOKE_HQ", "HQ"),
                ("SMOKE_BOTH", "Both"),
                ("SMOKE_SCOPE", "Store"),
            ]
            cases = [
                ("SMOKE-CASE-STORE", "Smoke store authority", STORE, "2026-10-02", "SMOKE_STORE"),
                ("SMOKE-CASE-HQ", "Smoke HQ authority", STORE, "2026-10-03", "SMOKE_HQ"),
                ("SMOKE-CASE-BOTH-STORE", "Smoke Both store", STORE, "2026-10-04", "SMOKE_BOTH"),
                ("SMOKE-CASE-BOTH-HQ", "Smoke Both HQ", STORE, "2026-10-05", "SMOKE_BOTH"),
                ("SMOKE-CASE-SCOPE", "Smoke store scope", "S2", "2026-10-06", "SMOKE_SCOPE"),
            ]
            async with async_session() as db:
                db.add_all(
                    SalesAuditErrorDefinition(
                        code=code,
                        description=f"{code} HTTP scenario",
                        short_description=f"{code} HTTP scenario",
                        recommended_solution="Review the source evidence.",
                        override_authority=authority,
                    )
                    for code, authority in definitions
                )
                for index, (case_number, case_type, store, business_date, code) in enumerate(
                    cases
                ):
                    case_id = f"smoke-override-case-{index}"
                    error_id = f"smoke-override-error-{index}"
                    db.add(
                        StoreDay(
                            id=f"smoke-override-day-{index}",
                            store_id=store,
                            business_date=business_date,
                            status="Open",
                            audit_version=1,
                            totals_stale=False,
                        )
                    )
                    db.add(
                        Case(
                            id=case_id,
                            case_number=case_number,
                            case_type=case_type,
                            business_date=business_date,
                            store_id=store,
                            currency="USD",
                        )
                    )
                    db.add(
                        ExceptionRow(
                            id=error_id,
                            case_id=case_id,
                            exception_type=code,
                            exception_family="Smoke",
                            source_system="POS",
                            detection_origin="smoke test",
                            detection_rule_id="SMOKE-OVERRIDE",
                            exception_amount="1.00",
                            estimated_exposure="1.00",
                            severity="Medium",
                            confidence="High",
                            close_impact="Yes",
                            status="Open",
                        )
                    )
                await db.commit()

        asyncio.run(seed_override_scenarios())

        def day_matches_status(business_date: str, audit_status: str) -> bool:
            rows = call(
                "finance",
                "GET",
                "/api/store-days",
                params={
                    "store_id": STORE,
                    "date_from": business_date,
                    "date_to": business_date,
                    "audit_status": audit_status,
                },
            )
            return (
                rows.status_code == 200
                and len(rows.json()) == 1
                and rows.json()[0]["business_date"] == business_date
            )

        def override(code, index):
            return f"/api/audit-errors/{code}/exceptions/smoke-override-error-{index}/override"

        check(
            "Store authority appears in the Store Errors Pending queue",
            day_matches_status("2026-10-02", "Store Errors Pending"),
        )
        for who in ("it", "finance"):
            check(
                f"{who} cannot request an override",
                call(who, "POST", override("SMOKE_STORE", 0), json={"reason": "Not a Sales Auditor."}).status_code
                == 403,
            )
        for code, index in (("SMOKE_STORE", 0), ("SMOKE_HQ", 1), ("SMOKE_BOTH", 2), ("SMOKE_BOTH", 3)):
            requested = call(
                "analyst", "POST", override(code, index), json={"reason": "Evidence supports the override."}
            )
            check(f"Sales Auditor requests a {code} override", requested.status_code == 200, requested.text)
        check(
            "pending Store override moves to HQ Errors Pending",
            day_matches_status("2026-10-02", "HQ Errors Pending"),
        )
        check(
            "pending status summary counts the HQ queue",
            call(
                "finance",
                "GET",
                "/api/store-days/summary",
                params={
                    "store_id": STORE,
                    "date_from": "2026-10-02",
                    "date_to": "2026-10-02",
                    "audit_status": "HQ Errors Pending",
                },
            ).json()["total"] == 1,
        )
        check(
            "a Sales Auditor cannot approve their own request",
            call("analyst", "POST", override("SMOKE_HQ", 1) + "/approve").status_code == 403,
        )
        approval = call("finance2", "POST", override("SMOKE_HQ", 1) + "/approve")
        check(
            "Finance approves the HQ override",
            approval.status_code == 200 and approval.json()["status"] == "Overridden",
            approval.text,
        )
        check(
            "an approved override cannot be requested again",
            call("analyst", "POST", override("SMOKE_HQ", 1), json={"reason": "Requesting the same override again."}).status_code == 409,
        )

        destination = call(
            "it", "POST", "/api/exports/destinations", json={"name": "ERP / GL", "kind": "file"}
        )
        check(
            "IT creates a file destination", destination.status_code in (200, 201), destination.text
        )
        destination_id = destination.json().get("id")

        check(
            "a viewer cannot import",
            call(
                "viewer",
                "POST",
                "/api/ingest",
                json={"source_system": "POS", "delivery_id": "x", "records": []},
            ).status_code
            == 403,
        )
        for source, delivery, records in (
            ("POS", "pos-1", [sale("t1", "10.00"), sale("t2", "20.00")]),
            (
                "POSControl",
                "control-1",
                [
                    {
                        "source_record_id": "control",
                        "store_id": STORE,
                        "business_date": DAY,
                        "declared_count": 2,
                        "declared_total": "30.00",
                    }
                ],
            ),
            (
                "ERP",
                "gl-1",
                [
                    {
                        "source_record_id": "gl-posting",
                        "record_type": "Posting",
                        "event_time": f"{DAY}T23:00:00Z",
                        "store_id": STORE,
                        "amount": "30.00",
                        "currency": "USD",
                    }
                ],
            ),
        ):
            response = call(
                "it",
                "POST",
                "/api/ingest",
                json={"source_system": source, "delivery_id": delivery, "records": records},
            )
            check(f"IT imports {source}", response.status_code == 200, response.text)
        rerun = call(
            "it",
            "POST",
            "/api/ingest",
            json={
                "source_system": "POS",
                "delivery_id": "pos-1",
                "records": [sale("t1", "10.00"), sale("t2", "20.00")],
            },
        )
        check(
            "a repeated delivery adds nothing",
            rerun.status_code == 200 and rerun.json().get("canonical_created", 0) == 0,
            rerun.text,
        )

        totals_file = call(
            "it",
            "POST",
            "/api/ingest/pos-log",
            json={
                "format": "rtlog",
                "delivery_id": "cash-total",
                "currency": "USD",
                "content": cash_total_log(),
            },
        )
        check(
            "IT imports the synthetic CASHP declaration",
            totals_file.status_code == 200
            and totals_file.json().get("register_events", {}).get("created") == 1,
            totals_file.text,
        )
        reconcile = call("it", "POST", "/api/reconcile", params={"business_date": DAY})
        check("reconciliation runs", reconcile.status_code == 200, reconcile.text)
        opened = call(
            "it", "POST", "/api/store-days", json={"store_id": STORE, "business_date": DAY}
        )
        path = f"/api/store-days/{STORE}/{DAY}"
        existing = call("it", "GET", path)
        check(
            "store day is open for audit",
            existing.status_code == 200 and existing.json()["store_day"]["status"] != "Closed",
            opened.text,
        )
        # Exercise governed activation with a card total that is zero for this cash-only fixture.
        # The installed ReSA cash definitions and the synthetic CASHP event balance separately.
        created = call(
            "finance",
            "POST",
            "/api/total-definitions",
            json={
                "name": "Card Accounted For (smoke)",
                "category": "Over/Short",
                "over_short_group": "Accounted For",
                "over_short_operator": "+",
                "source_system": "POS",
                "transaction_types": ["Sale", "Return"],
                "tender_type": "Card",
            },
        )
        check(
            "Finance drafts an Accounted For total", created.status_code in (200, 201), created.text
        )
        definition_id = created.json().get("id")
        impact = call("finance", "POST", f"/api/total-definitions/{definition_id}/impact")
        check("its impact is previewed", impact.status_code == 200, impact.text)
        activation = {"impact_fingerprint": impact.json().get("fingerprint")}
        submitted = call(
            "finance", "POST", f"/api/total-definitions/{definition_id}/submit", json=activation
        )
        check("it is submitted for approval", submitted.status_code == 200, submitted.text)
        self_approval = call(
            "finance", "POST", f"/api/total-definitions/{definition_id}/activate", json=activation
        )
        check(
            "its author cannot approve it",
            self_approval.status_code in (403, 409),
            self_approval.text,
        )
        approved = call(
            "finance2", "POST", f"/api/total-definitions/{definition_id}/activate", json=activation
        )
        check("a second Finance user activates it", approved.status_code == 200, approved.text)

        # The cash office counts the till and banks the cash; the standard Over/Short total needs it.
        declared = call(
            "finance",
            "POST",
            "/api/cash-controls",
            json={
                "store_id": STORE,
                "business_date": DAY,
                "register_id": "R1",
                "tender_type": "Cash",
                "declared_cash": "30.00",
            },
        )
        check(
            "the cash office declares the till", declared.status_code in (200, 201), declared.text
        )
        deposit = call(
            "finance",
            "POST",
            "/api/cash-controls/deposits",
            json={
                "store_id": STORE,
                "business_date": DAY,
                "deposit_reference": "DEP-1",
                "deposited_amount": "30.00",
            },
        )
        check("the bank deposit is recorded", deposit.status_code in (200, 201), deposit.text)
        check(
            "an analyst cannot re-total",
            call("viewer", "POST", f"{path}/retotal").status_code == 403,
        )
        retotal = call("finance", "POST", f"{path}/retotal", json={"reason": "Smoke test totals"})
        check("Finance re-totals", retotal.status_code == 200, retotal.text)

        detail = call("finance", "GET", path).json()
        readiness = detail["readiness"]
        check(
            "audit is clean but not yet audited before reconciliation",
            readiness["audit"]["state"] == "Clean" and not readiness["audit"]["audited"],
            readiness["audit"],
        )
        filtered_days = call(
            "finance",
            "GET",
            "/api/store-days",
            params={
                "store_id": STORE,
                "date_from": DAY,
                "date_to": DAY,
                "audit_status": "Totaled",
            },
        )
        check(
            "derived audit-status filter returns the totaled day",
            filtered_days.status_code == 200
            and len(filtered_days.json()) == 1
            and filtered_days.json()[0]["store_id"] == STORE,
            filtered_days.text,
        )
        filtered_summary = call(
            "finance",
            "GET",
            "/api/store-days/summary",
            params={
                "store_id": STORE,
                "date_from": DAY,
                "date_to": DAY,
                "audit_status": "Totaled",
            },
        )
        check(
            "filtered readiness summary counts the same day",
            filtered_summary.status_code == 200 and filtered_summary.json()["total"] == 1,
            filtered_summary.text,
        )

        requested = call(
            "it", "POST", f"{path}/closure-requests", json={"evidence_basis": "Totals reviewed"}
        )
        check("IT requests closure", requested.status_code in (200, 201), requested.text)
        same = call("it", "POST", f"{path}/close")
        check("the requester cannot approve their own closure", same.status_code in (401, 403), same.text)
        closed = call("finance2", "POST", f"{path}/close")
        check(
            "a second Finance user closes the day",
            closed.status_code == 200 and closed.json()["status"] == "Closed",
            closed.text,
        )
        check(
            "nothing is exported before the day is audited",
            call("it", "POST", "/api/exports/run", json={"destination_id": destination_id, "dataset": "audited_totals"})
            .json()
            .get("count")
            == 0,
        )
        post_close = call("it", "POST", "/api/reconcile", params={"business_date": DAY})
        check("reconciliation runs after close", post_close.status_code == 200, post_close.text)
        readiness = call("finance", "GET", path).json()["readiness"]
        check("ingest is complete", readiness["ingest"]["state"] == "Complete", readiness["ingest"])
        check(
            "the day is Audited with no sign-off step",
            readiness["audit"]["audited"] and readiness["audit"]["resa_status"] == "Audited",
            readiness["audit"],
        )

        for dataset in ("audited_totals", "audited_transactions"):
            run = call(
                "it",
                "POST",
                "/api/exports/run",
                json={"destination_id": destination_id, "dataset": dataset},
            )
            check(
                f"IT exports {dataset}",
                run.status_code == 200 and run.json().get("status") in ("Sent", "Acknowledged"),
                run.text,
            )
        batches = call("it", "GET", "/api/exports/batches")
        rows = (
            batches.json() if isinstance(batches.json(), list) else batches.json().get("items", [])
        )
        check("two batches exist", len(rows) == 2, batches.text[:300])
        for batch in rows:
            if batch.get("status") == "Sent":
                ack = call(
                    "it",
                    "POST",
                    f"/api/exports/batches/{batch['id']}/ack",
                    json={"reference": "ERP-1"},
                )
                check(f"acknowledge {batch['dataset']}", ack.status_code == 200, ack.text)
        final = call("finance", "GET", path).json()["readiness"]["export"]["state"]
        check("the day is Final", final == "Final", final)
        check("export files were written", any(Path(export_dir).iterdir()))
        # Sales Auditors see every store; Viewers see none.
        other = call("it", "POST", "/api/store-days", json={"store_id": "S2", "business_date": DAY})
        check("IT opens a second store's day", other.status_code in (200, 201), other.text)
        check("Sales Auditor reads any store", call("analyst", "GET", f"/api/store-days/S2/{DAY}").status_code == 200)
        check("Viewer cannot read a store day", call("viewer", "GET", path).status_code == 403)
        check("Viewer cannot read cases", call("viewer", "GET", "/api/cases").status_code == 403)
        check(
            "Sales Auditor cannot export",
            call("analyst", "POST", "/api/exports/run", json={"destination_id": destination_id, "dataset": "audited_totals"}).status_code
            == 403,
        )

        reopen = call(
            "finance", "POST", f"{path}/reopen", json={"rationale": "Found another error"}
        )
        check("a Final day cannot be reopened", reopen.status_code == 409, reopen.text)
    finally:
        server.terminate()
        server.wait(timeout=15)
        identity.shutdown()
    print(f"\n{len(failures)} failure(s)" if failures else "\nAll checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
