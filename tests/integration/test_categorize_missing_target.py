"""Categorizing an unknown id is 404 and a provisional Shortcut claim is 409, never 500."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from uuid6 import uuid7

from billzebub.api import create_app
from billzebub.categories import CategoryCatalog
from billzebub.claims import ClaimBook, ClaimDraft, ClaimType
from billzebub.config import Settings
from billzebub.financial_history import TransactionKind
from billzebub.money import Money
from billzebub.persistence.database import Database
from billzebub.persistence.models import Extraction, FinancialAccount, SourceArtifact

HEADERS = {"Origin": "http://testserver", "X-Billzebub-CSRF": "bzb-spa"}


@pytest.fixture
def evidence(database: Database) -> tuple[UUID, UUID, UUID]:
    account_id, artifact_id, extraction_id = uuid7(), uuid7(), uuid7()
    with database.transaction() as session:
        session.add(
            FinancialAccount(
                id=account_id,
                slug="synthetic-missing-card",
                institution="synthetic-bank",
                kind="credit_card",
                display_name="Synthetic Missing Card",
                default_currency="SGD",
            )
        )
        session.add(
            SourceArtifact(
                id=artifact_id,
                sha256="f" * 64,
                size=128,
                media_type="application/json",
                content_path="sha256/ff/" + "f" * 64,
                captured_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        )
        session.flush()
        session.add(
            Extraction(
                id=extraction_id,
                artifact_id=artifact_id,
                financial_account_id=account_id,
                adapter_key="synthetic-missing",
                parser_version="v1",
                status="accepted",
                accepted_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        )
    return account_id, artifact_id, extraction_id


def _client(database: Database, tmp_path: Path) -> TestClient:
    app = create_app(
        Settings(artifact_root=tmp_path, development_identity="owner@example.test"), database
    )
    return TestClient(app, client=("127.0.0.1", 50000), raise_server_exceptions=False)


def _put(client: TestClient, target: UUID, category_id: UUID) -> tuple[int, dict[str, object]]:
    response = client.put(
        f"/api/v1/transactions/{target}/category",
        headers={**HEADERS, "If-Match": f'"transaction:{target}:v1"'},
        json={"category_id": str(category_id)},
    )
    return response.status_code, response.json()


@pytest.mark.integration
def test_categorize_unknown_transaction_is_404(database: Database, tmp_path: Path) -> None:
    category_id = CategoryCatalog(database).create("Groceries").id

    with _client(database, tmp_path) as client:
        code, body = _put(client, uuid7(), category_id)

    assert code == 404
    assert body["detail"] == "transaction_not_found"


@pytest.mark.integration
def test_categorize_provisional_claim_is_409(
    database: Database,
    tmp_path: Path,
    evidence: tuple[UUID, UUID, UUID],
) -> None:
    account_id, artifact_id, extraction_id = evidence
    category_id = CategoryCatalog(database).create("Groceries").id
    claim = ClaimBook(database).record(
        ClaimDraft(
            claim_type=ClaimType.REAL_TIME,
            financial_account_id=account_id,
            source_artifact_id=artifact_id,
            extraction_id=extraction_id,
            raw_description="Synthetic Shortcut merchant",
            authorized_amount=Money.parse("-12.34", "SGD"),
            occurrence_at=datetime(2026, 3, 7, 8, tzinfo=UTC),
            transaction_kind_hint=TransactionKind.EXPENSE.value,
        )
    )

    with _client(database, tmp_path) as client:
        listed = client.get("/api/v1/transactions").json()["items"]
        code, body = _put(client, claim.id, category_id)

    provisional = next(item for item in listed if item["id"] == str(claim.id))
    assert Decimal(provisional["posted_amount"]["amount"]) == 0
    assert code == 409
    assert body["detail"] == "transaction_provisional"
    assert body["title"] == "Provisional Shortcut claim is not a Transaction yet"
