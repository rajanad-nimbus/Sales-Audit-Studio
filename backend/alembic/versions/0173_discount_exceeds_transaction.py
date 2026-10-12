"""Define the transaction discount-over-amount finding."""

from alembic import op
import sqlalchemy as sa

revision = "0173"
down_revision = "0172"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        sa.text(
            "INSERT INTO sales_audit_error_definitions "
            "(code, description, short_description, form, tab, recommended_solution) "
            "SELECT 'DISCOUNT_EXCEEDS_TRANSACTION', "
            "'An approved audit rule found that recorded transaction discounts exceed the Sale amount.', "
            "'Discount exceeds transaction amount', 'Transaction', 'Discounts', "
            "'Compare the full POS transaction with its coupon and discount records; request corrected source detail when they disagree, then re-audit.' "
            "WHERE NOT EXISTS (SELECT 1 FROM sales_audit_error_definitions "
            "WHERE code = 'DISCOUNT_EXCEEDS_TRANSACTION')"
        )
    )


def downgrade():
    op.execute(
        sa.text(
            "DELETE FROM sales_audit_error_definitions "
            "WHERE code = 'DISCOUNT_EXCEEDS_TRANSACTION'"
        )
    )
