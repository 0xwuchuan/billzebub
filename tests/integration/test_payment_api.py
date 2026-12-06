import hashlib
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from billzebub.api import create_app
from billzebub.config import Environment, Settings
from billzebub.payment_api import AccountPatch, patch_account
from billzebub.persistence.database import Database
from billzebub.persistence.models import FinancialAccount, PaymentDue, PushSubscription

pytestmark = pytest.mark.integration
HEADERS = {
    "origin": "http://testserver",
    "content-type": "application/json",
    "x-billzebub-csrf": "bzb-spa",
}


def _client(database: Database, tmp_path: Path) -> TestClient:
    return TestClient(
        create_app(
            Settings(
                environment=Environment.TEST,
                development_identity="owner@example.test",
                statement_inbox_root=tmp_path / "inbox",
                statement_password_root=tmp_path / "passwords",
            ),
            database=database,
        ),
        client=("127.0.0.1", 50000),
    )


def _account(database: Database, kind: str = "credit_card") -> UUID:
    with database.transaction() as session:
        account = FinancialAccount(
            slug="synthetic-card",
            display_name="Synthetic Card",
            institution="synthetic",
            kind=kind,
            default_currency="SGD",
            statement_account_identifier="4444",
        )
        session.add(account)
        session.flush()
        return account.id


def test_patch_account_and_detail_wire(database: Database, tmp_path: Path) -> None:
    account_id = _account(database)
    client = _client(database, tmp_path)
    response = client.patch(
        f"/api/v1/financial-accounts/{account_id}",
        headers=HEADERS,
        json={
            "display_name": "Synthetic Updated",
            "active": False,
            "statement_account_identifier": "5555",
            "card_payment": {
                "network": "visa",
                "colour": "blue",
                "due_rule_kind": "fixed_day",
                "due_day_of_month": 31,
                "reminder_lead_days": [1, 5, 1],
                "reminders_enabled": True,
            },
        },
    )
    assert response.status_code == 200, response.text
    wire = response.json()
    assert wire["last4"] == "5555"
    assert wire["display_name"] == "Synthetic Updated"
    assert wire["active"] is False
    assert wire["card_payment"]["reminder_lead_days"] == [5, 1]
    assert client.get(f"/api/v1/financial-accounts/{account_id}").json() == wire
    assert client.get("/api/v1/financial-accounts").json()["items"][0] == wire
    with database.read() as session:
        assert len(session.scalars(select(PaymentDue)).all()) == 2


def test_patch_account_validates_rules_and_browser_mutation(
    database: Database, tmp_path: Path
) -> None:
    account_id = _account(database)
    client = _client(database, tmp_path)
    url = f"/api/v1/financial-accounts/{account_id}"
    assert client.patch(url, json={"active": False}).status_code == 403
    for config in [
        {"due_rule_kind": "fixed_day"},
        {"due_rule_kind": "days_after_close", "due_days_after_close": 5},
    ]:
        assert client.patch(url, headers=HEADERS, json={"card_payment": config}).status_code == 422
    for config in [
        {"reminder_lead_days": [32]},
        {"reminder_lead_days": [True]},
        {"reminder_lead_days": [1, 2, 3, 4, 5, 6]},
    ]:
        response = client.patch(url, headers=HEADERS, json={"card_payment": config})
        assert response.status_code == 400
        assert response.json()["detail"] == "invalid_request"


def test_patch_card_config_rejected_for_other_account_kind(
    database: Database, tmp_path: Path
) -> None:
    account_id = _account(database, "deposit")
    client = _client(database, tmp_path)
    response = client.patch(
        f"/api/v1/financial-accounts/{account_id}",
        headers=HEADERS,
        json={"card_payment": {"network": "visa"}},
    )
    assert response.status_code == 422


def test_patch_materializes_clamped_cycles_and_preserves_manual_date(database: Database) -> None:
    account_id = _account(database)
    payload = AccountPatch.model_validate(
        {"card_payment": {"due_rule_kind": "fixed_day", "due_day_of_month": 31}}
    )
    patch_account(database, account_id, payload, date(2026, 2, 1))
    with database.transaction() as session:
        due = session.scalars(select(PaymentDue).order_by(PaymentDue.cycle_key)).first()
        assert due is not None
        assert due.due_date == date(2026, 2, 28)
        assert due.statement_balance is None
        due.due_date_manual = True
        due.due_date = date(2026, 3, 2)
    patch_account(database, account_id, payload, date(2026, 2, 1))
    with database.read() as session:
        dates = session.scalars(select(PaymentDue.due_date).order_by(PaymentDue.cycle_key)).all()
        assert dates == [date(2026, 3, 2), date(2026, 3, 31)]


