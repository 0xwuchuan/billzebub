"""Card rules and statement-backed payment due records."""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator
from sqlalchemy import case
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session
from uuid6 import uuid7

from billzebub.persistence.models import (
    Extraction,
    FinancialAccount,
    FinancialAccountKind,
    PaymentDue,
)


class CardPaymentWire(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")
    network: str | None = Field(default=None, max_length=20)
    colour: str | None = Field(default=None, max_length=32)
    statement_close_day: int | None = Field(default=None, ge=1, le=31)
    due_rule_kind: Literal["fixed_day", "days_after_close"] | None = None
    due_day_of_month: int | None = Field(default=None, ge=1, le=31)
    due_days_after_close: int | None = Field(default=None, ge=0)
    reminders_enabled: bool = False
    reminder_lead_days: list[StrictInt] = Field(default_factory=lambda: [5, 1], max_length=5)

    @field_validator("reminder_lead_days")
    @classmethod
    def lead_days(cls, value: list[int]) -> list[int]:
        if any(day < 0 or day > 31 for day in value):
            raise ValueError("lead days must be between 0 and 31")
        return sorted(set(value), reverse=True)

    def validate_rule(self) -> None:
        if self.due_rule_kind == "fixed_day":
            valid = self.due_day_of_month is not None and self.due_days_after_close is None
        elif self.due_rule_kind == "days_after_close":
            valid = (
                self.statement_close_day is not None
                and self.due_days_after_close is not None
                and self.due_day_of_month is None
            )
        else:
            valid = self.due_day_of_month is None and self.due_days_after_close is None
        if not valid:
            raise ValueError("inconsistent payment due rule")


def next_cycles(rule: CardPaymentWire, today: date) -> list[tuple[date, date]]:
    """Next two unpaid dates; a fixed day on/before close belongs to next month.

    Without a close day, the due date itself is the cycle key. With one, use
    the actual clamped close date so a later statement can fill that cycle.
    """
    rule.validate_rule()
    if rule.due_rule_kind is None:
        return []

    def day_in_month(month_index: int, day: int) -> date:
        year, month = divmod(month_index, 12)
        return date(year, month + 1, min(day, calendar.monthrange(year, month + 1)[1]))

    month_index = today.year * 12 + today.month - 1
    # Include earlier closes whose due dates are still ahead (including long rules).
    lookback = (rule.due_days_after_close or 0) // 28 + 2
    result = []
    for index in range(month_index - lookback, month_index + 4):
        close = day_in_month(index, rule.statement_close_day or rule.due_day_of_month or 1)
        if rule.due_rule_kind == "days_after_close":
            due = close + timedelta(days=rule.due_days_after_close or 0)
        else:
            due = day_in_month(index, rule.due_day_of_month or 1)
            if rule.statement_close_day is not None and due <= close:
                due = day_in_month(index + 1, rule.due_day_of_month or 1)
        if due >= today:
            result.append((close if rule.statement_close_day else due, due))
        if len(result) == 2:
            break
    return result


def materialize_cycles(
    session: Session, account: FinancialAccount, rule: CardPaymentWire, today: date
) -> None:
    for cycle, due in next_cycles(rule, today):
        statement = insert(PaymentDue).values(
            id=uuid7(),
            financial_account_id=account.id,
            cycle_key=cycle,
            due_date=due,
            currency=account.default_currency,
        )
        session.execute(
            statement.on_conflict_do_update(
                index_elements=[PaymentDue.financial_account_id, PaymentDue.cycle_key],
                set_={"due_date": due},
                where=PaymentDue.due_date_manual.is_(False) & PaymentDue.extraction_id.is_(None),
            )
        )


def accept_payment_due(session: Session, account: FinancialAccount, extraction: Extraction) -> None:
    if account.kind != FinancialAccountKind.CREDIT_CARD or extraction.period_end is None:
        return
    if extraction.payment_due_date is None:
        # A blank due date must not erase an existing rule's date.
        from sqlalchemy import select

        due = session.scalar(
            select(PaymentDue).where(
                PaymentDue.financial_account_id == account.id,
                PaymentDue.cycle_key == extraction.period_end,
            )
        )
        if due is not None and not due.amount_manual:
            due.statement_balance = extraction.closing_balance
            due.minimum_due = extraction.minimum_due
            due.extraction_id = extraction.id
        return
    statement = insert(PaymentDue).values(
        id=uuid7(),
        financial_account_id=account.id,
        cycle_key=extraction.period_end,
        due_date=extraction.payment_due_date,
        statement_balance=extraction.closing_balance,
        minimum_due=extraction.minimum_due,
        currency=extraction.statement_currency or account.default_currency,
        extraction_id=extraction.id,
    )
    session.execute(
        statement.on_conflict_do_update(
            index_elements=[PaymentDue.financial_account_id, PaymentDue.cycle_key],
            set_={
                "due_date": case(
                    (PaymentDue.due_date_manual, PaymentDue.due_date),
                    else_=statement.excluded.due_date,
                ),
                "statement_balance": case(
                    (PaymentDue.amount_manual, PaymentDue.statement_balance),
                    else_=statement.excluded.statement_balance,
                ),
                "minimum_due": case(
                    (PaymentDue.amount_manual, PaymentDue.minimum_due),
                    else_=statement.excluded.minimum_due,
                ),
                "extraction_id": extraction.id,
            },
        )
    )
