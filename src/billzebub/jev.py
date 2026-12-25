"""TypeSafe Jev Category proposals with fail-closed confidence gating.

Shared by the NAS worker (primary) and the optional host-side CLI. State is
limited to agent-safe fields: Counterparty, normalized Counterparty, amount,
currency, date, and kind.
"""

from __future__ import annotations

import os
import re
import stat
import unicodedata
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

from typesafe_sdk import Choice, TypeSafeClient, TypeSafeError

from billzebub.agent_mcp import McpRequestError, assert_agent_safe
from billzebub.jev_hierarchy import catalog_choices, resolve_catalog_choice
from billzebub.recurrings import normalize_counterparty

DEFAULT_MODEL = "jev-1.16.0"
DEFAULT_MIN_CONFIDENCE = Decimal("0.5")
DEFAULT_TIMEOUT_SECONDS = 30.0
CHOICE_QUESTION = "category"
JEV_INSTRUCTIONS = (
    "Choose exactly one existing catalog Category for this Singapore Expense or Cash Withdrawal. "
    "similar_confirmed_transactions lists earlier categorized spends: entries labelled "
    "owner_confirmed were categorized by the account owner, and entries labelled jev_applied were "
    "decided only by an earlier automatic categorization. Prefer owner_confirmed history, "
    "especially for the same normalized_counterparty, over jev_applied history. Use each option's "
    "description, which names Singapore merchants and examples for that Category, together with "
    "the merchant, source_channel, account_kind, institution, local_time_bucket, local_weekday, "
    "and any original_amount and original_currency for foreign spend."
)
UNCATEGORIZED_NAME = "uncategorized"
MAX_CHOICE_OPTIONS = 255
SKIP_LOW_CONFIDENCE = "low_confidence"
SKIP_MISSING_CHOICE = "missing_choice"
SKIP_MISSING_CONFIDENCE = "missing_confidence"
SKIP_UNKNOWN_CATEGORY = "unknown_category"
SKIP_AMBIGUOUS_CATEGORY = "ambiguous_category"
SKIP_JEV_UNAVAILABLE = "jev_unavailable"
SKIP_EMPTY_CATALOG = "empty_catalog"
SKIP_REASONS = frozenset(
    {
        SKIP_LOW_CONFIDENCE,
        SKIP_MISSING_CHOICE,
        SKIP_MISSING_CONFIDENCE,
        SKIP_UNKNOWN_CATEGORY,
        SKIP_AMBIGUOUS_CATEGORY,
        SKIP_JEV_UNAVAILABLE,
        SKIP_EMPTY_CATALOG,
    }
)
_PATH_SPLIT = re.compile(r"\s*(?:>|/)\s*")
TYPESAFE_BASE_URL = "https://api.typesafe.ai"
TYPESAFE_ENDPOINT = f"{TYPESAFE_BASE_URL}/v1/systemone"
_SECRETISH = re.compile(r"(?i)(?:api[_-]?key|bearer|token|secret)\s*[:=]\s*\S+")


class JevError(ValueError):
    """Jev did not return a usable structured proposal."""


class JevConfigurationError(ValueError):
    """TypeSafe or Jev configuration is missing or unsafe."""


@dataclass(frozen=True, slots=True)
class SimilarConfirmed:
    """One confirmed spend Jev may imitate. No ids, accounts, or raw descriptions."""

    counterparty: str
    normalized_counterparty: str
    amount: str
    currency: str
    kind: str
    category: str
    date: str = ""
    source: str | None = None


@dataclass(frozen=True, slots=True)
class JevDerivedState:
    """Derived labels about where and when a spend happened. No ids, no raw descriptions."""

    source_channel: str | None = None
    account_kind: str | None = None
    institution: str | None = None
    local_time_bucket: str | None = None
    local_weekday: str | None = None
    original_amount: str | None = None
    original_currency: str | None = None


