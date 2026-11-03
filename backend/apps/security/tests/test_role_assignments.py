"""Ontology Studio authenticates; Nimbus decides the business role, and never for a Studio administrator."""

import asyncio
import csv
import io

import pytest
from fastapi import HTTPException
from models import AuditEvent
from pydantic import ValidationError
from sqlalchemy import select
from starlette.requests import Request
from starlette.responses import PlainTextResponse

from apps.security import middleware
from apps.security.authentication import ASSIGNABLE_ROLES, normalize_identity
from apps.security.models import UserRoleAssignment, VerifiedStoreUser
from apps.security.routes import (
    RoleAssignmentImportBody,
    RoleAssignmentInput,
    apply_role_assignment_import,
    list_role_assignments,
    parse_role_assignment_csv,
    preview_role_assignment_import,
    remove_role_assignment,
    set_role_assignment,
)

ADMIN = {"user": "admin@example.test", "role": "admin"}
REASON = "Covers the finance desk from Monday"


def studio_user(role="viewer", real_role="viewer", identity_id="u-7", **extra):
    return {
        "user": "pat@example.test",
        "name": "Pat Doe",
        "role": role,
        "real_role": real_role,
        "impersonating": role != real_role,
        "ontology_user_id": identity_id,
        **extra,
    }


def through_middleware(monkeypatch, user, path="/api/me"):
    """Send one request through the real middleware and return (status, the user it authorized)."""

    async def fake_user(request, authorization=None):
        return dict(user)

    monkeypatch.setattr(middleware, "current_user", fake_user)
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": path,
            "headers": [],
            "query_string": b"",
            "scheme": "http",
            "server": ("t", 80),
            "client": ("c", 1),
        }
    )
    seen = {}

    async def call_next(inner):
        seen["user"] = inner.state.user
        return PlainTextResponse("ok")

    response = asyncio.run(middleware.ontology_authentication(request, call_next))
    return response.status_code, seen.get("user")


def listing_of(db, *, q=None, assigned="all", page=1, page_size=50):
    """Call the list route directly, spelling out every filter whose default is a FastAPI Query object."""
    return list_role_assignments(
        q=q,
        assigned=assigned,
        assigned_role=None,
        inactive_days=None,
        page=page,
        page_size=page_size,
        format="json",
        db=db,
        _=ADMIN,
    )


def db_run(work):
    async def go():
        async with middleware.async_session() as db:
            return await work(db)

    return asyncio.run(go())


def test_a_viewer_in_studio_becomes_finance_when_nimbus_assigns_it(monkeypatch):
    status, user = through_middleware(monkeypatch, studio_user())
    assert status == 200 and user["role"] == "viewer" and user["role_source"] == "identity"

    async def verify_then_assign(db):
        # They signed in above, so they are in the directory and can be assigned.
        await set_role_assignment(
            RoleAssignmentInput(assignment_identifier="u-7", role="finance", reason=REASON),
            db,
            ADMIN,
        )

    db_run(verify_then_assign)
    status, user = through_middleware(monkeypatch, studio_user())
    assert status == 200
    assert (user["role"], user["role_source"]) == ("finance", "assignment")
    assert user["real_role"] == "viewer"  # Studio's own answer is kept alongside


def test_retired_internal_auditor_identity_falls_back_to_viewer(monkeypatch):
    monkeypatch.setenv("NIMBUS_ONTOLOGY_ROLE_MAP", "auditor:analyst")
    identity = normalize_identity({"role": "auditor", "email": "audit@example.test"}, Request({
        "type": "http",
        "method": "GET",
        "path": "/api/me",
        "headers": [],
        "query_string": b"",
        "scheme": "http",
        "server": ("test", 80),
        "client": ("test", 1),
    }))
    assert identity["role"] == identity["real_role"] == "viewer"
    assert "auditor" not in ASSIGNABLE_ROLES


def test_retired_internal_auditor_assignment_is_not_applied(monkeypatch):
    async def create_legacy_assignment(db):
        db.add(
            UserRoleAssignment(
                assignment_identifier="u-7", role="auditor", reason=REASON, assigned_by="admin"
            )
        )
        await db.commit()

    db_run(create_legacy_assignment)
    status, user = through_middleware(monkeypatch, studio_user())
    assert status == 200
    assert (user["role"], user["role_source"]) == ("viewer", "identity")


