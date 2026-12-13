"""Domain-specialist routing and isolated read-only execution tests."""

import asyncio
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest
from apps.agents import agent_settings
from apps.agents.specialists import (
    EXCEPTION_TO_SPECIALIST,
    SPECIALISTS,
    investigate_for_case,
    render_deferred_review_context,
    render_reports,
    route_specialist_reviews,
    route_specialists,
    validate_registry,
)
from integrations.ontology import ontology


def test_every_ontology_exception_has_one_registered_specialist():
    validate_registry()
    assert set(EXCEPTION_TO_SPECIALIST) == set(ontology.EXCEPTION_TYPES)
    assert len(EXCEPTION_TO_SPECIALIST) == len(ontology.EXCEPTION_TYPES)
    assert len({specialist.key for specialist in SPECIALISTS}) == len(SPECIALISTS)
    assert all(
        not any(
            tool.startswith(("post_", "put_", "patch_", "delete_")) for tool in specialist.tools
        )
        for specialist in SPECIALISTS
    )
    item_master = next(item for item in SPECIALISTS if item.key == "item_master")
    assert "lookup_item_catalog" in item_master.tools
    assert "get_source_record" in item_master.tools
    tax_specialist = next(item for item in SPECIALISTS if item.key == "tax_pricing")
    assert "lookup_tax_code_references" in tax_specialist.tools
    returns = next(item for item in SPECIALISTS if item.key == "returns_refunds")
    assert "RETURN_REF_REQ" in returns.exception_types
    assert "RETURN_LINK_UNRESOLVED" in returns.exception_types
    assert "do not infer or attach a candidate sale" in returns.instructions
    pos_integrity = next(item for item in SPECIALISTS if item.key == "pos_transaction_integrity")
    assert "lookup_store_references" in pos_integrity.tools
    tender_specialist = next(item for item in SPECIALISTS if item.key == "tender_store_operations")
    assert "lookup_tender_references" in tender_specialist.tools


def test_item_specialist_checks_raw_pos_status_when_product_code_is_missing():
    specialist = next(item for item in SPECIALISTS if item.key == "item_master")
    instructions = specialist.instructions.lower()

    assert "when no product code appears in normalized details" in instructions
    assert "fetch all linked pos/oms source records in one get_source_record call" in instructions
    assert "call lookup_item_catalog once for an observed code" in instructions
    assert "instead of making another catalog call" in instructions
    assert "do not skip the source-code lookup" in instructions
    assert "record ids already returned by case-scoped tools" in instructions
    assert "fetch the original pos payload" in instructions
    assert "status flags or source mappings" in instructions
    assert "keep both causes inconclusive" in instructions
    assert "do not infer a product code" in instructions
    assert "complete applied product snapshot confirms that code is absent" in instructions
    assert (
        "recommend authorized product setup with effective dates covering the business date"
        in instructions
    )
    assert "lookup_item_catalog confirms the proposed replacement is active" in instructions
    assert "do not recommend either product setup or line correction yet" in instructions
    assert "never alter the immutable source record" in instructions
    assert (
        "do not claim the case is resolved solely because a product row was added" in instructions
    )


def test_pos_integrity_agent_distinguishes_tender_amount_header_and_missing_row_fixes():
    specialist = next(item for item in SPECIALISTS if item.key == "pos_transaction_integrity")
    instructions = specialist.instructions

    assert "complete POS/settlement evidence proves one existing tender amount" in instructions
    assert "recommend a Tender amount correction on that exact tender row" in instructions
    assert "recommend the header Amount correction instead" in instructions
    assert "use Add tender only after source evidence verifies a missing row" in instructions
    assert "keep the cause inconclusive" in instructions
    assert "never guess an amount or recommend a balancing change" in instructions
    assert "Store Day re-total, and authorized Finance recheck" in instructions


def test_transaction_specialists_can_inspect_exact_lineage_sibling_findings():
    for key in ("item_master", "tender_store_operations", "payment_settlement"):
        specialist = next(item for item in SPECIALISTS if item.key == key)
        assert "list_related_cases" in specialist.tools
        assert "exact-lineage related cases" in specialist.instructions
        assert "independent" in specialist.instructions
        assert "report the partial context" in specialist.instructions


