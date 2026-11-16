"""Drafts stay out of audit results until their previewed impact is activated."""

import asyncio
from decimal import Decimal

import pytest
from fastapi import HTTPException
from models import (
    AuditEvent,
    AuditTotalDefinition,
    Base,
    FoundationReference,
    StoreDay,
    StoreDayClosureRequest,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.ingest.service import ingest
from apps.totals.calculation import effective_definitions
from apps.totals.routes import (
    activate_activation_group,
    activate_definition,
    create_definition,
    get_activation_group,
    impact_activation_group,
    impact_definition,
    preview_unsaved_definition_impact,
    return_activation_group,
    return_definition,
    submit_activation_group,
    submit_definition,
    update_definition,
)
from apps.totals.schemas import (
    ActivationBody,
    ReturnBody,
    TotalDefinitionBody,
    TotalDefinitionGroupActivationBody,
    TotalDefinitionGroupBody,
)

FINANCE = {"user": "finance.user"}
APPROVER = {"user": "approver.user"}
DATE = "2026-10-01"


def run_with_db(scenario):
    async def run():
        engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                await scenario(db)
        finally:
            await engine.dispose()

    asyncio.run(run())


def sale(record_id: str, amount: str, store: str = "S1") -> dict:
    return {
        "source_record_id": record_id,
        "record_type": "Sale",
        "event_time": f"{DATE}T10:00:00Z",
        "store_id": store,
        "amount": amount,
    }


async def calculated_day(db, *, store: str = "S1", closure: bool = True) -> None:
    """Two sales (10 + 5) on a calculated store day with a pending closure request."""
    db.add_all(
        [
            FoundationReference(
                id=f"ref-{store}", category="Store", code=store, name=store, active=True
            ),
            StoreDay(id=f"day-{store}", store_id=store, business_date=DATE),
            AuditTotalDefinition(id="live", name="Sales", status="Active", active=True),
        ]
    )
    await db.flush()
    await ingest(
        db,
        "POS",
        f"delivery-{store}",
        [sale(f"a-{store}", "10", store), sale(f"b-{store}", "5", store)],
    )
    day = await db.get(StoreDay, f"day-{store}")
    day.audit_version, day.totals_stale = 1, False
    if closure:
        db.add(
            StoreDayClosureRequest(
                id=f"req-{store}", store_day_id=day.id, requested_by="auditor", evidence_basis="ok"
            )
        )
    await db.commit()


async def count_draft(db) -> dict:
    return await update_definition(
        "live", TotalDefinitionBody(name="Sales", aggregation="Count"), db, FINANCE
    )


def test_saving_a_draft_changes_no_audit_result():
    async def scenario(db):
        await calculated_day(db)
        draft = await count_draft(db)

        db.expire_all()
        assert draft["status"] == "Worksheet"
        assert not (await db.get(StoreDay, "day-S1")).totals_stale
        assert (await db.get(StoreDayClosureRequest, "req-S1")).status == "Pending"
        effective = await effective_definitions(db, DATE, "S1")
        assert [row.id for row in effective] == ["live"]

    run_with_db(scenario)


def test_a_brand_new_total_is_a_draft_until_activated():
    async def scenario(db):
        created = await create_definition(TotalDefinitionBody(name="New"), db, FINANCE)
        assert created["status"] == "Worksheet"
        assert await effective_definitions(db, DATE, "S1") == []

    run_with_db(scenario)


def test_manual_reported_value_permissions_are_versioned_with_the_definition():
    async def scenario(db):
        created = await create_definition(
            TotalDefinitionBody(
                name="Manual input",
                store_override_allowed=True,
                hq_override_allowed=False,
            ),
            db,
            FINANCE,
        )
        assert created["store_override_allowed"] is True
        assert created["hq_override_allowed"] is False

        updated = await update_definition(
            created["id"],
            TotalDefinitionBody(
                name="Manual input",
                store_override_allowed=True,
                hq_override_allowed=True,
            ),
            db,
            FINANCE,
        )
        assert updated["revision"] == 2
        assert updated["store_override_allowed"] is True
        assert updated["hq_override_allowed"] is True

    run_with_db(scenario)


def test_saves_cannot_make_a_revision_live_directly():
    async def scenario(db):
        with pytest.raises(HTTPException) as error:
            await create_definition(TotalDefinitionBody(name="New", status="Active"), db, FINANCE)
        assert error.value.status_code == 422
        assert "activate" in error.value.detail

    run_with_db(scenario)


def test_impact_compares_current_and_proposed_values_per_store_day():
    async def scenario(db):
        await calculated_day(db)
        draft = await count_draft(db)

        report = await impact_definition(draft["id"], db, FINANCE)

        assert report["summary"] == {
            "store_days": 1,
            "changed": 1,
            "net_change": Decimal("-13"),
            "absolute_change": Decimal("13"),
            "closed": 0,
            "would_go_stale": 1,
            "closure_requests_superseded": 1,
            "errors": 0,
            "rules_newly_breached": 0,
            "rules_cleared": 0,
            "over_short_changed": 0,
        }
        assert report["truncated"] is False
        [row] = report["rows"]
        assert row["store_id"] == "S1" and row["business_date"] == DATE
        assert row["current"] == Decimal("15") and row["proposed"] == Decimal("2")
        assert row["change"] == Decimal("-13")
        assert row["current_over_short"] is None
        assert row["proposed_over_short"] is None
        assert len(report["fingerprint"]) == 64

    run_with_db(scenario)


def test_unsaved_definition_preview_reuses_impact_calculation_without_persisting():
    async def scenario(db):
        await calculated_day(db)
        before_audit_count = len((await db.execute(select(AuditEvent))).scalars().all())

        report = await preview_unsaved_definition_impact(
            TotalDefinitionBody(name="Sales", aggregation="Count"), db, FINANCE
        )

        assert report["revision"] == 2
        assert report["summary"]["changed"] == 1
        assert report["rows"][0]["current"] == Decimal("15")
        assert report["rows"][0]["proposed"] == Decimal("2")
        assert len((await db.execute(select(AuditTotalDefinition))).scalars().all()) == 1
        assert len((await db.execute(select(AuditEvent))).scalars().all()) == before_audit_count

    run_with_db(scenario)


def test_impact_shows_current_and_proposed_over_short_amounts():
    async def scenario(db):
        await calculated_day(db, closure=False)
        sales = await db.get(AuditTotalDefinition, "live")
        sales.category = "Over/Short"
        sales.over_short_group = "Accountable For"
        sales.over_short_operator = "+"
        db.add(
            AuditTotalDefinition(
                id="accounted",
                name="Accounted",
                category="Over/Short",
                over_short_group="Accounted For",
                over_short_operator="+",
                status="Active",
                active=True,
            )
        )
        await db.commit()

        draft = await update_definition(
            "live",
            TotalDefinitionBody(
                name="Sales",
                aggregation="Count",
                category="Over/Short",
                over_short_group="Accountable For",
                over_short_operator="+",
            ),
            db,
            FINANCE,
        )
        report = await impact_definition(draft["id"], db, FINANCE)

        [row] = report["rows"]
        assert row["current_over_short"] == {
            "accountable": Decimal("15"),
            "accounted": Decimal("15"),
            "variance": Decimal("0"),
            "missing_accounted_for": False,
        }
        assert row["proposed_over_short"] == {
            "accountable": Decimal("2"),
            "accounted": Decimal("15"),
            "variance": Decimal("-13"),
            "missing_accounted_for": False,
        }
        assert report["summary"]["over_short_changed"] == 1

        accounted = await db.get(AuditTotalDefinition, "accounted")
        accounted.active = False
        await db.commit()
        incomplete_report = await impact_definition(draft["id"], db, FINANCE)
        [incomplete_row] = incomplete_report["rows"]
        assert incomplete_row["proposed_over_short"]["missing_accounted_for"] is True
        assert incomplete_row["proposed_over_short"]["accounted"] == Decimal("0")

    run_with_db(scenario)


def test_impact_shows_combined_totals_the_change_would_break():
    async def scenario(db):
        await calculated_day(db, closure=False)
        db.add_all(
            [
                AuditTotalDefinition(id="other", name="Other", status="Active", active=True),
                AuditTotalDefinition(
                    id="pinned",
                    name="Pinned",
                    status="Active",
                    active=True,
                    calculation_basis="Combined",
                    combined_total_ids=["live", "other"],
                    combined_operator="+",
                ),
            ]
        )
        await db.commit()
        draft = await count_draft(db)

        report = await impact_definition(draft["id"], db, FINANCE)

        [row] = report["rows"]
        assert row["current_error"] is None
        assert "Pinned" in row["proposed_error"]
        assert report["summary"]["errors"] == 1

        with pytest.raises(HTTPException) as broken:
            await submit_definition(
                draft["id"], ActivationBody(impact_fingerprint=report["fingerprint"]), db, FINANCE
            )
        assert broken.value.status_code == 422
        assert "break calculation" in broken.value.detail

    run_with_db(scenario)


def test_related_combined_drafts_can_be_previewed_and_activated_as_one_group():
    async def scenario(db):
        await calculated_day(db, closure=False)
        db.add_all(
            [
                AuditTotalDefinition(id="other", name="Other", status="Active", active=True),
                AuditTotalDefinition(
                    id="pinned",
                    name="Pinned",
                    status="Active",
                    active=True,
                    calculation_basis="Combined",
                    combined_total_ids=["live", "other"],
                    combined_operator="+",
                ),
            ]
        )
        await db.commit()
        sales_draft = await count_draft(db)
        pinned_draft = await update_definition(
            "pinned",
            TotalDefinitionBody(
                name="Pinned",
                calculation_basis="Combined",
                combined_total_ids=[sales_draft["id"], "other"],
                combined_operator="+",
            ),
            db,
            FINANCE,
        )
        body = TotalDefinitionGroupBody(definition_ids=[pinned_draft["id"], sales_draft["id"]])
        report = await impact_activation_group(body, db, FINANCE)
        assert report["summary"]["errors"] == 0
        [row] = report["rows"]
        assert row["current_error"] is None and row["proposed_error"] is None
        assert row["draft_changes"] == [
            {
                "definition_id": pinned_draft["id"],
                "name": "Pinned",
                "revision": 2,
                "current": Decimal("30"),
                "proposed": Decimal("17"),
            },
            {
                "definition_id": sales_draft["id"],
                "name": "Sales",
                "revision": 2,
                "current": Decimal("15"),
                "proposed": Decimal("2"),
            },
        ]

        submit_body = TotalDefinitionGroupActivationBody(
            definition_ids=body.definition_ids,
            impact_fingerprint=report["fingerprint"],
        )
        submitted_group = await submit_activation_group(submit_body, db, FINANCE)
        assert submitted_group["status"] == "Pending Approval"
        group_details = await get_activation_group(submitted_group["id"], db, APPROVER)
        assert set(group_details["member_definition_ids"]) == set(body.definition_ids)
        pending_preview = await impact_activation_group(body, db, APPROVER)
        assert pending_preview["fingerprint"] == report["fingerprint"]
        with pytest.raises(HTTPException) as same_reviewer:
            await activate_activation_group(
                submitted_group["id"],
                ActivationBody(impact_fingerprint=report["fingerprint"]),
                db,
                FINANCE,
            )
        assert same_reviewer.value.status_code == 403

        activated = await activate_activation_group(
            submitted_group["id"],
            ActivationBody(impact_fingerprint=report["fingerprint"]),
            db,
            APPROVER,
        )
        assert activated["status"] == "Active"
        definitions = await effective_definitions(db, DATE, "S1", validate_all_combined=True)
        assert {row.name: row.id for row in definitions}["Pinned"] == pinned_draft["id"]

    run_with_db(scenario)


def test_activation_group_return_is_atomic_and_members_cannot_be_decided_individually():
    async def scenario(db):
        await calculated_day(db, closure=False)
        first = await count_draft(db)
        second = await create_definition(TotalDefinitionBody(name="Other"), db, FINANCE)
        body = TotalDefinitionGroupBody(definition_ids=[first["id"], second["id"]])
        report = await impact_activation_group(body, db, FINANCE)
        submitted = await submit_activation_group(
            TotalDefinitionGroupActivationBody(
                definition_ids=body.definition_ids,
                impact_fingerprint=report["fingerprint"],
            ),
            db,
            FINANCE,
        )
        group_body = ActivationBody(impact_fingerprint=report["fingerprint"])

        with pytest.raises(HTTPException) as individual_activate:
            await activate_definition(first["id"], group_body, db, APPROVER)
        assert individual_activate.value.status_code == 409
        with pytest.raises(HTTPException) as individual_return:
            await return_definition(
                first["id"], ReturnBody(rationale="Return together please"), db, APPROVER
            )
        assert individual_return.value.status_code == 409

        await update_definition(
            first["id"],
            TotalDefinitionBody(name="Sales", description="A newer draft"),
            db,
            FINANCE,
        )

        returned = await return_activation_group(
            submitted["id"], ReturnBody(rationale="Review both formulas together"), db, APPROVER
        )
        assert returned["status"] == "Returned"
        assert {row["status"] for row in returned["definitions"]} == {"Worksheet"}

    run_with_db(scenario)


def test_group_activation_refuses_a_stale_impact():
    async def scenario(db):
        await calculated_day(db, closure=False)
        first = await count_draft(db)
        second = await create_definition(TotalDefinitionBody(name="Other"), db, FINANCE)
        body = TotalDefinitionGroupBody(definition_ids=[first["id"], second["id"]])
        report = await impact_activation_group(body, db, FINANCE)
        submitted = await submit_activation_group(
            TotalDefinitionGroupActivationBody(
                definition_ids=body.definition_ids,
                impact_fingerprint=report["fingerprint"],
            ),
            db,
            FINANCE,
        )
        await ingest(db, "POS", "late-group-sale", [sale("late-group-sale", "7")])
        await db.commit()

        with pytest.raises(HTTPException) as moved:
            await activate_activation_group(
                submitted["id"],
                ActivationBody(impact_fingerprint=report["fingerprint"]),
                db,
                APPROVER,
            )
        assert moved.value.status_code == 409
        assert "changed since submission" in moved.value.detail

    run_with_db(scenario)


def test_impact_reports_other_totals_whose_values_change():
    async def scenario(db):
        await calculated_day(db, closure=False)
        db.add_all(
            [
                AuditTotalDefinition(id="other", name="Other", status="Active", active=True),
                AuditTotalDefinition(
                    id="draft-combined",
                    name="Pinned",
                    status="Worksheet",
                    active=True,
                    calculation_basis="Combined",
                    combined_total_ids=["other", "other-2"],
                    combined_operator="+",
                ),
            ]
        )
        await db.commit()
        draft = await count_draft(db)
        report = await impact_definition(draft["id"], db, FINANCE)
        # Drafts of other totals are never part of either side of the comparison.
        assert report["rows"][0]["changed_totals"] == []
        assert report["rows"][0]["proposed_error"] is None

    run_with_db(scenario)


def test_submission_requires_the_fingerprint_of_a_current_preview():
    async def scenario(db):
        await calculated_day(db)
        draft = await count_draft(db)

        with pytest.raises(HTTPException) as unseen:
            await submit_definition(
                draft["id"], ActivationBody(impact_fingerprint="0" * 64), db, FINANCE
            )
        assert unseen.value.status_code == 409

        report = await impact_definition(draft["id"], db, FINANCE)
        await ingest(db, "POS", "late", [sale("c-S1", "7")])
        await db.commit()
        with pytest.raises(HTTPException) as moved:
            await submit_definition(
                draft["id"], ActivationBody(impact_fingerprint=report["fingerprint"]), db, FINANCE
            )
        assert moved.value.status_code == 409
        assert "preview" in moved.value.detail

    run_with_db(scenario)


async def submitted(db) -> tuple[dict, ActivationBody]:
    draft = await count_draft(db)
    report = await impact_definition(draft["id"], db, FINANCE)
    body = ActivationBody(impact_fingerprint=report["fingerprint"])
    await submit_definition(draft["id"], body, db, FINANCE)
    return draft, body


def test_a_submitted_revision_is_not_live_until_a_second_user_approves_it():
    async def scenario(db):
        await calculated_day(db)
        draft, body = await submitted(db)

        db.expire_all()
        assert (await db.get(AuditTotalDefinition, draft["id"])).status == "Pending Approval"
        assert [row.id for row in await effective_definitions(db, DATE, "S1")] == ["live"]
        assert not (await db.get(StoreDay, "day-S1")).totals_stale

        with pytest.raises(HTTPException) as same_person:
            await activate_definition(draft["id"], body, db, FINANCE)
        assert same_person.value.status_code == 403

    run_with_db(scenario)


def test_the_approver_must_see_the_impact_that_was_submitted():
    async def scenario(db):
        await calculated_day(db)
        draft, body = await submitted(db)
        await ingest(db, "POS", "late", [sale("c-S1", "7")])
        await db.commit()
        with pytest.raises(HTTPException) as moved:
            await activate_definition(draft["id"], body, db, APPROVER)
        assert moved.value.status_code == 409
        assert "since it was submitted" in moved.value.detail

    run_with_db(scenario)


def test_a_reviewer_can_return_a_submission_to_worksheet():
    async def scenario(db):
        await calculated_day(db)
        draft, body = await submitted(db)
        returned = await return_definition(
            draft["id"], ReturnBody(rationale="Count is the wrong measure"), db, APPROVER
        )
        assert returned["status"] == "Worksheet" and returned["submitted_by"] is None
        with pytest.raises(HTTPException) as not_pending:
            await activate_definition(draft["id"], body, db, APPROVER)
        assert not_pending.value.status_code == 409
        event = (
            await db.execute(
                select(AuditEvent).where(AuditEvent.event_type == "TOTAL_DEFINITION_RETURNED")
            )
        ).scalar_one()
        assert event.actor == "approver.user"

    run_with_db(scenario)


def test_only_the_latest_draft_can_be_activated():
    async def scenario(db):
        await calculated_day(db)
        first = await count_draft(db)
        await update_definition(
            first["id"], TotalDefinitionBody(name="Sales", description="newer"), db, FINANCE
        )
        report = await impact_definition(first["id"], db, FINANCE)
        with pytest.raises(HTTPException) as older:
            await submit_definition(
                first["id"], ActivationBody(impact_fingerprint=report["fingerprint"]), db, FINANCE
            )
        assert older.value.status_code == 409

        with pytest.raises(HTTPException) as live:
            await impact_definition("live", db, FINANCE)
        assert live.value.status_code == 409

    run_with_db(scenario)


def test_store_scoped_users_see_only_their_stores_and_cannot_activate():
    async def scenario(db):
        await calculated_day(db)
        db.add_all(
            [
                FoundationReference(
                    id="ref-S2", category="Store", code="S2", name="S2", active=True
                ),
                StoreDay(id="day-S2", store_id="S2", business_date=DATE, audit_version=1),
            ]
        )
        await db.commit()
        draft = await count_draft(db)
        manager = {"user": "manager", "store_scoped": True, "stores": ["S2"]}

        report = await impact_definition(draft["id"], db, manager)
        assert [row["store_id"] for row in report["rows"]] == ["S2"]

        with pytest.raises(HTTPException) as forbidden:
            await submit_definition(
                draft["id"], ActivationBody(impact_fingerprint=report["fingerprint"]), db, manager
            )
        assert forbidden.value.status_code == 403

    run_with_db(scenario)


def test_wide_changes_are_truncated_not_hidden(monkeypatch):
    async def scenario(db):
        await calculated_day(db, closure=False)
        db.add_all(
            [
                FoundationReference(
                    id="ref-S2", category="Store", code="S2", name="S2", active=True
                ),
                StoreDay(id="day-S2", store_id="S2", business_date=DATE, audit_version=1),
            ]
        )
        await db.commit()
        monkeypatch.setattr("apps.totals.impact.IMPACT_STORE_DAY_LIMIT", 1)
        draft = await count_draft(db)
        report = await impact_definition(draft["id"], db, FINANCE)
        assert report["truncated"] is True
        assert report["summary"]["store_days"] == 1

    run_with_db(scenario)


def test_impact_reports_audit_rules_that_would_newly_breach_or_clear(install_controls):
    from integrations.ontology.audit_controls import TotalRule

    def rule(identifier, name, comparison, threshold, **options):
        return TotalRule(
            id=identifier,
            name=name,
            total_name="Configured: Sales",
            balance_level=options.pop("balance_level", "Store"),
            comparison=comparison,
            threshold=Decimal(threshold),
            threshold_currency="USD",
            severity="Medium",
            **options,
        )

    install_controls(
        total_rules=[
            rule("low", "Above 10", "GT", "10"),
            rule("below", "Below 10", "LT", "10"),
            rule("future", "Future", "GT", "10", start_date="2026-11-01"),
            rule("ended", "Ended", "GT", "10", end_date="2026-09-30"),
            rule("other-trait", "Other trait", "GT", "10", location_traits=("OTHER",)),
            rule(
                "matching",
                "Matching trait",
                "GT",
                "10",
                start_date=DATE,
                end_date=DATE,
                location_traits=("MATCH",),
            ),
            rule("register", "Register only", "GT", "10", balance_level="Register"),
        ]
    )

    async def scenario(db):
        await calculated_day(db, closure=False)
        (await db.get(FoundationReference, "ref-S1")).attributes = {"location_traits": ["MATCH"]}
        await db.commit()
        # Sales goes from 15 (the sum) to 2 (the count).
        draft = await count_draft(db)
        report = await impact_definition(draft["id"], db, FINANCE)

        [row] = report["rows"]
        assert [(c["rule"], c["effect"]) for c in row["rule_changes"]] == [
            ("Above 10", "Clears"),
            ("Below 10", "Newly breaches"),
            ("Matching trait", "Clears"),
        ]
        assert report["summary"]["rules_cleared"] == 2
        assert report["summary"]["rules_newly_breached"] == 1

    run_with_db(scenario)
