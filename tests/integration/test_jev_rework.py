from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select, text
from uuid6 import uuid7

from billzebub.agent_mcp import FORBIDDEN_AGENT_FIELDS, assert_agent_safe
from billzebub.categories import CategoryCatalog
from billzebub.category_description_seeds import TOP_LEVEL_DESCRIPTIONS
from billzebub.claims import ClaimBook, ClaimDraft, ClaimType
from billzebub.financial_history import Confirmation, FinancialHistory, TransactionKind
from billzebub.identity import OwnerIdentity
from billzebub.jev import JevCategory, JevSubject, Proposal, jev_state
from billzebub.jev_categorizer import JevCategorizer
from billzebub.jev_context import derived_for_transaction, similar_confirmed
from billzebub.merchant_memory import refresh_merchant_memory, remember_exclusion
from billzebub.money import Money
from billzebub.owner_actors import OwnerActors
from billzebub.owner_transaction_actions import OwnerCategorizationCommand, OwnerTransactionActions
from billzebub.persistence.database import Database
from billzebub.persistence.models import (
    Category,
    Extraction,
    FinancialAccount,
    JevCategorizationAttempt,
    MerchantCategoryMemory,
    SourceArtifact,
)

pytestmark = pytest.mark.integration


class _RecordingProposer:
    def __init__(self, category_id: UUID | None = None, category_name: str = "Dining") -> None:
        self.category_id = category_id
        self.category_name = category_name
        self.subjects: list[JevSubject] = []
        self.model = "jev-1.16.0"

    def propose(self, subject: JevSubject, categories: Sequence[JevCategory]) -> Proposal:
        del categories
        self.subjects.append(subject)
        if self.category_id is None:
            return Proposal(
                action="skip",
                category_id=None,
                category_name=None,
                confidence=Decimal("0.1"),
                model=self.model,
                skip_reason="low_confidence",
            )
        return Proposal(
            action="apply",
            category_id=self.category_id,
            category_name=self.category_name,
            confidence=Decimal("0.95"),
            model=self.model,
        )