def test_routing_deduplicates_roles_and_reports_types_beyond_fanout_cap():
    selected, deferred = route_specialists(
        ["SKU_NOT_FOUND", "TAX_MISMATCH", "SKU_NOT_FOUND", "BANK_VARIANCE"], limit=2
    )
    assert [specialist.key for specialist, _ in selected] == ["item_master", "tax_pricing"]
    assert [types for _, types in selected] == [("SKU_NOT_FOUND",), ("TAX_MISMATCH",)]
    assert deferred == ("BANK_VARIANCE",)
    bank_specialist = next(item for item in SPECIALISTS if item.key == "bank_treasury")
    assert "list_bank_settlement_records" in bank_specialist.tools
    rule_specialist = next(item for item in SPECIALISTS if item.key == "total_rule_configuration")
    assert "list_configured_rule_definitions" in rule_specialist.tools


def test_unknown_configured_transaction_rule_routes_to_read_only_rule_review():
    selected, deferred, deferred_reviews = route_specialist_reviews(["HIGH_VALUE_ORDER"], limit=2)

    assert [specialist.key for specialist, _ in selected] == ["configured_transaction_rule"]
    specialist, exception_types = selected[0]
    assert exception_types == ("HIGH_VALUE_ORDER",)
    assert "list_configured_transaction_rule_context" in specialist.tools
    assert "current approved transaction rules" in specialist.instructions.lower()
    assert "do not infer the historical threshold" in specialist.instructions.lower()
    assert deferred == ()
    assert deferred_reviews == ()


def test_configured_item_discount_finding_routes_to_rule_review():
    selected, deferred, deferred_reviews = route_specialist_reviews(
        ["DISCOUNT_EXCEEDS_ITEM_PRICE"], limit=2
    )

    assert [specialist.key for specialist, _ in selected] == ["configured_transaction_rule"]
    specialist, exception_types = selected[0]
    assert exception_types == ("DISCOUNT_EXCEEDS_ITEM_PRICE",)
    assert "list_transaction_details" in specialist.tools
    assert "list_configured_transaction_rule_context" in specialist.tools
    assert deferred == ()
    assert deferred_reviews == ()


def test_negative_selling_price_routes_to_configured_rule_review():
    selected, deferred, deferred_reviews = route_specialist_reviews(
        ["NEGATIVE_SELLING_PRICE"], limit=2
    )

    assert [specialist.key for specialist, _ in selected] == ["configured_transaction_rule"]
    assert selected[0][1] == ("NEGATIVE_SELLING_PRICE",)
    assert deferred == ()
    assert deferred_reviews == ()


def test_transaction_discount_excess_routes_to_configured_rule_review():
    selected, deferred, deferred_reviews = route_specialist_reviews(
        ["DISCOUNT_EXCEEDS_TRANSACTION"], limit=2
    )

    assert [specialist.key for specialist, _ in selected] == ["configured_transaction_rule"]
    assert selected[0][1] == ("DISCOUNT_EXCEEDS_TRANSACTION",)
    assert "cite each discount kind, code/reference, amount" in selected[0][0].instructions
    assert deferred == ()
    assert deferred_reviews == ()


@pytest.mark.parametrize(
    "exception_type",
    [
        "HIGH_VALUE_ORDER",
        "EXCESSIVE_DISCOUNTS",
    ],
)
def test_configured_risk_pattern_executes_evidence_first_review(exception_type):
    async def run():
        captured = []

        async def fake_run(*args, **kwargs):
            captured.append(kwargs)
            return {"result": {"summary": "Rule context checked."}, "trace": {"tool_calls": []}}

        case = NS(id=f"case-{exception_type.lower()}", store_id="S1", business_date="2026-10-01")
        result = await investigate_for_case(
            None,
            case,
            [NS(exception_type=exception_type, exception_amount=Decimal("5001.00"))],
            run_fn=fake_run,
        )

        assert [row["specialist"] for row in result["reports"]] == ["configured_transaction_rule"]
        assert "list_configured_transaction_rule_context" in captured[0]["enabled_tools"]
        assert "list_transaction_details" in captured[0]["enabled_tools"]
        assert "get_source_record" in captured[0]["enabled_tools"]
        assert (
            "treat pattern thresholds as review signals"
            in captured[0]["specialist_instructions"].lower()
        )
        assert "never as proof of fraud or intent" in captured[0]["specialist_instructions"].lower()
        assert (
            "do not change source data, rule configuration, or case disposition"
            in captured[0]["specialist_instructions"].lower()
        )

    asyncio.run(run())