@dataclass(frozen=True, slots=True)
class JevSubject:
    """Agent-safe Transaction fields sent to Jev. Never include ids or artifacts."""

    counterparty: str
    amount: str
    currency: str
    effective_date: str
    kind: str
    similar_confirmed_transactions: tuple[SimilarConfirmed, ...] = ()
    derived: JevDerivedState | None = None


@dataclass(frozen=True, slots=True)
class JevCategory:
    id: UUID
    name: str
    parent_id: UUID | None = None
    parent_name: str | None = None
    description: str | None = None


@dataclass(frozen=True, slots=True)
class JevClientConfig:
    typesafe_api_key: str = field(repr=False)
    model: str = DEFAULT_MODEL
    min_confidence: Decimal = DEFAULT_MIN_CONFIDENCE
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS

    @classmethod
    def from_environment(
        cls,
        environ: Mapping[str, str] | None = None,
        *,
        require_key: bool = True,
    ) -> JevClientConfig | None:
        values = os.environ if environ is None else environ
        typesafe_api_key = resolve_typesafe_api_key(values)
        if not typesafe_api_key:
            if require_key:
                raise JevConfigurationError("TYPESAFE_API_KEY or TYPESAFE_API_KEY_FILE is required")
            return None
        min_confidence = _decimal_env(
            values, "BILLZEBUB_JEV_MIN_CONFIDENCE", DEFAULT_MIN_CONFIDENCE
        )
        if not Decimal("0") <= min_confidence <= Decimal("1"):
            raise JevConfigurationError("BILLZEBUB_JEV_MIN_CONFIDENCE must be between 0 and 1")
        timeout = _float_env(values, "BILLZEBUB_JEV_TIMEOUT_SECONDS", DEFAULT_TIMEOUT_SECONDS)
        if timeout <= 0:
            raise JevConfigurationError("BILLZEBUB_JEV_TIMEOUT_SECONDS must be positive")
        model = values.get("BILLZEBUB_JEV_MODEL", "").strip() or DEFAULT_MODEL
        return cls(
            typesafe_api_key=typesafe_api_key,
            model=model,
            min_confidence=min_confidence,
            timeout_seconds=timeout,
        )


@dataclass(frozen=True, slots=True)
class Proposal:
    action: str
    category_id: UUID | None
    category_name: str | None
    confidence: Decimal
    model: str
    choice: str | None = None
    noul: Decimal | None = None
    error_class: str | None = None
    error_message: str | None = None
    fell_back_to_parent: bool = False
    skip_reason: str | None = None


class Proposer(Protocol):
    def propose(self, subject: JevSubject, categories: Sequence[JevCategory]) -> Proposal: ...


class JevProposer:
    """Call TypeSafe System One and parse a fail-closed Category proposal."""

    def __init__(self, config: JevClientConfig) -> None:
        self._config = config

    @property
    def model(self) -> str:
        return self._config.model

    def propose(self, subject: JevSubject, categories: Sequence[JevCategory]) -> Proposal:
        state = jev_state(subject)
        questions = jev_questions(categories)
        try:
            assert_agent_safe(state)
        except McpRequestError as error:
            raise JevError("jev state contains a forbidden field") from error
        try:
            with TypeSafeClient(
                api_key=self._config.typesafe_api_key,
                model=self._config.model,
                timeout=self._config.timeout_seconds,
                base_url=TYPESAFE_BASE_URL,
            ) as client:
                response = client.system_one(
                    state=state,
                    questions=questions,
                    model=self._config.model,
                    timeout=self._config.timeout_seconds,
                )
        except TypeSafeError as error:
            scrubbed = TypeSafeError(
                safe_error_message(error, secret=self._config.typesafe_api_key)
            )
            raise JevError("typesafe systemone failed") from scrubbed
        return parse_jev_response(
            response, categories, self._config.min_confidence, model=self._config.model
        )