def test_subscribe_unsubscribe_and_vapid_endpoints(database: Database, tmp_path: Path) -> None:
    client = _client(database, tmp_path)
    assert client.get("/api/v1/push/vapid-public-key").json() == {
        "enabled": False,
        "public_key": None,
    }
    payload = {
        "endpoint": "https://push.example.test/synthetic",
        "keys": {"p256dh": "synthetic-public", "auth": "synthetic-auth"},
        "user_agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)",
    }
    assert client.post("/api/v1/push-subscriptions", json=payload).status_code == 403
    response = client.post("/api/v1/push-subscriptions", headers=HEADERS, json=payload)
    assert response.status_code == 201, response.text
    wire = response.json()
    assert wire["name"] == "iPhone"
    assert wire["disabled_at"] is None
    assert set(wire) >= {"id", "name", "created_at", "last_success_at", "disabled_at", "user_agent"}
    # Hash only: the push endpoint URL itself never goes back on the wire.
    assert (
        wire["endpoint_hash"] == hashlib.sha256(b"https://push.example.test/synthetic").hexdigest()
    )
    assert "push.example.test" not in response.text
    created_at = datetime.fromisoformat(wire["created_at"])
    assert created_at.tzinfo is not None
    offset = created_at.utcoffset()
    assert offset is not None
    assert offset.total_seconds() == 8 * 3600
    with database.transaction() as session:
        session.scalars(select(PushSubscription)).one().disabled_at = datetime(
            2026, 1, 1, tzinfo=UTC
        )
    listed = client.get("/api/v1/push-subscriptions").json()
    assert len(listed) == 1
    gone_at = datetime.fromisoformat(listed[0]["disabled_at"])
    assert gone_at == datetime(2026, 1, 1, 8, tzinfo=ZoneInfo("Asia/Singapore"))
    again = client.post("/api/v1/push-subscriptions", headers=HEADERS, json=payload)
    assert again.json()["id"] == wire["id"]
    assert again.json()["disabled_at"] is None
    assert len(client.get("/api/v1/push-subscriptions").json()) == 1
    assert (
        client.delete(f"/api/v1/push-subscriptions/{wire['id']}", headers=HEADERS).status_code
        == 204
    )
    assert client.get("/api/v1/push-subscriptions").json() == []


def test_push_endpoints_require_owner_not_bearer(database: Database) -> None:
    client = TestClient(create_app(Settings(), database=database))
    headers = HEADERS | {"authorization": "Bearer synthetic-not-an-owner"}
    for url in ["/api/v1/push/vapid-public-key", "/api/v1/push-subscriptions"]:
        assert client.get(url, headers=headers).status_code == 401
    assert (
        client.post(
            "/api/v1/push-subscriptions",
            headers=headers,
            json={
                "endpoint": "https://push.example.test/synthetic",
                "keys": {"p256dh": "synthetic", "auth": "synthetic"},
            },
        ).status_code
        == 401
    )


def test_last4_is_truncated_and_never_on_the_wire(database: Database, tmp_path: Path) -> None:
    account_id = _account(database)
    client = _client(database, tmp_path)
    pan = "4111111111114821"
    response = client.patch(
        f"/api/v1/financial-accounts/{account_id}",
        headers=HEADERS,
        json={"statement_account_identifier": pan},
    )
    assert response.status_code == 200, response.text
    assert response.json()["last4"] == "4821"
    assert pan not in response.text
    listing = client.get("/api/v1/financial-accounts")
    assert listing.json()["items"][0]["last4"] == "4821"
    assert pan not in listing.text


def test_rule_change_prunes_estimated_rows_only(database: Database, tmp_path: Path) -> None:
    account_id = _account(database)
    client = _client(database, tmp_path)
    first = client.patch(
        f"/api/v1/financial-accounts/{account_id}",
        headers=HEADERS,
        json={"card_payment": {"due_rule_kind": "fixed_day", "due_day_of_month": 31}},
    )
    assert first.status_code == 200, first.text
    assert first.json()["card_payment"]["reminders_enabled"] is True
    assert len(first.json()["card_payment"]["next_due"]) == 2
    with database.transaction() as session:
        kept = session.scalars(select(PaymentDue).order_by(PaymentDue.cycle_key)).first()
        assert kept is not None
        kept.due_date_manual = True
        kept_id = kept.id
    second = client.patch(
        f"/api/v1/financial-accounts/{account_id}",
        headers=HEADERS,
        json={
            "card_payment": {
                "due_rule_kind": "days_after_close",
                "statement_close_day": 20,
                "due_days_after_close": 21,
                "due_day_of_month": None,
            }
        },
    )
    assert second.status_code == 200, second.text
    with database.read() as session:
        rows = session.scalars(select(PaymentDue)).all()
        assert any(row.id == kept_id for row in rows)
        assert len(rows) == 3
        assert second.json()["card_payment"]["next_due"]


