"""Card rules and statement-backed payment due records."""

from __future__ import annotations

import calendar
import logging
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator
from sqlalchemy import case, delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session
from uuid6 import uuid7

from billzebub.persistence.models import (
    CardPaymentConfig,
    Extraction,
    FinancialAccount,
    FinancialAccountKind,
    PaymentDue,
)

logger = logging.getLogger(__name__)

SOURCE_EDITED = "edited"
SOURCE_STATEMENT = "from statement"
SOURCE_RULE = "estimated from rule"


class NextDueWire(BaseModel):
    date: date
    source: str


class CardPaymentWire(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")
    network: str | None = Field(default=None, max_length=20)
    colour: str | None = Field(default=None, max_length=32)
    statement_close_day: int | None = Field(default=None, ge=1, le=31)
    due_rule_kind: Literal["fixed_day", "days_after_close"] | None = None
    due_day_of_month: int | None = Field(default=None, ge=1, le=31)
    due_days_after_close: int | None = Field(default=None, ge=0)
    reminders_enabled: bool = False
    remind_on_due_day: bool = True
    remind_when_overdue: bool = True
    reminder_lead_days: list[StrictInt] = Field(default_factory=lambda: [5, 1], max_length=5)
    next_due: list[NextDueWire] = Field(default_factory=list)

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

    def persisted(self) -> dict[str, object]:
        return self.model_dump(exclude={"next_due"})


def _day_in_month(month_index: int, day: int) -> date:
    year, month = divmod(month_index, 12)
    return date(year, month + 1, min(day, calendar.monthrange(year, month + 1)[1]))


def _clamp_day(value: date, day: int) -> date:
    return date(value.year, value.month, min(day, calendar.monthrange(value.year, value.month)[1]))


def next_cycles(rule: CardPaymentWire, today: date) -> list[tuple[date, date]]:
    """Next two unpaid dates; a fixed day on/before close belongs to next month.

    Without a close day, the due date itself is the cycle key. With one, use
    the actual clamped close date so a later statement can fill that cycle.
    """
    rule.validate_rule()
    if rule.due_rule_kind is None:
        return []

    month_index = today.year * 12 + today.month - 1
    # Include earlier closes whose due dates are still ahead (including long rules).
    lookback = (rule.due_days_after_close or 0) // 28 + 2
    result = []
    for index in range(month_index - lookback, month_index + 4):
        close = _day_in_month(index, rule.statement_close_day or rule.due_day_of_month or 1)
        if rule.due_rule_kind == "days_after_close":
            due = close + timedelta(days=rule.due_days_after_close or 0)
        else:
            due = _day_in_month(index, rule.due_day_of_month or 1)
            if rule.statement_close_day is not None and due <= close:
                due = _day_in_month(index + 1, rule.due_day_of_month or 1)
        if due >= today:
            result.append((close if rule.statement_close_day else due, due))
        if len(result) == 2:
            break
    return result


def due_date_for_cycle(rule: CardPaymentWire, cycle_key: date) -> date:
    rule.validate_rule()
    if rule.due_rule_kind == "days_after_close":
        return cycle_key + timedelta(days=rule.due_days_after_close or 0)
    if rule.due_rule_kind == "fixed_day" and rule.statement_close_day is None:
        return cycle_key
    if rule.due_rule_kind == "fixed_day":
        due = _clamp_day(cycle_key, rule.due_day_of_month or 1)
        if due <= cycle_key:
            month_index = cycle_key.year * 12 + cycle_key.month
            due = _day_in_month(month_index, rule.due_day_of_month or 1)
        return due
    return cycle_key


class CycleSource(Protocol):
    period_end: date | None
    payment_due_date: date | None


def cycle_key_for_extraction(rule: CardPaymentWire | None, extraction: CycleSource) -> date:
    """Key a statement onto the same cycle as a rule-estimated payment_due row.

    A Citi fallback that copied Payment Due Date into period_end is not used as
    the cycle key when a close-day rule can be inverted from the due date.
    """
    period_end = extraction.period_end
    if period_end is None:
        raise ValueError("extraction is missing a cycle end")
    if rule is None or rule.due_rule_kind is None:
        return period_end
    due = extraction.payment_due_date
    if rule.statement_close_day is None:
        return due or period_end
    if due is not None and period_end == due:
        if rule.due_rule_kind == "days_after_close":
            close = due - timedelta(days=rule.due_days_after_close or 0)
            return _clamp_day(close, rule.statement_close_day)
        if rule.due_rule_kind == "fixed_day":
            close_this_month = _clamp_day(due, rule.statement_close_day)
            if due <= close_this_month:
                previous = date(due.year, due.month, 1) - timedelta(days=1)
                return _clamp_day(previous, rule.statement_close_day)
            return close_this_month
    return _clamp_day(period_end, rule.statement_close_day)


def due_source(due: PaymentDue, extraction: Extraction | None, field: str) -> str:
    if field == "due_date":
        if due.due_date_manual:
            return SOURCE_EDITED
        if extraction is not None and extraction.payment_due_date is not None:
            return SOURCE_STATEMENT
        return SOURCE_RULE
    if due.amount_manual:
        return SOURCE_EDITED
    if extraction is None:
        return SOURCE_RULE
    if field == "minimum_due":
        return SOURCE_STATEMENT if extraction.minimum_due is not None else SOURCE_RULE
    return SOURCE_STATEMENT if due.statement_balance is not None else SOURCE_RULE


def payment_status(due: PaymentDue, today: date) -> str:
    if due.paid_at is not None:
        return "paid"
    if due.due_date == today:
        return "due_today"
    if due.due_date < today:
        return "overdue"
    return "upcoming"


def next_due_wires(
    session: Session, account_id: object, rule: CardPaymentWire, today: date
) -> list[NextDueWire]:
    wires: list[NextDueWire] = []
    for cycle, due_date in next_cycles(rule, today):
        row = session.scalar(
            select(PaymentDue).where(
                PaymentDue.financial_account_id == account_id,
                PaymentDue.cycle_key == cycle,
            )
        )
        extraction = (
            session.get(Extraction, row.extraction_id) if row and row.extraction_id else None
        )
        source = due_source(row, extraction, "due_date") if row else SOURCE_RULE
        wires.append(NextDueWire(date=row.due_date if row else due_date, source=source))
    return wires


def materialize_cycles(
    session: Session, account: FinancialAccount, rule: CardPaymentWire, today: date
) -> None:
    upcoming = next_cycles(rule, today)
    keep = {cycle for cycle, _due in upcoming}
    session.execute(
        delete(PaymentDue).where(
            PaymentDue.financial_account_id == account.id,
            PaymentDue.extraction_id.is_(None),
            PaymentDue.due_date_manual.is_(False),
            PaymentDue.amount_manual.is_(False),
            PaymentDue.paid_at.is_(None),
            PaymentDue.cycle_key.not_in(keep) if keep else PaymentDue.cycle_key.is_not(None),
        )
    )
    for cycle, due in upcoming:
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


def accept_payment_due(
    session: Session,
    account: FinancialAccount,
    extraction: Extraction,
    *,
    amount_to_pay: Decimal | None = None,
) -> None:
    if account.kind != FinancialAccountKind.CREDIT_CARD or extraction.period_end is None:
        return
    config = session.get(CardPaymentConfig, account.id)
    rule = CardPaymentWire.model_validate(config) if config is not None else None
    cycle_key = cycle_key_for_extraction(rule, extraction)
    balance = amount_to_pay if amount_to_pay is not None else extraction.closing_balance
    if (
        amount_to_pay is not None
        and extraction.closing_balance is not None
        and amount_to_pay != extraction.closing_balance
    ):
        logger.warning("amount_to_pay differs from closing_balance")
    due = session.scalar(
        select(PaymentDue).where(
            PaymentDue.financial_account_id == account.id,
            PaymentDue.cycle_key == cycle_key,
        )
    )
    if extraction.payment_due_date is None:
        # A blank due date must not erase an existing rule's date.
        if due is not None and not due.amount_manual:
            due.statement_balance = balance
            due.minimum_due = extraction.minimum_due
            due.extraction_id = extraction.id
        return
    statement = insert(PaymentDue).values(
        id=uuid7(),
        financial_account_id=account.id,
        cycle_key=cycle_key,
        due_date=extraction.payment_due_date,
        statement_balance=balance,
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
