from datetime import UTC, datetime

from apps.store_days import automation


def test_window_only_open_at_end_of_day(monkeypatch):
    monkeypatch.setattr(automation, "BANK_SETTLEMENT_WINDOW_START", "23:00")
    monkeypatch.setattr(automation, "BANK_SETTLEMENT_WINDOW_MINUTES", 120)
    monkeypatch.setattr(automation, "BANK_SETTLEMENT_WINDOW_TZ", "UTC")

    def at(d, h, m):
        return datetime(2026, 12, d, h, m, tzinfo=UTC)

    assert automation.bank_settlement_window_date(at(13, 12, 0)) is None
    assert automation.bank_settlement_window_date(at(13, 22, 59)) is None
    assert automation.bank_settlement_window_date(at(13, 23, 0)) == "2026-12-13"
    assert automation.bank_settlement_window_date(at(14, 0, 30)) == "2026-12-13"
    assert automation.bank_settlement_window_date(at(14, 1, 0)) is None
