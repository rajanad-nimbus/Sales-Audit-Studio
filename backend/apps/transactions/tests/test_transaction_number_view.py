"""The POS transaction number is the auditor's key for matching a receipt or a missing number."""

from types import SimpleNamespace

from apps.transactions.views import row_view


class Transaction(SimpleNamespace):
    """Only the fields a test names; every other column reads as empty."""

    def __getattr__(self, name):
        return None


def test_the_transaction_view_carries_the_source_transaction_number():
    transaction = Transaction(
        id="tx",
        store_id="9804",
        register_id="001",
        transaction_number="134",
        transaction_type="Sale",
        signed_amount=10,
        currency="USD",
        customer_details={},
        customer_attributes={},
        user_references={},
        paid_out_details={},
    )
    assert row_view(transaction, None)["transaction_number"] == "134"