def jev_state(subject: JevSubject) -> dict[str, Any]:
    """Agent-safe fields only; never include ids, artifacts, or raw descriptions.

    Similar confirmed spends sit on the state object the way the TypeSafe
    basic_memory cookbook puts earlier examples under one named key.
    """
    state: dict[str, Any] = {
        "counterparty": subject.counterparty,
        "normalized_counterparty": normalize_counterparty(subject.counterparty),
        "amount": subject.amount,
        "currency": subject.currency,
        "effective_date": subject.effective_date,
        "kind": subject.kind,
    }
    derived = subject.derived
    if derived is not None:
        for key in (
            "source_channel",
            "account_kind",
            "institution",
            "local_time_bucket",
            "local_weekday",
            "original_amount",
            "original_currency",
        ):
            value = getattr(derived, key)
            if value:
                state[key] = value
    similar = subject.similar_confirmed_transactions[:10]
    if similar:
        examples: list[dict[str, Any]] = []
        for item in similar:
            example: dict[str, Any] = {
                "counterparty": item.counterparty,
                "normalized_counterparty": item.normalized_counterparty,
                "amount": item.amount,
                "currency": item.currency,
                "kind": item.kind,
                "category": item.category,
            }
            if item.date:
                example["date"] = item.date
            if item.source:
                example["source"] = item.source
            examples.append(example)
        state["similar_confirmed_transactions"] = examples
    return state


def choice_criteria(categories: Sequence[JevCategory]) -> dict[str, str]:
    """One option per Category. The key is the label Jev returns.

    A child whose parent row is in the catalog is offered as ``Parent > Child``.
    When the catalog only carries ``parent_name`` (the parent row is absent),
    a unique leaf stays the leaf name and colliding leaves use ``Parent > Child``.
    Duplicate labels are omitted. Grandchildren and Uncategorized are not offered.
    The value is the Category description when one is stored, otherwise the label.
    """
    by_id = {category.id: category for category in categories}
    criteria: dict[str, str] = {}
    for choice in catalog_choices(categories):
        category = by_id.get(choice.category_id)
        criteria[choice.label] = (
            _choice_description(category, choice.label) if category is not None else choice.label
        )
    for label, category in _unique_option_labels(categories).items():
        if category.parent_id is not None and category.parent_id in by_id:
            continue
        criteria.setdefault(label, _choice_description(category, label))
    if len(criteria) > MAX_CHOICE_OPTIONS:
        raise JevError("category catalog exceeds Jev Choice limit")
    return criteria


def _choice_description(category: JevCategory, label: str) -> str:
    description = " ".join((category.description or "").split())
    return description or label


def jev_questions(categories: Sequence[JevCategory]) -> dict[str, Choice]:
    return {
        CHOICE_QUESTION: Choice(
            instructions=JEV_INSTRUCTIONS,
            criteria=choice_criteria(categories),
        ),
    }


def parse_jev_response(
    response: object,
    categories: Sequence[JevCategory],
    min_confidence: Decimal,
    *,
    model: str,
) -> Proposal:
    choice_answer = _named_answer(response, "choices", CHOICE_QUESTION)
    if choice_answer is None:
        answers = getattr(response, "answers", None)
        if isinstance(answers, Mapping):
            choice_answer = answers.get(CHOICE_QUESTION)
    response_model = getattr(response, "model", None)
    resolved_model = response_model if isinstance(response_model, str) and response_model else model
    probabilities = (
        getattr(choice_answer, "probabilities", None) if choice_answer is not None else None
    )
    if not isinstance(probabilities, Mapping):
        probabilities = None
    return parse_jev_proposal(
        getattr(choice_answer, "choice", None) if choice_answer is not None else None,
        getattr(choice_answer, "confidence", None) if choice_answer is not None else None,
        categories,
        min_confidence,
        model=resolved_model,
        probabilities=probabilities,
    )


