from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

import pytest
from sqlalchemy import func, select
from uuid6 import uuid7

from billzebub.payment_reminders import send_payment_due_reminders
from billzebub.persistence.database import Database
from billzebub.persistence.models import (
    CardPaymentConfig,
    FinancialAccount,
    PaymentDue,
    PushSendLog,
    PushSubscription,
)
from billzebub.web_push import PushDeliveryError

pytestmark = pytest.mark.integration
TODAY = date(2026, 12, 6)


class FakeSender:
    enabled = True

    def __init__(self, status_code: int | None = None) -> None:
        self.payloads: list[dict[str, str]] = []
        self.status_code = status_code

    def send(self, subscription: PushSubscription, payload: dict[str, str]) -> None:
        if self.status_code:
            raise PushDeliveryError(self.status_code)
        self.payloads.append(payload)


@pytest.fixture
def due_id(database: Database) -> UUID:
    with database.transaction() as session:
        account = FinancialAccount(
            slug="synthetic-card",
            display_name="Synthetic Card",
            institution="synthetic",
            kind="credit_card",
            default_currency="SGD",
        )
        session.add(account)
        session.flush()
        session.add(CardPaymentConfig(financial_account_id=account.id, reminders_enabled=True))
        due = PaymentDue(
            id=uuid7(),
            financial_account_id=account.id,
            cycle_key=date(2026, 11, 20),
            due_date=date(2026, 12, 11),
            statement_balance=Decimal("-1234.56"),
            minimum_due=Decimal("50"),
            currency="SGD",
        )
        session.add(due)
        session.add(
            PushSubscription(
                endpoint="https://push.example.test/synthetic",
                p256dh="synthetic-public",
                auth="synthetic-auth",
            )
        )
        return due.id


def _run(database: Database, sender: FakeSender, hour: int = 9) -> None:
    with database.transaction() as session:
        send_payment_due_reminders(
            session, sender, TODAY, clock=lambda: datetime(2026, 12, 6, hour, tzinfo=UTC)
        )


def test_reminder_job_runs_twice_sends_once(database: Database, due_id: UUID) -> None:
    sender = FakeSender()
    _run(database, sender)
    _run(database, sender)
    assert len(sender.payloads) == 1
    assert sender.payloads[0]["title"] == "Synthetic Card due in 5 days"
    assert sender.payloads[0]["body"] == "SGD 1,234.56 (min SGD 50.00) · due Fri 11 Dec"
    assert sender.payloads[0]["url"] == f"/#/accounts/payments/{due_id}"
    assert sender.payloads[0]["tag"] == f"due-{due_id}"
    with database.read() as session:
        log = session.scalars(select(PushSendLog)).one()
        assert log.sent_count == 1
        assert log.slot == "lead:5"
        assert log.run_date == TODAY
        assert session.scalars(select(PushSubscription)).one().last_success_at is not None


def test_reminder_job_catch_up_same_day_no_double_send(database: Database, due_id: UUID) -> None:
    sender = FakeSender()
    _run(database, sender, hour=12)
    _run(database, sender, hour=23)
    assert len(sender.payloads) == 1


def test_reminder_job_disabled_config_sends_nothing(database: Database, due_id: UUID) -> None:
    with database.transaction() as session:
        session.scalars(select(CardPaymentConfig)).one().reminders_enabled = False
    sender = FakeSender()
    _run(database, sender)
    assert not sender.payloads
    with database.read() as session:
        assert session.scalar(select(func.count()).select_from(PushSendLog)) == 0


def test_reminder_job_paid_sends_nothing(database: Database, due_id: UUID) -> None:
    with database.transaction() as session:
        session.scalars(select(PaymentDue)).one().paid_at = datetime(2026, 12, 5, tzinfo=UTC)
    sender = FakeSender()
    _run(database, sender)
    assert not sender.payloads


@pytest.mark.parametrize("status_code", [404, 410])
def test_reminder_job_expired_subscription_disabled(
    database: Database, due_id: UUID, status_code: int
) -> None:
    sender = FakeSender(status_code)
    _run(database, sender)
    with database.read() as session:
        assert session.scalars(select(PushSubscription)).one().disabled_at is not None
        assert session.scalars(select(PushSendLog)).one().sent_count == 0


def test_reminder_job_push_disabled_leaves_no_send_log(database: Database, due_id: UUID) -> None:
    sender = FakeSender()
    sender.enabled = False
    _run(database, sender)
    assert not sender.payloads
    with database.read() as session:
        assert session.scalar(select(func.count()).select_from(PushSendLog)) == 0