def test_tender_specialist_treats_no_sale_reason_as_unverified_without_corroboration():
    specialist = next(item for item in SPECIALISTS if item.key == "tender_store_operations")

    assert "applied rule ID/name" in specialist.instructions
    assert "count, comparison, threshold, and balancing dimension" in specialist.instructions
    assert "never assign a current rule retroactively" in specialist.instructions
    assert "A raw reason code is only what the register recorded" in specialist.instructions
    assert "do not infer theft or training" in specialist.instructions.lower()


def test_excessive_voids_route_to_register_event_evidence_specialist():
    selected, deferred, _ = route_specialist_reviews(["EXCESSIVE_VOIDS"], limit=2)

    assert [specialist.key for specialist, _ in selected] == ["tender_store_operations"]
    specialist, codes = selected[0]
    assert codes == ("EXCESSIVE_VOIDS",)
    assert "list_register_events" in specialist.tools
    assert "post_void_counts" in specialist.instructions
    assert "review signal only" in specialist.instructions
    assert deferred == ()


def test_excessive_refunds_route_to_return_evidence_specialist():
    selected, deferred, _ = route_specialist_reviews(["EXCESSIVE_REFUNDS"], limit=2)

    assert [specialist.key for specialist, _ in selected] == ["returns_refunds"]
    specialist, codes = selected[0]
    assert codes == ("EXCESSIVE_REFUNDS",)
    assert "list_transactions" in specialist.tools
    assert "refund_activity_counts" in specialist.instructions
    assert "currently stored for this Store Day" in specialist.instructions
    assert deferred == ()


def test_duplicate_specialist_does_not_treat_a_shared_payment_reference_as_identity():
    specialist = next(item for item in SPECIALISTS if item.key == "duplicate_identity")

    assert "shared payment reference alone does not prove a duplicate" in specialist.instructions
    assert "all available line, tax, tender, amount, customer/order, and timing evidence" in (
        specialist.instructions
    )
    assert "Keep both possible-duplicate causes inconclusive" in specialist.instructions


def test_refund_specialist_distinguishes_late_rejected_and_unsubmitted_refunds():
    specialist = next(item for item in SPECIALISTS if item.key == "returns_refunds")

    assert "For MISSING_REFUND" in specialist.instructions
    assert "distinguish an explicit pending/late status from rejection or no submission" in (
        specialist.instructions
    )
    assert "bank posting is still required for closure" in specialist.instructions


def test_payment_specialist_requires_exact_reference_for_unmatched_sale():
    specialist = next(item for item in SPECIALISTS if item.key == "payment_settlement")

    assert "For UNMATCHED_SALE" in specialist.instructions
    assert "same amount but a different reference is not a match" in specialist.instructions
    assert "currency and amount must also agree" in specialist.instructions


def test_tender_specialist_treats_the_limit_as_a_strict_greater_than_boundary():
    specialist = next(item for item in SPECIALISTS if item.key == "tender_store_operations")

    assert "absolute tender-line amount" in specialist.instructions
    assert "using a strict greater-than rule" in specialist.instructions
    assert "equal to or below the limit is not an over-limit breach" in specialist.instructions


def test_total_specialist_applies_the_configured_comparison_to_calculated_total():
    specialist = next(item for item in SPECIALISTS if item.key == "total_rule_configuration")

    assert "configured comparison and threshold" in specialist.instructions
    assert "observed calculated total" in specialist.instructions
    assert "ABS_GT uses the absolute total value" in specialist.instructions
    assert "Do not use declared-versus-calculated variance as the threshold input" in (
        specialist.instructions
    )


def test_total_specialist_uses_only_current_rule_evaluation_outcomes():
    specialist = next(item for item in SPECIALISTS if item.key == "total_rule_configuration")

    assert "execution order" in specialist.instructions
    assert "stop_processing flag" in specialist.instructions
    assert (
        "snapshot matches the current non-stale Store Day audit version" in specialist.instructions
    )
    assert "If no current snapshot is available, keep execution outcomes unknown" in (
        specialist.instructions
    )


