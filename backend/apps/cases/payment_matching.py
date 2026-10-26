"""Deterministic links between a POS payment event and its settlement observations."""


def linked_payment_observation(
    expected, observed, *, expected_amount=None, amount_tolerance=0
) -> bool:
    """Require a shared stable reference, currency, and amount within the allowed tolerance."""
    amount = expected.signed_amount if expected_amount is None else expected_amount
    if (
        expected.currency != observed.currency
        or abs(abs(amount) - abs(observed.signed_amount)) > amount_tolerance
    ):
        return False
    for field in ("payment_reference", "settlement_reference"):
        expected_reference = (getattr(expected, field) or "").strip().casefold()
        observed_reference = (getattr(observed, field) or "").strip().casefold()
        if expected_reference and expected_reference == observed_reference:
            return True
    return False
