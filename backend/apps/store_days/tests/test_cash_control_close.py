"""Exercise cash-control status against the clean RTLOG store-day close path."""

import json
from decimal import Decimal

import pytest
from apps.cash.routes import CashControlBody, CashDepositBody, declare_cash, record_deposit
from apps.ingest import reconciliation
from apps.ingest.contracts import PosLogRequest
from apps.ingest.models import SourceSetting
from apps.ingest.routes import ingest_pos_log
from apps.ingest.service import ingest
from apps.store_days import automation
from apps.store_days.readiness import readiness
from apps.store_days.tests.test_clean_rtlog_narrative import DAY, FIXTURES
from apps.store_days.tests.test_store_day_agent import day_of, run_with_db
from apps.totals.client_totals import CLIENT_TOTALS
from models import AuditTotal, AuditTotalDefinition, CashControl, CashDeposit, FoundationReference
from sqlalchemy import select


@pytest.mark.parametrize(
    ("count", "deposited"), [("20", "20"), ("19", "19"), ("20", "19"), ("19", "18")]
)
@pytest.mark.parametrize("pos_declared", ["20", "19"])
def test_cash_control_and_deposit_discrepancies_on_store_day_close(
    count, deposited, pos_declared, install_controls
):
    from integrations.ontology.audit_controls import TotalRule
    from models import Case

    install_controls(
        total_rules=[
            TotalRule(
                id="cash-variance",
                name="Cash POS variance",
                total_name="Configured: CASHO",
                balance_level="Store",
                comparison="ABS_GT",
                threshold=Decimal("0"),
                threshold_currency="USD",
                severity="High",
            )
        ]
    )

    async def scenario(db):
        db.add_all(
            [
                SourceSetting(source_system="POS", require_day_close=True),
                SourceSetting(
                    source_system="Shopify",
                    sync_frequency="daily",
                    sync_time="23:59",
                    sync_timezone="UTC",
                ),
                FoundationReference(
                    id="store",
                    category="Store",
                    code="9753",
                    name="Store",
                    active=True,
                    attributes={"area": 4500},
                ),
                FoundationReference(
                    id="item", category="Item", code="QA-CLEAN-SHIRT", name="Shirt", active=True
                ),
            ]
        )
        db.add_all(AuditTotalDefinition(**definition, revision=1) for definition in CLIENT_TOTALS)
        await db.flush()
        content = (FIXTURES / "RTLOG_9753_20261119.DAT").read_text()
        if pos_declared == "19":
            lines = content.splitlines()
            index = next(i for i, line in enumerate(lines) if "CASHP" in line)
            lines[index] = lines[index].replace("P00000000000000200000", "P00000000000000190000")
            content = "\n".join(lines)
        first = await ingest_pos_log(
            PosLogRequest(
                format="rtlog",
                delivery_id="clean",
                content=content,
            ),
            db,
            {"user": "it", "role": "it"},
        )
        assert first["sales_and_returns"]["canonical_created"] == 1
        for system, records in json.loads(
            (FIXTURES / "clean-supporting-feeds.json").read_text()
        ).items():
            await ingest(db, system, f"feed-{system}", records)
        await reconciliation.reconcile(db, DAY)
        await db.commit()
        await automation.open_days_with_data(db, DAY)
        declaration = await declare_cash(
            CashControlBody(
                store_id="9753", business_date=DAY, register_id="001", declared_cash=Decimal(count)
            ),
            db,
            {"user": "finance", "role": "finance"},
        )
        cash = await db.get(CashControl, declaration["id"])
        assert (cash.expected_amount, cash.variance_amount, cash.status) == (
            Decimal("20"),
            Decimal("20") - Decimal(count),
            "Balanced" if count == "20" else "Over/Short",
        )
        deposit = await record_deposit(
            CashDepositBody(
                store_id="9753",
                business_date=DAY,
                deposit_reference="synthetic",
                deposited_amount=Decimal(deposited),
            ),
            db,
            {"user": "finance", "role": "finance"},
        )
        bank = await db.get(CashDeposit, deposit["id"])
        assert bank.variance_amount == Decimal(count) - Decimal(deposited)
        assert bank.status == ("Balanced" if count == deposited else "Over/Short")
        result = await automation.run_store_day_agent(db, DAY)
        day = await day_of(db, "9753", DAY)
        view = (await readiness(db, [day]))[day.id]
        cases = (
            (
                await db.execute(
                    select(Case).where(Case.case_type == "Rule breach: Cash POS variance")
                )
            )
            .scalars()
            .all()
        )
        assert result["closed"] == 1, (result, view)
        assert day.status == "Closed"
        if pos_declared == "20":
            assert view["audit"]["state"] == "Clean"
            assert not cases
        else:
            assert view["audit"]["state"] == "Needs attention"
            assert len(cases) == 1 and cases[0].status == "Open"
            assert cases[0].total_exception_amount == Decimal("1")
        totals = (
            (
                await db.execute(
                    select(AuditTotal).where(
                        AuditTotal.store_day_id == day.id,
                        AuditTotal.audit_version == day.audit_version,
                        AuditTotal.total_name.in_(
                            ["Configured: CASH", "Configured: CASHP", "Configured: CASHO"]
                        ),
                        AuditTotal.level == "Store",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert {row.total_name: row.calculated_amount for row in totals} == {
            "Configured: CASH": Decimal("20"),
            "Configured: CASHP": Decimal(pos_declared),
            "Configured: CASHO": Decimal("20") - Decimal(pos_declared),
        }
        await db.refresh(cash)
        assert cash.status == ("Balanced" if count == "20" else "Over/Short")
        await db.refresh(bank)
        assert bank.status == ("Balanced" if count == deposited else "Over/Short")

    run_with_db(scenario)
