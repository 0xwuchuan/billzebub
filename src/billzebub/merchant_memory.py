"""Unambiguous merchant Category memory consulted before Jev.

A normalized counterparty maps to one Category only when the evidence agrees.
Owner categorizations win over Jev applies at confidence 0.9 or higher. More
than one owner Category, or more than one Jev Category with no owner decision,
leaves no row so the worker still calls Jev.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Literal
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session
from uuid6 import uuid7

from billzebub.persistence.models import (
    AuditActor,
    AuditActorKind,
    Category,
    CategorySplit,
    Claim,
    ClaimCategory,
    CorrectionEvent,
    DurableJob,
    FinancialTransaction,
    JevCategorizationAttempt,
    JobStatus,
    MerchantCategoryMemory,
    MerchantMemoryExclusion,
    TransactionClaim,
    TransactionVersion,
)
from billzebub.recurrings import normalize_counterparty

if TYPE_CHECKING:
    from billzebub.persistence.database import Database

MEMORY_REASON = "merchant_memory"
UNDO_REASON = "undo_merchant_apply"
SOURCE_OWNER = "owner"
SOURCE_JEV = "jev"
JEV_MEMORY_MIN_CONFIDENCE = Decimal("0.9")
_UNCATEGORIZED = "Uncategorized"
_SPENDING_KINDS = ("expense", "cash_withdrawal")
SMOKE_SOURCE = "smoke"
_CHUNK = 2000


REFRESH_MERCHANT_MEMORY_JOB = "refresh_merchant_memory"


class MerchantMemoryError(ValueError):
    """Merchant memory could not be read or written."""


@dataclass(frozen=True, slots=True)
class MemoryRule:
    normalized_key: str
    category_id: UUID
    category_name: str
    source: str


@dataclass(frozen=True, slots=True)
class MemoryBackfillReport:
    rules_before: int
    would_write: int
    would_clear: int
    rules_after: int
    written: int
    cleared: int
    applied: bool


def resolve_memory(
    owner_category_ids: set[UUID],
    jev_category_ids: set[UUID],
) -> tuple[UUID, str] | None:
    """Pick one Category, or nothing when the merchant is ambiguous.

    A single owner Category wins even when Jev seeds disagree. Several owner
    Categories, or several Jev Categories with no owner decision, fall through.
    """
    if len(owner_category_ids) == 1:
        return next(iter(owner_category_ids)), SOURCE_OWNER
    if owner_category_ids:
        return None
    if len(jev_category_ids) == 1:
        return next(iter(jev_category_ids)), SOURCE_JEV
    return None


def format_memory_backfill(report: MemoryBackfillReport) -> str:
    lines = [f"before rules={report.rules_before}"]
    if report.applied:
        lines.append(
            f"after rules={report.rules_after} written={report.written} cleared={report.cleared}"
        )
    else:
        lines.append(f"would_write={report.would_write} would_clear={report.would_clear}")
        lines.append(f"after rules={report.rules_after}")
    return "\n".join(lines)


def refresh_merchant_memory(session: Session, counterparty: str) -> MemoryRule | None:
    """Recompute the rule for one counterparty from current owner and Jev evidence."""
    key = normalize_counterparty(counterparty)
    return refresh_normalized_key(session, key)


def enqueue_memory_refresh(session: Session, normalized_key: str) -> None:
    """Queue a rule recompute in the caller's transaction (a transactional outbox).

    The job commits or rolls back with the categorization that made it necessary,
    so the worker never recomputes before the evidence is visible and a crash
    cannot lose the refresh. Duplicates for one key are coalesced when the job
    runs, not here: deduplicating against a job that is already leased would drop
    a refresh whose evidence that job never saw.
    """
    key = normalized_key.strip()
    if not key:
        return
    session.add(
        DurableJob(
            id=uuid7(),
            kind=REFRESH_MERCHANT_MEMORY_JOB,
            payload={"normalized_key": key},
        )
    )


def cancel_queued_refreshes(session: Session, normalized_key: str) -> int:
    """Complete queued refreshes for a key; the caller is about to recompute it."""
    now = datetime.now(UTC)
    result = session.execute(
        update(DurableJob)
        .where(
            DurableJob.kind == REFRESH_MERCHANT_MEMORY_JOB,
            DurableJob.status == JobStatus.QUEUED,
            DurableJob.payload["normalized_key"].as_string() == normalized_key,
        )
        .values(status=JobStatus.SUCCEEDED, updated_at=now, completed_at=now)
    )
    return int(getattr(result, "rowcount", 0) or 0)


def run_memory_refresh_job(database: Database, payload: dict[str, object]) -> None:
    """Worker handler: recompute one merchant rule from committed evidence.

    Queued duplicates are completed first. Each was committed before this
    statement, so the recompute below already sees its categorization.
    """
    key = payload.get("normalized_key")
    if not isinstance(key, str) or not key.strip():
        raise MerchantMemoryError("refresh job has no normalized_key")
    with database.transaction() as session:
        cancel_queued_refreshes(session, key.strip())
        refresh_normalized_key(session, key.strip())


def forget_normalized_key(session: Session, normalized_key: str) -> bool:
    """Drop a future rule without recomputing it from historical evidence."""
    key = normalized_key.strip()
    if not key:
        return False
    existing = session.scalar(
        select(MerchantCategoryMemory).where(MerchantCategoryMemory.normalized_key == key)
    )
    if existing is None:
        return False
    session.delete(existing)
    session.flush()
    return True


def refresh_normalized_key(session: Session, normalized_key: str) -> MemoryRule | None:
    key = normalized_key.strip()
    if not key:
        return None
    desired = _desired_for_keys(session, frozenset({key})).get(key)
    _replace_rule(session, key, desired)
    if desired is None:
        return None
    category = session.get(Category, desired[0])
    if category is None:
        return None
    return MemoryRule(
        normalized_key=key,
        category_id=category.id,
        category_name=category.name,
        source=desired[1],
    )


def rule_for_counterparty(session: Session, counterparty: str) -> MemoryRule | None:
    key = normalize_counterparty(counterparty)
    if not key:
        return None
    row = session.scalar(
        select(MerchantCategoryMemory).where(MerchantCategoryMemory.normalized_key == key)
    )
    if row is None:
        row = _legacy_doubled_rule(session, key)
    if row is None:
        return None
    category = session.get(Category, row.category_id)
    if (
        category is None
        or not category.active
        or (category.parent_id is None and category.name == _UNCATEGORIZED)
    ):
        return None
    return MemoryRule(
        normalized_key=row.normalized_key,
        category_id=category.id,
        category_name=category.name,
        source=row.source,
    )


def _legacy_doubled_rule(session: Session, key: str) -> MerchantCategoryMemory | None:
    """A rule stored before doubled Wallet keys ("tada tada") were collapsed to "tada".

    Only an unambiguous legacy row counts; the next refresh rewrites it under
    the collapsed key.
    """
    doubled = f"{key} {key}"
    legacy = [
        row
        for row in session.scalars(
            select(MerchantCategoryMemory).where(
                MerchantCategoryMemory.normalized_key.in_((doubled, f"{doubled} {doubled}"))
            )
        )
        if row.normalized_key in (doubled, f"{doubled} {doubled}")
    ]
    if len({row.category_id for row in legacy}) != 1:
        return None
    return legacy[0]


def list_memory_rules(session: Session) -> tuple[MemoryRule, ...]:
    rows = session.execute(
        select(MerchantCategoryMemory, Category)
        .join(Category, Category.id == MerchantCategoryMemory.category_id)
        .order_by(MerchantCategoryMemory.normalized_key, MerchantCategoryMemory.id)
    ).all()
    return tuple(
        MemoryRule(
            normalized_key=memory.normalized_key,
            category_id=category.id,
            category_name=category.name,
            source=memory.source,
        )
        for memory, category in rows
        if category.active and not (category.parent_id is None and category.name == _UNCATEGORIZED)
    )


def is_memory_excluded(session: Session, transaction_id: UUID) -> bool:
    found = session.scalar(
        select(MerchantMemoryExclusion.transaction_id).where(
            MerchantMemoryExclusion.transaction_id == transaction_id
        )
    )
    return found is not None


def remember_exclusion(session: Session, transaction_id: UUID, normalized_key: str) -> None:
    key = normalized_key.strip()
    if not key:
        return
    session.execute(
        insert(MerchantMemoryExclusion)
        .values(
            transaction_id=transaction_id,
            normalized_key=key,
            created_at=datetime.now(UTC),
        )
        .on_conflict_do_update(
            index_elements=(MerchantMemoryExclusion.transaction_id,),
            set_={"normalized_key": key},
        )
    )


def clear_exclusion(session: Session, transaction_id: UUID) -> None:
    session.execute(
        delete(MerchantMemoryExclusion).where(
            MerchantMemoryExclusion.transaction_id == transaction_id
        )
    )


def clear_exclusions(session: Session, transaction_ids: set[UUID]) -> None:
    if not transaction_ids:
        return
    session.execute(
        delete(MerchantMemoryExclusion).where(
            MerchantMemoryExclusion.transaction_id.in_(transaction_ids)
        )
    )


def backfill_merchant_memory(database: Database, *, apply: bool) -> MemoryBackfillReport:
    """Rebuild every merchant rule. Dry-run is the default and writes nothing."""
    with database.transaction() as session:
        before_rows = list_memory_rules(session)
        desired = _desired_for_keys(session, None)
        current = {rule.normalized_key: (rule.category_id, rule.source) for rule in before_rows}
        keys = set(desired) | set(current)
        would_write = 0
        would_clear = 0
        for key in keys:
            if desired.get(key) == current.get(key):
                continue
            if key in desired:
                would_write += 1
            else:
                would_clear += 1
        written = 0
        cleared = 0
        if apply:
            for key in sorted(keys):
                if desired.get(key) == current.get(key):
                    continue
                _replace_rule(session, key, desired.get(key))
                if key in desired:
                    written += 1
                else:
                    cleared += 1
            after = len(list_memory_rules(session))
        else:
            after = len(before_rows)
        return MemoryBackfillReport(
            rules_before=len(before_rows),
            would_write=would_write,
            would_clear=would_clear,
            rules_after=after,
            written=written,
            cleared=cleared,
            applied=apply,
        )


def _replace_rule(
    session: Session,
    key: str,
    desired: tuple[UUID, str] | None,
) -> None:
    existing = session.scalar(
        select(MerchantCategoryMemory).where(MerchantCategoryMemory.normalized_key == key)
    )
    if desired is None:
        if existing is not None:
            session.delete(existing)
            session.flush()
        return
    category_id, source = desired
    now = datetime.now(UTC)
    if existing is None:
        session.add(
            MerchantCategoryMemory(
                id=uuid7(),
                normalized_key=key,
                category_id=category_id,
                source=source,
                created_at=now,
                updated_at=now,
            )
        )
    else:
        existing.category_id = category_id
        existing.source = source
        existing.updated_at = now
    session.flush()


def _desired_for_keys(
    session: Session,
    only: frozenset[str] | None,
) -> dict[str, tuple[UUID, str]]:
    owner: dict[str, set[UUID]] = defaultdict(set)
    jev: dict[str, set[UUID]] = defaultdict(set)
    for key, category_id, source in _evidence(session, only):
        if source == SOURCE_OWNER:
            owner[key].add(category_id)
        elif source == SOURCE_JEV:
            jev[key].add(category_id)
    keys = set(owner) | set(jev)
    if only is not None:
        keys |= set(only)
    desired: dict[str, tuple[UUID, str]] = {}
    for key in keys:
        if not key:
            continue
        resolved = resolve_memory(owner.get(key, set()), jev.get(key, set()))
        if resolved is None:
            continue
        category_id, source = resolved
        category = session.get(Category, category_id)
        if (
            category is None
            or not category.active
            or (category.parent_id is None and category.name == _UNCATEGORIZED)
        ):
            continue
        desired[key] = (category.id, source)
    if only is not None:
        return {key: value for key, value in desired.items() if key in only}
    return desired


def _evidence(
    session: Session,
    only: frozenset[str] | None,
) -> list[tuple[str, UUID, str]]:
    """Collect (key, Category, source) evidence, restricted to `only` keys when given.

    Counterparties are normalized before any per-Transaction lookup, so refreshing
    one merchant never loads evidence for the others.
    """
    found: list[tuple[str, UUID, str]] = []
    spending = _current_spending(session, only)
    sources = _transaction_sources(session, spending)
    for transaction_id, key, category_id in spending:
        source = sources.get(transaction_id)
        if source is not None:
            found.append((key, category_id, source))
    for key, category_id in _claim_only_jev(session, only):
        found.append((key, category_id, SOURCE_JEV))
    return found


def _chunks[T](items: Sequence[T], size: int = _CHUNK) -> Iterator[Sequence[T]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def _current_spending(
    session: Session,
    only: frozenset[str] | None,
) -> list[tuple[UUID, str, UUID]]:
    """Current spending Transactions with exactly one usable Category: (id, key, Category)."""
    candidates = session.execute(
        select(FinancialTransaction.id, TransactionVersion.id, TransactionVersion.counterparty)
        .join(
            TransactionVersion,
            (TransactionVersion.transaction_id == FinancialTransaction.id)
            & (TransactionVersion.version == FinancialTransaction.current_version),
        )
        .where(TransactionVersion.kind.in_(_SPENDING_KINDS))
    ).all()
    matched: dict[UUID, tuple[UUID, str]] = {}
    for transaction_id, version_id, counterparty in candidates:
        key = normalize_counterparty(counterparty)
        if not key or (only is not None and key not in only):
            continue
        matched[version_id] = (transaction_id, key)
    usable: dict[UUID, list[UUID]] = defaultdict(list)
    for version_ids in _chunks(list(matched)):
        rows = session.execute(
            select(
                CategorySplit.transaction_version_id, Category.id, Category.name, Category.parent_id
            )
            .join(Category, Category.id == CategorySplit.category_id)
            .where(CategorySplit.transaction_version_id.in_(version_ids))
        ).all()
        for version_id, category_id, name, parent_id in rows:
            if not (parent_id is None and name == _UNCATEGORIZED):
                usable[version_id].append(category_id)
    loaded: list[tuple[UUID, str, UUID]] = []
    for version_id, (transaction_id, key) in matched.items():
        categories = usable.get(version_id, [])
        if len(categories) == 1:
            loaded.append((transaction_id, key, categories[0]))
    return loaded


def _transaction_sources(
    session: Session,
    spending: Sequence[tuple[UUID, str, UUID]],
) -> dict[UUID, str]:
    """Resolve the evidence source for each Transaction with a fixed number of queries."""
    transaction_ids = [transaction_id for transaction_id, _key, _category in spending]
    events: dict[UUID, list[CorrectionEvent]] = defaultdict(list)
    for ids in _chunks(transaction_ids):
        for event in session.scalars(
            select(CorrectionEvent)
            .where(CorrectionEvent.transaction_id.in_(ids))
            .order_by(CorrectionEvent.created_at.desc(), CorrectionEvent.id.desc())
        ):
            events[event.transaction_id].append(event)
    all_events = [event for per_transaction in events.values() for event in per_transaction]
    primary = _primary_categories(
        session,
        {event.replacement_version_id for event in all_events}
        | {event.prior_version_id for event in all_events},
    )
    owner_actors = _owner_actor_ids(
        session,
        {event.actor_id for event in all_events if event.actor_id is not None},
    )
    jev_applied_transactions = _jev_applied_pairs(session, "transaction_id", transaction_ids)
    claim_ids = _real_time_claim_ids(session, transaction_ids)
    stored_claim_categories = _claim_categories(session, list(claim_ids.values()))
    jev_applied_claims = _jev_applied_pairs(session, "claim_id", list(claim_ids.values()))

    sources: dict[UUID, str] = {}
    for transaction_id, _key, category_id in spending:
        decided, source = _event_chain_source(
            events.get(transaction_id, ()),
            category_id,
            primary=primary,
            owner_actors=owner_actors,
            jev_applied=jev_applied_transactions,
        )
        if not decided:
            claim_id = claim_ids.get(transaction_id)
            if (
                claim_id is not None
                and stored_claim_categories.get(claim_id) == category_id
                and (claim_id, category_id) in jev_applied_claims
            ):
                source = SOURCE_JEV
        if source is not None:
            sources[transaction_id] = source
    return sources


def _event_chain_source(
    events: Sequence[CorrectionEvent],
    category_id: UUID,
    *,
    primary: dict[UUID, UUID | None],
    owner_actors: set[UUID],
    jev_applied: set[tuple[UUID, UUID]],
) -> tuple[bool, str | None]:
    """Newest Correction that moved the Transaction into the Category decides the source.

    `decided` is False when no Correction moved it there, so the confirmed Claim decides.
    """
    for event in events:
        if event.source == SMOKE_SOURCE:
            continue
        if primary.get(event.replacement_version_id) != category_id:
            continue
        if primary.get(event.prior_version_id) == category_id:
            continue
        if event.reason in {MEMORY_REASON, UNDO_REASON}:
            return True, None
        if event.actor_id is not None and event.actor_id in owner_actors:
            return True, SOURCE_OWNER
        if (
            event.reason == "jev_categorization"
            and (event.transaction_id, category_id) in jev_applied
        ):
            return True, SOURCE_JEV
        return True, None
    return False, None


def _owner_actor_ids(session: Session, actor_ids: set[UUID]) -> set[UUID]:
    found: set[UUID] = set()
    for ids in _chunks(list(actor_ids)):
        found.update(
            session.scalars(
                select(AuditActor.id).where(
                    AuditActor.id.in_(ids),
                    AuditActor.kind == AuditActorKind.OWNER,
                )
            )
        )
    return found


def _real_time_claim_ids(session: Session, transaction_ids: Sequence[UUID]) -> dict[UUID, UUID]:
    found: dict[UUID, UUID] = {}
    for ids in _chunks(transaction_ids):
        for transaction_id, claim_id in session.execute(
            select(TransactionClaim.transaction_id, TransactionClaim.claim_id).where(
                TransactionClaim.transaction_id.in_(ids),
                TransactionClaim.role == "real_time",
            )
        ):
            found.setdefault(transaction_id, claim_id)
    return found


def _claim_categories(session: Session, claim_ids: Sequence[UUID]) -> dict[UUID, UUID]:
    found: dict[UUID, UUID] = {}
    for ids in _chunks(claim_ids):
        for claim_id, category_id in session.execute(
            select(ClaimCategory.claim_id, ClaimCategory.category_id).where(
                ClaimCategory.claim_id.in_(ids)
            )
        ):
            found.setdefault(claim_id, category_id)
    return found


def _jev_applied_pairs(
    session: Session,
    subject: Literal["transaction_id", "claim_id"],
    subject_ids: Sequence[UUID],
) -> set[tuple[UUID, UUID]]:
    """(subject, Category) pairs where Jev applied that Category confidently."""
    column = (
        JevCategorizationAttempt.transaction_id
        if subject == "transaction_id"
        else JevCategorizationAttempt.claim_id
    )
    found: set[tuple[UUID, UUID]] = set()
    for ids in _chunks(subject_ids):
        for subject_id, category_id in session.execute(
            select(column, JevCategorizationAttempt.category_id)
            .where(
                column.in_(ids),
                JevCategorizationAttempt.action == "apply",
                JevCategorizationAttempt.choice_confidence >= JEV_MEMORY_MIN_CONFIDENCE,
                JevCategorizationAttempt.category_id.is_not(None),
            )
            .distinct()
        ):
            if subject_id is not None and category_id is not None:
                found.add((subject_id, category_id))
    return found


def _claim_only_jev(
    session: Session,
    only: frozenset[str] | None,
) -> list[tuple[str, UUID]]:
    rows = session.execute(
        select(Claim.raw_description, ClaimCategory.category_id, Claim.id)
        .join(ClaimCategory, ClaimCategory.claim_id == Claim.id)
        .where(~Claim.id.in_(select(TransactionClaim.claim_id)))
    ).all()
    candidates: list[tuple[str, UUID, UUID]] = []
    for raw_description, category_id, claim_id in rows:
        counterparty = " ".join(raw_description.split())[:300]
        key = normalize_counterparty(counterparty) if counterparty else ""
        if key and (only is None or key in only):
            candidates.append((key, category_id, claim_id))
    applied = _jev_applied_pairs(session, "claim_id", [claim_id for _k, _c, claim_id in candidates])
    return [
        (key, category_id)
        for key, category_id, claim_id in candidates
        if (claim_id, category_id) in applied
    ]


def _primary_categories(
    session: Session,
    version_ids: set[UUID],
) -> dict[UUID, UUID | None]:
    """Each version's single non-Uncategorized Category, or None when not exactly one."""
    usable: dict[UUID, list[UUID]] = defaultdict(list)
    for ids in _chunks(list(version_ids)):
        for version_id, category_id, name, parent_id in session.execute(
            select(
                CategorySplit.transaction_version_id, Category.id, Category.name, Category.parent_id
            )
            .join(CategorySplit, CategorySplit.category_id == Category.id)
            .where(CategorySplit.transaction_version_id.in_(ids))
        ):
            if not (parent_id is None and name == _UNCATEGORIZED):
                usable[version_id].append(category_id)
    return {
        version_id: (usable[version_id][0] if len(usable.get(version_id, ())) == 1 else None)
        for version_id in version_ids
    }
