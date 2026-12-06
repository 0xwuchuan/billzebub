"""Daily card reminders with persistent per-cycle slot deduplication."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session
from uuid6 import uuid7

from billzebub.persistence.models import (
    CardPaymentConfig,
    FinancialAccount,
    PaymentDue,
    PushSendLog,
    PushSubscription,
)
from billzebub.web_push import PushDeliveryError, PushSender

PAYMENT_REMINDER_JOB = "send_payment_due_reminders"


@dataclass
class PaymentReminderScheduler:
    hour: int = 9
    timezone: ZoneInfo = field(default_factory=lambda: ZoneInfo("Asia/Singapore"))
    _queued_dates: set[date] = field(default_factory=set)

    def catchup_date(self, now: datetime) -> str | None:
        local = now.astimezone(self.timezone)
        if local.hour < self.hour or local.date() in self._queued_dates:
            return None
        self._queued_dates.add(local.date())
        return local.date().isoformat()


def reminder_slot(due_date: date, today: date, lead_days: list[int]) -> str | None:
    days = (due_date - today).days
    if days == 0:
        return "due_day"
    if days == -1:
        return "overdue:1"
    if days > 0 and days in lead_days:
        return f"lead:{days}"
    return None


def _amount(value: Decimal | None, currency: str) -> str:
    if value is None:
        return "-"
    prefix = "S$" if currency == "SGD" else f"{currency} "
    return f"{prefix}{abs(value):,.2f}"


def send_payment_due_reminders(
    session: Session,
    sender: PushSender,
    today: date,
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> None:
    if not sender.enabled:
        return
    records = session.execute(
        select(PaymentDue, FinancialAccount, CardPaymentConfig)
        .join(FinancialAccount, FinancialAccount.id == PaymentDue.financial_account_id)
        .join(CardPaymentConfig, CardPaymentConfig.financial_account_id == FinancialAccount.id)
        .where(PaymentDue.paid_at.is_(None), CardPaymentConfig.reminders_enabled.is_(True))
    ).all()
    subscriptions = session.scalars(
        select(PushSubscription).where(PushSubscription.disabled_at.is_(None))
    ).all()
    if not subscriptions:
        # Leave slots unclaimed so a device subscribed later today still gets them.
        return
    for due, account, config in records:
        slot = reminder_slot(due.due_date, today, config.reminder_lead_days)
        if slot is None:
            continue
        log_id = session.scalar(
            insert(PushSendLog)
            .values(
                id=uuid7(),
                payment_due_id=due.id,
                slot=slot,
                due_date=due.due_date,
                run_date=today,
                sent_count=0,
            )
            .on_conflict_do_nothing(index_elements=[PushSendLog.payment_due_id, PushSendLog.slot])
            .returning(PushSendLog.id)
        )
        if log_id is None:
            continue
        days = (due.due_date - today).days
        timing = "due today" if days == 0 else "overdue" if days < 0 else f"due in {days} days"
        body = f"{account.display_name} {timing}: {_amount(due.statement_balance, due.currency)}"
        if due.minimum_due is not None:
            body += f" (min {_amount(due.minimum_due, due.currency)})"
        payload = {
            "title": "Card payment reminder",
            "body": body,
            "url": f"/?payment_due={due.id}",
            "tag": f"payment-due:{due.id}:{slot}",
        }
        sent_count = 0
        for subscription in subscriptions:
            if subscription.disabled_at is not None:
                continue
            try:
                sender.send(subscription, payload)
            except PushDeliveryError as error:
                if error.status_code in {404, 410}:
                    subscription.disabled_at = clock()
            else:
                subscription.last_success_at = clock()
                sent_count += 1
        log = session.get(PushSendLog, log_id)
        assert log is not None
        log.sent_count = sent_count