def test_scenario_co_reviews_pair_duplicate_and_refund_roles_with_complementary_specialists():
    duplicate_roles, deferred_types, deferred_reviews = route_specialist_reviews(
        ["SHOPIFY_POSSIBLE_DUPLICATE_ORDER"]
    )
    assert [specialist.key for specialist, _ in duplicate_roles] == [
        "duplicate_identity",
        "shopify_commerce",
    ]
    assert [types for _, types in duplicate_roles] == [
        ("SHOPIFY_POSSIBLE_DUPLICATE_ORDER",),
        ("SHOPIFY_POSSIBLE_DUPLICATE_ORDER",),
    ]
    assert deferred_types == ()
    assert deferred_reviews == ()


def test_cross_domain_scenarios_select_the_required_complementary_role():
    expected_roles = {
        "TIMING_DIFFERENCE": ["payment_settlement", "bank_treasury"],
        "BANK_VARIANCE": ["bank_treasury", "payment_settlement"],
        "MISSING_DEPOSIT": ["bank_treasury", "payment_settlement"],
        "SHOPIFY_EOD_TOTAL_MISMATCH": ["shopify_commerce", "source_completeness"],
        "SHOPIFY_INCOMPLETE_FEED": ["source_completeness", "shopify_commerce"],
        "SHOPIFY_UNMATCHED_REFUND": ["returns_refunds", "shopify_commerce"],
        "SHOPIFY_REFUND_MANUAL_REVIEW": ["returns_refunds", "shopify_commerce"],
        "SHOPIFY_PARTIAL_REFUND": ["returns_refunds", "shopify_commerce"],
        "SHOPIFY_OVERAGE_REFUND": ["returns_refunds", "shopify_commerce"],
    }

    for exception_type, expected in expected_roles.items():
        selected, deferred_types, deferred_reviews = route_specialist_reviews([exception_type])
        assert [specialist.key for specialist, _ in selected] == expected, exception_type
        assert all(exception_type in scoped_types for _, scoped_types in selected), exception_type
        assert deferred_types == (), exception_type
        assert deferred_reviews == (), exception_type


def test_shopify_order_revision_routes_to_read_only_commerce_specialist():
    selected, deferred_types, deferred_reviews = route_specialist_reviews(
        ["SHOPIFY_ORDER_REVISION_REVIEW"]
    )
    assert [specialist.key for specialist, _ in selected] == ["shopify_commerce"]
    assert selected[0][0].tools.count("list_shopify_order_revisions") == 1
    assert "Never replace the canonical order" in selected[0][0].instructions
    assert "A later received timestamp alone does not prove" in selected[0][0].instructions
    assert "keep freshness inconclusive" in selected[0][0].instructions
    assert deferred_types == ()
    assert deferred_reviews == ()


def test_gl_posting_reference_routes_only_to_sales_audit_finance_handoff():
    for exception_type in ("GL_VARIANCE", "MISSING_GL_POSTING"):
        selected, deferred_types, deferred_reviews = route_specialist_reviews([exception_type])
        assert [specialist.key for specialist, _ in selected] == ["finance_handoff"]
        assert selected[0][0].tools == (
            "get_store_day_totals",
            "list_audited_totals_exports",
        )
        assert (
            "Store Day state, audit version, freshness, sign-off, totals"
            in selected[0][0].instructions
        )
        assert "Do not inspect or infer GL accounts, ledger balances" in selected[0][0].instructions
        assert "Do not recommend a ledger adjustment or export retry" in selected[0][0].instructions
        assert deferred_types == ()
        assert deferred_reviews == ()


def test_cross_domain_co_reviews_are_recorded_when_primary_roles_fill_the_cap():
    selected, deferred_types, deferred_reviews = route_specialist_reviews(
        ["BANK_VARIANCE", "BALANCING_VARIANCE", "SHOPIFY_PARTIAL_REFUND"]
    )

    assert [specialist.key for specialist, _ in selected] == [
        "bank_treasury",
        "total_rule_configuration",
        "returns_refunds",
    ]
    assert deferred_types == ()
    assert deferred_reviews == (
        {"specialist": "payment_settlement", "exception_types": ["BANK_VARIANCE"]},
        {"specialist": "source_completeness", "exception_types": ["BALANCING_VARIANCE"]},
        {"specialist": "shopify_commerce", "exception_types": ["SHOPIFY_PARTIAL_REFUND"]},
    )


