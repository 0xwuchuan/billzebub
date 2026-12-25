"""Similar confirmed Transactions attached to Jev state.

The list follows the TypeSafe basic_memory shape: one named list on the state
object, agent-safe fields only, no Transaction ids.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from billzebub.jev import JevDerivedState, JevSubject, SimilarConfirmed
from billzebub.merchant_memory import SOURCE_JEV, SOURCE_OWNER, _transaction_sources
from billzebub.persistence.models import (
    Category,
    CategorySplit,
    Claim,
    Extraction,
    FinancialAccount,
    FinancialTransaction,
    TransactionClaim,
    TransactionVersion,
)
from billzebub.recurrings import normalize_counterparty

SIMILAR_LIMIT = 8
OWNER_CONFIRMED = "owner_confirmed"
JEV_APPLIED = "jev_applied"
_SOURCE_LABELS = {SOURCE_OWNER: OWNER_CONFIRMED, SOURCE_JEV: JEV_APPLIED}
_SOURCE_ORDER = {OWNER_CONFIRMED: 0, None: 1, JEV_APPLIED: 2}
CHANNEL_APPLE_WALLET = "apple_wallet"
CHANNEL_PAYLAH = "paylah"
CHANNEL_STATEMENT = "statement"
_ADAPTER_CHANNELS = {
    "apple_wallet_shortcut": CHANNEL_APPLE_WALLET,
    "paylah_shortcut": CHANNEL_PAYLAH,
}
_SINGAPORE = ZoneInfo("Asia/Singapore")
_UNCATEGORIZED = "Uncategorized"
_SPENDING_KINDS = ("expense", "cash_withdrawal")


@dataclass(frozen=True, slots=True)
class _Candidate:
    counterparty: str
    normalized_counterparty: str
    amount: str
    currency: str
    kind: str
    category: str
    effective_date: str
    source: str | None = None
    category_id: UUID | None = None
    transaction_id: UUID | None = None


def similar_confirmed(
    session: Session,
    subject: JevSubject,
    *,
    exclude_transaction_id: UUID | None = None,
    limit: int = SIMILAR_LIMIT,
) -> tuple[SimilarConfirmed, ...]:
    """Top confirmed spends, same merchant first, then kind and amount."""
    bounded = max(0, min(limit, 10))
    if bounded == 0:
        return ()
    candidates = _candidates(session, exclude_transaction_id)
    subject_key = normalize_counterparty(subject.counterparty)
    owner_merchants = {
        candidate.normalized_counterparty
        for candidate in candidates
        if candidate.source == OWNER_CONFIRMED and candidate.normalized_counterparty
    }
    # A Jev-only example for a merchant the owner already categorized adds noise
    # and can repeat an earlier Jev mistake, so drop it.
    kept = [
        candidate
        for candidate in candidates
        if not (
            candidate.source == JEV_APPLIED and candidate.normalized_counterparty in owner_merchants
        )
    ]
    ranked = sorted(
        kept,
        key=lambda candidate: _rank(candidate, subject, subject_key),
        reverse=True,
    )
    return tuple(
        SimilarConfirmed(
            counterparty=candidate.counterparty,
            normalized_counterparty=candidate.normalized_counterparty,
            amount=candidate.amount,
            currency=candidate.currency,
            kind=candidate.kind,
            category=candidate.category,
            date=candidate.effective_date,
            source=candidate.source,
        )
        for candidate in ranked[:bounded]
    )


def similarity_rank(
    *,
    subject_key: str,
    subject_kind: str,
    subject_amount: str,
    candidate_key: str,
    candidate_kind: str,
    candidate_amount: str,
) -> tuple[int, float, int, Decimal]:
    """Sort key. Higher is closer. Same normalized merchant outranks the rest."""
    same_merchant = int(bool(subject_key) and candidate_key == subject_key)
    overlap = _jaccard(subject_key, candidate_key)
    same_kind = int(candidate_kind == subject_kind)
    return (same_merchant, overlap, same_kind, -_amount_gap(subject_amount, candidate_amount))


def _rank(
    candidate: _Candidate,
    subject: JevSubject,
    subject_key: str,
) -> tuple[int, int, float, int, Decimal, str]:
    score = similarity_rank(
        subject_key=subject_key,
        subject_kind=subject.kind,
        subject_amount=subject.amount,
        candidate_key=candidate.normalized_counterparty,
        candidate_kind=candidate.kind,
        candidate_amount=candidate.amount,
    )
    # Same-merchant examples come first, so unrelated owner examples cannot push
    # them out of the limit. Within each group, owner_confirmed ranks ahead of
    # unlabelled examples, and those ahead of examples decided only by Jev.
    same_merchant, overlap, same_kind, amount_gap = score
    return (
        same_merchant,
        -_SOURCE_ORDER.get(candidate.source, 1),
        overlap,
        same_kind,
        amount_gap,
        candidate.effective_date,
    )


def _candidates(session: Session, exclude_transaction_id: UUID | None) -> list[_Candidate]:
    query = (
        select(
            FinancialTransaction.id,
            TransactionVersion.counterparty,
            TransactionVersion.posted_amount,
            TransactionVersion.posted_currency,
            TransactionVersion.kind,
            TransactionVersion.effective_date,
            Category.id,
            Category.name,
            Category.parent_id,
        )
        .join(
            TransactionVersion,
            (TransactionVersion.transaction_id == FinancialTransaction.id)
            & (TransactionVersion.version == FinancialTransaction.current_version),
        )
        .join(CategorySplit, CategorySplit.transaction_version_id == TransactionVersion.id)
        .join(Category, Category.id == CategorySplit.category_id)
        .where(TransactionVersion.kind.in_(_SPENDING_KINDS))
    )
    if exclude_transaction_id is not None:
        query = query.where(FinancialTransaction.id != exclude_transaction_id)
    rows = session.execute(query).all()
    parent_ids = {parent_id for *_rest, parent_id in rows if parent_id is not None}
    parents = _parent_names(session, parent_ids)
    grouped: dict[UUID, list[tuple[str, Decimal, str, str, date, UUID, str, UUID | None]]] = (
        defaultdict(list)
    )
    for (
        transaction_id,
        counterparty,
        posted_amount,
        posted_currency,
        kind,
        effective_date,
        category_id,
        name,
        parent_id,
    ) in rows:
        grouped[transaction_id].append(
            (
                counterparty,
                posted_amount,
                posted_currency,
                kind,
                effective_date,
                category_id,
                name,
                parent_id,
            )
        )
    loaded: list[_Candidate] = []
    for transaction_id, splits in grouped.items():
        usable = [
            split for split in splits if not (split[7] is None and split[6] == _UNCATEGORIZED)
        ]
        names = {split[6] for split in usable}
        if len(names) != 1:
            continue
        (
            counterparty,
            posted_amount,
            posted_currency,
            kind,
            effective_date,
            category_id,
            name,
            parent_id,
        ) = usable[0]
        parent = parents.get(parent_id) if parent_id is not None else None
        category = f"{parent} > {name}" if parent else name
        loaded.append(
            _Candidate(
                counterparty=counterparty,
                normalized_counterparty=normalize_counterparty(counterparty),
                amount=format(posted_amount, "f"),
                currency=posted_currency,
                kind=kind,
                category=category,
                effective_date=effective_date.isoformat(),
                category_id=category_id,
                transaction_id=transaction_id,
            )
        )
    sources = _transaction_sources(
        session,
        [
            (candidate.transaction_id, candidate.normalized_counterparty, candidate.category_id)
            for candidate in loaded
            if candidate.transaction_id is not None and candidate.category_id is not None
        ],
    )
    return [
        replace(
            candidate,
            source=_SOURCE_LABELS.get(
                sources.get(candidate.transaction_id, "")
                if candidate.transaction_id is not None
                else ""
            ),
        )
        for candidate in loaded
    ]


def _parent_names(session: Session, parent_ids: set[UUID]) -> dict[UUID, str]:
    if not parent_ids:
        return {}
    rows = session.execute(
        select(Category.id, Category.name).where(Category.id.in_(parent_ids))
    ).all()
    names: dict[UUID, str] = {}
    for category_id, name in rows:
        names[category_id] = name
    return names


def _jaccard(left: str, right: str) -> float:
    left_tokens = set(left.split())
    right_tokens = set(right.split())
    if not left_tokens or not right_tokens:
        return 0.0
    return len(left_tokens & right_tokens) / len(left_tokens | right_tokens)


def _amount_gap(left: str, right: str) -> Decimal:
    try:
        return abs(abs(Decimal(left)) - abs(Decimal(right)))
    except (InvalidOperation, ValueError):
        return Decimal("999999999")


def local_time_bucket(moment: datetime) -> str:
    """Asia/Singapore time-of-day bucket: night, morning, afternoon, or evening."""
    hour = moment.astimezone(_SINGAPORE).hour
    if hour < 5:
        return "night"
    if hour < 12:
        return "morning"
    if hour < 17:
        return "afternoon"
    if hour < 22:
        return "evening"
    return "night"


def local_weekday(moment: datetime) -> str:
    return moment.astimezone(_SINGAPORE).strftime("%A").casefold()


def _channel_for_adapters(adapters: Sequence[tuple[str, str | None]]) -> str | None:
    """Prefer the Real-time Claim's channel; a statement-only Transaction is ``statement``."""
    for role, adapter in adapters:
        if role == "real_time":
            return _ADAPTER_CHANNELS.get(adapter or "", CHANNEL_APPLE_WALLET)
    if any(role == "statement" for role, _adapter in adapters):
        return CHANNEL_STATEMENT
    return None


