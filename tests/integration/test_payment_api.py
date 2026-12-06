from datetime import UTC, date, datetime
from pathlib import Path
from uuid import UUID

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
        "user_agent": "Synthetic Browser",
    }
    assert client.post("/api/v1/push-subscriptions", json=payload).status_code == 403
    response = client.post("/api/v1/push-subscriptions", headers=HEADERS, json=payload)
    assert response.status_code == 201, response.text
    wire = response.json()
    assert set(wire) == {"id", "created_at", "user_agent", "last_success_at", "disabled_at"}
    with database.transaction() as session:
        session.scalars(select(PushSubscription)).one().disabled_at = datetime(
            2026, 1, 1, tzinfo=UTC
        )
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