def test_cross_domain_co_review_executes_with_complementary_tool_allowlists():
    async def run():
        captured = []

        async def fake_run(*args, **kwargs):
            captured.append(kwargs)
            return {
                "result": {"summary": "Scoped complementary review completed.", "hypotheses": []},
                "trace": {"tool_calls": []},
            }

        case = NS(id="case-cross-domain", store_id="S1", business_date="2026-10-01")
        for exception_type, expected_roles in (
            ("BANK_VARIANCE", ["bank_treasury", "payment_settlement"]),
            ("SHOPIFY_PARTIAL_REFUND", ["returns_refunds", "shopify_commerce"]),
        ):
            captured.clear()
            result = await investigate_for_case(
                None,
                case,
                [NS(exception_type=exception_type, exception_amount=Decimal("10.00"))],
                run_fn=fake_run,
            )
            assert [report["specialist"] for report in result["reports"]] == expected_roles
            assert len(captured) == len(expected_roles)
            assert result["deferred_specialist_reviews"] == []
            toolsets = [set(call["enabled_tools"]) for call in captured]
            if exception_type == "BANK_VARIANCE":
                assert "list_bank_settlement_records" in toolsets[0]
                assert "list_transactions" in toolsets[1]
            else:
                assert "list_shopify_day_totals" in toolsets[1]

        captured.clear()
        duplicate = await investigate_for_case(
            None,
            case,
            [NS(exception_type="SHOPIFY_DUPLICATE_ORDER", exception_amount=Decimal("10.00"))],
            run_fn=fake_run,
        )
        assert [report["specialist"] for report in duplicate["reports"]] == [
            "duplicate_identity",
            "shopify_commerce",
        ]
        assert (
            "complete line/tax/tender/amount/payment fingerprint"
            in captured[1]["specialist_instructions"]
        )

    asyncio.run(run())


def test_co_review_deferral_is_reported_separately_from_primary_coverage():
    selected, deferred_types, deferred_reviews = route_specialist_reviews(
        ["SHOPIFY_DUPLICATE_ORDER"], limit=1
    )
    assert [specialist.key for specialist, _ in selected] == ["duplicate_identity"]
    assert deferred_types == ()
    assert deferred_reviews == (
        {
            "specialist": "shopify_commerce",
            "exception_types": ["SHOPIFY_DUPLICATE_ORDER"],
        },
    )


def test_tender_specialist_receives_reference_lookup_tool():
    async def run():
        captured = []

        async def fake_run(*args, **kwargs):
            captured.append(kwargs)
            return {
                "result": {"summary": "Tender reviewed", "hypotheses": []},
                "trace": {"tool_calls": []},
            }

        case = NS(case_number="C-2", id="case-2", store_id="S1", business_date="2026-10-01")
        plan = await investigate_for_case(
            None,
            case,
            [NS(exception_type="TENDER_NOT_FOUND", exception_amount=Decimal("0"))],
            enabled_tools=[
                "list_transactions",
                "list_transaction_details",
                "lookup_tender_references",
            ],
            run_fn=fake_run,
        )
        assert captured[0]["enabled_tools"] == [
            "list_transaction_details",
            "list_transactions",
            "lookup_tender_references",
        ]
        assert "current governed Tender references" in captured[0]["specialist_instructions"]
        assert plan["reports"][0]["status"] == "Completed"

    asyncio.run(run())


def test_tender_specialist_distinguishes_missing_rows_from_an_unknown_tender_code():
    async def run():
        captured = []

        async def fake_run(*args, **kwargs):
            captured.append(kwargs)
            return {
                "result": {"summary": "Tender evidence reviewed", "hypotheses": []},
                "trace": {"tool_calls": []},
            }

        case = NS(case_number="C-3", id="case-3", store_id="S1", business_date="2026-10-01")
        await investigate_for_case(
            None,
            case,
            [NS(exception_type="TENDER_MISSING", exception_amount=Decimal("10.00"))],
            enabled_tools=[
                "list_transactions",
                "list_transaction_details",
                "lookup_tender_references",
            ],
            run_fn=fake_run,
        )
        instructions = captured[0]["specialist_instructions"]
        assert "no tender rows on a nonzero sale" in instructions
        assert "never infer the tender from the header amount" in instructions

    asyncio.run(run())