def _foreign_money(
    original_amount: Decimal | None,
    original_currency: str | None,
    posted_currency: str | None,
) -> tuple[str | None, str | None]:
    if original_amount is None or not original_currency:
        return None, None
    if posted_currency is not None and original_currency.upper() == posted_currency.upper():
        return None, None
    return format(original_amount, "f"), original_currency.upper()


def derived_for_transaction(session: Session, transaction_id: UUID) -> JevDerivedState:
    """Labels for one Transaction: channel, account kind, institution, local time, foreign spend."""
    row = session.execute(
        select(
            FinancialTransaction.financial_account_id,
            TransactionVersion.occurrence_at,
            TransactionVersion.posted_currency,
        )
        .join(
            TransactionVersion,
            (TransactionVersion.transaction_id == FinancialTransaction.id)
            & (TransactionVersion.version == FinancialTransaction.current_version),
        )
        .where(FinancialTransaction.id == transaction_id)
    ).one_or_none()
    if row is None:
        return JevDerivedState()
    account_id, occurrence_at, posted_currency = row
    account = session.get(FinancialAccount, account_id)
    claims = session.execute(
        select(
            TransactionClaim.role,
            Extraction.adapter_key,
            Claim.original_amount,
            Claim.original_currency,
            Claim.occurrence_at,
        )
        .join(Claim, Claim.id == TransactionClaim.claim_id)
        .join(Extraction, Extraction.id == Claim.extraction_id)
        .where(TransactionClaim.transaction_id == transaction_id)
    ).all()
    if occurrence_at is None:
        occurrence_at = next(
            (
                claim_occurrence
                for role, _a, _oa, _oc, claim_occurrence in claims
                if role == "real_time" and claim_occurrence is not None
            ),
            None,
        )
    original = next(
        (
            (amount, currency)
            for _role, _adapter, amount, currency, _occ in sorted(
                claims, key=lambda claim: claim[0] != "statement"
            )
            if amount is not None and currency
        ),
        (None, None),
    )
    original_amount, original_currency = _foreign_money(original[0], original[1], posted_currency)
    return JevDerivedState(
        source_channel=_channel_for_adapters([(role, adapter) for role, adapter, *_ in claims]),
        account_kind=_account_kind(account),
        institution=account.institution if account is not None else None,
        local_time_bucket=local_time_bucket(occurrence_at) if occurrence_at is not None else None,
        local_weekday=local_weekday(occurrence_at) if occurrence_at is not None else None,
        original_amount=original_amount,
        original_currency=original_currency,
    )


def derived_for_claim(session: Session, claim: Claim) -> JevDerivedState:
    """Labels for one claim-only provisional Real-time Claim."""
    adapter = session.scalar(
        select(Extraction.adapter_key).where(Extraction.id == claim.extraction_id)
    )
    account = session.get(FinancialAccount, claim.financial_account_id)
    original_amount, original_currency = _foreign_money(
        claim.original_amount, claim.original_currency, claim.authorized_currency
    )
    occurrence_at = claim.occurrence_at
    return JevDerivedState(
        source_channel=_ADAPTER_CHANNELS.get(adapter or "", CHANNEL_APPLE_WALLET),
        account_kind=_account_kind(account),
        institution=account.institution if account is not None else None,
        local_time_bucket=local_time_bucket(occurrence_at) if occurrence_at is not None else None,
        local_weekday=local_weekday(occurrence_at) if occurrence_at is not None else None,
        original_amount=original_amount,
        original_currency=original_currency,
    )


def _account_kind(account: FinancialAccount | None) -> str | None:
    if account is None:
        return None
    kind = account.kind
    return kind.value if hasattr(kind, "value") else str(kind)
