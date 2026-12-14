from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from billzebub.card_payments import CardPaymentWire, cycle_key_for_extraction, next_cycles
from billzebub.payment_reminders import (
    PaymentReminderScheduler,
    reminder_body,
    reminder_payload,
    reminder_slot,
    reminder_title,
)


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


def test_reminder_slot_honours_due_day_and_overdue_toggles() -> None:
    today = date(2026, 12, 6)
    assert reminder_slot(today, today, [5, 1], remind_on_due_day=False) is None
    assert (
        reminder_slot(today - timedelta(days=1), today, [5, 1], remind_when_overdue=False) is None
    )
    assert reminder_slot(today, today, [5, 1], remind_on_due_day=True) == "due_day"


def test_citi_fallback_cycle_key_matches_rule_estimated_row() -> None:
    rule = CardPaymentWire(
        statement_close_day=20, due_rule_kind="days_after_close", due_days_after_close=21
    )
    extraction = SimpleNamespace(period_end=date(2026, 12, 11), payment_due_date=date(2026, 12, 11))
    assert cycle_key_for_extraction(rule, extraction) == date(2026, 11, 20)
    assert next_cycles(rule, date(2026, 11, 21))[0] == (date(2026, 11, 20), date(2026, 12, 11))


def test_cycle_key_uses_close_day_in_statement_month_when_dates_differ() -> None:
    rule = CardPaymentWire(
        statement_close_day=20, due_rule_kind="days_after_close", due_days_after_close=21
    )
    extraction = SimpleNamespace(period_end=date(2026, 11, 21), payment_due_date=date(2026, 12, 11))
    assert cycle_key_for_extraction(rule, extraction) == date(2026, 11, 20)


def test_cycle_key_without_close_day_uses_payment_due_date() -> None:
    rule = CardPaymentWire(due_rule_kind="fixed_day", due_day_of_month=15)
    extraction = SimpleNamespace(period_end=date(2026, 7, 26), payment_due_date=date(2026, 8, 15))
    assert cycle_key_for_extraction(rule, extraction) == date(2026, 8, 15)


def test_push_copy_title_body_and_deep_link() -> None:
    from decimal import Decimal
    from uuid import uuid4

    today = date(2026, 12, 6)
    due = SimpleNamespace(
        id=uuid4(),
        due_date=date(2026, 12, 11),
        statement_balance=Decimal("1234.56"),
        minimum_due=Decimal("50"),
        currency="SGD",
    )
    account = SimpleNamespace(display_name="Citi PremierMiles Extra Rewards")
    payload = reminder_payload(account, due, today)  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]
    assert payload["title"] == "Citi PremierMiles Ex… due in 5 days"
    assert payload["body"] == "SGD 1,234.56 (min SGD 50.00) · due Fri 11 Dec"
    assert payload["url"] == f"/#/accounts/payments/{due.id}"
    assert payload["tag"] == f"due-{due.id}"
    assert reminder_title("Card", date(2026, 12, 7), today) == "Card due tomorrow"
    assert reminder_title("Card", today, today) == "Card due today"
    assert reminder_title("Card", date(2026, 12, 5), today) == "Card was due yesterday"
    empty = SimpleNamespace(
        due_date=date(2026, 12, 11), statement_balance=None, minimum_due=None, currency="SGD"
    )
    assert reminder_body(empty, today) == "Amount not available yet · due Fri 11 Dec"  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]
    overdue = SimpleNamespace(
        due_date=date(2026, 12, 5),
        statement_balance=Decimal("10"),
        minimum_due=None,
        currency="SGD",
    )
    assert reminder_body(overdue, today) == "Still unpaid · SGD 10.00 · was due Sat 5 Dec"  # type: ignore[arg-type]  # ty: ignore[invalid-argument-type]