def test_pos_specialist_does_not_claim_partial_item_loss_without_source_counts():
    async def run():
        captured = []

        async def fake_run(*args, **kwargs):
            captured.append(kwargs)
            return {
                "result": {"summary": "Item detail reviewed", "hypotheses": []},
                "trace": {"tool_calls": []},
            }

        case = NS(case_number="C-ITEMS", id="case-items", store_id="S1", business_date="2026-10-01")
        await investigate_for_case(
            None,
            case,
            [NS(exception_type="ITEM_DETAIL_MISSING", exception_amount=Decimal("25.00"))],
            enabled_tools=["list_transactions", "list_transaction_details", "get_source_record"],
            run_fn=fake_run,
        )
        instructions = captured[0]["specialist_instructions"].lower()
        assert "list_transaction_details.line_count_checks" in instructions
        assert "matching count verifies count only" in instructions
        assert "completeness is unverified" in instructions
        assert "never invent product lines, quantities, or amounts" in instructions

    asyncio.run(run())


def test_investigation_runs_selected_co_reviews_and_returns_deferred_plan(monkeypatch):
    async def run():
        captured = []

        async def fake_run(*args, **kwargs):
            captured.append(kwargs)
            return {
                "result": {"summary": "Scoped review", "hypotheses": []},
                "trace": {"tool_calls": []},
            }

        case = NS(case_number="C-1", id="case-1", store_id="S1", business_date="2026-10-01")
        missing_refund = await investigate_for_case(
            None,
            case,
            [NS(exception_type="MISSING_REFUND", exception_amount=Decimal("18.00"))],
            run_fn=fake_run,
        )
        assert [kwargs["enabled_tools"] for kwargs in captured] == [
            [
                "get_source_record",
                "get_store_day_totals",
                "list_related_cases",
                "list_related_shopify_decisions",
                "list_transaction_details",
                "list_transactions",
            ],
            [
                "get_source_record",
                "get_store_day_totals",
                "list_bank_settlement_records",
                "list_control_manifests",
                "list_related_cases",
                "list_transaction_details",
                "list_transactions",
            ],
        ]
        assert [report["specialist"] for report in missing_refund["reports"]] == [
            "returns_refunds",
            "bank_treasury",
        ]
        assert (
            "distinguish an explicit pending/late status" in captured[0]["specialist_instructions"]
        )
        assert "list_bank_settlement_records" in captured[1]["enabled_tools"]
        assert missing_refund["deferred_specialist_reviews"] == []

        captured.clear()
        total_variance = await investigate_for_case(
            None,
            case,
            [NS(exception_type="CONFIGURED_RULE_VARIANCE", exception_amount=Decimal("8.00"))],
            run_fn=fake_run,
        )
        assert [report["specialist"] for report in total_variance["reports"]] == [
            "total_rule_configuration",
            "source_completeness",
        ]
        assert "list_configured_rule_definitions" in captured[0]["enabled_tools"]
        assert "execution order" in captured[0]["specialist_instructions"]
        assert (
            "snapshot matches the current non-stale Store Day audit version"
            in captured[0]["specialist_instructions"]
        )
        assert "list_control_manifests" in captured[1]["enabled_tools"]

        captured.clear()
        duplicate = await investigate_for_case(
            None,
            case,
            [
                NS(
                    exception_type="SHOPIFY_POSSIBLE_DUPLICATE_ORDER",
                    exception_amount=Decimal("40.00"),
                )
            ],
            run_fn=fake_run,
            max_cost_usd=0.01,
        )
        assert [report["specialist"] for report in duplicate["reports"]] == [
            "duplicate_identity",
            "shopify_commerce",
        ]
        assert (
            "shared payment reference alone does not prove a duplicate"
            in captured[0]["specialist_instructions"]
        )
        assert "list_shopify_day_totals" in captured[1]["enabled_tools"]
        assert duplicate["deferred_specialist_reviews"] == []

        captured.clear()
        monkeypatch.setitem(agent_settings._current, "specialist_max_per_case", 1)
        capped = await investigate_for_case(
            None,
            case,
            [
                NS(
                    exception_type="SHOPIFY_POSSIBLE_DUPLICATE_ORDER",
                    exception_amount=Decimal("40.00"),
                )
            ],
            run_fn=fake_run,
        )
        assert [report["specialist"] for report in capped["reports"]] == ["duplicate_identity"]
        assert capped["deferred_exception_types"] == []
        assert capped["deferred_specialist_reviews"] == [
            {
                "specialist": "shopify_commerce",
                "exception_types": ["SHOPIFY_POSSIBLE_DUPLICATE_ORDER"],
            }
        ]
        assert "Lead investigator assigned scenario co-review" in render_reports(capped)
        deferred_context = render_deferred_review_context(capped)
        assert (
            "Required scenario co-reviews assigned to this lead investigation" in deferred_context
        )
        assert "list_shopify_order_revisions" in deferred_context
        assert "preserve both orders in totals pending human review" in deferred_context

    asyncio.run(run())


