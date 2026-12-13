"""Count the standard tender totals on tender records, not on a transaction's one primary tender.

A sale paid with two tenders was counted wholly under the larger one, so TEND_CASH, TEND_CARD and the rest could
disagree with the tenders actually taken. Only the untouched system rows are changed; an edited total is left alone.
"""

import json

import sqlalchemy as sa
from alembic import op

revision = "0192"
down_revision = "0191"
branch_labels = None
depends_on = None

TENDERS = ("Cash", "Card", "Voucher", "GiftCard", "StoreCredit")
JOINS = [{"parent_realm": "Transaction", "child_realm": "Tender"}]
PARAMETERS = [{"realm": "Tender", "field": "amount"}]


def restrictions(tender: str) -> list[dict]:
    return [{"realm": "Tender", "field": "tender_type", "operator": "eq", "value": tender}]


def upgrade() -> None:
    for tender in TENDERS:
        op.execute(
            sa.text(
                "UPDATE audit_total_definitions SET tender_type = NULL, "
                "realms = CAST(:realms AS JSON), joins = CAST(:joins AS JSON), "
                "parameters = CAST(:parameters AS JSON), restrictions = CAST(:restrictions AS JSON) "
                "WHERE name = :name AND revision = 1 AND updated_by = 'system' AND tender_type = :tender"
            ).bindparams(
                name=f"TEND_{tender.upper()}",
                tender=tender,
                realms=json.dumps(["Transaction", "Tender"]),
                joins=json.dumps(JOINS),
                parameters=json.dumps(PARAMETERS),
                restrictions=json.dumps(restrictions(tender)),
            )
        )


def downgrade() -> None:
    for tender in TENDERS:
        op.execute(
            sa.text(
                "UPDATE audit_total_definitions SET tender_type = :tender, "
                "realms = CAST('[]' AS JSON), joins = CAST('[]' AS JSON), "
                "parameters = CAST('[]' AS JSON), restrictions = CAST('[]' AS JSON) "
                "WHERE name = :name AND revision = 1 AND updated_by = 'system' "
                "AND tender_type IS NULL AND restrictions::text = :restrictions"
            ).bindparams(
                name=f"TEND_{tender.upper()}",
                tender=tender,
                restrictions=json.dumps(restrictions(tender)),
            )
        )