def parse_jev_proposal(
    choice: object,
    confidence_raw: object,
    categories: Sequence[JevCategory],
    min_confidence: Decimal,
    *,
    model: str,
    probabilities: Mapping[str, object] | None = None,
) -> Proposal:
    confidence = _unit_interval(confidence_raw)
    choice_text = choice if isinstance(choice, str) and choice.strip() else None
    if confidence is None:
        return _skip(
            model,
            choice=choice_text,
            confidence=confidence,
            skip_reason=SKIP_MISSING_CONFIDENCE,
        )
    if choice_text is None:
        return _skip(model, confidence=confidence, skip_reason=SKIP_MISSING_CHOICE)
    resolved = resolve_catalog_choice(
        choice_text,
        confidence,
        categories,
        min_confidence,
        probabilities=probabilities,
    )
    if resolved is not None:
        return Proposal(
            action="apply",
            category_id=resolved.category_id,
            category_name=resolved.category_name,
            confidence=resolved.confidence,
            model=model,
            choice=choice_text,
            fell_back_to_parent=resolved.fell_back_to_parent,
        )
    if confidence < min_confidence:
        return _skip(
            model,
            choice=choice_text,
            confidence=confidence,
            skip_reason=SKIP_LOW_CONFIDENCE,
        )
    chosen = _match_choice(choice_text, categories)
    if isinstance(chosen, str):
        return _skip(model, choice=choice_text, confidence=confidence, skip_reason=chosen)
    return Proposal(
        action="apply",
        category_id=chosen.id,
        category_name=chosen.name,
        confidence=confidence,
        model=model,
        choice=choice_text,
    )


def resolve_typesafe_api_key(values: Mapping[str, str]) -> str | None:
    key_file = (
        values.get("TYPESAFE_API_KEY_FILE", "").strip()
        or values.get("BILLZEBUB_TYPESAFE_API_KEY_FILE", "").strip()
    )
    if key_file:
        return read_private_secret_file(Path(key_file), label="TypeSafe API key")
    key = (
        values.get("TYPESAFE_API_KEY", "").strip()
        or values.get("BILLZEBUB_TYPESAFE_API_KEY", "").strip()
    )
    return key or None


def read_private_secret_file(path: Path, *, label: str) -> str:
    expanded = path.expanduser()
    try:
        metadata = expanded.lstat()
    except OSError as error:
        raise JevConfigurationError(f"{label} file is unreadable") from error
    if not stat.S_ISREG(metadata.st_mode) or expanded.is_symlink() or metadata.st_mode & 0o077:
        raise JevConfigurationError(f"{label} file is unsafe")
    try:
        value = expanded.read_text(encoding="utf-8").strip()
    except OSError as error:
        raise JevConfigurationError(f"{label} file is unreadable") from error
    if not value:
        raise JevConfigurationError(f"{label} file is empty")
    return value


def _decimal_env(values: Mapping[str, str], name: str, default: Decimal) -> Decimal:
    raw = values.get(name, "").strip()
    if not raw:
        return default
    try:
        return Decimal(raw)
    except InvalidOperation as error:
        raise JevConfigurationError(f"{name} is invalid") from error


def _float_env(values: Mapping[str, str], name: str, default: float) -> float:
    raw = values.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError as error:
        raise JevConfigurationError(f"{name} is invalid") from error


def _unit_interval(value: object) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        if isinstance(value, int):
            parsed = Decimal(value)
        elif isinstance(value, float):
            parsed = Decimal(str(value))
        elif isinstance(value, str):
            parsed = Decimal(value.strip())
        elif isinstance(value, Decimal):
            parsed = value
        else:
            return None
    except InvalidOperation:
        return None
    if parsed < Decimal("0") or parsed > Decimal("1"):
        return None
    return parsed


def normalize_category_label(value: str) -> str:
    """Trim, collapse whitespace, apply NFKC, then casefold."""
    return " ".join(unicodedata.normalize("NFKC", value).split()).casefold()


def _is_uncategorized_name(name: str) -> bool:
    return normalize_category_label(name) == UNCATEGORIZED_NAME


def _usable_categories(categories: Sequence[JevCategory]) -> tuple[JevCategory, ...]:
    return tuple(category for category in categories if not _is_uncategorized_name(category.name))


def _lineage(category: JevCategory) -> tuple[str, ...]:
    if category.parent_name:
        return (category.parent_name, category.name)
    return (category.name,)


