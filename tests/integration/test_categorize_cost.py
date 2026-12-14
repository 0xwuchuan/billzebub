"""Categorizing must cost the same however much history exists, and never wait on memory."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select
from uuid6 import uuid7

from billzebub.api import create_app
from billzebub.categories import CategoryCatalog
from billzebub.claims import ClaimBook, ClaimDraft, ClaimType
from billzebub.config import Settings
from billzebub.entrypoints.worker import memory_refresh_handler
from billzebub.financial_history import Confirmation, FinancialHistory, TransactionKind
from billzebub.identity import OwnerIdentity
from billzebub.jobs import JobQueue
from billzebub.merchant_memory import (
    REFRESH_MERCHANT_MEMORY_JOB,
    enqueue_memory_refresh,
    refresh_normalized_key,
    run_memory_refresh_job,
)
from billzebub.money import Money
from billzebub.owner_actors import OwnerActors
from billzebub.owner_transaction_actions import (
    MemoryRefresh,
    OwnerCategorizationCommand,
    OwnerTransactionActions,
)
from billzebub.persistence.database import Database
from billzebub.persistence.models import (
    DurableJob,
    Extraction,
    FinancialAccount,
    JobStatus,
    MerchantCategoryMemory,
    SourceArtifact,
)
from billzebub.worker import Worker

# Total statements for one categorize request: owner actor, lock and version reads,
# the correction (version, splits, reversing and replacement journals, event), the
# review sync, the queued refresh, and the response read-back. Raise it only with a reason.
SINGLE_CATEGORIZE_STATEMENT_CEILING = 40
HEADERS = {"Origin": "http://testserver", "X-Billzebub-CSRF": "bzb-spa"}


@pytest.fixture
def evidence(database: Database) -> tuple[UUID, UUID, UUID]:
    account_id, artifact_id, extraction_id = uuid7(), uuid7(), uuid7()
    with database.transaction() as session:
        session.add(
            FinancialAccount(
                id=account_id,
                slug="synthetic-cost-card",
                institution="synthetic-bank",
                kind="credit_card",
                display_name="Synthetic Cost Card",
                default_currency="SGD",
            )
        )
        session.add(
            SourceArtifact(
                id=artifact_id,
                sha256="c" * 64,
                size=128,
                media_type="application/pdf",
                content_path="sha256/cc/" + "c" * 64,
                captured_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        )
        session.flush()
        session.add(
            Extraction(
                id=extraction_id,
                artifact_id=artifact_id,
                financial_account_id=account_id,
                adapter_key="synthetic-cost",
                parser_version="v1",
                status="accepted",
                accepted_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        )
    return account_id, artifact_id, extraction_id


class Ledger:
    def __init__(self, database: Database, evidence: tuple[UUID, UUID, UUID]) -> None:
        self.database = database
        self.evidence = evidence
        self.actor = OwnerActors(database).resolve(
            OwnerIdentity(login="owner@example.test", name="Synthetic Owner")
        )
        self.leaf = CategoryCatalog(database).create("Groceries").id
        self.other = CategoryCatalog(database).create("Dining").id
        self.serial = 0

    def confirm(self, counterparty: str) -> UUID:
        account_id, artifact_id, extraction_id = self.evidence
        self.serial += 1
        day = date(2026, 1, 1 + self.serial % 27)
        statement = ClaimBook(self.database).record(
            ClaimDraft(
                claim_type=ClaimType.STATEMENT,
                financial_account_id=account_id,
                source_artifact_id=artifact_id,
                extraction_id=extraction_id,
                raw_description=f"{counterparty} posted {self.serial}",
                posted_amount=Money.parse(f"-{10 + self.serial}.00", "SGD"),
                provider_transaction_date=day,
                posting_date=day,
                transaction_kind_hint=TransactionKind.EXPENSE.value,
            )
        )
        return (
            FinancialHistory(self.database)
            .confirm(
                Confirmation(
                    statement_claim_id=statement.id,
                    kind=TransactionKind.EXPENSE,
                    counterparty=counterparty,
                )
            )
            .id
        )

    def add_history(self, merchants: int, per_merchant: int = 3) -> None:
        """Owner-categorized history, recategorized once so each has Correction events."""
        actions = OwnerTransactionActions(self.database)
        for merchant in range(merchants):
            for _ in range(per_merchant):
                transaction_id = self.confirm(f"HISTORY MERCHANT {merchant:03d}")
                for version, category_id in enumerate((self.leaf, self.other), start=1):
                    actions.categorize(
                        OwnerCategorizationCommand(
                            transaction_id=transaction_id,
                            expected_version=version,
                            category_id=category_id,
                            actor_id=self.actor,
                        )
                    )


@contextmanager
def statements(database: Database) -> Generator[list[str]]:
    seen: list[str] = []

    def record(
        conn: object, cursor: object, statement: str, params: object, context: object, many: bool
    ) -> None:
        seen.append(" ".join(statement.split()))

    event.listen(database.engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(database.engine, "before_cursor_execute", record)


def _client(database: Database, tmp_path: Path) -> TestClient:
    app = create_app(
        Settings(artifact_root=tmp_path, development_identity="owner@example.test"), database
    )
    return TestClient(app, client=("127.0.0.1", 50000))


def _put_category(client: TestClient, transaction_id: UUID, category_id: UUID) -> int:
    current = client.get(f"/api/v1/transactions/{transaction_id}")
    response = client.put(
        f"/api/v1/transactions/{transaction_id}/category",
        headers={**HEADERS, "If-Match": current.headers["ETag"]},
        json={"category_id": str(category_id)},
    )
    return response.status_code


def _jobs(database: Database, status: JobStatus = JobStatus.QUEUED) -> list[str]:
    with database.transaction() as session:
        payloads = session.scalars(
            select(DurableJob.payload).where(
                DurableJob.kind == REFRESH_MERCHANT_MEMORY_JOB, DurableJob.status == status
            )
        ).all()
    return sorted(str(payload["normalized_key"]) for payload in payloads)


@pytest.mark.integration
def test_single_categorize_cost_is_flat_in_history_and_defers_memory(
    database: Database,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
    evidence: tuple[UUID, UUID, UUID],
) -> None:
    ledger = Ledger(database, evidence)
    ledger.add_history(merchants=3)
    first = ledger.confirm("SPOTIFY SG")
    with _client(database, tmp_path) as client, statements(database) as small:
        assert _put_category(client, first, ledger.leaf) == 200
    ledger.add_history(merchants=25)
    second = ledger.confirm("SPOTIFY SG")
    with (
        caplog.at_level("INFO", logger="billzebub.request"),
        _client(database, tmp_path) as client,
        statements(database) as large,
    ):
        assert _put_category(client, second, ledger.leaf) == 200

    assert len(large) <= len(small) + 2
    assert len(large) <= SINGLE_CATEGORIZE_STATEMENT_CEILING
    for seen in (small, large):
        reads = [sql for sql in seen if sql.startswith("SELECT")]
        assert not any("merchant_category_memory" in sql for sql in reads)
        assert not any("FROM correction_event" in sql for sql in reads)
        assert sum(sql.startswith("INSERT INTO durable_job") for sql in seen) == 1
    assert _jobs(database) == ["spotify", "spotify"]
    timing = [m for m in caplog.messages if "method=PUT" in m]
    assert len(timing) == 1
    assert (
        "route=/api/v1/transactions/{transaction_id}/category status=200 duration_ms=" in timing[0]
    )
    assert str(second) not in "".join(caplog.messages)
    with database.transaction() as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(MerchantCategoryMemory)
                .where(MerchantCategoryMemory.normalized_key == "spotify")
            )
            == 0
        )
    run_memory_refresh_job(database, {"normalized_key": "spotify"})
    assert _jobs(database) == []
    with database.transaction() as session:
        rule = session.scalar(
            select(MerchantCategoryMemory).where(MerchantCategoryMemory.normalized_key == "spotify")
        )
    assert rule is not None
    assert rule.category_id == ledger.leaf


@pytest.mark.integration
def test_failed_categorize_queues_nothing(
    database: Database,
    tmp_path: Path,
    evidence: tuple[UUID, UUID, UUID],
) -> None:
    ledger = Ledger(database, evidence)
    transaction_id = ledger.confirm("SPOTIFY SG")
    with _client(database, tmp_path) as client:
        response = client.put(
            f"/api/v1/transactions/{transaction_id}/category",
            headers={**HEADERS, "If-Match": f'"transaction:{transaction_id}:v9"'},
            json={"category_id": str(ledger.leaf)},
        )

    assert response.status_code == 412
    assert _jobs(database) == []


@pytest.mark.integration
def test_refresh_cost_is_flat_in_unrelated_history(
    database: Database,
    evidence: tuple[UUID, UUID, UUID],
) -> None:
    ledger = Ledger(database, evidence)
    ledger.add_history(merchants=3)
    target = ledger.confirm("SPOTIFY SG")
    OwnerTransactionActions(database).categorize(
        OwnerCategorizationCommand(
            transaction_id=target,
            expected_version=1,
            category_id=ledger.leaf,
            actor_id=ledger.actor,
        )
    )

    def refresh_statements() -> int:
        with statements(database) as seen, database.transaction() as session:
            refresh_normalized_key(session, "spotify")
        return len(seen)

    small = refresh_statements()
    ledger.add_history(merchants=30)
    large = refresh_statements()

    assert large == small
    assert large <= 20


@pytest.mark.integration
def test_queued_refreshes_coalesce_per_key(
    database: Database,
    evidence: tuple[UUID, UUID, UUID],
) -> None:
    ledger = Ledger(database, evidence)
    for counterparty in ("SPOTIFY SG", "SPOTIFY PTE LTD"):
        transaction_id = ledger.confirm(counterparty)
        OwnerTransactionActions(database).categorize(
            OwnerCategorizationCommand(
                transaction_id=transaction_id,
                expected_version=1,
                category_id=ledger.leaf,
                actor_id=ledger.actor,
            )
        )
    with database.transaction() as session:
        for key in ("spotify", "spotify", "spotify", "netflix"):
            enqueue_memory_refresh(session, key)

    run_memory_refresh_job(database, {"normalized_key": "spotify"})

    assert _jobs(database) == ["netflix"]
    assert _jobs(database, JobStatus.SUCCEEDED) == ["spotify", "spotify", "spotify"]
    with database.transaction() as session:
        rule = session.scalar(select(MerchantCategoryMemory))
    assert rule is not None
    assert rule.normalized_key == "spotify"


@pytest.mark.integration
def test_worker_runs_a_deferred_refresh_and_rejects_a_malformed_one(
    database: Database,
    evidence: tuple[UUID, UUID, UUID],
) -> None:
    ledger = Ledger(database, evidence)
    transaction_id = ledger.confirm("SPOTIFY SG")
    OwnerTransactionActions(database).categorize(
        OwnerCategorizationCommand(
            transaction_id=transaction_id,
            expected_version=1,
            category_id=ledger.leaf,
            actor_id=ledger.actor,
            memory_refresh=MemoryRefresh.DEFER,
        )
    )
    queue = JobQueue(database)
    queue.enqueue(REFRESH_MERCHANT_MEMORY_JOB, {"normalized_key": ""})
    worker = Worker(
        queue,
        {REFRESH_MERCHANT_MEMORY_JOB: memory_refresh_handler(database)},
        worker_id="test-worker",
        poll_seconds=0.01,
    )

    assert worker.run_once()
    assert worker.run_once()
    assert not worker.run_once()

    assert _jobs(database) == []
    assert _jobs(database, JobStatus.FAILED) == [""]
    with database.transaction() as session:
        rule = session.scalar(select(MerchantCategoryMemory))
    assert rule is not None
    assert rule.normalized_key == "spotify"


@pytest.mark.integration
def test_bulk_apply_queues_one_refresh_and_ignores_unrelated_pending_reviews(
    database: Database,
    tmp_path: Path,
    evidence: tuple[UUID, UUID, UUID],
) -> None:
    ledger = Ledger(database, evidence)
    for _ in range(6):
        ledger.confirm("SPOTIFY SG")

    def apply_group(client: TestClient, key: str) -> list[str]:
        groups = client.get("/api/v1/reviews/merchant-groups").json()["items"]
        group = next(item for item in groups if item["normalized_key"] == key)
        with statements(database) as seen:
            response = client.post(
                "/api/v1/reviews/merchant-groups/apply",
                headers={**HEADERS, "If-Match": group["etag"]},
                json={"normalized_key": key, "category_id": str(ledger.leaf)},
            )
        assert response.status_code == 200
        return seen

    with _client(database, tmp_path) as client:
        small = apply_group(client, "spotify")
    for index in range(40):
        ledger.confirm(f"UNRELATED PENDING {index:03d} SG")
    for _ in range(6):
        ledger.confirm("NETFLIX COM")
    with _client(database, tmp_path) as client:
        large = apply_group(client, "netflix")

    assert len(large) <= len(small) + 2
    assert len(large) <= 6 * 30
    for seen in (small, large):
        assert sum(sql.startswith("INSERT INTO durable_job") for sql in seen) == 1
        assert not any("FROM correction_event" in sql for sql in seen)
    assert _jobs(database) == ["netflix", "spotify"]