def _evidence(
    database: Database,
    *,
    adapter_key: str = "synthetic-rework",
    institution: str = "synthetic-bank",
    kind: str = "credit_card",
) -> tuple[UUID, UUID, UUID]:
    account_id, artifact_id, extraction_id = uuid7(), uuid7(), uuid7()
    with database.transaction() as session:
        session.add(
            FinancialAccount(
                id=account_id,
                slug=f"synthetic-{account_id.hex[-8:]}",
                institution=institution,
                kind=kind,
                display_name="Synthetic Rework Account",
                default_currency="SGD",
            )
        )
        session.add(
            SourceArtifact(
                id=artifact_id,
                sha256=artifact_id.hex * 2,
                size=64,
                media_type="application/json",
                content_path=f"sha256/synthetic/{artifact_id.hex}",
                captured_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        )
        session.flush()
        session.add(
            Extraction(
                id=extraction_id,
                artifact_id=artifact_id,
                financial_account_id=account_id,
                adapter_key=adapter_key,
                parser_version="v1",
                status="accepted",
                accepted_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        )
    return account_id, artifact_id, extraction_id


def _statement_expense(
    database: Database,
    evidence: tuple[UUID, UUID, UUID],
    counterparty: str,
    *,
    day: date = date(2026, 3, 7),
    original: Money | None = None,
) -> UUID:
    account_id, artifact_id, extraction_id = evidence
    statement = ClaimBook(database).record(
        ClaimDraft(
            claim_type=ClaimType.STATEMENT,
            financial_account_id=account_id,
            source_artifact_id=artifact_id,
            extraction_id=extraction_id,
            raw_description=counterparty,
            posted_amount=Money.parse("-12.34", "SGD"),
            original_amount=original,
            provider_transaction_date=day,
            posting_date=day,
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


def _wallet_claim(
    database: Database,
    evidence: tuple[UUID, UUID, UUID],
    description: str,
    *,
    occurred_at: datetime = datetime(2026, 3, 7, 11, 30, tzinfo=UTC),
    original: Money | None = None,
) -> UUID:
    account_id, artifact_id, extraction_id = evidence
    return (
        ClaimBook(database)
        .record(
            ClaimDraft(
                claim_type=ClaimType.REAL_TIME,
                financial_account_id=account_id,
                source_artifact_id=artifact_id,
                extraction_id=extraction_id,
                raw_description=description,
                authorized_amount=Money.parse("-9.80", "SGD"),
                original_amount=original,
                occurrence_at=occurred_at,
                transaction_kind_hint=TransactionKind.EXPENSE.value,
            )
        )
        .id
    )


def _owner(database: Database) -> UUID:
    return OwnerActors(database).resolve(
        OwnerIdentity(login="owner@example.test", name="Synthetic Owner")
    )


def _owner_categorize(database: Database, transaction_id: UUID, category_id: UUID) -> None:
    OwnerTransactionActions(database).categorize(
        OwnerCategorizationCommand(
            transaction_id=transaction_id,
            expected_version=1,
            category_id=category_id,
            actor_id=_owner(database),
        )
    )


def _category_name(database: Database, transaction_id: UUID) -> str:
    split = FinancialHistory(database).get(transaction_id).category_splits[0]
    return split.category_name


def _attempts(database: Database, **where: UUID) -> list[JevCategorizationAttempt]:
    with database.transaction() as session:
        query = select(JevCategorizationAttempt)
        for column, value in where.items():
            query = query.where(getattr(JevCategorizationAttempt, column) == value)
        return list(session.scalars(query))


def _transport_tree(database: Database, *, children: bool = False) -> dict[str, UUID]:
    catalog = CategoryCatalog(database)
    transport = catalog.create("Transport")
    ids = {"Transport": transport.id, "Dining": catalog.create("Dining").id}
    if children:
        ids["Taxi/Rideshare"] = catalog.create("Taxi/Rideshare", parent_id=transport.id).id
        ids["Public transport"] = catalog.create("Public transport", parent_id=transport.id).id
    return ids


def test_tada_and_grab_rides_resolve_to_transport_without_calling_jev(database: Database) -> None:
    ids = _transport_tree(database)
    evidence = _evidence(database)
    proposer = _RecordingProposer()
    categorizer = JevCategorizer(database, proposer)
    tada = _statement_expense(database, evidence, "TADA")
    grab = _statement_expense(database, evidence, "GRAB* RIDES", day=date(2026, 3, 8))

    assert categorizer.categorize_transaction(tada) is not None
    assert categorizer.categorize_transaction(grab) is not None

    assert proposer.subjects == []
    assert _category_name(database, tada) == "Transport"
    assert _category_name(database, grab) == "Transport"
    hits = {row.transaction_id: row for row in _attempts(database)}
    assert hits[tada].model == "sg_transport_rule:tada"
    assert hits[grab].model == "sg_transport_rule:grab_ride"
    assert hits[tada].category_id == ids["Transport"]
    assert hits[tada].action == "apply"


def test_transport_rule_prefers_transport_children(database: Database) -> None:
    ids = _transport_tree(database, children=True)
    evidence = _evidence(database)
    proposer = _RecordingProposer()
    tada = _statement_expense(database, evidence, "TADA")
    simplygo = _statement_expense(database, evidence, "SimplyGo", day=date(2026, 3, 8))

    JevCategorizer(database, proposer).categorize_transaction(tada)
    JevCategorizer(database, proposer).categorize_transaction(simplygo)

    assert proposer.subjects == []
    splits = {
        tada: FinancialHistory(database).get(tada).category_splits[0].category_id,
        simplygo: FinancialHistory(database).get(simplygo).category_splits[0].category_id,
    }
    assert splits[tada] == ids["Taxi/Rideshare"]
    assert splits[simplygo] == ids["Public transport"]


def test_grabfood_does_not_hit_the_transport_rule(database: Database) -> None:
    ids = _transport_tree(database)
    evidence = _evidence(database)
    proposer = _RecordingProposer(ids["Dining"])
    food = _statement_expense(database, evidence, "GrabFood")

    JevCategorizer(database, proposer).categorize_transaction(food)

    assert len(proposer.subjects) == 1
    assert _category_name(database, food) == "Dining"
    assert all(not row.model.startswith("sg_transport_rule") for row in _attempts(database))


def test_wallet_claim_tada_hits_rule_and_merchant_memory_wins_first(database: Database) -> None:
    ids = _transport_tree(database)
    wallet = _evidence(database, adapter_key="apple_wallet_shortcut")
    proposer = _RecordingProposer()
    claim_id = _wallet_claim(database, wallet, "TADA — TADA")

    assert JevCategorizer(database, proposer).categorize_claim(claim_id) == ids["Transport"]
    assert proposer.subjects == []
    attempts = _attempts(database, claim_id=claim_id)
    assert [row.model for row in attempts] == ["sg_transport_rule:tada"]

    # Merchant memory is consulted before the rule table.
    dining_claim = _wallet_claim(database, wallet, "Ryde")
    with database.transaction() as session:
        session.add(
            MerchantCategoryMemory(
                id=uuid7(),
                normalized_key="ryde",
                category_id=ids["Dining"],
                source="owner",
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            )
        )
    assert JevCategorizer(database, proposer).categorize_claim(dining_claim) == ids["Dining"]
    assert proposer.subjects == []


def test_wallet_tada_claim_finds_statement_merchant_memory(database: Database) -> None:
    catalog = CategoryCatalog(database)
    rides = catalog.create("Ride hailing memory")
    statement = _evidence(database)
    taught = _statement_expense(database, statement, "TADA")
    _owner_categorize(database, taught, rides.id)
    with database.transaction() as session:
        refresh_merchant_memory(session, "TADA")
        keys = set(session.scalars(select(MerchantCategoryMemory.normalized_key)))
    assert keys == {"tada"}

    wallet = _evidence(database, adapter_key="apple_wallet_shortcut")
    claim_id = _wallet_claim(database, wallet, "TADA — TADA")
    proposer = _RecordingProposer()
    # Memory answers with the owner's Category before the rule table or Jev.
    assert JevCategorizer(database, proposer).categorize_claim(claim_id) == rides.id
    assert proposer.subjects == []


def test_legacy_doubled_memory_key_is_not_consulted(database: Database) -> None:
    """The doubled-key fallback was dropped: an old "tada tada" row no longer matches "tada".

    With no Transport category the rule cannot apply either, so the spend reaches Jev.
    """
    catalog = CategoryCatalog(database)
    rides = catalog.create("Ride hailing memory")
    with database.transaction() as session:
        session.add(
            MerchantCategoryMemory(
                id=uuid7(),
                normalized_key="tada tada",
                category_id=rides.id,
                source="owner",
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            )
        )
        session.add(
            MerchantCategoryMemory(
                id=uuid7(),
                normalized_key="shop shop",
                category_id=rides.id,
                source="owner",
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            )
        )
    evidence = _evidence(database)
    later = _statement_expense(database, evidence, "TADA")
    shop = _statement_expense(database, evidence, "Shop", day=date(2026, 3, 8))
    proposer = _RecordingProposer()
    JevCategorizer(database, proposer).categorize_transaction(later)
    JevCategorizer(database, proposer).categorize_transaction(shop)
    assert [subject.counterparty for subject in proposer.subjects] == ["TADA", "Shop"]
    assert _category_name(database, later) == "Uncategorized"
    assert _category_name(database, shop) == "Uncategorized"


def test_owner_excluded_transaction_skips_the_transport_rule(database: Database) -> None:
    _transport_tree(database)
    evidence = _evidence(database)
    excluded = _statement_expense(database, evidence, "TADA")
    kept = _statement_expense(database, evidence, "TADA", day=date(2026, 3, 8))
    with database.transaction() as session:
        remember_exclusion(session, excluded, "tada")
    proposer = _RecordingProposer()
    JevCategorizer(database, proposer).categorize_transaction(excluded)
    assert [subject.counterparty for subject in proposer.subjects] == ["TADA"]
    assert _category_name(database, excluded) == "Uncategorized"
    assert all(not row.model.startswith("sg_transport_rule") for row in _attempts(database))
    JevCategorizer(database, proposer).categorize_transaction(kept)
    assert _category_name(database, kept) == "Transport"


def test_same_merchant_examples_outrank_unrelated_owner_examples(database: Database) -> None:
    ids = _transport_tree(database)
    evidence = _evidence(database)
    # Nine unrelated owner-confirmed spends would fill the list of 8 on their own.
    for index in range(9):
        other = _statement_expense(
            database,
            evidence,
            f"Synthetic Unrelated {chr(ord('A') + index)}",
            day=date(2026, 2, 1 + index),
        )
        _owner_categorize(database, other, ids["Dining"])
    same = _statement_expense(database, evidence, "Synthetic Kopi", day=date(2026, 3, 2))
    JevCategorizer(
        database, _RecordingProposer(ids["Transport"], "Transport")
    ).categorize_transaction(same)
    subject = JevSubject(
        counterparty="Synthetic Kopi",
        amount="-5.00",
        currency="SGD",
        effective_date="2026-03-09",
        kind="expense",
    )
    with database.transaction() as session:
        examples = similar_confirmed(session, subject)
    assert len(examples) == 8
    assert examples[0].normalized_counterparty == "synthetic kopi"
    assert examples[0].source == "jev_applied"


def test_owner_confirmed_examples_rank_first_and_drop_same_merchant_jev_examples(
    database: Database,
) -> None:
    ids = _transport_tree(database)
    evidence = _evidence(database)
    owner_row = _statement_expense(database, evidence, "Synthetic Kopi", day=date(2026, 3, 1))
    _owner_categorize(database, owner_row, ids["Dining"])
    # A second owner Category for the same merchant makes memory ambiguous, so
    # the next Synthetic Kopi spend reaches Jev.
    owner_other = _statement_expense(database, evidence, "Synthetic Kopi", day=date(2026, 2, 20))
    _owner_categorize(database, owner_other, ids["Transport"])
    jev_same = _statement_expense(database, evidence, "Synthetic Kopi", day=date(2026, 3, 2))
    jev_other = _statement_expense(database, evidence, "Synthetic Kopi House", day=date(2026, 3, 3))
    categorizer = JevCategorizer(database, _RecordingProposer(ids["Transport"], "Transport"))
    categorizer.categorize_transaction(jev_same)
    categorizer.categorize_transaction(jev_other)

    subject = JevSubject(
        counterparty="Synthetic Kopi",
        amount="-5.00",
        currency="SGD",
        effective_date="2026-03-09",
        kind="expense",
    )
    with database.transaction() as session:
        examples = similar_confirmed(session, subject)
    by_date = {example.date: example for example in examples}
    assert examples[0].source == "owner_confirmed"
    assert examples[0].date == "2026-03-01"
    assert "2026-03-02" not in by_date
    assert by_date["2026-03-03"].source == "jev_applied"
    sources = [example.source for example in examples]
    assert sources.index("owner_confirmed") < sources.index("jev_applied")


def test_state_payload_snapshot_has_derived_labels_and_labelled_examples(
    database: Database,
) -> None:
    ids = _transport_tree(database)
    evidence = _evidence(database, adapter_key="apple_wallet_shortcut", institution="uob")
    earlier = _statement_expense(database, evidence, "Synthetic Bistro Bar", day=date(2026, 3, 1))
    _owner_categorize(database, earlier, ids["Dining"])
    account_id, artifact_id, wallet_extraction = evidence
    _ = account_id
    wallet_claim = ClaimBook(database).record(
        ClaimDraft(
            claim_type=ClaimType.REAL_TIME,
            financial_account_id=evidence[0],
            source_artifact_id=artifact_id,
            extraction_id=wallet_extraction,
            raw_description="Synthetic Bistro",
            authorized_amount=Money.parse("-20.00", "SGD"),
            original_amount=Money.parse("-15.00", "USD"),
            occurrence_at=datetime(2026, 3, 7, 11, 30, tzinfo=UTC),
            transaction_kind_hint=TransactionKind.EXPENSE.value,
        )
    )
    statement = ClaimBook(database).record(
        ClaimDraft(
            claim_type=ClaimType.STATEMENT,
            financial_account_id=evidence[0],
            source_artifact_id=artifact_id,
            extraction_id=wallet_extraction,
            raw_description="Synthetic Bistro",
            posted_amount=Money.parse("-20.10", "SGD"),
            original_amount=Money.parse("-15.00", "USD"),
            provider_transaction_date=date(2026, 3, 7),
            posting_date=date(2026, 3, 7),
            transaction_kind_hint=TransactionKind.EXPENSE.value,
        )
    )
    target = (
        FinancialHistory(database)
        .confirm(
            Confirmation(
                statement_claim_id=statement.id,
                real_time_claim_id=wallet_claim.id,
                kind=TransactionKind.EXPENSE,
                counterparty="Synthetic Bistro",
            )
        )
        .id
    )
    proposer = _RecordingProposer(ids["Dining"])
    JevCategorizer(database, proposer).categorize_transaction(target)
    assert len(proposer.subjects) == 1
    state = jev_state(proposer.subjects[0])
    assert state == {
        "counterparty": "Synthetic Bistro",
        "normalized_counterparty": "synthetic bistro",
        "amount": "-20.10",
        "currency": "SGD",
        "effective_date": "2026-03-07",
        "kind": "expense",
        "source_channel": "apple_wallet",
        "account_kind": "credit_card",
        "institution": "uob",
        "local_time_bucket": "evening",
        "local_weekday": "saturday",
        "original_amount": "-15.00",
        "original_currency": "USD",
        "similar_confirmed_transactions": [
            {
                "counterparty": "Synthetic Bistro Bar",
                "normalized_counterparty": "synthetic bistro bar",
                "amount": "-12.34",
                "currency": "SGD",
                "kind": "expense",
                "category": "Dining",
                "date": "2026-03-01",
                "source": "owner_confirmed",
            }
        ],
    }


def test_statement_only_channel_and_no_foreign_fields_for_local_spend(
    database: Database,
) -> None:
    evidence = _evidence(database, institution="dbs")
    target = _statement_expense(database, evidence, "Synthetic Local Shop")
    with database.transaction() as session:
        derived = derived_for_transaction(session, target)
    assert derived.source_channel == "statement"
    assert derived.institution == "dbs"
    assert derived.original_amount is None
    assert derived.local_time_bucket is None


def test_jev_state_never_carries_forbidden_fields(database: Database) -> None:
    ids = _transport_tree(database)
    evidence = _evidence(database, adapter_key="apple_wallet_shortcut")
    with database.transaction() as session:
        session.add(Category(id=uuid7(), name="Uncategorized", active=True, sort_order=0))
    claim_id = _wallet_claim(
        database,
        evidence,
        "Synthetic Wallet Shop",
        original=Money.parse("-7.00", "MYR"),
    )
    proposer = _RecordingProposer(ids["Dining"])
    JevCategorizer(database, proposer).categorize_claim(claim_id)
    state: dict[str, Any] = jev_state(proposer.subjects[0])
    target = claim_id
    assert_agent_safe(state)
    flat = repr(state)
    assert str(target) not in flat
    assert str(evidence[0]) not in flat
    assert "raw_description" not in flat
    assert state["source_channel"] == "apple_wallet"
    assert state["original_currency"] == "MYR"
    assert not {key.casefold() for key in state} & FORBIDDEN_AGENT_FIELDS


def test_transport_rule_categorize_commits_once(database: Database) -> None:
    _transport_tree(database)
    evidence = _evidence(database)
    target = _statement_expense(database, evidence, "TADA")
    categorizer = JevCategorizer(database, _RecordingProposer())
    commits: list[int] = []
    dialect = database.engine.dialect
    original_commit = dialect.do_commit

    def count_commit(dbapi_connection: Any) -> None:
        commits.append(1)
        original_commit(dbapi_connection)

    dialect.do_commit = count_commit  # type: ignore[method-assign]
    try:
        categorizer.categorize_transaction(target)
    finally:
        dialect.do_commit = original_commit  # type: ignore[method-assign]
    assert len(commits) == 1


def test_description_seed_fills_blanks_and_keeps_owner_text(database: Database) -> None:
    config = Config("alembic.ini")
    command.downgrade(config, "0022")
    catalog = CategoryCatalog(database)
    transport = catalog.create("Transport")
    dining = catalog.create("Dining", description="Owner dining text")
    catalog.create("Groceries", description="   ")
    command.upgrade(config, "head")
    with database.transaction() as session:
        rows = {
            row.name: row.description
            for row in session.scalars(select(Category).where(Category.parent_id.is_(None)))
        }
        splits = session.execute(text("SELECT count(*) FROM category_split")).scalar()
    assert rows["Transport"] == TOP_LEVEL_DESCRIPTIONS["transport"]
    assert rows["Transport"] == (
        "TADA, Grab rides, Gojek, MRT/bus via SimplyGo, taxis, petrol, parking"
    )
    assert rows["Dining"] == "Owner dining text"
    assert rows["Groceries"] == TOP_LEVEL_DESCRIPTIONS["groceries"]
    assert transport.id != dining.id
    assert splits == 0