def _option_label(category: JevCategory, leaf_counts: Mapping[str, int]) -> str:
    leaf = normalize_category_label(category.name)
    if leaf_counts[leaf] > 1 and category.parent_name:
        return f"{category.parent_name} > {category.name}"
    return category.name


def _unique_option_labels(categories: Sequence[JevCategory]) -> dict[str, JevCategory]:
    usable = _usable_categories(categories)
    leaf_counts: dict[str, int] = defaultdict(int)
    for category in usable:
        leaf_counts[normalize_category_label(category.name)] += 1
    grouped: dict[str, list[tuple[str, JevCategory]]] = defaultdict(list)
    for category in usable:
        label = _option_label(category, leaf_counts)
        grouped[normalize_category_label(label)].append((label, category))
    return {
        label: category
        for matches in grouped.values()
        if len(matches) == 1
        for label, category in matches
    }


def _path_keys(category: JevCategory) -> frozenset[str]:
    parts = tuple(normalize_category_label(part) for part in _lineage(category))
    if len(parts) < 2:
        return frozenset()
    return frozenset({" > ".join(parts), "/".join(parts), " / ".join(parts)})


def _path_lookup_keys(folded: str) -> frozenset[str]:
    keys = {folded}
    if ">" not in folded and "/" not in folded:
        return frozenset(keys)
    parts = tuple(part for part in _PATH_SPLIT.split(folded) if part)
    if len(parts) < 2:
        return frozenset(keys)
    keys.update({" > ".join(parts), "/".join(parts), " / ".join(parts)})
    return frozenset(keys)


def _match_choice(choice: str, categories: Sequence[JevCategory]) -> JevCategory | str:
    """Resolve a raw Choice to one category, or a skip reason.

    An exact leaf or option label wins before ``>`` / ``/`` are treated as a
    path, so a category whose name contains a slash still matches itself.
    """
    usable = _usable_categories(categories)
    folded = normalize_category_label(choice)
    options = _unique_option_labels(usable)
    chosen = options.get(choice if choice in options else folded)
    if chosen is None:
        for label, category in options.items():
            if normalize_category_label(label) == folded:
                chosen = category
                break
    if chosen is not None:
        return chosen

    leaves: dict[str, list[JevCategory]] = defaultdict(list)
    paths: dict[str, list[JevCategory]] = defaultdict(list)
    for category in usable:
        leaves[normalize_category_label(category.name)].append(category)
        for key in _path_keys(category):
            paths[key].append(category)
    leaf_matches = leaves.get(folded, [])
    if len(leaf_matches) == 1:
        return leaf_matches[0]
    if len(leaf_matches) > 1:
        return SKIP_AMBIGUOUS_CATEGORY

    seen: dict[UUID, JevCategory] = {}
    for key in _path_lookup_keys(folded):
        for category in paths.get(key, []):
            seen.setdefault(category.id, category)
    if len(seen) == 1:
        return next(iter(seen.values()))
    if len(seen) > 1:
        return SKIP_AMBIGUOUS_CATEGORY
    return SKIP_UNKNOWN_CATEGORY


def _named_answer(response: object, group: str, name: str) -> object | None:
    answers = getattr(response, group, None)
    if isinstance(answers, Mapping):
        return answers.get(name)
    return None


def _skip(
    model: str,
    *,
    skip_reason: str,
    choice: str | None = None,
    confidence: Decimal | None = None,
) -> Proposal:
    return Proposal(
        action="skip",
        category_id=None,
        category_name=None,
        confidence=confidence if confidence is not None else Decimal("0"),
        model=model,
        choice=choice,
        skip_reason=skip_reason,
    )


def safe_error_message(error: BaseException, *, secret: str | None = None) -> str:
    """Keep TypeSafe failures reviewable without logging an API key."""
    message = str(error)
    if secret:
        message = message.replace(secret, "[redacted]")
    message = _SECRETISH.sub("[redacted]", message)
    return " ".join(message.split())[:500]
