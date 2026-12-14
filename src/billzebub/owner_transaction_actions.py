"""Owner-authored Transaction actions that preserve Financial History."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy.orm import Session

from billzebub.financial_history import (
    CategoryAllocation,
    Correction,
    FinancialHistory,
    FinancialHistoryError,
    TransactionKind,
    TransactionSnapshot,
)
from billzebub.merchant_memory import (
    clear_exclusion,
    enqueue_memory_refresh,
    refresh_merchant_memory,
)
from billzebub.money import Money
from billzebub.persistence.models import Category
from billzebub.recurrings import normalize_counterparty

if TYPE_CHECKING:
    from billzebub.persistence.database import Database


class OwnerTransactionActionError(ValueError):
    """An owner action would violate the current Transaction's invariants."""


class MemoryRefresh(StrEnum):
    """When to recompute the merchant rule a categorization may change."""

    INLINE = "inline"
    """In this transaction. Right for the worker, which has nothing to keep responsive."""
    DEFER = "defer"
    """Queue a durable worker job in this transaction. Right for any HTTP request."""
    SKIP = "skip"
    """The caller refreshes or queues each distinct merchant itself, once."""


@dataclass(frozen=True, slots=True)
class OwnerCategorizationCommand:
    transaction_id: UUID
    expected_version: int
    category_id: UUID
    actor_id: UUID
    reason: str = "owner_categorization"
    memory_refresh: MemoryRefresh = MemoryRefresh.INLINE
    smoke: bool = False


class OwnerTransactionActions:
    """Apply the small set of owner actions that change effective Transaction facts."""

    def __init__(self, database: Database) -> None:
        self._database = database
        self._history = FinancialHistory(database)

    def categorize(self, command: OwnerCategorizationCommand) -> TransactionSnapshot:
        with self._database.transaction() as session:
            return self.categorize_in_session(session, command)

    def categorize_in_session(
        self,
        session: Session,
        command: OwnerCategorizationCommand,
    ) -> TransactionSnapshot:
        """Categorize inside the caller's transaction."""
        snapshot = self._history.current_in_session(session, command.transaction_id)
        if snapshot.version != command.expected_version:
            raise OwnerTransactionActionError("Transaction version is stale")
        if snapshot.kind not in {TransactionKind.EXPENSE, TransactionKind.CASH_WITHDRAWAL}:
            raise OwnerTransactionActionError("only an Expense can be categorized")
        category = session.get(Category, command.category_id)
        if category is None or not category.active or self._is_uncategorized(category):
            raise OwnerTransactionActionError("Category is not available for categorization")
        if command.smoke and {split.category_id for split in snapshot.category_splits} != {
            category.id
        }:
            raise OwnerTransactionActionError(
                "a smoke categorization must keep the Transaction's current Category"
            )
        try:
            updated = self._history.correct_in_session(
                session,
                Correction(
                    transaction_id=command.transaction_id,
                    reason=command.reason,
                    category_splits=(
                        CategoryAllocation(
                            category_id=category.id,
                            amount=Money(
                                abs(snapshot.posted_amount.amount),
                                snapshot.posted_amount.currency,
                            ),
                        ),
                    ),
                    actor_id=command.actor_id,
                    source="smoke" if command.smoke else None,
                ),
            )
        except FinancialHistoryError as error:
            raise OwnerTransactionActionError(str(error)) from error
        if command.smoke:
            # A smoke write re-applies the current Category: no exclusion or memory change.
            return updated
        if command.reason == "owner_categorization":
            clear_exclusion(session, command.transaction_id)
        if command.memory_refresh is MemoryRefresh.INLINE:
            refresh_merchant_memory(session, updated.counterparty)
        elif command.memory_refresh is MemoryRefresh.DEFER:
            enqueue_memory_refresh(session, normalize_counterparty(updated.counterparty))
        return updated

    @staticmethod
    def _is_uncategorized(category: Category) -> bool:
        return category.parent_id is None and category.name == "Uncategorized"
