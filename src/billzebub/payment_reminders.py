"""Daily card reminders with persistent per-cycle slot deduplication."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID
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
_NAME_LIMIT = 20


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


def reminder_slot(
    due_date: date,
    today: date,
    lead_days: list[int],
    *,
    remind_on_due_day: bool = True,
    remind_when_overdue: bool = True,
) -> str | None:
    days = (due_date - today).days
    if days == 0:
        return "due_day" if remind_on_due_day else None
    if days == -1:
        return "overdue:1" if remind_when_overdue else None
    if days > 0 and days in lead_days:
        return f"lead:{days}"
    return None


def _capped_name(value: str) -> str:
    if len(value) <= _NAME_LIMIT:
        return value
    return f"{value[:_NAME_LIMIT]}…"


def _day_label(value: date) -> str:
    return f"{value.strftime('%a')} {value.day} {value.strftime('%b')}"


def _amount(value: Decimal, currency: str) -> str:
    return f"{currency} {abs(value):,.2f}"


def reminder_title(display_name: str, due_date: date, today: date) -> str:
    name = _capped_name(display_name)
    days = (due_date - today).days
    if days == 1:
        return f"{name} due tomorrow"
    if days == 0:
        return f"{name} due today"
    if days == -1:
        return f"{name} was due yesterday"
    if days > 1:
        unit = "day" if days == 1 else "days"
        return f"{name} due in {days} {unit}"
    return f"{name} was due yesterday"


def reminder_body(due: PaymentDue, today: date) -> str:
    days = (due.due_date - today).days
    due_label = _day_label(due.due_date)
    if due.statement_balance is None:
        amount_clause = "Amount not available yet"
    else:
        amount_clause = _amount(due.statement_balance, due.currency)
        if due.minimum_due is not None:
            amount_clause += f" (min {_amount(due.minimum_due, due.currency)})"
    if days == 0:
        return f"{amount_clause} · due today, {due_label}"
    if days < 0:
        return f"Still unpaid · {amount_clause} · was due {due_label}"
    return f"{amount_clause} · due {due_label}"


def reminder_payload(account: FinancialAccount, due: PaymentDue, today: date) -> dict[str, str]:
    return {
        "title": reminder_title(account.display_name, due.due_date, today),
        "body": reminder_body(due, today),
        "url": f"/#/accounts/payments/{due.id}",
        "tag": f"due-{due.id}",
    }


def test_notification_payload() -> dict[str, str]:
    return {
        "title": "billzebub",
        "body": "Test notification — reminders are working on this iPhone.",
        "url": "/#/settings/notifications",
        "tag": "test-notification",
    }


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
        slot = reminder_slot(
            due.due_date,
            today,
            config.reminder_lead_days,
            remind_on_due_day=config.remind_on_due_day,
            remind_when_overdue=config.remind_when_overdue,
        )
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
        payload = reminder_payload(account, due, today)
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


def send_test_notification(
    session: Session,
    sender: PushSender,
    subscription_id: UUID,
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> str:
    """Return 'sent', or a stable error token: missing, disabled, gone, unconfigured, failed."""
    if not sender.enabled:
        return "unconfigured"
    subscription = session.get(PushSubscription, subscription_id)
    if subscription is None:
        return "missing"
    if subscription.disabled_at is not None:
        return "disabled"
    try:
        sender.send(subscription, test_notification_payload())
    except PushDeliveryError as error:
        if error.status_code in {404, 410}:
            subscription.disabled_at = clock()
            return "gone"
        return "failed"
    subscription.last_success_at = clock()
    return "sent"