def test_deferred_review_context_is_empty_when_every_specialist_ran():
    assert render_deferred_review_context({"deferred_specialist_reviews": []}) == ""


def test_specialist_calls_use_role_specific_read_only_tools_and_instructions():
    async def run():
        captured = []

        async def fake_run(*args, **kwargs):
            captured.append((args, kwargs))
            return {
                "result": {
                    "summary": "Evidence reviewed.",
                    "hypotheses": [],
                    "missing_evidence": [],
                },
                "trace": {"tool_calls": []},
            }

        case = NS(case_number="C-1", id="case-1", store_id="S1", business_date="2026-10-01")
        exceptions = [
            NS(exception_type="SKU_NOT_FOUND", exception_amount=Decimal("12.00")),
            NS(exception_type="TAX_MISMATCH", exception_amount=Decimal("2.00")),
        ]
        plan = await investigate_for_case(
            None,
            case,
            exceptions,
            enabled_tools=[
                "list_transactions",
                "list_transaction_details",
                "lookup_item_catalog",
                "lookup_tax_code_references",
                "lookup_tender_references",
                "get_source_record",
                "lookup_ontology",
            ],
            run_fn=fake_run,
        )
        assert len(captured) == 2
        assert captured[0][1]["enabled_tools"] == [
            "get_source_record",
            "list_transaction_details",
            "list_transactions",
            "lookup_item_catalog",
        ]
        assert "Role: Product catalog and merchandise" in captured[0][1]["specialist_instructions"]
        assert captured[1][1]["enabled_tools"] == [
            "get_source_record",
            "list_transaction_details",
            "list_transactions",
            "lookup_tax_code_references",
        ]
        assert "Role: Tax and pricing" in captured[1][1]["specialist_instructions"]
        # Two selected specialists divide the 40% share of the default $0.50 cap.
        assert [call[1]["max_cost_usd"] for call in captured] == [0.1, 0.1]
        assert plan["budgeted_cost_usd"] == 0.2
        assert plan["deferred_exception_types"] == []
        assert [report["status"] for report in plan["reports"]] == ["Completed", "Completed"]
        assert all(
            report["result"]["summary"] == "Evidence reviewed." for report in plan["reports"]
        )

    asyncio.run(run())


def test_provider_rate_limit_stops_remaining_specialist_calls_and_reports_coverage_gap():
    async def run():
        calls = []

        async def rate_limited_run(*_args, **_kwargs):
            calls.append("provider call")
            return {
                "result": None,
                "trace": {"failure_code": "provider_rate_limit", "tool_calls": []},
            }

        case = NS(case_number="C-RATE", id="case-rate", store_id="S1", business_date="2026-10-01")
        exceptions = [
            NS(exception_type="SKU_NOT_FOUND", exception_amount=Decimal("12.00")),
            NS(exception_type="TAX_MISMATCH", exception_amount=Decimal("2.00")),
        ]
        plan = await investigate_for_case(None, case, exceptions, run_fn=rate_limited_run)

        assert calls == ["provider call"]
        assert plan["provider_pause_reason"] == "provider_rate_limit"
        assert plan["provider_deferred_exception_types"] == ["TAX_MISMATCH"]
        assert plan["reports"][1]["status"] == "Deferred after provider rate limit"
        narrative = render_reports(plan)
        assert "AI reviews stopped after a provider rate limit" in narrative
        assert "deterministic checks remain active" in narrative
        assert "Remaining exception types: TAX_MISMATCH" in narrative

    asyncio.run(run())