def test_assigned_sales_auditor_is_unscoped_and_can_open_any_store_path(monkeypatch):
    through_middleware(monkeypatch, studio_user())

    async def assign(db):
        await set_role_assignment(
            RoleAssignmentInput(assignment_identifier="u-7", role="analyst", reason=REASON),
            db,
            ADMIN,
        )

    db_run(assign)
    for path in ("/api/store-days/S1/2026-10-01", "/api/store-days/S2/2026-10-01"):
        status, user = through_middleware(monkeypatch, studio_user(), path)
        assert status == 200 and user["role"] == "analyst"
        assert "store_scoped" not in user and "stores" not in user


def test_a_studio_administrator_is_never_given_an_assigned_role_or_recorded(monkeypatch):
    async def stray_assignment(db):
        db.add(
            UserRoleAssignment(
                assignment_identifier="u-1", role="auditor", reason=REASON, assigned_by="x"
            )
        )
        await db.commit()

    db_run(stray_assignment)
    admin = studio_user(role="admin", real_role="admin", identity_id="u-1")
    status, user = through_middleware(monkeypatch, admin)
    assert status == 200 and user["role"] == "admin" and user["role_source"] == "identity"
    assert db_run(lambda db: db.get(VerifiedStoreUser, "u-1")) is None


def test_removing_the_assignment_gives_the_studio_role_back(monkeypatch):
    through_middleware(monkeypatch, studio_user())

    async def assign_then_remove(db):
        await set_role_assignment(
            RoleAssignmentInput(assignment_identifier="u-7", role="it", reason=REASON), db, ADMIN
        )

    db_run(assign_then_remove)
    assert through_middleware(monkeypatch, studio_user())[1]["role"] == "it"
    db_run(lambda db: remove_role_assignment("u-7", "Moved to another team", db, ADMIN))
    after = through_middleware(monkeypatch, studio_user())[1]
    assert (after["role"], after["role_source"]) == ("viewer", "identity")


def test_the_admin_api_validates_audits_and_lists(monkeypatch):
    with pytest.raises(ValidationError):
        RoleAssignmentInput(
            assignment_identifier="u-7", role="admin", reason=REASON
        )  # not assignable
    with pytest.raises(ValidationError):
        RoleAssignmentInput(assignment_identifier="u-7", role="auditor", reason=REASON)
    with pytest.raises(ValidationError):
        RoleAssignmentInput(assignment_identifier="u-7", role="finance", reason="short")

    through_middleware(monkeypatch, studio_user())  # they sign in, so they are in the directory

    async def scenario(db):
        with pytest.raises(HTTPException) as unknown:
            await set_role_assignment(
                RoleAssignmentInput(assignment_identifier="ghost", role="it", reason=REASON),
                db,
                ADMIN,
            )
        assert unknown.value.status_code == 422 and "sign in" in unknown.value.detail

        view = await set_role_assignment(
            RoleAssignmentInput(assignment_identifier="U-7 ", role="analyst", reason=REASON),
            db,
            ADMIN,
        )
        assert view["assigned_role"] == "analyst" and view["assigned_by"] == ADMIN["user"]
        changed = await set_role_assignment(
            RoleAssignmentInput(assignment_identifier="u-7", role="finance", reason=REASON + "!"),
            db,
            ADMIN,
        )
        assert changed["assigned_role"] == "finance"

        listing = await listing_of(db)
        assert [(role["key"], role["label"]) for role in listing["roles"]] == [
            ("finance", "Finance"),
            ("it", "IT Admin"),
            ("analyst", "Sales Auditor"),
        ]
        assert [i["assigned_role"] for i in listing["items"]] == ["finance"]
        assert (await listing_of(db, assigned="unassigned"))["items"] == []
        assert (await listing_of(db, q="pat", assigned="assigned"))["pagination"][
            "total"
        ] == 1

        with pytest.raises(HTTPException) as nothing:
            await remove_role_assignment("nobody", "Housekeeping removal", db, ADMIN)
        assert nothing.value.status_code == 404
        await remove_role_assignment("u-7", "Housekeeping removal", db, ADMIN)
        events = (
            (await db.execute(select(AuditEvent).order_by(AuditEvent.created_at))).scalars().all()
        )
        assert [e.event_type for e in events] == [
            "ROLE_ASSIGNMENT_SET",
            "ROLE_ASSIGNMENT_SET",
            "ROLE_ASSIGNMENT_REMOVED",
        ]
        assert events[1].before_state == {"role": "analyst"}

    db_run(scenario)


