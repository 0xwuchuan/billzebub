"""Smoke categorizations never change a Category, a rule, or merchant-memory evidence."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from uuid6 import uuid7

from billzebub.api import create_app
from billzebub.api_tokens import ApiTokenManager, ApiTokenScope
from billzebub.categories import CategoryCatalog
from billzebub.claims import ClaimBook, ClaimDraft, ClaimType
from billzebub.config import Settings
from billzebub.financial_history import Confirmation, FinancialHistory, TransactionKind
from billzebub.identity import OwnerIdentity
from billzebub.merchant_memory import REFRESH_MERCHANT_MEMORY_JOB
from billzebub.money import Money
from billzebub.owner_actors import OwnerActors
from billzebub.owner_transaction_actions import OwnerCategorizationCommand, OwnerTransactionActions
from billzebub.persistence.database import Database
from billzebub.persistence.models import (
    CorrectionEvent,
    DurableJob,
    Extraction,
    FinancialAccount,
    SourceArtifact,
)

OWNER = "owner@example.test"
BROWSER = {"Origin": "http://testserver", "X-Billzebub-CSRF": "bzb-spa"}


@pytest.fixture
def evidence(database: Database) -> tuple[UUID, UUID, UUID]:
    account_id, artifact_id, extraction_id = uuid7(), uuid7(), uuid7()
    with database.transaction() as session:
        session.add(
            FinancialAccount(
                id=account_id,
                slug="synthetic-smoke-card",
                institution="synthetic-bank",
                kind="credit_card",
                display_name="Synthetic Smoke Card",
                default_currency="SGD",
            )
        )
        session.add(
            SourceArtifact(
                id=artifact_id,
                sha256="e" * 64,
                size=128,
                media_type="application/pdf",
                content_path="sha256/ee/" + "e" * 64,
                captured_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        )
        session.flush()
        session.add(
            Extraction(
                id=extraction_id,
                artifact_id=artifact_id,
                financial_account_id=account_id,
                adapter_key="synthetic-smoke",
                parser_version="v1",
                status="accepted",
                accepted_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        )
    return account_id, artifact_id, extraction_id


def _confirm(database: Database, evidence: tuple[UUID, UUID, UUID], counterparty: str) -> UUID:
    account_id, artifact_id, extraction_id = evidence
    statement = ClaimBook(database).record(
        ClaimDraft(
            claim_type=ClaimType.STATEMENT,
            financial_account_id=account_id,
            source_artifact_id=artifact_id,
            extraction_id=extraction_id,
            raw_description=f"{counterparty} posted",
            posted_amount=Money.parse("-11.00", "SGD"),
            provider_transaction_date=date(2026, 5, 1),
            posting_date=date(2026, 5, 1),
            transaction_kind_hint=TransactionKind.EXPENSE.value,
        )
    )
    return (
        FinancialHistory(database)
        .confirm(
            Confirmation(
                statement_claim_id=statement.id,
                kind=TransactionKind.EXPENSE,
                counterparty=counterparty,
            )
        )
        .id
    )


def _owner(database: Database) -> UUID:
    return OwnerActors(database).resolve(OwnerIdentity(login=OWNER, name="Synthetic Owner"))


def _sources(database: Database, transaction_id: UUID) -> list[str | None]:
    with database.transaction() as session:
        return list(
            session.scalars(
                select(CorrectionEvent.source)
                .where(CorrectionEvent.transaction_id == transaction_id)
                .order_by(CorrectionEvent.created_at, CorrectionEvent.id)
            )
        )


def _queued_refreshes(database: Database) -> int:
    with database.transaction() as session:
        return len(
            session.scalars(
                select(DurableJob.id).where(DurableJob.kind == REFRESH_MERCHANT_MEMORY_JOB)
            ).all()
        )


def _app(database: Database, tmp_path: Path) -> TestClient:
    app = create_app(
        Settings(
            trust_tailscale_headers=True,
            tailscale_allowed_logins=(OWNER,),
            artifact_root=tmp_path,
            development_identity=None,
        ),
        database,
        api_tokens=ApiTokenManager(database),
    )
    return TestClient(app, client=("127.0.0.1", 50000))


def _bearer(database: Database) -> dict[str, str]:
    token = ApiTokenManager(database).create(
        OWNER, "Synthetic smoke", frozenset({ApiTokenScope.READ, ApiTokenScope.WRITE}), None
    )
    return {"Authorization": f"Bearer {token.plaintext}"}


@pytest.mark.integration
def test_smoke_categorize_keeps_category_and_queues_no_refresh(
    database: Database,
    tmp_path: Path,
    evidence: tuple[UUID, UUID, UUID],
) -> None:
    groceries = CategoryCatalog(database).create("Groceries").id
    dining = CategoryCatalog(database).create("Dining").id
    transaction_id = _confirm(database, evidence, "SPOTIFY SG")
    OwnerTransactionActions(database).categorize(
        OwnerCategorizationCommand(
            transaction_id=transaction_id,
            expected_version=1,
            category_id=groceries,
            actor_id=_owner(database),
        )
    )
    bearer = _bearer(database)
    path = f"/api/v1/transactions/{transaction_id}"

    with _app(database, tmp_path) as client:
        etag = client.get(path, headers=bearer).headers["ETag"]
        same = client.put(
            path + "/category",
            headers={**bearer, "If-Match": etag, "X-Billzebub-Smoke": "1"},
            json={"category_id": str(groceries)},
        )
        changed = client.put(
            path + "/category",
            headers={
                **bearer,
                "If-Match": same.headers.get("ETag", etag),
                "X-Billzebub-Smoke": "1",
            },
            json={"category_id": str(dining)},
        )
        after = client.get(path, headers=bearer).json()

    assert same.status_code == 200
    assert [split["id"] for split in same.json()["category_splits"]] == [str(groceries)]
    assert changed.status_code == 400
    assert [split["id"] for split in after["category_splits"]] == [str(groceries)]
    assert _sources(database, transaction_id) == [None, "smoke"]
    assert _queued_refreshes(database) == 0


@pytest.mark.integration
def test_smoke_marker_is_refused_without_a_bearer_token(
    database: Database,
    tmp_path: Path,
    evidence: tuple[UUID, UUID, UUID],
) -> None:
    groceries = CategoryCatalog(database).create("Groceries").id
    transaction_id = _confirm(database, evidence, "SPOTIFY SG")
    path = f"/api/v1/transactions/{transaction_id}"

    with _app(database, tmp_path) as client:
        etag = client.get(path, headers={"Tailscale-User-Login": OWNER}).headers.get("ETag")
        response = client.put(
            path + "/category",
            headers={
                **BROWSER,
                "Tailscale-User-Login": OWNER,
                "If-Match": etag or "",
                "X-Billzebub-Smoke": "1",
            },
            json={"category_id": str(groceries)},
        )

    assert response.status_code == 403
    assert _sources(database, transaction_id) == []


@pytest.mark.integration
def test_smoke_events_are_not_merchant_memory_evidence(
    database: Database,
    evidence: tuple[UUID, UUID, UUID],
) -> None:
    groceries = CategoryCatalog(database).create("Groceries").id
    dining = CategoryCatalog(database).create("Dining").id
    transaction_id = _confirm(database, evidence, "SPOTIFY SG")
    actions = OwnerTransactionActions(database)
    actor = _owner(database)
    # Owner picks Groceries, then corrects to Dining; a smoke write follows.
    actions.categorize(
        OwnerCategorizationCommand(
            transaction_id=transaction_id,
            expected_version=1,
            category_id=groceries,
            actor_id=actor,
        )
    )
    actions.categorize(
        OwnerCategorizationCommand(
            transaction_id=transaction_id,
            expected_version=2,
            category_id=dining,
            actor_id=actor,
        )
    )
    from billzebub.merchant_memory import refresh_normalized_key, run_memory_refresh_job
    from billzebub.persistence.models import MerchantCategoryMemory

    with database.transaction() as session:
        refresh_normalized_key(session, "spotify")
    actions.categorize(
        OwnerCategorizationCommand(
            transaction_id=transaction_id,
            expected_version=3,
            category_id=dining,
            actor_id=actor,
            smoke=True,
        )
    )
    run_memory_refresh_job(database, {"normalized_key": "spotify"})

    with database.transaction() as session:
        rule = session.scalar(
            select(MerchantCategoryMemory).where(MerchantCategoryMemory.normalized_key == "spotify")
        )
    assert rule is not None
    assert rule.category_id == dining
    assert rule.source == "owner"
    assert _sources(database, transaction_id) == [None, None, "smoke"]


@pytest.mark.integration
def test_smoke_write_cannot_change_the_category_directly(
    database: Database,
    evidence: tuple[UUID, UUID, UUID],
) -> None:
    groceries = CategoryCatalog(database).create("Groceries").id
    dining = CategoryCatalog(database).create("Dining").id
    transaction_id = _confirm(database, evidence, "SPOTIFY SG")
    actions = OwnerTransactionActions(database)
    actor = _owner(database)
    actions.categorize(
        OwnerCategorizationCommand(
            transaction_id=transaction_id,
            expected_version=1,
            category_id=groceries,
            actor_id=actor,
        )
    )

    from billzebub.owner_transaction_actions import OwnerTransactionActionError

    with pytest.raises(OwnerTransactionActionError, match="smoke"):
        actions.categorize(
            OwnerCategorizationCommand(
                transaction_id=transaction_id,
                expected_version=2,
                category_id=dining,
                actor_id=actor,
                smoke=True,
            )
        )
    assert (
        FinancialHistory(database).get(transaction_id).category_splits[0].category_id == groceries
    )


_PHASE = re.compile(r"(?:^|, )([a-z_]+);dur=(\d+\.\d)")


@pytest.mark.integration
def test_categorize_reports_server_timing_phases(
    database: Database,
    tmp_path: Path,
    evidence: tuple[UUID, UUID, UUID],
) -> None:
    groceries = CategoryCatalog(database).create("Groceries").id
    transaction_id = _confirm(database, evidence, "SPOTIFY SG")
    OwnerTransactionActions(database).categorize(
        OwnerCategorizationCommand(
            transaction_id=transaction_id,
            expected_version=1,
            category_id=groceries,
            actor_id=_owner(database),
        )
    )
    bearer = _bearer(database)
    path = f"/api/v1/transactions/{transaction_id}"

    with _app(database, tmp_path) as client:
        etag = client.get(path, headers=bearer).headers["ETag"]
        detail = client.get(path, headers=bearer)
        smoke = client.put(
            path + "/category",
            headers={**bearer, "If-Match": etag, "X-Billzebub-Smoke": "1"},
            json={"category_id": str(groceries)},
        )

    assert smoke.status_code == 200
    timing = smoke.headers["server-timing"]
    phases = {name: float(value) for name, value in _PHASE.findall(timing)}
    assert next(iter(phases)) == "app"
    assert {"auth", "actor", "write", "read", "serialize", "sql", "commit"} <= phases.keys()
    parts = phases["auth"] + phases["actor"] + phases["write"] + phases["read"]
    assert parts <= phases["app"] + 0.5
    assert phases["sql"] + phases["commit"] <= parts + 0.5
    assert str(transaction_id) not in timing
    # Other bearer routes show auth and DB time, but no categorize handler phases.
    assert "auth;dur=" in detail.headers["server-timing"]
    assert "write;dur=" not in detail.headers["server-timing"]


@pytest.mark.integration
def test_categorize_commits_once_when_the_token_was_used_recently(
    database: Database,
    tmp_path: Path,
    evidence: tuple[UUID, UUID, UUID],
) -> None:
    groceries = CategoryCatalog(database).create("Groceries").id
    transaction_id = _confirm(database, evidence, "SPOTIFY SG")
    OwnerTransactionActions(database).categorize(
        OwnerCategorizationCommand(
            transaction_id=transaction_id,
            expected_version=1,
            category_id=groceries,
            actor_id=_owner(database),
        )
    )
    bearer = _bearer(database)
    path = f"/api/v1/transactions/{transaction_id}"
    commits: list[int] = []
    dialect = database.engine.dialect
    original_commit = dialect.do_commit

    def count_commit(dbapi_connection: Any) -> None:
        commits.append(1)
        original_commit(dbapi_connection)

    with _app(database, tmp_path) as client:
        # Warm up: records last_used_at and resolves the owner actor once.
        etag = client.get(path, headers=bearer).headers["ETag"]
        warm = client.put(
            path + "/category",
            headers={**bearer, "If-Match": etag, "X-Billzebub-Smoke": "1"},
            json={"category_id": str(groceries)},
        )
        assert warm.status_code == 200
        dialect.do_commit = count_commit  # type: ignore[method-assign]
        try:
            smoke = client.put(
                path + "/category",
                headers={
                    **bearer,
                    "If-Match": warm.headers["ETag"],
                    "X-Billzebub-Smoke": "1",
                },
                json={"category_id": str(groceries)},
            )
        finally:
            dialect.do_commit = original_commit  # type: ignore[method-assign]

    assert smoke.status_code == 200
    assert len(commits) == 1
    assert "actor;dur=" in smoke.headers["server-timing"]
