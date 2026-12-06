from datetime import UTC, date, datetime, timedelta

import pytest

from billzebub.card_payments import CardPaymentWire, next_cycles
from billzebub.payment_reminders import PaymentReminderScheduler, reminder_slot


@pytest.mark.parametrize(
    ("offset", "expected"),
    [(5, "lead:5"), (1, "lead:1"), (0, "due_day"), (-1, "overdue:1"), (-2, None), (3, None)],
)
def test_reminder_slot_selection(offset: int, expected: str | None) -> None:
    today = date(2026, 12, 6)
    assert reminder_slot(today + timedelta(days=offset), today, [5, 1, 0]) == expected


def test_scheduler_fires_at_0900_sgt() -> None:
    scheduler = PaymentReminderScheduler()
    assert scheduler.catchup_date(datetime(2026, 12, 6, 0, 59, tzinfo=UTC)) is None
    assert scheduler.catchup_date(datetime(2026, 12, 6, 1, tzinfo=UTC)) == "2026-12-06"
    assert scheduler.catchup_date(datetime(2026, 12, 6, 5, tzinfo=UTC)) is None
    assert (
        PaymentReminderScheduler().catchup_date(datetime(2026, 12, 6, 15, tzinfo=UTC))
        == "2026-12-06"
    )


def test_next_cycles_february_31_clamp() -> None:
    rule = CardPaymentWire(due_rule_kind="fixed_day", due_day_of_month=31)
    assert next_cycles(rule, date(2026, 2, 1)) == [
        (date(2026, 2, 28), date(2026, 2, 28)),
        (date(2026, 3, 31), date(2026, 3, 31)),
    ]
    rule = CardPaymentWire(
        statement_close_day=31, due_rule_kind="days_after_close", due_days_after_close=5
    )
    assert next_cycles(rule, date(2028, 2, 10)) == [
        (date(2028, 2, 29), date(2028, 3, 5)),
        (date(2028, 3, 31), date(2028, 4, 5)),
    ]


def test_fixed_day_uses_prior_close_cycle() -> None:
    rule = CardPaymentWire(statement_close_day=20, due_rule_kind="fixed_day", due_day_of_month=5)
    assert next_cycles(rule, date(2026, 12, 1)) == [
        (date(2026, 11, 20), date(2026, 12, 5)),
        (date(2026, 12, 20), date(2027, 1, 5)),
    ]