def test_role_csv_parser_normalizes_headers_and_rejects_unsafe_rows():
    rows, errors = parse_role_assignment_csv(
        "\ufeff Assignment_Identifier , ROLE , Reason \n U-7 , FINANCE , Cover finance desk \n"
    )
    assert errors == []
    assert rows == [
        {
            "assignment_identifier": "u-7",
            "role": "finance",
            "reason": "Cover finance desk",
            "row": 2,
        }
    ]

    for csv_text, expected in [
        ("assignment_identifier,role\nu-7,finance\n", "CSV headers"),
        (
            "assignment_identifier,role,reason\nu-7,finance,Valid reason here\nU-7,it,Another valid reason\n",
            "Duplicate identity u-7",
        ),
        ("assignment_identifier,role,reason\nu-7,admin,Valid reason here\n", "Input should be"),
        ("assignment_identifier,role,reason\nu-7,finance,short\n", "at least 10"),
        (
            "assignment_identifier,role,reason\nu-7,finance,Valid reason here,extra\n",
            "more values than the header",
        ),
        ("assignment_identifier,role,reason\n", "no role assignments"),
    ]:
        parsed, parse_errors = parse_role_assignment_csv(csv_text)
        assert parse_errors and any(expected in item["message"] for item in parse_errors)
        # Duplicate CSVs preserve the first parsed row for diagnostics; other rejected examples
        # have no usable row. In all cases preview exposes errors and refuses the whole file.
        assert len(parsed) == (1 if expected.startswith("Duplicate identity") else 0)


def test_role_csv_preview_apply_is_atomic_audited_and_reports_all_actions(monkeypatch):
    for identity_id in ("u-new", "u-change", "u-same"):
        through_middleware(monkeypatch, studio_user(identity_id=identity_id))

    csv_text = (
        "assignment_identifier,role,reason\n"
        "u-new,analyst,Assign east stores\n"
        "u-change,finance,Finance desk cover\n"
        "u-same,it,Existing IT assignment\n"
    )

    async def scenario(db):
        await set_role_assignment(
            RoleAssignmentInput(
                assignment_identifier="u-change", role="it", reason="Previous IT assignment"
            ),
            db,
            ADMIN,
        )
        await set_role_assignment(
            RoleAssignmentInput(
                assignment_identifier="u-same", role="it", reason="Existing IT assignment"
            ),
            db,
            ADMIN,
        )
        body = RoleAssignmentImportBody(csv_text=csv_text)
        preview = await preview_role_assignment_import(body, db, ADMIN)
        assert preview["valid"] is True
        assert preview["counts"] == {"Create": 1, "Replace": 1, "Unchanged": 1}
        assert [row["action"] for row in preview["rows"]] == ["Create", "Replace", "Unchanged"]

        result = await apply_role_assignment_import(
            RoleAssignmentImportBody(csv_text=csv_text, preview_token=preview["preview_token"]),
            db,
            ADMIN,
        )
        assert result == {"applied": {"created": 1, "replaced": 1, "unchanged": 1}}
        assignments = {
            row.assignment_identifier: row
            for row in (
                await db.execute(
                    select(UserRoleAssignment).where(
                        UserRoleAssignment.assignment_identifier.in_(
                            ("u-new", "u-change", "u-same")
                        )
                    )
                )
            ).scalars()
        }
        assert {key: row.role for key, row in assignments.items()} == {
            "u-new": "analyst",
            "u-change": "finance",
            "u-same": "it",
        }
        assert assignments["u-new"].reason == "Assign east stores"
        events = (
            await db.execute(
                select(AuditEvent)
                .where(AuditEvent.event_type == "ROLE_ASSIGNMENT_SET")
                .order_by(AuditEvent.created_at, AuditEvent.object_id)
            )
        ).scalars().all()
        imported = [event for event in events if event.after_state.get("import_source") == "CSV"]
        assert len(imported) == 2
        assert {event.object_id for event in imported} == {"u-new", "u-change"}
        assert all(event.actor == ADMIN["user"] for event in imported)

    db_run(scenario)


