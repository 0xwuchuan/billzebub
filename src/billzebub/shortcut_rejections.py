"""Owner cleanup for Shortcut deliveries that were rejected and are not worth acting on."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import select

from billzebub.persistence.models import Extraction, PendingReview
from billzebub.review_actions import ReviewActions
from billzebub.reviews import ReviewDecision

if TYPE_CHECKING:
    from billzebub.persistence.database import Database

_CONDITION = "shortcut_payload_invalid"
_DECISION = "exclude_source_artifact"
_SHORTCUT_ADAPTER_KEYS = ("apple_wallet_shortcut", "paylah_shortcut")


@dataclass(frozen=True, slots=True)
class DismissReport:
    pending: int
    dismissed: int


def dismiss_rejected(database: Database, *, apply: bool) -> DismissReport:
    """Exclude every pending shortcut_payload_invalid Review and hide its failed Extractions.

    Blocking setup Reviews (unmapped card, PayLah account) are left alone: they need a decision.
    Reads only unless apply is true. Safe to repeat.
    """
    with database.transaction() as session:
        reviews = [
            (review.id, review.version, review.subject_id)
            for review in session.scalars(
                select(PendingReview).where(
                    PendingReview.condition_code == _CONDITION,
                    PendingReview.status == "pending",
                )
            )
        ]
    if not apply:
        return DismissReport(pending=len(reviews), dismissed=0)
    actions = ReviewActions(database)
    for review_id, version, _ in reviews:
        actions.decide(
            ReviewDecision(review_id=review_id, expected_version=version, choice=_DECISION)
        )
    now = datetime.now(UTC)
    with database.transaction() as session:
        for extraction in session.scalars(
            select(Extraction).where(
                Extraction.artifact_id.in_([subject for _, _, subject in reviews]),
                Extraction.status == "failed",
                Extraction.adapter_key.in_(_SHORTCUT_ADAPTER_KEYS),
                Extraction.dismissed_at.is_(None),
            )
        ):
            extraction.dismissed_at = now
    return DismissReport(pending=len(reviews), dismissed=len(reviews))