def test_payment_due_list_get_edit_paid_undo_and_reset(database: Database, tmp_path: Path) -> None:
    from datetime import date

    account_id = _account(database)
    payload = AccountPatch.model_validate(
        {"card_payment": {"due_rule_kind": "fixed_day", "due_day_of_month": 15}}
    )
    patch_account(database, account_id, payload, date(2026, 12, 1))
    client = _client(database, tmp_path)
    items = client.get("/api/v1/payment-dues", params={"account_id": str(account_id)}).json()
    assert items
    due_id = items[0]["id"]
    assert items[0]["status"] in {"upcoming", "due_today", "overdue"}
    assert items[0]["source"]["due_date"] == "estimated from rule"
    edited = client.patch(
        f"/api/v1/payment-dues/{due_id}",
        headers=HEADERS,
        json={"due_date": "2026-12-20", "statement_balance": "80.00"},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["source"]["due_date"] == "edited"
    assert edited.json()["source"]["statement_balance"] == "edited"
    paid = client.post(
        f"/api/v1/payment-dues/{due_id}/paid",
        headers=HEADERS,
        json={"paid_amount": "80.00"},
    )
    assert paid.status_code == 200
    assert paid.json()["status"] == "paid"
    from datetime import datetime

    paid_at = datetime.fromisoformat(paid.json()["paid_at"])
    assert paid_at.tzinfo is not None
    assert paid_at.utcoffset() == timedelta(hours=8)
    again = client.post(f"/api/v1/payment-dues/{due_id}/paid", headers=HEADERS, json={})
    assert again.json()["paid_amount"] == "80.00"
    again_at = datetime.fromisoformat(again.json()["paid_at"])
    assert again_at == paid_at
    undone = client.post(f"/api/v1/payment-dues/{due_id}/undo-paid", headers=HEADERS)
    assert undone.json()["paid_at"] is None
    client.post(f"/api/v1/payment-dues/{due_id}/undo-paid", headers=HEADERS)
    reset = client.post(f"/api/v1/payment-dues/{due_id}/reset", headers=HEADERS)
    assert reset.status_code == 200, reset.text
    assert reset.json()["source"]["due_date"] == "estimated from rule"
    assert reset.json()["statement_balance"] is None
    detail = client.get(f"/api/v1/payment-dues/{due_id}").json()
    assert detail["id"] == due_id


def test_test_notification_error_shapes(database: Database, tmp_path: Path) -> None:
    from datetime import UTC, datetime
    from uuid import uuid4

    from billzebub.payment_reminders import send_test_notification
    from billzebub.web_push import PushDeliveryError

    client = _client(database, tmp_path)
    missing = uuid4()
    assert client.post(
        f"/api/v1/push-subscriptions/{missing}/test", headers=HEADERS
    ).status_code == 503 or client.post(
        f"/api/v1/push-subscriptions/{missing}/test", headers=HEADERS
    ).json()["detail"] in {"push_not_configured", "subscription_not_found"}
    # Unconfigured host (no VAPID) → 503
    response = client.post(f"/api/v1/push-subscriptions/{missing}/test", headers=HEADERS)
    assert response.status_code == 503
    assert response.json()["detail"] == "push_not_configured"

    created = client.post(
        "/api/v1/push-subscriptions",
        headers=HEADERS,
        json={
            "endpoint": "https://push.example.test/synthetic",
            "keys": {"p256dh": "synthetic-public", "auth": "synthetic-auth"},
            "user_agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)",
        },
    )
    subscription_id = created.json()["id"]
    with database.transaction() as session:
        subscription = session.get(PushSubscription, UUID(subscription_id))
        assert subscription is not None
        subscription.disabled_at = datetime(2026, 1, 1, tzinfo=UTC)

    class _Sender:
        enabled = True

        def send(self, subscription: PushSubscription, payload: dict[str, str]) -> None:
            raise AssertionError("disabled subscriptions must not be sent")

    with database.transaction() as session:
        assert send_test_notification(session, _Sender(), UUID(subscription_id)) == "disabled"

    class _Failing:
        enabled = True

        def send(self, subscription: PushSubscription, payload: dict[str, str]) -> None:
            raise PushDeliveryError(502)

    with database.transaction() as session:
        subscription = session.get(PushSubscription, UUID(subscription_id))
        assert subscription is not None
        subscription.disabled_at = None
        assert send_test_notification(session, _Failing(), UUID(subscription_id)) == "failed"

    listed = client.get("/api/v1/push-subscriptions").json()
    assert len(listed) == 1
    assert listed[0]["name"] == "iPhone"
    assert listed[0]["disabled_at"] is None


def test_statement_fills_estimated_cycle_instead_of_duplicating(database: Database) -> None:
    from decimal import Decimal

    from billzebub.card_payments import accept_payment_due, cycle_key_for_extraction

    account_id = _account(database)
    payload = AccountPatch.model_validate(
        {
            "card_payment": {
                "due_rule_kind": "days_after_close",
                "statement_close_day": 20,
                "due_days_after_close": 21,
            }
        }
    )
    patch_account(database, account_id, payload, date(2026, 11, 21))
    from uuid6 import uuid7

    from billzebub.persistence.models import Extraction, SourceArtifact

    with database.transaction() as session:
        artifact = SourceArtifact(
            id=uuid7(),
            sha256="a" * 64,
            size=10,
            media_type="application/pdf",
            content_path="synthetic/a",
            captured_at=datetime(2026, 11, 21, tzinfo=UTC),
        )
        session.add(artifact)
        session.flush()
        row = Extraction(
            artifact_id=artifact.id,
            financial_account_id=account_id,
            adapter_key="synthetic",
            parser_version="synthetic",
            status="accepted",
            statement_identity="synthetic-2026-11",
            period_end=date(2026, 12, 11),
            payment_due_date=date(2026, 12, 11),
            closing_balance=Decimal("99.00"),
            minimum_due=Decimal("10.00"),
            statement_currency="SGD",
            accepted_at=datetime(2026, 11, 21, tzinfo=UTC),
        )
        session.add(row)
        session.flush()
        account = session.get(FinancialAccount, account_id)
        assert account is not None
        accept_payment_due(session, account, row)
        dues = session.scalars(select(PaymentDue).order_by(PaymentDue.cycle_key)).all()
        assert len(dues) == 2
        filled = next(item for item in dues if item.cycle_key == date(2026, 11, 20))
        assert filled.statement_balance == Decimal("99.00")
        assert filled.due_date == date(2026, 12, 11)
        assert filled.extraction_id == row.id
        assert cycle_key_for_extraction(payload.card_payment, row) == date(2026, 11, 20)


def test_test_notification_410_disables_subscription(database: Database) -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from uuid6 import uuid7

    from billzebub.payment_reminders import send_test_notification
    from billzebub.web_push import PushDeliveryError

    sgt = ZoneInfo("Asia/Singapore")
    stamp = datetime(2026, 12, 6, 9, 0, tzinfo=sgt)
    subscription_id = uuid7()
    with database.transaction() as session:
        session.add(
            PushSubscription(
                id=subscription_id,
                endpoint="https://push.example.test/gone",
                p256dh="synthetic-public",
                auth="synthetic-auth",
                user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)",
            )
        )

    class _Gone:
        enabled = True

        def send(self, subscription: PushSubscription, payload: dict[str, str]) -> None:
            raise PushDeliveryError(410)

    with database.transaction() as session:
        assert (
            send_test_notification(session, _Gone(), subscription_id, clock=lambda: stamp) == "gone"
        )
        row = session.get(PushSubscription, subscription_id)
        assert row is not None
        assert row.disabled_at == stamp

    class _Missing:
        enabled = True

        def send(self, subscription: PushSubscription, payload: dict[str, str]) -> None:
            raise PushDeliveryError(404)

    with database.transaction() as session:
        row = session.get(PushSubscription, subscription_id)
        assert row is not None
        row.disabled_at = None
        assert (
            send_test_notification(session, _Missing(), subscription_id, clock=lambda: stamp)
            == "gone"
        )
        gone = session.get(PushSubscription, subscription_id)
        assert gone is not None
        assert gone.disabled_at == stamp


def test_payment_due_list_covers_large_days_after_close(database: Database, tmp_path: Path) -> None:
    from billzebub.card_payments import CardPaymentWire, next_cycles
    from billzebub.payment_api import _today

    account_id = _account(database)
    payload = AccountPatch.model_validate(
        {
            "card_payment": {
                "due_rule_kind": "days_after_close",
                "statement_close_day": 16,
                "due_days_after_close": 200,
            }
        }
    )
    today = _today()
    patch_account(database, account_id, payload, today)
    expected = [
        due.isoformat()
        for _cycle, due in next_cycles(
            CardPaymentWire.model_validate(payload.card_payment),
            today,
        )
    ]
    assert expected
    items = (
        _client(database, tmp_path)
        .get("/api/v1/payment-dues", params={"account_id": str(account_id)})
        .json()
    )
    got = {item["due_date"] for item in items}
    for due in expected:
        assert due in got, f"{due} missing from {got}; window must cover next 2 cycles"