def test_role_csv_preview_rejects_unknown_or_studio_admin_and_applies_nothing(monkeypatch):
    through_middleware(monkeypatch, studio_user(identity_id="u-admin", role="admin", real_role="admin"))
    through_middleware(monkeypatch, studio_user(identity_id="u-known"))
    csv_text = (
        "assignment_identifier,role,reason\n"
        "unknown,finance,Unknown person assignment\n"
        "u-admin,it,Studio admin assignment\n"
        "u-known,analyst,Valid but should not apply\n"
    )

    async def scenario(db):
        # A legacy/corrupt directory row must not let a Studio administrator receive a local role.
        db.add(
            VerifiedStoreUser(
                assignment_identifier="u-admin",
                user_identifier="studio-admin@example.test",
                identity_id="u-admin",
                display_name="Studio Admin",
                role="admin",
            )
        )
        await db.flush()
        preview = await preview_role_assignment_import(
            RoleAssignmentImportBody(csv_text=csv_text), db, ADMIN
        )
        assert preview["valid"] is False
        assert preview["preview_token"] is None
        assert [item["row"] for item in preview["errors"]] == [2, 3]
        assert "has not signed in" in preview["errors"][0]["message"]
        assert "Studio administrators" in preview["errors"][1]["message"]
        with pytest.raises(HTTPException) as invalid:
            await apply_role_assignment_import(
                RoleAssignmentImportBody(csv_text=csv_text, preview_token="0" * 64), db, ADMIN
            )
        assert invalid.value.status_code == 422
        assert (
            await db.execute(select(UserRoleAssignment))
        ).scalars().all() == []

    db_run(scenario)


def test_role_csv_apply_refuses_a_changed_preview_without_partial_writes(monkeypatch):
    through_middleware(monkeypatch, studio_user(identity_id="u-first"))
    through_middleware(monkeypatch, studio_user(identity_id="u-second"))
    csv_text = (
        "assignment_identifier,role,reason\n"
        "u-first,finance,First finance assignment\n"
        "u-second,analyst,Second analyst assignment\n"
    )

    async def scenario(db):
        preview = await preview_role_assignment_import(
            RoleAssignmentImportBody(csv_text=csv_text), db, ADMIN
        )
        await set_role_assignment(
            RoleAssignmentInput(
                assignment_identifier="u-first", role="it", reason="Concurrent role update"
            ),
            db,
            ADMIN,
        )
        with pytest.raises(HTTPException) as stale:
            await apply_role_assignment_import(
                RoleAssignmentImportBody(csv_text=csv_text, preview_token=preview["preview_token"]),
                db,
                ADMIN,
            )
        assert stale.value.status_code == 409
        assignments = (
            await db.execute(
                select(UserRoleAssignment).where(
                    UserRoleAssignment.assignment_identifier.in_(("u-first", "u-second"))
                )
            )
        ).scalars().all()
        assert [(row.assignment_identifier, row.role) for row in assignments] == [("u-first", "it")]

    db_run(scenario)


def test_role_assignment_csv_export_applies_the_same_people_and_role_filters(monkeypatch):
    through_middleware(monkeypatch, studio_user(identity_id="u-finance"))
    through_middleware(
        monkeypatch,
        studio_user(identity_id="u-analyst", user="alex@example.test", name="Alex Roe"),
    )

    async def scenario(db):
        await set_role_assignment(
            RoleAssignmentInput(
                assignment_identifier="u-finance", role="finance", reason="Finance desk cover"
            ),
            db,
            ADMIN,
        )
        await set_role_assignment(
            RoleAssignmentInput(
                assignment_identifier="u-analyst", role="analyst", reason="Auditor day cover"
            ),
            db,
            ADMIN,
        )
        response = await list_role_assignments(
            q="pat",
            assigned="assigned",
            assigned_role="finance",
            inactive_days=None,
            page=1,
            page_size=50,
            format="csv",
            db=db,
            _=ADMIN,
        )
        chunks = [chunk async for chunk in response.body_iterator]
        rows = list(csv.DictReader(io.StringIO("".join(chunks))))
        assert response.headers["content-type"].startswith("text/csv")
        assert response.headers["x-role-assignments-truncated"] == "false"
        assert [row["assignment_identifier"] for row in rows] == ["u-finance"]
        assert rows[0]["assigned_role"] == "finance"
        assert rows[0]["reason"] == "Finance desk cover"

    db_run(scenario)
