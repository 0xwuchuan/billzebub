"""Fail-closed ingestion of Shortcut Real-time Claims (Apple Wallet and PayLah).

Every authenticated delivery is retained as a Source Artifact first. Each delivery then lands in
exactly one of three buckets:

* accepted: one Provisional Real-time Claim.
* ignored: expected traffic (empty bodies, editor test runs, probes, zero or negative amounts,
  foreign-currency payments). Logged, never shown to the owner.
* rejected: the owner must act (map a card, fix the Shortcut). One Review with a plain reason.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import TYPE_CHECKING, Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session
from uuid6 import uuid7

from billzebub.artifact_capture import ArtifactArrivalInput, ArtifactCapture
from billzebub.financial_account_aliases import AppleWalletAccountRecord, FinancialAccountAliases
from billzebub.persistence.models import (
    Claim,
    ClaimDispositionEvent,
    Extraction,
    FinancialAccount,
    FinancialAccountKind,
    PendingReview,
    ReviewEvent,
    SourceArtifact,
)
from billzebub.reviews import ReviewCondition, ReviewInbox, ReviewSeverity

if TYPE_CHECKING:
    from billzebub.persistence.database import Database

logger = logging.getLogger(__name__)


class AppleWalletCaptureStatus(StrEnum):
    ACCEPTED = "accepted"
    REVIEW_REQUIRED = "review_required"
    IGNORED = "ignored"


@dataclass(frozen=True, slots=True)
class AppleWalletCaptureOutcome:
    status: AppleWalletCaptureStatus
    duplicate: bool


@dataclass(frozen=True, slots=True)
class _Payload:
    schema_version: str
    source: str
    name: str
    merchant: str
    instrument: str | None
    amount: str
    date: str
    ignored_fields: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _ArrivalTyping:
    source_type: str
    adapter_key: str
    metadata: dict[str, Any]


@dataclass(frozen=True, slots=True)
class _Reject:
    """The owner must act: persisted as a failed Extraction plus one Attention Review."""

    code: str
    subject: str
    reason: str


@dataclass(frozen=True, slots=True)
class _Ignore:
    """Expected traffic: logged, never surfaced, no Extraction and no Review."""

    reason: str


@dataclass(frozen=True, slots=True)
class _Accepted:
    payload: _Payload
    account: AppleWalletAccountRecord
    amount: Decimal
    occurrence_at: datetime


@dataclass(frozen=True, slots=True)
class _Decision:
    """What a delivery would become. account_id is set once the account was resolved."""

    outcome: _Accepted | _Reject | _Ignore
    account_id: UUID | None = None


# Every reason and code replay-failed can report, so the CLI can print zero counts too.
REPLAY_IGNORE_REASONS = (
    "blank_test_run",
    "empty_body",
    "empty_json",
    "foreign_currency",
    "negative_amount",
    "probe",
    "zero_amount",
)
REPLAY_REJECT_CODES = (
    "ambiguous_amount",
    "ambiguous_paylah_account",
    "invalid_amount",
    "invalid_card_label",
    "invalid_json",
    "invalid_occurrence_time",
    "invalid_payload_shape",
    "invalid_payload_values",
    "missing_paylah_account",
    "unmapped_card",
    "unsupported_schema_version",
    "unsupported_source",
)


@dataclass(frozen=True, slots=True)
class ReplayReport:
    """Counts only; never payload values."""

    examined: int
    would_create: int
    would_match: int
    duplicate: int
    would_ignore: dict[str, int]
    still_rejected: dict[str, int]
    applied: bool
    created: int
    ignored: int


@dataclass(frozen=True, slots=True)
class _Loaded:
    fields: dict[str, Any] | None
    verdict: _Reject | _Ignore | None


@dataclass(frozen=True, slots=True)
class _Amount:
    value: Decimal
    currency: str | None


_CURRENCY_TOKENS: dict[str, str] = {
    "s$": "SGD",
    "sg$": "SGD",
    "us$": "USD",
    "hk$": "HKD",
    "a$": "AUD",
    "au$": "AUD",
    "nz$": "NZD",
    "c$": "CAD",
    "ca$": "CAD",
    "nt$": "TWD",
    "rm": "MYR",
    "rp": "IDR",
    "€": "EUR",
    "£": "GBP",
    "¥": "JPY",
    "฿": "THB",
    "₩": "KRW",
    "₹": "INR",
    "₫": "VND",
    "₱": "PHP",
    "rmb": "CNY",
}
_MONTHS = (
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
)
_WEEKDAY = re.compile(
    r"^(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?\s+",
    re.IGNORECASE,
)
_DATE_DMY = re.compile(r"^(?P<d>\d{1,2})\s+(?P<m>[A-Za-z]{3,9})\.?\s+(?P<y>\d{4})\b\s*(?P<t>.*)$")
_DATE_MDY = re.compile(r"^(?P<m>[A-Za-z]{3,9})\.?\s+(?P<d>\d{1,2})\s+(?P<y>\d{4})\b\s*(?P<t>.*)$")
_DATE_ISO = re.compile(r"^(?P<y>\d{4})-(?P<mo>\d{2})-(?P<d>\d{2})(?:[T\s]+(?P<t>.*))?$")
_TIME = re.compile(
    r"^(?P<h>\d{1,2}):(?P<mi>\d{2})(?::(?P<s>\d{2})(?:\.\d+)?)?\s*"
    r"(?P<ap>[AaPp]\.?\s?[Mm]\.?)?\s*(?P<tz>Z|[+-]\d{2}:?\d{2})?$"
)
_NUMBER = re.compile(r"\d[\d .,'\u2019]*\d|\d")
_CURRENCY_WORDS = (
    r"S\$|SG\$|US\$|HK\$|A\$|AU\$|NZ\$|C\$|CA\$|NT\$|\$|SGD|USD|EUR|GBP|JPY|MYR|AUD|HKD|CNY|THB"
    r"|IDR|KRW|INR|NZD|CAD|CHF|TWD|VND|PHP|[\u20ac\u00a3\u00a5]"
)
_CANDIDATE = re.compile(
    r"(?<![\d.,])[-\u2212(]?\s*(?P<pre>(?:" + _CURRENCY_WORDS + r")\s*)?"
    r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d{2})?|\d+(?:\.\d{1,2})?)(?!\d|[.,]\d)"
    r"(?P<post>\s*(?:" + _CURRENCY_WORDS + r")(?![A-Za-z]))?"
)
_PLAIN_INTEGER = re.compile(r"\d+")
_PLAIN_DECIMAL = re.compile(r"\d+\.\d{1,2}")
_COMMA_THOUSANDS = re.compile(r"\d{1,3}(?:,\d{3})+")
_COMMA_THOUSANDS_DOT_DECIMAL = re.compile(r"\d{1,3}(?:,\d{3})+\.\d{1,2}")
_DOT_THOUSANDS_COMMA_DECIMAL = re.compile(r"\d{1,3}(?:\.\d{3})+,\d{1,2}")
_COMMA_DECIMAL = re.compile(r"\d+,\d{1,2}")
_SPACE_GROUPED = re.compile(r"\d{1,3}(?: \d{3})+(?:[.,]\d{1,2})?")
_ISO_CURRENCY = re.compile(r"[a-z]{3}")
_MAX_FIELD_LENGTH = 500
_MAX_AMOUNT = Decimal(1_000_000)
_FUTURE_TOLERANCE = timedelta(hours=36)
_PROBE_KEYS = ("probe", "ping", "healthcheck", "health_check")
_KNOWN_FIELDS = frozenset(
    {"schema_version", "source", "name", "merchant", "instrument", "card", "amount", "date"}
)
_PAYLAH_FORBIDDEN = ("merchant", "card", "instrument")


class AppleWalletIngestion:
    """Preserve every authenticated Shortcut delivery before deriving a Claim."""

    _WALLET_ADAPTER_KEY = "apple_wallet_shortcut"
    _PAYLAH_ADAPTER_KEY = "paylah_shortcut"
    _SHORTCUT_ADAPTER_KEYS = (_WALLET_ADAPTER_KEY, _PAYLAH_ADAPTER_KEY)
    _PARSER_VERSION = "3"
    _PROBE2_SCHEMA = "probe-2"
    _REALTIME_SCHEMA = "realtime-1"
    _SOURCE_APPLE_WALLET = "apple_wallet"
    _SOURCE_PAYLAH = "paylah"
    _APPLE_WALLET_SOURCE_ALIASES = frozenset(
        {"apple-wallet", "apple-pay", "applewallet", "applepay", "wallet"}
    )
    _PAYLAH_SOURCE_ALIASES = frozenset({"paylah", "dbs-paylah", "pay-lah"})
    _UNMAPPED_CARD_CONDITION = "apple_wallet_unmapped_card"
    _MISSING_PAYLAH_CONDITION = "paylah_account_missing"
    _AMBIGUOUS_PAYLAH_CONDITION = "paylah_account_ambiguous"
    _PAYLOAD_INVALID_CONDITION = "shortcut_payload_invalid"
    _EXCLUDE_SOURCE_ARTIFACT = "exclude_source_artifact"
    _CONFIGURATION_REVIEW_CONDITIONS = frozenset(
        {
            _UNMAPPED_CARD_CONDITION,
            _MISSING_PAYLAH_CONDITION,
            _AMBIGUOUS_PAYLAH_CONDITION,
            _PAYLOAD_INVALID_CONDITION,
        }
    )
    _PAYLOAD_FAILURE_CODES = frozenset(
        {
            "unsupported_source",
            "unsupported_schema_version",
            "invalid_payload_shape",
            "invalid_payload_values",
            "invalid_json",
            "invalid_amount",
            "ambiguous_amount",
            "invalid_occurrence_time",
            "invalid_card_label",
        }
    )

    def __init__(
        self,
        database: Database,
        artifacts: ArtifactCapture,
        aliases: FinancialAccountAliases,
        *,
        timezone: ZoneInfo,
        on_accepted_claim: Callable[[UUID], None] | None = None,
    ) -> None:
        self._database = database
        self._artifacts = artifacts
        self._aliases = aliases
        self._timezone = timezone
        self._on_accepted_claim = on_accepted_claim

    def ingest(
        self,
        body: bytes,
        *,
        received_at: datetime,
        actor_id: UUID | None,
    ) -> AppleWalletCaptureOutcome:
        """Record exact request bytes, then derive at most one eligible Real-time Claim."""
        loaded = self._load(body)
        arrival = self._arrival_typing(loaded.fields)
        artifact = self._artifacts.capture_bytes(
            body,
            ArtifactArrivalInput(
                source_type=arrival.source_type,
                media_type="application/json",
                received_at=received_at,
                metadata=arrival.metadata,
            ),
        )
        decision = self._decide(loaded, received_at)
        outcome = decision.outcome
        if isinstance(outcome, _Ignore):
            return self._ignore(artifact.id, outcome, arrival.adapter_key)
        if isinstance(outcome, _Reject):
            return self._persist_failure(
                artifact.id, decision.account_id, outcome, arrival.adapter_key
            )
        return self._persist_claim(
            artifact.id,
            outcome.account.id,
            outcome.account.default_currency,
            outcome.payload,
            outcome.amount,
            outcome.occurrence_at,
            artifact.sha256,
            actor_id,
            arrival.adapter_key,
        )

    def _decide(self, loaded: _Loaded, received_at: datetime) -> _Decision:
        """Pure classification of one delivery; reads accounts but writes nothing."""
        if loaded.verdict is not None:
            return _Decision(loaded.verdict)
        verdict = self._payload(loaded.fields or {})
        if isinstance(verdict, _Reject):
            return _Decision(verdict)
        payload = verdict
        amount = self._amount(payload.amount)
        if isinstance(amount, _Reject | _Ignore):
            return _Decision(amount)
        account, account_failure = self._resolve_account(payload)
        if account is None:
            return _Decision(account_failure)
        if amount.currency is not None and amount.currency != account.default_currency:
            return _Decision(_Ignore(f"foreign_currency_{amount.currency}"), account.id)
        occurrence_at = self._occurrence_at(payload.date, received_at)
        if isinstance(occurrence_at, _Reject):
            return _Decision(occurrence_at, account.id)
        return _Decision(_Accepted(payload, account, amount.value, occurrence_at), account.id)

    def reprocess(
        self,
        *,
        extraction_ids: tuple[UUID, ...] = (),
        artifact_ids: tuple[UUID, ...] = (),
        received_at: datetime | None = None,
    ) -> int:
        """Re-ingest selected failed Shortcut artifacts by id."""
        extraction_ids = tuple(dict.fromkeys(extraction_ids))
        artifact_ids = tuple(dict.fromkeys(artifact_ids))
        if not extraction_ids and not artifact_ids:
            raise ValueError("reprocess requires an extraction or artifact id")

        with self._database.transaction() as session:
            found_extraction_ids: set[UUID] = set()
            found_artifact_ids: set[UUID] = set()
            targets: list[tuple[str, int]] = []
            seen_hashes: set[str] = set()
            if extraction_ids:
                rows = session.execute(
                    select(
                        Extraction.id,
                        SourceArtifact.sha256,
                        SourceArtifact.size,
                    )
                    .join(SourceArtifact, SourceArtifact.id == Extraction.artifact_id)
                    .where(
                        Extraction.id.in_(extraction_ids),
                        Extraction.status == "failed",
                        Extraction.adapter_key.in_(self._SHORTCUT_ADAPTER_KEYS),
                    )
                ).all()
                for extraction_id, sha256, size in rows:
                    found_extraction_ids.add(extraction_id)
                    if sha256 not in seen_hashes:
                        seen_hashes.add(sha256)
                        targets.append((sha256, size))
            if artifact_ids:
                rows = session.execute(
                    select(SourceArtifact.id, SourceArtifact.sha256, SourceArtifact.size)
                    .join(Extraction, Extraction.artifact_id == SourceArtifact.id)
                    .where(
                        SourceArtifact.id.in_(artifact_ids),
                        Extraction.status == "failed",
                        Extraction.adapter_key.in_(self._SHORTCUT_ADAPTER_KEYS),
                    )
                ).all()
                for artifact_id, sha256, size in rows:
                    found_artifact_ids.add(artifact_id)
                    if sha256 not in seen_hashes:
                        seen_hashes.add(sha256)
                        targets.append((sha256, size))
            missing_extractions = set(extraction_ids) - found_extraction_ids
            missing_artifacts = set(artifact_ids) - found_artifact_ids
            if missing_extractions or missing_artifacts:
                raise ValueError("reprocess ids must be failed apple_wallet_shortcut Extractions")

        replayed_at = datetime.now(UTC) if received_at is None else received_at
        for sha256, size in targets:
            body = self._artifacts.verified_bytes(sha256, size)
            self.ingest(body, received_at=replayed_at, actor_id=None)
        return len(targets)

    def replay_failed(
        self, *, apply: bool = False, received_at: datetime | None = None
    ) -> ReplayReport:
        """Classify, and with apply=True re-ingest, every failed undismissed Shortcut artifact.

        The default only reads. Applying writes ledger Claims, so it needs the owner's yes.
        Idempotent: ingested artifacts are dismissed, accepted ones are skipped as duplicates.
        """
        now = datetime.now(UTC) if received_at is None else received_at
        with self._database.transaction() as session:
            targets = session.execute(
                select(SourceArtifact.id, SourceArtifact.sha256, SourceArtifact.size)
                .where(
                    SourceArtifact.id.in_(
                        select(Extraction.artifact_id).where(
                            Extraction.status == "failed",
                            Extraction.adapter_key.in_(self._SHORTCUT_ADAPTER_KEYS),
                            Extraction.dismissed_at.is_(None),
                        )
                    )
                )
                .order_by(SourceArtifact.created_at)
            ).all()
        would_create = would_match = duplicate = 0
        would_ignore: dict[str, int] = {}
        still_rejected: dict[str, int] = {}
        to_apply: list[tuple[str, int]] = []
        for artifact_id, sha256, size in targets:
            body = self._artifacts.verified_bytes(sha256, size)
            decision = self._decide(self._load(body), now)
            outcome = decision.outcome
            if isinstance(outcome, _Reject):
                still_rejected[outcome.code] = still_rejected.get(outcome.code, 0) + 1
            elif isinstance(outcome, _Ignore):
                reason = (
                    "foreign_currency"
                    if outcome.reason.startswith("foreign_currency")
                    else outcome.reason
                )
                would_ignore[reason] = would_ignore.get(reason, 0) + 1
                to_apply.append((sha256, size))
            else:
                with self._database.transaction() as session:
                    already = self._already_recorded(session, artifact_id, outcome)
                    matched = not already and self._matches_statement(session, outcome)
                if already:
                    duplicate += 1
                    continue
                would_create += 1
                would_match += int(matched)
                to_apply.append((sha256, size))
        created = ignored = 0
        if apply:
            for sha256, size in to_apply:
                result = self.ingest(
                    self._artifacts.verified_bytes(sha256, size), received_at=now, actor_id=None
                )
                if result.status is AppleWalletCaptureStatus.ACCEPTED and not result.duplicate:
                    created += 1
                elif result.status is AppleWalletCaptureStatus.IGNORED:
                    ignored += 1
        return ReplayReport(
            examined=len(targets),
            would_create=would_create,
            would_match=would_match,
            duplicate=duplicate,
            would_ignore=dict(sorted(would_ignore.items())),
            still_rejected=dict(sorted(still_rejected.items())),
            applied=apply,
            created=created,
            ignored=ignored,
        )

    def _already_recorded(self, session: Session, artifact_id: UUID, accepted: _Accepted) -> bool:
        """True when this artifact already has a Claim, or an identical Real-time Claim exists."""
        if session.scalar(select(Claim.id).where(Claim.source_artifact_id == artifact_id).limit(1)):
            return True
        return (
            session.scalar(
                select(Claim.id)
                .where(
                    Claim.claim_type == "real_time",
                    Claim.financial_account_id == accepted.account.id,
                    Claim.authorized_amount == -accepted.amount,
                    Claim.occurrence_at == accepted.occurrence_at,
                )
                .limit(1)
            )
            is not None
        )

    @staticmethod
    def _matches_statement(session: Session, accepted: _Accepted) -> bool:
        """A statement Claim with the same amount within two days would reconcile with it."""
        day = accepted.occurrence_at.date()
        window = timedelta(days=2)
        return (
            session.scalar(
                select(Claim.id)
                .where(
                    Claim.claim_type == "statement",
                    Claim.financial_account_id == accepted.account.id,
                    func.abs(Claim.posted_amount) == accepted.amount,
                    or_(
                        Claim.provider_transaction_date.between(day - window, day + window),
                        Claim.posting_date.between(day - window, day + window),
                    ),
                )
                .limit(1)
            )
            is not None
        )

    # ----- loading and typing -------------------------------------------------------------

    def _load(self, body: bytes) -> _Loaded:
        if not body.strip():
            return _Loaded(None, _Ignore("empty_body"))
        try:
            decoded = json.loads(body, strict=False)
        except (UnicodeDecodeError, json.JSONDecodeError):
            return _Loaded(
                None,
                _Reject(
                    "invalid_json",
                    "Shortcut: body is not valid JSON",
                    "The Shortcut sent text that is not valid JSON. A merchant or card name with "
                    "a quote in it can break a hand-written JSON body; build it with a "
                    "Dictionary action instead.",
                ),
            )
        if decoded is None or decoded in ({}, [], ""):
            return _Loaded(None, _Ignore("empty_json"))
        if not isinstance(decoded, dict):
            return _Loaded(
                None,
                _Reject(
                    "invalid_payload_shape",
                    "Shortcut: body is not a JSON object",
                    "The Shortcut body must be one JSON object with schema_version, source, "
                    "amount and date fields.",
                ),
            )
        fields: dict[str, Any] = {}
        for key, value in decoded.items():
            normalized = key.strip().casefold()
            if normalized in fields:
                return _Loaded(
                    None,
                    _Reject(
                        "invalid_payload_shape",
                        "Shortcut: duplicate field",
                        f"Two fields are both named '{normalized}' once case and spaces are "
                        "ignored. Remove one from the Shortcut.",
                    ),
                )
            fields[normalized] = value
        if all(self._is_blank(value) for value in fields.values()):
            return _Loaded(fields, _Ignore("blank_test_run"))
        if "amount" not in fields and any(self._is_truthy(fields.get(key)) for key in _PROBE_KEYS):
            return _Loaded(fields, _Ignore("probe"))
        return _Loaded(fields, None)

    @staticmethod
    def _is_blank(value: object) -> bool:
        if value is None:
            return True
        if isinstance(value, str):
            return not value.strip()
        if isinstance(value, list | dict):
            return not value
        return False

    @staticmethod
    def _is_truthy(value: object) -> bool:
        if isinstance(value, str):
            return value.strip().casefold() not in {"", "0", "false", "no"}
        return bool(value)

    @staticmethod
    def _schema_of(fields: dict[str, Any]) -> str | None:
        value = fields.get("schema_version")
        if not isinstance(value, str):
            return None
        return re.sub(r"[\s_]+", "-", value.strip().casefold()) or None

    @staticmethod
    def _declared_source(fields: dict[str, Any]) -> str | None:
        value = fields.get("source")
        if not isinstance(value, str):
            return None
        return value.strip() or None

    def _arrival_typing(self, fields: dict[str, Any] | None) -> _ArrivalTyping:
        schema_version = None if fields is None else self._schema_of(fields)
        declared = None if fields is None else self._declared_source(fields)
        source = None if declared is None else self._canonical_source(declared)
        if (
            source is None
            and fields is not None
            and self._looks_like_wallet(fields, schema_version)
        ):
            source = self._SOURCE_APPLE_WALLET
        if source == self._SOURCE_PAYLAH:
            adapter_key = self._PAYLAH_ADAPTER_KEY
            source_type = "paylah_shortcut"
        else:
            adapter_key = self._WALLET_ADAPTER_KEY
            source_type = "apple_wallet_shortcut"
        metadata: dict[str, Any] = {"adapter_key": adapter_key}
        if source is not None:
            metadata["source"] = source[:500]
        if schema_version is not None:
            metadata["schema_version"] = schema_version[:500]
        return _ArrivalTyping(source_type=source_type, adapter_key=adapter_key, metadata=metadata)

    def _looks_like_wallet(self, fields: dict[str, Any], schema_version: str | None) -> bool:
        return (
            schema_version == self._PROBE2_SCHEMA
            or not self._is_blank(fields.get("card"))
            or not self._is_blank(fields.get("instrument"))
        )

    @classmethod
    def _canonical_source(cls, value: str) -> str:
        compact = re.sub(r"[\s_]+", "-", value.strip().casefold())
        if compact in cls._APPLE_WALLET_SOURCE_ALIASES:
            return cls._SOURCE_APPLE_WALLET
        if compact in cls._PAYLAH_SOURCE_ALIASES:
            return cls._SOURCE_PAYLAH
        return value.strip()

    # ----- field parsing ------------------------------------------------------------------

    def _payload(self, fields: dict[str, Any]) -> _Payload | _Reject:
        schema = self._schema_of(fields)
        declared = self._declared_source(fields)
        if "source" in fields and fields["source"] is not None and declared is None:
            if not isinstance(fields["source"], str):
                return _Reject(
                    "invalid_payload_values",
                    "Shortcut: source must be text",
                    "The source field must be text such as apple_wallet or paylah.",
                )
        if schema is None:
            if declared is None and not self._looks_like_wallet(fields, None):
                return _Reject(
                    "invalid_payload_shape",
                    "Shortcut: schema_version missing",
                    f"The payload has no schema_version. Add schema_version "
                    f"'{self._REALTIME_SCHEMA}' to the Shortcut.",
                )
            schema = self._REALTIME_SCHEMA
        elif schema not in {self._PROBE2_SCHEMA, self._REALTIME_SCHEMA}:
            return _Reject(
                "unsupported_schema_version",
                "Shortcut: unsupported schema_version",
                f"schema_version '{schema[:40]}' is not supported. Use '{self._REALTIME_SCHEMA}'.",
            )
        if declared is None:
            if schema == self._PROBE2_SCHEMA or self._looks_like_wallet(fields, schema):
                source = self._SOURCE_APPLE_WALLET
            else:
                return _Reject(
                    "invalid_payload_shape",
                    "Shortcut: source missing",
                    "The payload has no source. Add source 'apple_wallet' or 'paylah' to "
                    "the Shortcut.",
                )
        else:
            source = self._canonical_source(declared)
        if source == self._SOURCE_APPLE_WALLET:
            return self._wallet_payload(fields, schema)
        if source == self._SOURCE_PAYLAH:
            return self._paylah_payload(fields, schema)
        if len(source) > _MAX_FIELD_LENGTH:
            return _Reject(
                "invalid_payload_values",
                "Shortcut: source too long",
                f"The source field is longer than {_MAX_FIELD_LENGTH} characters.",
            )
        return _Reject(
            "unsupported_source",
            "Shortcut: unknown source",
            f"source '{source[:40]}' is not supported. Use 'apple_wallet' or 'paylah'.",
        )

    def _wallet_payload(self, fields: dict[str, Any], schema: str) -> _Payload | _Reject:
        instrument_key = next(
            (key for key in ("instrument", "card") if not self._is_blank(fields.get(key))),
            "instrument" if "card" not in fields else "card",
        )
        failure = self._missing_fields(fields, ("amount", "date"), instrument_key)
        if failure is not None:
            return failure
        texts = self._texts(fields, (instrument_key, "amount", "date", "name", "merchant"))
        if isinstance(texts, _Reject):
            return texts
        return _Payload(
            schema_version=schema,
            source=self._SOURCE_APPLE_WALLET,
            name=texts["name"],
            merchant=texts["merchant"],
            instrument=texts[instrument_key],
            amount=texts["amount"],
            date=texts["date"],
            ignored_fields=self._extra_fields(fields),
        )

    def _paylah_payload(self, fields: dict[str, Any], schema: str) -> _Payload | _Reject:
        present = [key for key in _PAYLAH_FORBIDDEN if not self._is_blank(fields.get(key))]
        if present:
            return _Reject(
                "invalid_payload_shape",
                "Shortcut: PayLah payload has a card field",
                f"PayLah payloads must only carry name, amount and date, but this one also has "
                f"{', '.join(present)}. A Wallet payload may be using source 'paylah' by mistake.",
            )
        failure = self._missing_fields(fields, ("amount", "date"), None)
        if failure is not None:
            return failure
        texts = self._texts(fields, ("amount", "date", "name"))
        if isinstance(texts, _Reject):
            return texts
        return _Payload(
            schema_version=schema,
            source=self._SOURCE_PAYLAH,
            name=texts["name"],
            merchant="",
            instrument=None,
            amount=texts["amount"],
            date=texts["date"],
            ignored_fields=tuple(
                key for key in self._extra_fields(fields) if key not in _PAYLAH_FORBIDDEN
            ),
        )

    @staticmethod
    def _extra_fields(fields: dict[str, Any]) -> tuple[str, ...]:
        return tuple(sorted(key[:60] for key in fields if key not in _KNOWN_FIELDS))

    def _missing_fields(
        self,
        fields: dict[str, Any],
        required: tuple[str, ...],
        instrument_key: str | None,
    ) -> _Reject | None:
        keys = required if instrument_key is None else (instrument_key, *required)
        missing = [key for key in keys if self._is_blank(fields.get(key))]
        if not missing:
            return None
        absent = any(key not in fields for key in missing)
        labels = ["card" if key in {"instrument", "card"} else key for key in missing]
        subject = (
            f"Shortcut: {labels[0]} missing" if len(labels) == 1 else "Shortcut: fields missing"
        )
        return _Reject(
            "invalid_payload_shape" if absent else "invalid_payload_values",
            subject,
            f"The payload is missing or has an empty value for: {', '.join(labels)}. "
            "Add it to the Shortcut's request body.",
        )

    @staticmethod
    def _texts(fields: dict[str, Any], keys: tuple[str, ...]) -> dict[str, str] | _Reject:
        values: dict[str, str] = {}
        for key in keys:
            raw = fields.get(key)
            if raw is None:
                values[key] = ""
            elif isinstance(raw, bool) or isinstance(raw, list | dict):
                return _Reject(
                    "invalid_payload_values",
                    f"Shortcut: {key} must be text",
                    f"The {key} field must be text or a number, not a list, object or true/false.",
                )
            elif isinstance(raw, float):
                values[key] = format(Decimal(repr(raw)), "f")
            else:
                values[key] = str(raw).strip()
            if len(values[key]) > _MAX_FIELD_LENGTH:
                return _Reject(
                    "invalid_payload_values",
                    f"Shortcut: {key} too long",
                    f"The {key} field is longer than {_MAX_FIELD_LENGTH} characters.",
                )
        return values

    def _amount(self, value: str) -> _Amount | _Reject | _Ignore:
        """Strict parse first; for notification text, use its one money-like amount.

        Two or more distinct money-like amounts are ambiguous. Repeats of one amount count once,
        and reference numbers (bare integers without a currency or cents) are not amounts.
        """
        strict = self._strict_amount(value)
        if not isinstance(strict, _Reject):
            return strict
        text = unicodedata.normalize("NFKC", value)
        found: list[tuple[str, _Amount | _Reject | _Ignore]] = []
        for candidate in _CANDIDATE.finditer(text):
            if candidate["pre"] or candidate["post"] or re.search(r"\.\d{2}$", candidate["num"]):
                found.append((candidate[0].strip(), self._strict_amount(candidate[0].strip())))
        if not found:
            return strict
        distinct = {self._amount_identity(candidate, parsed) for candidate, parsed in found}
        if len(distinct) > 1:
            return _Reject(
                "ambiguous_amount",
                "Shortcut: more than one amount",
                "The amount field holds more than one amount, so it is unclear which is the "
                f'payment: "{self._quote(value)}". Send just the payment amount from the Shortcut.',
            )
        first = found[0][1]
        if isinstance(first, _Reject):
            return strict if first.code == strict.code else first
        return first

    @staticmethod
    def _amount_identity(candidate: str, parsed: _Amount | _Reject | _Ignore) -> object:
        if isinstance(parsed, _Amount):
            return ("amount", parsed.value.normalize(), parsed.currency)
        if isinstance(parsed, _Ignore):
            return ("ignored", parsed.reason, re.sub(r"\D", "", candidate).lstrip("0"))
        return ("unreadable", candidate.casefold())

    @staticmethod
    def _quote(value: str) -> str:
        text = " ".join(value.split())
        return text if len(text) <= 80 else text[:77] + "..."

    def _strict_amount(self, value: str) -> _Amount | _Reject | _Ignore:
        text = (
            unicodedata.normalize("NFKC", value)
            .replace("\u2212", "-")
            .replace("\u2013", "-")
            .strip()
        )
        numbers = _NUMBER.findall(text)
        unreadable = _Reject(
            "invalid_amount",
            "Shortcut: amount not readable",
            "The amount could not be read as money. Expected text like $12.34, S$1,234.50 or "
            "12,34.",
        )
        if len(numbers) != 1:
            return unreadable
        start = text.index(numbers[0])
        before, after = text[:start], text[start + len(numbers[0]) :]
        negative = "-" in before or "-" in after or ("(" in before and ")" in after)
        tokens = [re.sub(r"[\s\-+()]", "", part).casefold() for part in (before, after)]
        if tokens[0] and tokens[1] and tokens[0] != tokens[1]:
            return unreadable
        token = tokens[0] or tokens[1]
        currency = self._currency_of(token)
        if currency == "?":
            return unreadable
        number = self._decimal_of(numbers[0])
        if number is None:
            return unreadable
        if number == 0:
            return _Ignore("zero_amount")
        if negative:
            return _Ignore("negative_amount")
        if number > _MAX_AMOUNT:
            return _Reject(
                "invalid_amount",
                "Shortcut: amount unreasonably large",
                f"The amount is above {_MAX_AMOUNT:,}; check the Shortcut sends the real amount.",
            )
        return _Amount(number, currency)

    @staticmethod
    def _currency_of(token: str) -> str | None:
        if token in {"", "$"}:
            return None
        if token in _CURRENCY_TOKENS:
            return _CURRENCY_TOKENS[token]
        if _ISO_CURRENCY.fullmatch(token):
            return token.upper()
        return "?"

    @staticmethod
    def _decimal_of(raw: str) -> Decimal | None:
        compact = raw.replace("'", "").replace("\u2019", "")
        if _SPACE_GROUPED.fullmatch(compact):
            compact = compact.replace(" ", "")
        if _PLAIN_INTEGER.fullmatch(compact) or _PLAIN_DECIMAL.fullmatch(compact):
            normalized = compact
        elif _COMMA_THOUSANDS.fullmatch(compact) or _COMMA_THOUSANDS_DOT_DECIMAL.fullmatch(compact):
            normalized = compact.replace(",", "")
        elif _DOT_THOUSANDS_COMMA_DECIMAL.fullmatch(compact):
            normalized = compact.replace(".", "").replace(",", ".")
        elif _COMMA_DECIMAL.fullmatch(compact):
            normalized = compact.replace(",", ".")
        else:
            return None
        try:
            amount = Decimal(normalized)
        except InvalidOperation:
            return None
        return amount if amount.is_finite() else None

    def _occurrence_at(self, value: str, received_at: datetime) -> datetime | _Reject:
        unreadable = _Reject(
            "invalid_occurrence_time",
            "Shortcut: date not readable",
            "The date could not be read. Expected text like '7 Mar 2026 at 9:05 PM' "
            "(day, month name, year and time).",
        )
        text = unicodedata.normalize("NFKC", value)
        text = re.sub(r"[,·]|\bat\b", " ", text, flags=re.IGNORECASE)
        text = _WEEKDAY.sub("", re.sub(r"\s+", " ", text).strip())
        parts = self._date_parts(text)
        if parts is None:
            return unreadable
        year, month, day, time_text = parts
        if not time_text:
            return _Reject(
                "invalid_occurrence_time",
                "Shortcut: time missing from date",
                "The date has no time of day. Set the Shortcut's date format to include the "
                "time, for example '7 Mar 2026 at 9:05 PM'.",
            )
        matched = _TIME.fullmatch(time_text)
        if matched is None:
            return unreadable
        hour = int(matched["h"])
        meridiem = matched["ap"]
        if meridiem is not None:
            if not 1 <= hour <= 12:
                return unreadable
            hour = hour % 12 + (12 if meridiem.casefold().startswith("p") else 0)
        elif hour > 23:
            return unreadable
        zone = self._offset_zone(matched["tz"])
        try:
            parsed = datetime(
                year,
                month,
                day,
                hour,
                int(matched["mi"]),
                int(matched["s"] or 0),
                tzinfo=zone or self._timezone,
            )
        except ValueError:
            return unreadable
        if parsed > received_at + _FUTURE_TOLERANCE:
            return _Reject(
                "invalid_occurrence_time",
                "Shortcut: date is in the future",
                "The date is more than a day ahead of when the Shortcut ran. Check the "
                "Shortcut's date format and the phone's region.",
            )
        return parsed.astimezone(self._timezone) if zone is not None else parsed

    @staticmethod
    def _offset_zone(text: str | None) -> timezone | None:
        if text is None:
            return None
        if text == "Z":
            return UTC
        digits = text[1:].replace(":", "")
        offset = timedelta(hours=int(digits[:2]), minutes=int(digits[2:]))
        return timezone(-offset if text[0] == "-" else offset)

    @staticmethod
    def _date_parts(text: str) -> tuple[int, int, int, str] | None:
        iso = _DATE_ISO.fullmatch(text)
        if iso is not None:
            return int(iso["y"]), int(iso["mo"]), int(iso["d"]), (iso["t"] or "").strip()
        for pattern in (_DATE_DMY, _DATE_MDY):
            matched = pattern.fullmatch(text)
            if matched is None:
                continue
            word = matched["m"].casefold()
            month = next(
                (
                    index + 1
                    for index, full in enumerate(_MONTHS)
                    if full.startswith(word) and (len(word) >= 3)
                ),
                None,
            )
            if month is None and word == "sept":
                month = 9
            if month is None:
                return None
            return int(matched["y"]), month, int(matched["d"]), matched["t"].strip()
        return None

    def _resolve_account(
        self, payload: _Payload
    ) -> tuple[AppleWalletAccountRecord | None, _Reject]:
        none = _Reject("", "", "")
        if payload.source == self._SOURCE_PAYLAH:
            return self._resolve_unique_paylah()
        try:
            account = self._aliases.resolve_apple_wallet_card(payload.instrument or "")
        except ValueError:
            return None, _Reject(
                "invalid_card_label",
                "Shortcut: card name not readable",
                "The card name in the payload is empty once spaces are removed.",
            )
        if account is None:
            return None, _Reject(
                "unmapped_card",
                "Wallet card not linked to an account",
                "Apple Wallet sent a card that is not linked to a Financial Account yet. "
                "Map it in Settings, then re-run the payment.",
            )
        return account, none

    def _resolve_unique_paylah(self) -> tuple[AppleWalletAccountRecord | None, _Reject]:
        with self._database.transaction() as session:
            rows = session.execute(
                select(FinancialAccount.id, FinancialAccount.default_currency).where(
                    FinancialAccount.active.is_(True),
                    FinancialAccount.kind == FinancialAccountKind.PAYLAH,
                )
            ).all()
        if not rows:
            return None, _Reject(
                "missing_paylah_account",
                "PayLah account missing",
                "A PayLah payment arrived but there is no active PayLah account. Create one "
                "in Settings.",
            )
        if len(rows) > 1:
            return None, _Reject(
                "ambiguous_paylah_account",
                "PayLah account ambiguous",
                "A PayLah payment arrived but more than one PayLah account is active. Keep "
                "exactly one active.",
            )
        return AppleWalletAccountRecord(
            id=rows[0].id, default_currency=rows[0].default_currency
        ), _Reject("", "", "")

    # ----- persistence --------------------------------------------------------------------

    def _ignore(
        self, artifact_id: UUID, ignore: _Ignore, adapter_key: str
    ) -> AppleWalletCaptureOutcome:
        logger.info(
            "shortcut delivery ignored",
            extra={
                "reason": ignore.reason,
                "artifact_id": str(artifact_id),
                "adapter": adapter_key,
            },
        )
        with self._database.transaction() as session:
            self._cancel_configuration_reviews(session, artifact_id)
            self._dismiss_failed_extractions(session, artifact_id)
        return AppleWalletCaptureOutcome(AppleWalletCaptureStatus.IGNORED, duplicate=False)

    def _persist_claim(
        self,
        artifact_id: UUID,
        account_id: UUID,
        currency: str,
        payload: _Payload,
        amount: Decimal,
        occurrence_at: datetime,
        candidate_hash: str,
        actor_id: UUID | None,
        adapter_key: str,
    ) -> AppleWalletCaptureOutcome:
        parts = [part for part in (payload.merchant, payload.name) if part]
        raw_description = " — ".join(parts) if parts else "Apple Wallet payment"
        if payload.source == self._SOURCE_PAYLAH and not parts:
            raw_description = "PayLah payment"
        accepted_claim_id: UUID | None = None
        report: dict[str, Any] = {
            "payload_schema_version": payload.schema_version,
            "source": payload.source,
            "amount_currency_source": "financial_account_default",
            "occurrence_timezone_source": "configured_apple_wallet_timezone",
        }
        if payload.ignored_fields:
            report["ignored_fields"] = list(payload.ignored_fields)
        with self._database.transaction() as session:
            existing = self._existing(session, artifact_id, account_id, adapter_key)
            if existing is not None and existing.status == "accepted":
                return self._outcome_from_existing(session, existing)

            failed_before = self._failed_codes(session, artifact_id, adapter_key)
            if failed_before:
                report["recovered_from_failure"] = failed_before[0]
            extraction = Extraction(
                id=uuid7(),
                artifact_id=artifact_id,
                financial_account_id=account_id,
                adapter_key=adapter_key,
                parser_version=self._PARSER_VERSION,
                status="accepted",
                statement_currency=currency,
                candidate_row_count=1,
                claim_count=1,
                candidate_hash=candidate_hash,
                validation_report=report,
                accepted_at=datetime.now(UTC),
            )
            session.add(extraction)
            session.flush()
            claim = Claim(
                id=uuid7(),
                claim_type="real_time",
                financial_account_id=account_id,
                source_artifact_id=artifact_id,
                extraction_id=extraction.id,
                raw_description=raw_description,
                authorized_amount=-amount,
                authorized_currency=currency,
                occurrence_at=occurrence_at,
                transaction_kind_hint="expense",
            )
            session.add(claim)
            session.add(
                ClaimDispositionEvent(
                    id=uuid7(),
                    claim_id=claim.id,
                    disposition="provisional",
                    reason_code="claim_recorded",
                    actor_id=actor_id,
                )
            )
            self._cancel_configuration_reviews(session, artifact_id)
            self._dismiss_failed_extractions(session, artifact_id)
            if adapter_key == self._WALLET_ADAPTER_KEY:
                accepted_claim_id = claim.id
        if accepted_claim_id is not None and self._on_accepted_claim is not None:
            self._on_accepted_claim(accepted_claim_id)
        return AppleWalletCaptureOutcome(AppleWalletCaptureStatus.ACCEPTED, duplicate=False)

    def _persist_failure(
        self,
        artifact_id: UUID,
        account_id: UUID | None,
        reject: _Reject,
        adapter_key: str,
    ) -> AppleWalletCaptureOutcome:
        code = reject.code
        with self._database.transaction() as session:
            existing = self._existing(session, artifact_id, account_id, adapter_key)
            if existing is not None:
                return self._outcome_from_existing(session, existing)
            extraction = Extraction(
                id=uuid7(),
                artifact_id=artifact_id,
                financial_account_id=account_id,
                adapter_key=adapter_key,
                parser_version=self._PARSER_VERSION,
                status="failed",
                claim_count=0,
                failure_code=code,
                validation_report={"failure": {"code": code}},
            )
            session.add(extraction)
            review = self._review_for_failure(reject, adapter_key)
            ReviewInbox.synchronize_in_session(
                session,
                ReviewCondition(
                    subject_type="source_artifact",
                    subject_id=artifact_id,
                    condition_code=review[0],
                    severity=review[1],
                    allowed_decisions=review[2],
                    context=review[3],
                ),
                active=True,
            )
            return AppleWalletCaptureOutcome(
                AppleWalletCaptureStatus.REVIEW_REQUIRED, duplicate=False
            )

    def _review_for_failure(
        self, reject: _Reject, adapter_key: str
    ) -> tuple[str, ReviewSeverity, tuple[str, ...], dict[str, str]]:
        code = reject.code
        integration = "paylah" if adapter_key == self._PAYLAH_ADAPTER_KEY else "apple_wallet"
        if code == "unmapped_card":
            return (
                self._UNMAPPED_CARD_CONDITION,
                ReviewSeverity.BLOCKING,
                ("configure_card_alias",),
                {"integration": "apple_wallet", "body": reject.reason},
            )
        if code == "missing_paylah_account":
            return (
                self._MISSING_PAYLAH_CONDITION,
                ReviewSeverity.BLOCKING,
                ("configure_paylah_account",),
                {"integration": "paylah", "body": reject.reason},
            )
        if code == "ambiguous_paylah_account":
            return (
                self._AMBIGUOUS_PAYLAH_CONDITION,
                ReviewSeverity.BLOCKING,
                ("configure_paylah_account",),
                {"integration": "paylah", "body": reject.reason},
            )
        failure_code = code if code in self._PAYLOAD_FAILURE_CODES else "invalid_payload_shape"
        return (
            self._PAYLOAD_INVALID_CONDITION,
            ReviewSeverity.ATTENTION,
            (self._EXCLUDE_SOURCE_ARTIFACT,),
            {
                "integration": integration,
                "failure_code": failure_code,
                "subject": reject.subject,
                "body": f"{reject.reason} No Claim was created.",
            },
        )

    def _existing(
        self,
        session: Session,
        artifact_id: UUID,
        account_id: UUID | None,
        adapter_key: str,
    ) -> Extraction | None:
        """Find this delivery's earlier outcome under any parser version, accepted first."""
        conditions = [
            Extraction.artifact_id == artifact_id,
            Extraction.adapter_key == adapter_key,
        ]
        if account_id is None:
            conditions.append(Extraction.financial_account_id.is_(None))
        else:
            conditions.append(Extraction.financial_account_id == account_id)
        return session.scalars(
            select(Extraction)
            .where(*conditions)
            .order_by((Extraction.status == "accepted").desc(), Extraction.created_at.desc())
        ).first()

    @staticmethod
    def _failed_codes(session: Session, artifact_id: UUID, adapter_key: str) -> list[str]:
        codes = session.scalars(
            select(Extraction.failure_code)
            .where(
                Extraction.artifact_id == artifact_id,
                Extraction.adapter_key == adapter_key,
                Extraction.status == "failed",
                Extraction.failure_code.is_not(None),
            )
            .order_by(Extraction.created_at.desc())
        )
        return [code for code in codes if code is not None]

    @staticmethod
    def _outcome_from_existing(
        session: Session,
        extraction: Extraction,
    ) -> AppleWalletCaptureOutcome:
        if extraction.status == "accepted":
            claim = session.scalar(select(Claim.id).where(Claim.extraction_id == extraction.id))
            if claim is not None:
                return AppleWalletCaptureOutcome(AppleWalletCaptureStatus.ACCEPTED, duplicate=True)
        return AppleWalletCaptureOutcome(AppleWalletCaptureStatus.REVIEW_REQUIRED, duplicate=True)

    def _dismiss_failed_extractions(self, session: Session, artifact_id: UUID) -> None:
        """Hide stale failed rows once the same delivery is accepted or judged expected."""
        now = datetime.now(UTC)
        for extraction in session.scalars(
            select(Extraction).where(
                Extraction.artifact_id == artifact_id,
                Extraction.status == "failed",
                Extraction.adapter_key.in_(self._SHORTCUT_ADAPTER_KEYS),
                Extraction.dismissed_at.is_(None),
            )
        ):
            extraction.dismissed_at = now

    def _cancel_configuration_reviews(self, session: Session, artifact_id: UUID) -> None:
        reviews = session.scalars(
            select(PendingReview)
            .where(
                PendingReview.subject_type == "source_artifact",
                PendingReview.subject_id == artifact_id,
                PendingReview.condition_code.in_(self._CONFIGURATION_REVIEW_CONDITIONS),
                PendingReview.status == "pending",
            )
            .with_for_update()
        ).all()
        now = datetime.now(UTC)
        for review in reviews:
            review.status = "cancelled"
            review.version += 1
            review.updated_at = now
            session.add(
                ReviewEvent(
                    id=uuid7(),
                    review_id=review.id,
                    version=review.version,
                    event_type="cancelled",
                )
            )
