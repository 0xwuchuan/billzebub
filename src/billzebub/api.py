"""FastAPI application factory and versioned HTTP resources."""

from __future__ import annotations

import ipaddress
import os
import tempfile
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, Protocol, cast
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Header, Query, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from billzebub.agent_facade import (
    AgentFacade,
    AgentFacadeError,
    CategorizationCommand,
    ProposalCommand,
    ProposalType,
)
from billzebub.api_tokens import (
    ApiTokenAuthenticationError,
    ApiTokenManager,
    ApiTokenPrincipal,
    ApiTokenRateLimiter,
    ApiTokenRecord,
    ApiTokenScope,
    IssuedApiToken,
    allowed_owner,
    parse_scopes,
)
from billzebub.apple_wallet import AppleWalletCaptureOutcome, AppleWalletIngestion
from billzebub.artifact_capture import ArtifactCapture
from billzebub.artifacts import ArtifactStoreError, ContentAddressedStore
from billzebub.card_payments import CardPaymentWire
from billzebub.categories import CategoryCatalog, CategoryError, CategoryRecord, CategoryUpdate
from billzebub.category_spend import CategorySpendError, CategorySpendReport
from billzebub.config import Settings
from billzebub.csp import SecurityHeadersMiddleware
from billzebub.financial_account_aliases import (
    FinancialAccountAliasError,
    FinancialAccountAliases,
    FinancialAccountAliasRecord,
)
from billzebub.financial_accounts import (
    FinancialAccountBootstrap,
    FinancialAccountBootstrapCommand,
    FinancialAccountRecord,
    FinancialAccountSetupError,
    StatementAdapterRecord,
)
from billzebub.financial_history import FinancialHistoryError, TransactionKind
from billzebub.identity import IdentityError, OwnerIdentity, resolve_owner
from billzebub.imports import (
    ImportCatalog,
    ImportNotDismissableError,
    ImportNotFoundError,
    ImportRecord,
)
from billzebub.jev_categorizer import enqueue_accepted_claim
from billzebub.jobs import JobQueue
from billzebub.owner_actors import OwnerActors
from billzebub.owner_transaction_actions import (
    MemoryRefresh,
    OwnerCategorizationCommand,
    OwnerTransactionActionError,
    OwnerTransactionActions,
)
from billzebub.owner_workspace import OwnerWorkspace, OwnerWorkspaceError
from billzebub.payment_api import AccountPatch, patch_account, push_router
from billzebub.persistence.database import Database
from billzebub.persistence.models import AuditActorKind, FinancialAccountKind
from billzebub.phase_timing import phase
from billzebub.platform_auth import (
    BILL_SESSION_COOKIE,
    AssertionVerificationError,
    AssertionVerifier,
    AuthRateLimiter,
    BillInternalAccountService,
    BillSessionAuthenticationError,
    BillSessionManager,
    BillSessionRecord,
    HttpIdentityRpClient,
    HttpJwksProvider,
    IdentityRpClient,
    IdentityRpError,
    clear_bill_session_cookie,
    is_platform_owner_email,
    platform_owner_gate_applies,
    set_bill_session_cookie,
)
from billzebub.recurrings import (
    RecurringConflictError,
    RecurringCreate,
    RecurringError,
    RecurringNotFoundError,
    Recurrings,
    RecurringSeriesRecord,
    RecurringSummary,
    RecurringUpdate,
)
from billzebub.request_timing import RequestTimingMiddleware
from billzebub.review_actions import (
    ReviewActionError,
    ReviewActions,
    ReviewConfigurationRequiredError,
)
from billzebub.review_groups import MerchantReviewGroups, ReviewGroupError
from billzebub.reviews import PendingReviewStatus, ReviewDecision, ReviewError
from billzebub.statement_adapters import configured_statement_adapters
from billzebub.statement_coverage import (
    DEFAULT_WINDOW_MONTHS,
    StatementCoverageError,
    StatementCoverageReport,
)
from billzebub.statement_extraction import StatementAdapterRegistry, StatementExtraction
from billzebub.tokens import (
    IssuedToken,
    TokenAuthenticationError,
    TokenManager,
    TokenPrincipal,
    TokenRecord,
    TokenRotationError,
    TokenScope,
)
from billzebub.web_static import (
    EnsureAcceptEncodingVary,
    SecretSafeGZipMiddleware,
    SpaStaticFiles,
)

# Explicit allowlist: new owner routes deny tokens until deliberately classified.
# PDF bytes, decrypted statement text, passwords and secret references must never
# be returned by an allowed route (including nested diagnostic dictionaries).
TOKEN_ROUTE_SCOPES: dict[tuple[str, str], ApiTokenScope] = {
    ("GET", "/api/v1/whoami"): ApiTokenScope.READ,
    ("GET", "/api/v1/imports"): ApiTokenScope.READ,
    ("POST", "/api/v1/imports/dismiss-failed"): ApiTokenScope.WRITE,
    ("GET", "/api/v1/imports/{extraction_id}"): ApiTokenScope.READ,
    ("POST", "/api/v1/imports/{extraction_id}/dismiss"): ApiTokenScope.WRITE,
    ("GET", "/api/v1/statement-coverage"): ApiTokenScope.READ,
    ("GET", "/api/v1/categories"): ApiTokenScope.READ,
    ("POST", "/api/v1/categories"): ApiTokenScope.WRITE,
    ("GET", "/api/v1/categories/spending"): ApiTokenScope.READ,
    ("GET", "/api/v1/categories/{category_id}"): ApiTokenScope.READ,
    ("PATCH", "/api/v1/categories/{category_id}"): ApiTokenScope.WRITE,
    ("DELETE", "/api/v1/categories/{category_id}"): ApiTokenScope.WRITE,
    ("GET", "/api/v1/statement-adapters"): ApiTokenScope.READ,
    ("GET", "/api/v1/financial-accounts"): ApiTokenScope.READ,
    ("GET", "/api/v1/financial-accounts/{account_id}"): ApiTokenScope.READ,
    ("PATCH", "/api/v1/financial-accounts/{account_id}"): ApiTokenScope.WRITE,
    ("GET", "/api/v1/transactions"): ApiTokenScope.READ,
    ("PUT", "/api/v1/transactions/{transaction_id}/category"): ApiTokenScope.WRITE,
    ("GET", "/api/v1/transactions/{transaction_id}"): ApiTokenScope.READ,
    ("GET", "/api/v1/recurrings"): ApiTokenScope.READ,
    ("GET", "/api/v1/recurrings/proposed"): ApiTokenScope.READ,
    ("GET", "/api/v1/recurrings/summary"): ApiTokenScope.READ,
    ("POST", "/api/v1/recurrings"): ApiTokenScope.WRITE,
    ("PATCH", "/api/v1/recurrings/{series_id}"): ApiTokenScope.WRITE,
    ("POST", "/api/v1/recurrings/{series_id}/dismiss"): ApiTokenScope.WRITE,
    ("POST", "/api/v1/recurrings/{series_id}/match"): ApiTokenScope.WRITE,
    ("GET", "/api/v1/reviews"): ApiTokenScope.READ,
    ("GET", "/api/v1/reviews/merchant-groups"): ApiTokenScope.READ,
    ("POST", "/api/v1/reviews/merchant-groups/apply"): ApiTokenScope.WRITE,
    ("POST", "/api/v1/reviews/merchant-groups/undo"): ApiTokenScope.WRITE,
    ("POST", "/api/v1/merchant-memory/forget"): ApiTokenScope.WRITE,
    ("GET", "/api/v1/merchant-memory"): ApiTokenScope.READ,
    ("GET", "/api/v1/reviews/{review_id}"): ApiTokenScope.READ,
    ("POST", "/api/v1/reviews/{review_id}/decisions"): ApiTokenScope.WRITE,
    ("GET", "/api/v1/push/vapid-public-key"): ApiTokenScope.READ,
    ("GET", "/api/v1/push-subscriptions"): ApiTokenScope.READ,
    ("GET", "/api/v1/payment-dues"): ApiTokenScope.READ,
    ("GET", "/api/v1/payment-dues/{payment_due_id}"): ApiTokenScope.READ,
    ("PATCH", "/api/v1/payment-dues/{payment_due_id}"): ApiTokenScope.WRITE,
    ("POST", "/api/v1/payment-dues/{payment_due_id}/reset"): ApiTokenScope.WRITE,
    ("POST", "/api/v1/payment-dues/{payment_due_id}/paid"): ApiTokenScope.WRITE,
    ("POST", "/api/v1/payment-dues/{payment_due_id}/undo-paid"): ApiTokenScope.WRITE,
    (
        "POST",
        "/api/v1/ingestions/financial-accounts/{account_id}/reconcile",
    ): ApiTokenScope.INGEST_TRIGGER,
}

# Responses under these prefixes can carry credentials: token-session cookies,
# issued or rotated integration tokens, token prefixes. They are never gzipped so
# compressed lengths cannot leak them (BREACH).
UNCOMPRESSED_CREDENTIAL_PREFIXES: tuple[str, ...] = (
    "/api/auth/",
    "/api/v1/tokens",
    "/api/v1/device-tokens",
)

HUMAN_ONLY_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        # Integration credential metadata and management are human-only.
        ("GET", "/api/v1/tokens"),
        # Issues integration credentials.
        ("POST", "/api/v1/tokens"),
        # Reveals replacement integration credentials.
        ("POST", "/api/v1/tokens/{token_id}/rotate"),
        # Revokes integration credentials.
        ("POST", "/api/v1/tokens/{token_id}/revoke"),
        # Configures statement password secret references.
        ("POST", "/api/v1/financial-accounts"),
        # Changes ingestion identity mappings; account writes are PATCH only.
        ("POST", "/api/v1/financial-accounts/{account_id}/aliases"),
        # Registers a notification device.
        ("POST", "/api/v1/push-subscriptions"),
        # Removes a notification device.
        ("DELETE", "/api/v1/push-subscriptions/{subscription_id}"),
        # Sends a device notification.
        ("POST", "/api/v1/push-subscriptions/{subscription_id}/test"),
        # Device-token listing and revocation are human-only (never callable by a device token).
        ("GET", "/api/v1/device-tokens"),
        ("POST", "/api/v1/device-tokens/{token_id}/revoke"),
    }
)


class ApiTokenRuntime(Protocol):
    def authenticate(self, plaintext: str, client_ip: str) -> ApiTokenPrincipal: ...

    def authenticate_session(self, cookie_value: str, client_ip: str) -> ApiTokenPrincipal: ...

    def create_session(self, token_id: UUID) -> tuple[str, datetime]: ...

    def revoke_session(self, cookie_value: str) -> None: ...

    def create(
        self,
        owner_login: str,
        name: str,
        scopes: frozenset[ApiTokenScope],
        expires_at: datetime | None = None,
        *,
        device_name: str | None = None,
        platform_user_id: UUID | None = None,
        audience: str | None = None,
    ) -> IssuedApiToken: ...

    def list_for_owner(
        self,
        owner_login: str,
        *,
        include_revoked: bool = False,
        device_tokens_only: bool = False,
    ) -> tuple[ApiTokenRecord, ...]: ...

    def revoke_for_owner(
        self, token_id: UUID, owner_login: str, *, device_tokens_only: bool = False
    ) -> bool: ...


class ImportCatalogRuntime(Protocol):
    def list(self, *, include_dismissed: bool = False) -> tuple[ImportRecord, ...]: ...

    def get(self, extraction_id: UUID) -> ImportRecord: ...

    def dismiss(self, extraction_id: UUID) -> ImportRecord: ...

    def dismiss_failed(self) -> int: ...

    def coverage(
        self,
        *,
        months: int = DEFAULT_WINDOW_MONTHS,
        as_of: date | None = None,
    ) -> StatementCoverageReport: ...


class CategoryCatalogRuntime(Protocol):
    def list(self) -> tuple[CategoryRecord, ...]: ...

    def get(self, category_id: UUID) -> CategoryRecord: ...

    def create(
        self,
        name: str,
        *,
        parent_id: UUID | None = None,
        description: str | None = None,
    ) -> CategoryRecord: ...

    def update(self, category_id: UUID, command: CategoryUpdate) -> CategoryRecord: ...

    def delete(self, category_id: UUID, *, expected_version: int) -> None: ...

    def spending(self, month: str) -> CategorySpendReport: ...


class OwnerTransactionActionsRuntime(Protocol):
    def categorize(self, command: OwnerCategorizationCommand) -> Any: ...


class OwnerActorRuntime(Protocol):
    def resolve(self, identity: OwnerIdentity) -> UUID: ...


class ReviewActionsRuntime(Protocol):
    def decide(self, command: ReviewDecision) -> Any: ...


class OwnerWorkspaceRuntime(Protocol):
    def list_transactions(
        self,
        *,
        cursor: str | None = None,
        limit: int = 50,
        financial_account_id: UUID | None = None,
        kind: TransactionKind | None = None,
        needs_review: bool | None = None,
    ) -> Any: ...

    def get_transaction(self, transaction_id: UUID) -> Any: ...

    def list_reviews(
        self,
        *,
        cursor: str | None = None,
        limit: int = 50,
        review_status: PendingReviewStatus = PendingReviewStatus.PENDING,
    ) -> Any: ...

    def get_review(self, review_id: UUID) -> Any: ...


class AgentFacadeRuntime(Protocol):
    def list_transactions(self, *, cursor: str | None = None, limit: int = 50) -> Any: ...

    def get_transaction(self, transaction_id: UUID) -> Any: ...

    def list_categories(self) -> tuple[Any, ...]: ...

    def list_reviews(self) -> tuple[Any, ...]: ...

    def categorize(self, command: Any, *, principal: str, idempotency_key: str) -> Any: ...

    def propose(self, command: Any, *, principal: str, idempotency_key: str) -> Any: ...


class TokenRuntime(Protocol):
    def authenticate(
        self,
        plaintext: str,
        *,
        required_scopes: frozenset[TokenScope] = frozenset(),
    ) -> TokenPrincipal: ...


class OwnerTokenRuntime(Protocol):
    def list_active(self) -> tuple[TokenRecord, ...]: ...

    def issue(
        self,
        *,
        name: str,
        actor_kind: AuditActorKind,
        scopes: frozenset[TokenScope],
    ) -> IssuedToken: ...

    def rotate(self, token_id: UUID) -> IssuedToken: ...

    def revoke(self, token_id: UUID) -> bool: ...


class AccountBootstrapRuntime(Protocol):
    def accepted_adapters(self) -> tuple[StatementAdapterRecord, ...]: ...

    def list(self) -> tuple[FinancialAccountRecord, ...]: ...

    def get(self, account_id: UUID) -> FinancialAccountRecord: ...

    def bootstrap(
        self,
        command: FinancialAccountBootstrapCommand,
        *,
        dry_run: bool = False,
    ) -> Any: ...


class AccountAliasRuntime(Protocol):
    def list(self) -> tuple[FinancialAccountAliasRecord, ...]: ...

    def add_apple_wallet_card_for_account(
        self,
        account_id: UUID,
        *,
        card_label: str,
    ) -> FinancialAccountAliasRecord: ...


class DatabaseRuntime(Protocol):
    def ping(self) -> None: ...

    def close(self) -> None: ...


class AppleWalletRuntime(Protocol):
    def ingest(
        self,
        body: bytes,
        *,
        received_at: datetime,
        actor_id: UUID | None,
    ) -> AppleWalletCaptureOutcome: ...


class RecurringCatalogRuntime(Protocol):
    def list_series(self, *, status: str | None = None) -> tuple[RecurringSeriesRecord, ...]: ...

    def create_series(self, command: RecurringCreate) -> RecurringSeriesRecord: ...

    def update_series(self, series_id: UUID, command: RecurringUpdate) -> RecurringSeriesRecord: ...

    def dismiss_series(self, series_id: UUID) -> RecurringSeriesRecord: ...

    def match_series(self, series_id: UUID, transaction_id: UUID) -> RecurringSeriesRecord: ...

    def summary(self, *, limit: int = 5, as_of: date | None = None) -> RecurringSummary: ...


class CategorizePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category_id: UUID


class OwnerCategorizePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category_id: UUID


class OwnerCategoryPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    parent_id: UUID | None = None
    description: str | None = Field(default=None, max_length=500)


class OwnerCategoryUpdatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    parent_id: UUID | None = None
    active: bool | None = None


class OwnerFinancialAccountPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str = Field(min_length=1, max_length=80)
    display_name: str = Field(min_length=1, max_length=160)
    institution: str = Field(min_length=1, max_length=80)
    kind: Literal["credit_card", "paylah"]
    default_currency: str = Field(min_length=3, max_length=3)
    statement_adapter_key: str | None = None
    statement_account_identifier: str | None = None
    statement_password_secret: str | None = None


class OwnerAliasPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["apple_wallet_card"]
    card_label: str = Field(min_length=1, max_length=160)


class OwnerTokenIssuePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    kind: Literal["integration", "agent"]
    scopes: list[TokenScope] = Field(min_length=1)


class OwnerReviewDecisionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    choice: str = Field(min_length=1, max_length=120)
    category_id: UUID | None = None


class MerchantGroupApplyPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    normalized_key: str = Field(min_length=1, max_length=300)
    category_id: UUID
    exclude_transaction_ids: list[UUID] = Field(default_factory=list)
    remember: bool = True


class MerchantMemoryForgetPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    normalized_key: str = Field(min_length=1, max_length=300)


class MerchantGroupUndoTransaction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    transaction_id: UUID
    version: int = Field(ge=1)


class MerchantGroupUndoPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    normalized_key: str = Field(min_length=1, max_length=300)
    category_id: UUID
    transactions: list[MerchantGroupUndoTransaction] = Field(min_length=1)
    excluded_transaction_ids: list[UUID] = Field(default_factory=list)


class ProposalPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proposal_type: ProposalType
    summary: str = Field(min_length=1, max_length=500)


class RecurringCreatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    counterparty: str = Field(min_length=1, max_length=300)
    amount: str = Field(pattern=r"^\d+(?:\.\d+)?$")
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    cadence: Literal["weekly", "monthly", "yearly", "custom_days"]
    next_expected_date: date
    amount_min: str | None = Field(default=None, pattern=r"^\d+(?:\.\d+)?$")
    amount_max: str | None = Field(default=None, pattern=r"^\d+(?:\.\d+)?$")
    interval_days: int | None = Field(default=None, ge=1, le=400)
    category_id: UUID | None = None
    primary_account_id: UUID | None = None
    notes: str | None = Field(default=None, max_length=2000)


class RecurringPatchPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    counterparty: str | None = Field(default=None, min_length=1, max_length=300)
    amount: str | None = Field(default=None, pattern=r"^\d+(?:\.\d+)?$")
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    cadence: Literal["weekly", "monthly", "yearly", "custom_days"] | None = None
    interval_days: int | None = Field(default=None, ge=1, le=400)
    next_expected_date: date | None = None
    category_id: UUID | None = None
    primary_account_id: UUID | None = None
    notes: str | None = Field(default=None, max_length=2000)
    status: Literal["active", "paused", "ended"] | None = None
    amount_min: str | None = Field(default=None, pattern=r"^\d+(?:\.\d+)?$")
    amount_max: str | None = Field(default=None, pattern=r"^\d+(?:\.\d+)?$")


class RecurringMatchPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    transaction_id: UUID


class RecurringSeriesWire(BaseModel):
    id: UUID
    counterparty: str
    amount: MoneyWire
    amount_min: MoneyWire | None
    amount_max: MoneyWire | None
    cadence: Literal["weekly", "monthly", "yearly", "custom_days"]
    interval_days: int | None
    next_expected_date: date
    category_id: UUID | None
    primary_account_id: UUID | None
    status: Literal["proposed", "active", "paused", "ended", "dismissed"]
    source: Literal["detected", "manual"]
    confidence: str | None
    last_matched_tx_id: UUID | None
    last_amount: MoneyWire
    linked_count: int
    missed: bool
    notes: str | None
    cluster_key: str


class RecurringSeriesPageWire(BaseModel):
    items: list[RecurringSeriesWire]


class RecurringSummaryWire(BaseModel):
    month: str
    total: MoneyWire
    upcoming: list[RecurringSeriesWire]


class AppleWalletCaptureWire(BaseModel):
    status: Literal["accepted", "review_required", "ignored"]
    duplicate: bool


class MoneyWire(BaseModel):
    amount: str = Field(pattern=r"^-?\d+(?:\.\d+)?$")
    currency: str = Field(pattern=r"^[A-Z]{3}$")


class OwnerCategoryWire(BaseModel):
    id: UUID
    name: str
    parent_id: UUID | None
    active: bool
    description: str | None = None
    version: int


class CategorySpendChildWire(BaseModel):
    id: UUID
    name: str
    parent_id: UUID
    direct: MoneyWire
    total: MoneyWire


class CategorySpendGroupWire(BaseModel):
    id: UUID
    name: str
    parent_id: UUID | None
    direct: MoneyWire
    total: MoneyWire
    children: list[CategorySpendChildWire]


class CategorySpendWire(BaseModel):
    month: str
    items: list[CategorySpendGroupWire]


class OwnerCategoryPageWire(BaseModel):
    items: list[OwnerCategoryWire]


class OwnerAliasWire(BaseModel):
    id: UUID
    alias_kind: str
    display_label: str


class OwnerFinancialAccountWire(BaseModel):
    last4: str | None = None
    card_payment: CardPaymentWire | None = None
    id: UUID
    slug: str
    display_name: str
    institution: str
    kind: str
    default_currency: str
    statement_adapter_key: str | None
    active: bool
    password_configured: bool
    inbox_ready: bool
    aliases: list[OwnerAliasWire]


class OwnerFinancialAccountPageWire(BaseModel):
    items: list[OwnerFinancialAccountWire]


class OwnerStatementAdapterWire(BaseModel):
    key: str
    institution: str
    kind: str


class OwnerStatementAdapterPageWire(BaseModel):
    items: list[OwnerStatementAdapterWire]


class StatementCoverageMonthWire(BaseModel):
    month: str
    status: Literal["present", "missing", "partial"]


class StatementCoverageAccountWire(BaseModel):
    id: UUID
    display_name: str
    slug: str
    months: list[StatementCoverageMonthWire]


class StatementCoverageWire(BaseModel):
    as_of: date
    timezone: str
    window_months: int
    accounts: list[StatementCoverageAccountWire]


class ImportDismissFailedWire(BaseModel):
    dismissed_count: int


class OwnerTokenWire(BaseModel):
    id: UUID
    name: str
    prefix: str
    scopes: list[str]
    created_at: str
    last_used_at: str | None


class OwnerTokenPageWire(BaseModel):
    items: list[OwnerTokenWire]


class OwnerIssuedTokenWire(OwnerTokenWire):
    plaintext: str


class OwnerRevokedTokenWire(BaseModel):
    id: UUID
    revoked: bool


class OwnerAccountWire(BaseModel):
    id: UUID
    name: str


class OwnerTransactionCategoryWire(BaseModel):
    id: UUID
    name: str
    amount: MoneyWire


class OwnerTransactionReviewWire(BaseModel):
    id: UUID
    condition_code: str
    severity: str
    version: int = Field(ge=1)
    allowed_decisions: list[str]


class OwnerTransactionWire(BaseModel):
    id: UUID
    version: int = Field(ge=1)
    financial_account: OwnerAccountWire
    counterparty: str
    posted_amount: MoneyWire
    authorized_amount: MoneyWire | None
    effective_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    kind: str
    category_splits: list[OwnerTransactionCategoryWire]
    reviews: list[OwnerTransactionReviewWire]


class OwnerTransactionPageWire(BaseModel):
    items: list[OwnerTransactionWire]
    next_cursor: str | None


class OwnerReviewWire(BaseModel):
    id: UUID
    subject_type: str
    subject_id: UUID
    condition_code: str
    severity: str
    status: str
    version: int = Field(ge=1)
    allowed_decisions: list[str]
    context: dict[str, Any]
    created_at: str
    updated_at: str


class OwnerReviewPageWire(BaseModel):
    items: list[OwnerReviewWire]
    next_cursor: str | None


class AgentCategoryWire(BaseModel):
    id: UUID
    name: str
    parent_id: UUID | None


class AgentCategoryAllocationWire(BaseModel):
    category: AgentCategoryWire
    amount: MoneyWire


class AgentTransactionWire(BaseModel):
    id: UUID
    version: int = Field(ge=1)
    counterparty: str
    amount: MoneyWire
    effective_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    kind: str
    categories: list[AgentCategoryAllocationWire]
    review_choices: list[str]


class AgentTransactionPageWire(BaseModel):
    items: list[AgentTransactionWire]
    next_cursor: str | None


class AgentReviewWire(BaseModel):
    transaction_id: UUID
    choices: list[str]


class AgentReviewPageWire(BaseModel):
    items: list[AgentReviewWire]


class AgentCategoryPageWire(BaseModel):
    items: list[AgentCategoryWire]


class AgentProposalWire(BaseModel):
    transaction_id: UUID
    proposal_type: ProposalType
    status: Literal["pending"]


class Problem(BaseModel):
    type: str
    title: str
    status: int
    detail: str
    next_step: str | None = None
    command: str | None = None


class ProblemError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        title: str,
        extras: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.title = title
        self.extras = extras or {}
        self.headers = headers


@dataclass(slots=True)
class Runtime:
    settings: Settings
    database: DatabaseRuntime
    import_catalog: ImportCatalogRuntime | None
    category_catalog: CategoryCatalogRuntime | None
    owner_transaction_actions: OwnerTransactionActionsRuntime | None
    owner_actors: OwnerActorRuntime | None
    review_actions: ReviewActionsRuntime | None
    owner_workspace: OwnerWorkspaceRuntime | None
    agent_facade: AgentFacadeRuntime | None
    token_manager: TokenRuntime | None
    api_tokens: ApiTokenRuntime | None
    api_token_rate_limiter: ApiTokenRateLimiter
    owner_tokens: OwnerTokenRuntime | None
    account_bootstrap: AccountBootstrapRuntime | None
    account_aliases: AccountAliasRuntime | None
    apple_wallet_ingestion: AppleWalletRuntime | None
    recurrings: RecurringCatalogRuntime | None
    bill_sessions: BillSessionManager | None
    assertion_verifier: AssertionVerifier | None
    identity_rp: IdentityRpClient | None
    auth_rate_limiter: AuthRateLimiter
    upload_rate_limiter: AuthRateLimiter
    bill_internal_account: BillInternalAccountService | None


class BillSigninRequestCodePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=320)
    turnstile_token: str | None = Field(default=None, max_length=4096)


class BillSigninVerifyCodePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=320)
    code: str = Field(min_length=1, max_length=16)


class BillStepUpVerifyPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=1, max_length=16)


class DeviceTokenVerifyPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=320)
    code: str = Field(min_length=1, max_length=16)
    device_name: str = Field(min_length=1, max_length=120)
    scopes: list[str] | None = Field(default=None, max_length=4)
    expires_in_days: int = Field(default=90, ge=1, le=365)


def create_app(
    settings: Settings | None = None,
    database: DatabaseRuntime | None = None,
    import_catalog: ImportCatalogRuntime | None = None,
    category_catalog: CategoryCatalogRuntime | None = None,
    owner_transaction_actions: OwnerTransactionActionsRuntime | None = None,
    owner_actors: OwnerActorRuntime | None = None,
    review_actions: ReviewActionsRuntime | None = None,
    owner_workspace: OwnerWorkspaceRuntime | None = None,
    agent_facade: AgentFacadeRuntime | None = None,
    token_manager: TokenRuntime | None = None,
    owner_tokens: OwnerTokenRuntime | None = None,
    account_bootstrap: AccountBootstrapRuntime | None = None,
    account_aliases: AccountAliasRuntime | None = None,
    apple_wallet_ingestion: AppleWalletRuntime | None = None,
    recurrings: RecurringCatalogRuntime | None = None,
    api_tokens: ApiTokenRuntime | None = None,
    bill_sessions: BillSessionManager | None = None,
    assertion_verifier: AssertionVerifier | None = None,
    identity_rp: IdentityRpClient | None = None,
    auth_rate_limiter: AuthRateLimiter | None = None,
    upload_rate_limiter: AuthRateLimiter | None = None,
    bill_internal_account: BillInternalAccountService | None = None,
) -> FastAPI:
    """Build the HTTP process without creating hidden global dependencies."""
    resolved_settings = settings or Settings()
    resolved_database = database or Database(resolved_settings)
    resolved_catalog = import_catalog
    resolved_category_catalog = category_catalog
    resolved_owner_transaction_actions = owner_transaction_actions
    resolved_owner_actors = owner_actors
    resolved_review_actions = review_actions
    resolved_owner_workspace = owner_workspace
    resolved_agent_facade = agent_facade
    resolved_api_tokens = api_tokens
    resolved_token_manager = token_manager
    resolved_owner_tokens = owner_tokens
    resolved_account_bootstrap = account_bootstrap
    resolved_account_aliases = account_aliases
    resolved_apple_wallet_ingestion = apple_wallet_ingestion
    resolved_recurrings = recurrings
    resolved_bill_sessions = bill_sessions
    resolved_assertion_verifier = assertion_verifier
    resolved_identity_rp = identity_rp
    resolved_bill_internal_account = bill_internal_account
    if isinstance(resolved_database, Database):
        resolved_catalog = resolved_catalog or ImportCatalog(resolved_database)
        resolved_category_catalog = resolved_category_catalog or CategoryCatalog(resolved_database)
        resolved_owner_transaction_actions = (
            resolved_owner_transaction_actions or OwnerTransactionActions(resolved_database)
        )
        resolved_owner_actors = resolved_owner_actors or OwnerActors(resolved_database)
        resolved_review_actions = resolved_review_actions or ReviewActions(
            resolved_database,
            extraction=StatementExtraction(
                resolved_database,
                ContentAddressedStore(
                    resolved_settings.artifact_root,
                    max_bytes=resolved_settings.artifact_max_bytes,
                ),
                StatementAdapterRegistry(configured_statement_adapters()),
                password_root=resolved_settings.statement_password_root,
            ),
        )
        resolved_owner_workspace = resolved_owner_workspace or OwnerWorkspace(resolved_database)
        resolved_agent_facade = resolved_agent_facade or AgentFacade(resolved_database)
        resolved_token_manager = resolved_token_manager or TokenManager(resolved_database)
        resolved_api_tokens = resolved_api_tokens or ApiTokenManager(
            resolved_database, session_minutes=resolved_settings.api_token_session_minutes
        )
        if resolved_owner_tokens is None and isinstance(resolved_token_manager, TokenManager):
            resolved_owner_tokens = resolved_token_manager
        if resolved_account_bootstrap is None:
            resolved_account_bootstrap = cast(
                AccountBootstrapRuntime,
                FinancialAccountBootstrap(
                    resolved_database,
                    inbox_root=resolved_settings.statement_inbox_root,
                    password_root=resolved_settings.statement_password_root,
                ),
            )
        if resolved_account_aliases is None:
            resolved_account_aliases = FinancialAccountAliases(resolved_database)
        if resolved_recurrings is None:
            resolved_recurrings = Recurrings(resolved_database)
        if resolved_bill_sessions is None:
            resolved_bill_sessions = BillSessionManager(resolved_database)
        if resolved_bill_internal_account is None:
            resolved_bill_internal_account = BillInternalAccountService(resolved_database)
        if (
            resolved_assertion_verifier is None
            and resolved_settings.resolved_identity_jwks_url is not None
        ):
            resolved_assertion_verifier = AssertionVerifier(
                database=resolved_database,
                jwks=HttpJwksProvider(resolved_settings.resolved_identity_jwks_url),
                issuer=resolved_settings.identity_issuer,
            )
        if (
            resolved_apple_wallet_ingestion is None
            and resolved_settings.apple_wallet_timezone is not None
        ):
            resolved_apple_wallet_ingestion = AppleWalletIngestion(
                resolved_database,
                ArtifactCapture(
                    ContentAddressedStore(
                        resolved_settings.artifact_root,
                        max_bytes=resolved_settings.artifact_max_bytes,
                    ),
                    resolved_database,
                ),
                FinancialAccountAliases(resolved_database),
                timezone=ZoneInfo(resolved_settings.apple_wallet_timezone),
                on_accepted_claim=enqueue_accepted_claim(JobQueue(resolved_database)),
            )
    if (
        resolved_identity_rp is None
        and resolved_settings.identity_service_url is not None
        and resolved_settings.identity_client_secret_value is not None
    ):
        resolved_identity_rp = HttpIdentityRpClient(
            resolved_settings.identity_service_url,
            resolved_settings.identity_client_secret_value,
        )
    runtime = Runtime(
        settings=resolved_settings,
        database=resolved_database,
        import_catalog=resolved_catalog,
        category_catalog=resolved_category_catalog,
        owner_transaction_actions=resolved_owner_transaction_actions,
        owner_actors=resolved_owner_actors,
        review_actions=resolved_review_actions,
        owner_workspace=resolved_owner_workspace,
        agent_facade=resolved_agent_facade,
        token_manager=resolved_token_manager,
        api_tokens=resolved_api_tokens,
        api_token_rate_limiter=ApiTokenRateLimiter(
            resolved_settings.api_token_rate_limit_per_minute
        ),
        owner_tokens=resolved_owner_tokens,
        account_bootstrap=resolved_account_bootstrap,
        account_aliases=resolved_account_aliases,
        apple_wallet_ingestion=resolved_apple_wallet_ingestion,
        recurrings=resolved_recurrings,
        bill_sessions=resolved_bill_sessions,
        assertion_verifier=resolved_assertion_verifier,
        identity_rp=resolved_identity_rp,
        auth_rate_limiter=auth_rate_limiter
        or AuthRateLimiter(limit=resolved_settings.auth_rate_limit_per_10min),
        upload_rate_limiter=upload_rate_limiter
        or AuthRateLimiter(limit=resolved_settings.upload_rate_limit_per_10min),
        bill_internal_account=resolved_bill_internal_account,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        yield
        runtime.database.close()

    app = FastAPI(title="Billzebub", version="1.0.0", lifespan=lifespan)
    app.state.runtime = runtime

    @app.exception_handler(ProblemError)
    async def problem_response(_request: Request, error: ProblemError) -> JSONResponse:
        return JSONResponse(
            status_code=error.status_code,
            headers=error.headers,
            content=Problem(
                type=f"https://billzebub.local/problems/{error.code}",
                title=error.title,
                status=error.status_code,
                detail=error.code,
                **error.extras,
            ).model_dump(exclude_none=True),
            media_type="application/problem+json",
        )

    @app.exception_handler(RequestValidationError)
    async def validation_response(
        _request: Request, _error: RequestValidationError
    ) -> JSONResponse:
        return _problem("invalid_request", "Invalid request", status.HTTP_400_BAD_REQUEST)

    @app.get("/health/live", tags=["health"])
    def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready", tags=["health"], response_model=None)
    def ready() -> JSONResponse:
        dependencies: dict[str, str] = {"postgres": "ok", "artifact_store": "ok"}
        try:
            runtime.database.ping()
        except Exception:  # Health must redact driver details at the HTTP seam.
            dependencies["postgres"] = "unavailable"
        try:
            _verify_writable_directory(runtime.settings.artifact_root)
        except OSError:
            dependencies["artifact_store"] = "unavailable"

        ready_now = all(value == "ok" for value in dependencies.values())
        body: dict[str, object] = {
            "status": "ok" if ready_now else "unavailable",
            "dependencies": dependencies,
        }
        response_status = status.HTTP_200_OK if ready_now else status.HTTP_503_SERVICE_UNAVAILABLE
        return JSONResponse(status_code=response_status, content=body)

    def api_token_resource() -> ApiTokenRuntime:
        if runtime.api_tokens is None:
            raise ProblemError(401, "api_token_invalid", "Invalid API credential")
        return runtime.api_tokens

    def personal_principal(
        request: Request, *, via: Literal["bearer", "session"]
    ) -> ApiTokenPrincipal:
        manager = api_token_resource()
        client_ip = request.client.host if request.client is not None else ""
        try:
            if via == "bearer":
                scheme, separator, plaintext = request.headers.get("authorization", "").partition(
                    " "
                )
                if (
                    scheme.casefold() != "bearer"
                    or not separator
                    or not plaintext.startswith("bzp_v1_")
                ):
                    raise ApiTokenAuthenticationError("invalid API credential")
                principal = manager.authenticate(plaintext, client_ip)
            else:
                principal = manager.authenticate_session(
                    request.cookies.get("bzb_token_session", ""), client_ip
                )
            if not allowed_owner(
                principal.owner_login,
                runtime.settings,
                platform_user_id=principal.platform_user_id,
                audience=principal.audience,
            ):
                raise ApiTokenAuthenticationError("invalid API credential")
        except ApiTokenAuthenticationError:
            raise ProblemError(401, "api_token_invalid", "Invalid API credential") from None
        request.state.api_token_principal = principal
        retry_after = runtime.api_token_rate_limiter.check(principal.token_id)
        if retry_after:
            raise ProblemError(
                429,
                "api_token_rate_limited",
                "API token rate limited",
                headers={"Retry-After": str(retry_after)},
            )
        return principal

    def owner(request: Request) -> OwnerIdentity:
        principal = None
        if "authorization" in request.headers:
            principal = personal_principal(request, via="bearer")
        elif "bzb_token_session" in request.cookies:
            principal = personal_principal(request, via="session")
        if principal is not None:
            required_scope = TOKEN_ROUTE_SCOPES.get((request.method, request.scope["route"].path))
            if required_scope is None:
                raise ProblemError(403, "api_token_forbidden", "API token forbidden")
            if required_scope not in principal.scopes:
                raise ProblemError(
                    403, "api_token_scope_insufficient", "API token scope insufficient"
                )
            # OwnerActors.resolve keeps the existing actor label on conflict.
            return OwnerIdentity(login=principal.owner_login, name=principal.owner_login)
        if BILL_SESSION_COOKIE in request.cookies and runtime.bill_sessions is not None:
            try:
                session_rec = runtime.bill_sessions.authenticate(
                    request.cookies[BILL_SESSION_COOKIE]
                )
            except BillSessionAuthenticationError:
                tailscale_on = (
                    runtime.settings.trust_tailscale_headers
                    and runtime.settings.tailscale_header_auth_enabled
                )
                if not tailscale_on:
                    raise ProblemError(401, "bill_session_invalid", "Sign in required") from None
            else:
                request.state.bill_session = session_rec
                request.state.bill_session_cookie = request.cookies[BILL_SESSION_COOKIE]
                return OwnerIdentity(login=session_rec.email, name=session_rec.display_name)
        client_host = request.client.host if request.client is not None else ""
        try:
            return resolve_owner(
                request.headers, client_host=client_host, settings=runtime.settings
            )
        except IdentityError as error:
            raise ProblemError(401, "owner_identity_required", "Owner identity required") from error

    def check_browser_csrf(request: Request) -> None:
        origin = request.headers.get("origin")
        expected_origin = (
            runtime.settings.public_origin
            or f"{request.url.scheme}://{request.headers.get('host', '')}"
        )
        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip()
        if (
            origin != expected_origin
            or content_type != "application/json"
            or request.headers.get("x-billzebub-csrf") != "bzb-spa"
        ):
            raise ProblemError(403, "browser_mutation_forbidden", "Browser mutation forbidden")

    def browser_mutation(request: Request) -> OwnerIdentity:
        identity = owner(request)
        principal = getattr(request.state, "api_token_principal", None)
        if principal is None or principal.via != "bearer":
            check_browser_csrf(request)
        return identity

    @app.post("/api/auth/token-session", status_code=201)
    def create_token_session(request: Request, response: Response) -> dict[str, Any]:
        _check_auth_rate(request, "token-session")
        principal = personal_principal(request, via="bearer")
        if principal.platform_user_id is not None:
            raise ProblemError(
                403,
                "device_token_session_forbidden",
                "Device tokens cannot open a browser token session",
            )
        try:
            cookie, expires_at = api_token_resource().create_session(principal.token_id)
        except ApiTokenAuthenticationError:
            raise ProblemError(401, "api_token_invalid", "Invalid API credential") from None
        max_age = max(0, min(1800, int((expires_at - datetime.now(UTC)).total_seconds())))
        response.set_cookie(
            "bzb_token_session",
            cookie,
            max_age=max_age,
            expires=expires_at,
            httponly=True,
            secure=request.url.scheme == "https",
            samesite="strict",
            path="/",
        )
        response.headers["Cache-Control"] = "no-store"
        return {"expires_at": expires_at, "scopes": sorted(principal.scopes)}

    @app.delete("/api/auth/token-session", status_code=204)
    def delete_token_session(request: Request) -> Response:
        _check_auth_rate(request, "token-session")
        personal_principal(request, via="session")
        check_browser_csrf(request)
        api_token_resource().revoke_session(request.cookies["bzb_token_session"])
        response = Response(status_code=204, headers={"Cache-Control": "no-store"})
        response.delete_cookie(
            "bzb_token_session",
            path="/",
            httponly=True,
            secure=request.url.scheme == "https",
            samesite="strict",
        )
        return response

    def _client_ip(request: Request) -> str:
        peer = request.client.host if request.client is not None else "127.0.0.1"
        # Same trust boundary as uvicorn proxy_headers: forwarded headers are only
        # honoured when the deployment sits behind the trusted Tailscale Serve proxy.
        if not runtime.settings.trust_tailscale_headers:
            return peer
        forwarded = request.headers.get("x-forwarded-for", "")
        hops = [hop.strip() for hop in forwarded.split(",") if hop.strip()]
        if not hops:
            return peer
        candidate = hops[-1]
        try:
            ipaddress.ip_address(candidate)
        except ValueError:
            return peer
        return candidate

    def _check_auth_rate(request: Request, bucket: str) -> None:
        retry = runtime.auth_rate_limiter.check(f"{bucket}:{_client_ip(request)}")
        if retry:
            raise ProblemError(
                429,
                "rate_limited",
                "Too many requests. Try again shortly.",
                headers={"Retry-After": str(retry)},
            )

    def _check_upload_rate(request: Request, bucket: str) -> None:
        retry = runtime.upload_rate_limiter.check(f"{bucket}:{_client_ip(request)}")
        if retry:
            raise ProblemError(
                429,
                "rate_limited",
                "Too many upload requests. Try again shortly.",
                headers={"Retry-After": str(retry)},
            )

    def _require_rp() -> tuple[IdentityRpClient, AssertionVerifier, BillSessionManager]:
        if (
            runtime.identity_rp is None
            or runtime.assertion_verifier is None
            or runtime.bill_sessions is None
        ):
            raise ProblemError(
                503,
                "platform_auth_unconfigured",
                "Platform sign-in is not configured on this server.",
            )
        return runtime.identity_rp, runtime.assertion_verifier, runtime.bill_sessions

    def _require_bill_session(request: Request) -> BillSessionRecord:
        if runtime.bill_sessions is None or BILL_SESSION_COOKIE not in request.cookies:
            raise ProblemError(401, "bill_session_required", "Bill browser session required")
        try:
            rec = runtime.bill_sessions.authenticate(request.cookies[BILL_SESSION_COOKIE])
        except BillSessionAuthenticationError:
            raise ProblemError(401, "bill_session_invalid", "Sign in required") from None
        request.state.bill_session = rec
        request.state.bill_session_cookie = request.cookies[BILL_SESSION_COOKIE]
        return rec

    def _raise_rp_error(error: IdentityRpError) -> None:
        headers = {"Retry-After": str(error.retry_after)} if error.retry_after else None
        raise ProblemError(error.status_code, error.code, error.message, headers=headers) from None

    @app.get("/api/auth/config")
    def get_auth_config(response: Response) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        return {
            "platform_auth_enabled": (
                runtime.identity_rp is not None and runtime.assertion_verifier is not None
            ),
            "turnstile_site_key": runtime.settings.turnstile_site_key,
            "apps_shell_url": runtime.settings.apps_shell_url,
            "tailscale_header_auth_enabled": (
                runtime.settings.trust_tailscale_headers
                and runtime.settings.tailscale_header_auth_enabled
            ),
        }

    @app.get("/api/auth/me")
    def get_auth_me(request: Request, response: Response) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        identity = owner(request)
        bill_sess: BillSessionRecord | None = getattr(request.state, "bill_session", None)
        api_prin: ApiTokenPrincipal | None = getattr(request.state, "api_token_principal", None)
        now = datetime.now(UTC)
        via = (
            "bill_session"
            if bill_sess is not None
            else "api_token"
            if api_prin is not None
            else "tailscale"
            if (
                runtime.settings.trust_tailscale_headers
                and runtime.settings.tailscale_header_auth_enabled
            )
            else "development"
        )
        return {
            "authenticated": True,
            "email": identity.login,
            "display_name": identity.name,
            "via": via,
            "step_up_active": bool(
                bill_sess is not None
                and bill_sess.step_up_until is not None
                and bill_sess.step_up_until > now
            ),
        }

    @app.post("/api/auth/signin/request-code", status_code=202)
    def bill_signin_request_code(
        payload: BillSigninRequestCodePayload, request: Request, response: Response
    ) -> dict[str, Any]:
        check_browser_csrf(request)
        _check_auth_rate(request, "signin-send")
        rp, _, _ = _require_rp()
        try:
            sent = rp.request_code(
                email=payload.email.strip(),
                purpose="signin",
                turnstile_token=payload.turnstile_token,
                client_ip=_client_ip(request),
            )
        except IdentityRpError as error:
            _raise_rp_error(error)
        response.headers["Cache-Control"] = "no-store"
        return {
            "status": sent.status,
            "resend_in_s": sent.resend_in_s,
            "expires_in_s": sent.expires_in_s,
        }

    @app.post("/api/auth/signin/verify-code")
    def bill_signin_verify_code(
        payload: BillSigninVerifyCodePayload, request: Request, response: Response
    ) -> dict[str, Any]:
        check_browser_csrf(request)
        _check_auth_rate(request, "signin-verify")
        rp, verifier, sessions = _require_rp()
        try:
            verified_rp = rp.verify_code(
                email=payload.email.strip(),
                code=payload.code.strip(),
                purpose="signin",
                client_ip=_client_ip(request),
            )
        except IdentityRpError as error:
            _raise_rp_error(error)
        try:
            claims = verifier.verify_bill_assertion(
                verified_rp.assertion, expected_purpose="signin"
            )
        except AssertionVerificationError:
            raise ProblemError(401, "invalid_assertion", "Sign-in assertion rejected") from None
        if not is_platform_owner_email(
            claims.email or verified_rp.email, runtime.settings.platform_owner_email
        ):
            raise ProblemError(
                403, "platform_owner_required", "Bill data is restricted to the owner"
            )
        previous = request.cookies.get(BILL_SESSION_COOKIE)
        if previous:
            sessions.revoke(previous)
        cookie_val, sess_rec = sessions.create(
            user_id=claims.user_id,
            email=claims.email or verified_rp.email,
            display_name=verified_rp.display_name,
            user_agent=request.headers.get("user-agent"),
        )
        set_bill_session_cookie(response, cookie_val)
        response.headers["Cache-Control"] = "no-store"
        return {
            "user": {
                "id": str(sess_rec.user_id),
                "email": sess_rec.email,
                "display_name": sess_rec.display_name,
            }
        }

    @app.post("/api/auth/signout", status_code=204)
    def bill_signout(request: Request) -> Response:
        check_browser_csrf(request)
        _check_auth_rate(request, "signout")
        if runtime.bill_sessions is not None and BILL_SESSION_COOKIE in request.cookies:
            runtime.bill_sessions.revoke(request.cookies[BILL_SESSION_COOKIE])
        response = Response(status_code=204, headers={"Cache-Control": "no-store"})
        clear_bill_session_cookie(response)
        return response

    @app.post("/api/auth/step-up/request-code", status_code=202)
    def bill_step_up_request_code(request: Request, response: Response) -> dict[str, Any]:
        check_browser_csrf(request)
        _check_auth_rate(request, "stepup-send")
        sess_rec = _require_bill_session(request)
        rp, _, _ = _require_rp()
        try:
            sent = rp.request_code(
                email=sess_rec.email,
                purpose="step_up",
                turnstile_token=None,
                client_ip=_client_ip(request),
            )
        except IdentityRpError as error:
            _raise_rp_error(error)
        response.headers["Cache-Control"] = "no-store"
        return {
            "status": sent.status,
            "resend_in_s": sent.resend_in_s,
            "expires_in_s": sent.expires_in_s,
        }

    @app.post("/api/auth/step-up/verify-code")
    def bill_step_up_verify_code(
        payload: BillStepUpVerifyPayload, request: Request, response: Response
    ) -> dict[str, Any]:
        check_browser_csrf(request)
        _check_auth_rate(request, "stepup-verify")
        sess_rec = _require_bill_session(request)
        rp, verifier, sessions = _require_rp()
        try:
            verified_rp = rp.verify_code(
                email=sess_rec.email,
                code=payload.code.strip(),
                purpose="step_up",
                client_ip=_client_ip(request),
            )
        except IdentityRpError as error:
            _raise_rp_error(error)
        try:
            claims = verifier.verify_bill_assertion(
                verified_rp.assertion, expected_purpose="step_up"
            )
        except AssertionVerificationError:
            raise ProblemError(401, "invalid_assertion", "Step-up assertion rejected") from None
        if claims.user_id != sess_rec.user_id:
            raise ProblemError(403, "subject_mismatch", "Step-up subject mismatch")
        rotated = sessions.rotate(request.cookies[BILL_SESSION_COOKIE])
        if rotated is None:
            raise ProblemError(401, "bill_session_invalid", "Sign in required")
        cookie_val, new_rec = rotated
        until = sessions.mark_step_up(new_rec.id)
        set_bill_session_cookie(response, cookie_val)
        response.headers["Cache-Control"] = "no-store"
        return {"step_up_until": until.isoformat()}

    @app.post(
        "/api/auth/device-token/request-code",
        status_code=202,
        description=(
            "Native clients (iOS, Shortcuts, CLI) must send the same browser checks as the "
            "web app: an Origin header exactly equal to bill's public origin "
            "(BILLZEBUB_PUBLIC_ORIGIN, e.g. https://bill.wuchuan.xyz), "
            "Content-Type: application/json, and the header x-billzebub-csrf: bzb-spa. "
            "Requests must not carry an Authorization header or a __Host-bill_session cookie."
        ),
    )
    def bill_device_token_request_code(
        payload: BillSigninRequestCodePayload, request: Request, response: Response
    ) -> dict[str, Any]:
        check_browser_csrf(request)
        if "authorization" in request.headers or BILL_SESSION_COOKIE in request.cookies:
            raise ProblemError(
                403,
                "device_token_auth_forbidden",
                "Device-token sign-in must not carry existing credentials",
            )
        _check_auth_rate(request, "device-send")
        rp, _, _ = _require_rp()
        try:
            sent = rp.request_code(
                email=payload.email.strip(),
                purpose="device_token",
                turnstile_token=payload.turnstile_token,
                client_ip=_client_ip(request),
            )
        except IdentityRpError as error:
            _raise_rp_error(error)
        response.headers["Cache-Control"] = "no-store"
        return {
            "status": sent.status,
            "resend_in_s": sent.resend_in_s,
            "expires_in_s": sent.expires_in_s,
        }

    @app.post(
        "/api/auth/device-token/verify-code",
        status_code=201,
        description=(
            "Native clients (iOS, Shortcuts, CLI) must send the same browser checks as the "
            "web app: an Origin header exactly equal to bill's public origin "
            "(BILLZEBUB_PUBLIC_ORIGIN, e.g. https://bill.wuchuan.xyz), "
            "Content-Type: application/json, and the header x-billzebub-csrf: bzb-spa. "
            "Requests must not carry an Authorization header or a __Host-bill_session cookie."
        ),
    )
    def bill_device_token_verify_code(
        payload: DeviceTokenVerifyPayload, request: Request, response: Response
    ) -> dict[str, Any]:
        check_browser_csrf(request)
        if "authorization" in request.headers or BILL_SESSION_COOKIE in request.cookies:
            raise ProblemError(
                403,
                "device_token_auth_forbidden",
                "Device-token sign-in must not carry existing credentials",
            )
        _check_auth_rate(request, "device-verify")
        rp, verifier, _ = _require_rp()
        manager = api_token_resource()
        raw_scopes = ",".join(payload.scopes) if payload.scopes else "read,write"
        try:
            scopes = parse_scopes(raw_scopes)
        except ValueError as error:
            raise ProblemError(422, "invalid_scopes", str(error)) from None
        try:
            verified_rp = rp.verify_code(
                email=payload.email.strip(),
                code=payload.code.strip(),
                purpose="device_token",
                client_ip=_client_ip(request),
            )
        except IdentityRpError as error:
            _raise_rp_error(error)
        try:
            claims = verifier.verify_bill_assertion(
                verified_rp.assertion, expected_purpose="device_token"
            )
        except AssertionVerificationError:
            raise ProblemError(
                401, "invalid_assertion", "Device-token assertion rejected"
            ) from None
        if not is_platform_owner_email(
            claims.email or verified_rp.email, runtime.settings.platform_owner_email
        ):
            raise ProblemError(
                403, "platform_owner_required", "Bill data is restricted to the owner"
            )
        device_label = payload.device_name.strip()
        if not device_label:
            raise ProblemError(422, "invalid_device_name", "Device name is required")
        expires_at = datetime.now(UTC) + timedelta(days=payload.expires_in_days)
        issued = manager.create(
            claims.email or verified_rp.email,
            device_label,
            scopes,
            expires_at=expires_at,
            device_name=device_label,
            platform_user_id=claims.user_id,
            audience="bill",
        )
        response.headers["Cache-Control"] = "no-store"
        return {
            "id": str(issued.id),
            "prefix": issued.prefix,
            "name": issued.name,
            "device_name": device_label,
            "audience": "bill",
            "scopes": sorted(issued.scopes),
            "expires_at": issued.expires_at.isoformat() if issued.expires_at else None,
            "token": issued.plaintext,
        }

    @app.get("/api/v1/device-tokens", dependencies=[Depends(owner)])
    def list_device_tokens(request: Request, response: Response) -> dict[str, Any]:
        identity = owner(request)
        manager = api_token_resource()
        records = manager.list_for_owner(identity.login, device_tokens_only=True)
        response.headers["Cache-Control"] = "no-store"
        return {
            "items": [
                {
                    "id": str(rec.id),
                    "prefix": rec.prefix,
                    "name": rec.name,
                    "device_name": rec.device_name or rec.name,
                    "audience": rec.audience or "bill",
                    "scopes": list(rec.scopes),
                    "created_at": rec.created_at.isoformat(),
                    "expires_at": rec.expires_at.isoformat() if rec.expires_at else None,
                    "last_used_at": rec.last_used_at.isoformat() if rec.last_used_at else None,
                }
                for rec in records
            ]
        }

    @app.post("/api/v1/device-tokens/{token_id}/revoke", dependencies=[Depends(browser_mutation)])
    def revoke_device_token(
        token_id: UUID,
        request: Request,
        response: Response,
    ) -> dict[str, Any]:
        _check_auth_rate(request, "device-revoke")
        identity = owner(request)
        manager = api_token_resource()
        revoked = manager.revoke_for_owner(token_id, identity.login, device_tokens_only=True)
        if not revoked:
            raise ProblemError(404, "device_token_not_found", "Device token not found")
        response.headers["Cache-Control"] = "no-store"
        return {"id": str(token_id), "revoked": True}

    def _verify_internal_bearer(
        request: Request, *, expected_scope: Literal["export", "delete"], user_id: UUID
    ) -> None:
        if runtime.assertion_verifier is None or runtime.bill_internal_account is None:
            raise ProblemError(503, "internal_auth_unconfigured", "Internal auth unconfigured")
        scheme, sep, token = request.headers.get("authorization", "").partition(" ")
        if scheme.casefold() != "bearer" or not sep or not token:
            raise ProblemError(401, "internal_auth_required", "Internal bearer credential required")
        try:
            runtime.assertion_verifier.verify_internal_assertion(
                token, expected_scope=expected_scope, expected_user_id=user_id
            )
        except AssertionVerificationError:
            raise ProblemError(
                401, "internal_auth_invalid", "Internal credential invalid"
            ) from None

    @app.post("/internal/v1/users/{user_id}/export", include_in_schema=False)
    def internal_export_user(user_id: UUID, request: Request, response: Response) -> dict[str, Any]:
        _verify_internal_bearer(request, expected_scope="export", user_id=user_id)
        assert runtime.bill_internal_account is not None
        response.headers["Cache-Control"] = "no-store"
        return runtime.bill_internal_account.export_user(user_id)

    @app.post("/internal/v1/users/{user_id}/delete", include_in_schema=False)
    def internal_delete_user(user_id: UUID, request: Request, response: Response) -> dict[str, Any]:
        _verify_internal_bearer(request, expected_scope="delete", user_id=user_id)
        assert runtime.bill_internal_account is not None
        response.headers["Cache-Control"] = "no-store"
        return runtime.bill_internal_account.delete_user(user_id)

    def imports() -> ImportCatalogRuntime:
        if runtime.import_catalog is None:
            raise ProblemError(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "import_catalog_unavailable",
                "Import catalog unavailable",
            )
        return runtime.import_catalog

    def categories() -> CategoryCatalogRuntime:
        if runtime.category_catalog is None:
            raise ProblemError(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "category_catalog_unavailable",
                "Category catalog unavailable",
            )
        return runtime.category_catalog

    def owner_transaction_actions_resource() -> OwnerTransactionActionsRuntime:
        if runtime.owner_transaction_actions is None:
            raise ProblemError(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "owner_transaction_actions_unavailable",
                "Owner Transaction action service unavailable",
            )
        return runtime.owner_transaction_actions

    def owner_actors_resource() -> OwnerActorRuntime:
        if runtime.owner_actors is None:
            raise ProblemError(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "owner_actors_unavailable",
                "Owner audit actor service unavailable",
            )
        return runtime.owner_actors

    def review_actions_resource() -> ReviewActionsRuntime:
        if runtime.review_actions is None:
            raise ProblemError(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "review_actions_unavailable",
                "Review action service unavailable",
            )
        return runtime.review_actions

    def owner_workspace_resource() -> OwnerWorkspaceRuntime:
        if runtime.owner_workspace is None:
            raise ProblemError(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "owner_workspace_unavailable",
                "Owner workspace unavailable",
            )
        return runtime.owner_workspace

    def agent() -> AgentFacadeRuntime:
        if runtime.agent_facade is None:
            raise ProblemError(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "agent_facade_unavailable",
                "Agent facade unavailable",
            )
        return runtime.agent_facade

    def bearer(
        request: Request,
        scopes: frozenset[TokenScope],
    ) -> TokenPrincipal:
        authorization = request.headers.get("authorization", "")
        scheme, separator, plaintext = authorization.partition(" ")
        if scheme.casefold() != "bearer" or not separator or not plaintext.strip():
            raise ProblemError(
                status.HTTP_401_UNAUTHORIZED,
                "bearer_token_required",
                "Bearer token required",
            )
        if runtime.token_manager is None:
            raise ProblemError(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "token_authentication_unavailable",
                "Token authentication unavailable",
            )
        try:
            return runtime.token_manager.authenticate(
                plaintext.strip(),
                required_scopes=scopes,
            )
        except TokenAuthenticationError as error:
            raise ProblemError(
                status.HTTP_401_UNAUTHORIZED,
                "bearer_token_invalid",
                "Bearer token invalid",
            ) from error

    def agent_reader(request: Request) -> TokenPrincipal:
        return bearer(request, frozenset({TokenScope.AGENT_READ}))

    def agent_categorizer(request: Request) -> TokenPrincipal:
        return bearer(request, frozenset({TokenScope.AGENT_CATEGORIZE}))

    def agent_proposer(request: Request) -> TokenPrincipal:
        return bearer(request, frozenset({TokenScope.AGENT_PROPOSE}))

    def shortcut_claim_creator(request: Request) -> TokenPrincipal:
        return bearer(request, frozenset({TokenScope.SHORTCUT_CLAIMS_CREATE}))

    def apple_wallet_capture_resource() -> AppleWalletRuntime:
        if runtime.apple_wallet_ingestion is None:
            raise ProblemError(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "apple_wallet_ingestion_unavailable",
                "Apple Wallet ingestion unavailable",
            )
        return runtime.apple_wallet_ingestion

    def account_bootstrap_resource() -> AccountBootstrapRuntime:
        if runtime.account_bootstrap is None:
            raise ProblemError(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "financial_account_setup_unavailable",
                "Financial Account setup unavailable",
            )
        return runtime.account_bootstrap

    def account_aliases_resource() -> AccountAliasRuntime:
        if runtime.account_aliases is None:
            raise ProblemError(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "financial_account_alias_unavailable",
                "Financial Account alias service unavailable",
            )
        return runtime.account_aliases

    def merchant_groups_resource() -> MerchantReviewGroups:
        if not isinstance(runtime.database, Database):
            raise ProblemError(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "merchant_groups_unavailable",
                "Merchant groups unavailable",
            )
        return MerchantReviewGroups(runtime.database)

    def recurrings_resource() -> RecurringCatalogRuntime:
        if runtime.recurrings is None:
            raise ProblemError(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "recurrings_unavailable",
                "Recurrings unavailable",
            )
        return runtime.recurrings

    def owner_tokens_resource() -> OwnerTokenRuntime:
        if runtime.owner_tokens is None:
            raise ProblemError(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "owner_tokens_unavailable",
                "Owner token service unavailable",
            )
        return runtime.owner_tokens

    owner_dependency = Depends(owner)
    browser_mutation_dependency = Depends(browser_mutation)
    imports_dependency = Depends(imports)
    categories_dependency = Depends(categories)
    owner_transaction_actions_dependency = Depends(owner_transaction_actions_resource)
    owner_actors_dependency = Depends(owner_actors_resource)
    review_actions_dependency = Depends(review_actions_resource)
    owner_workspace_dependency = Depends(owner_workspace_resource)
    account_bootstrap_dependency = Depends(account_bootstrap_resource)
    account_aliases_dependency = Depends(account_aliases_resource)
    owner_tokens_dependency = Depends(owner_tokens_resource)
    recurrings_dependency = Depends(recurrings_resource)
    merchant_groups_dependency = Depends(merchant_groups_resource)
    agent_dependency = Depends(agent)
    agent_reader_dependency = Depends(agent_reader)
    agent_categorizer_dependency = Depends(agent_categorizer)
    agent_proposer_dependency = Depends(agent_proposer)
    shortcut_claim_creator_dependency = Depends(shortcut_claim_creator)
    apple_wallet_capture_dependency = Depends(apple_wallet_capture_resource)

    @app.post(
        "/api/v1/ingestions/apple-wallet",
        tags=["ingestions"],
        response_model=AppleWalletCaptureWire,
    )
    async def ingest_apple_wallet(
        request: Request,
        principal: TokenPrincipal = shortcut_claim_creator_dependency,
        capture: AppleWalletRuntime = apple_wallet_capture_dependency,
    ) -> JSONResponse:
        _check_upload_rate(request, "apple-wallet-upload")
        if request.headers.get("content-type", "").split(";", 1)[0].strip() != "application/json":
            raise ProblemError(
                status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                "apple_wallet_content_type_invalid",
                "Apple Wallet content type invalid",
            )
        body = await request.body()
        if len(body) > runtime.settings.apple_wallet_max_bytes:
            raise ProblemError(
                status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                "apple_wallet_body_too_large",
                "Apple Wallet request too large",
            )
        try:
            outcome = capture.ingest(
                body,
                received_at=datetime.now(UTC),
                actor_id=principal.actor_id,
            )
        except (ArtifactStoreError, OSError, ValueError) as error:
            raise ProblemError(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "apple_wallet_capture_unavailable",
                "Apple Wallet capture unavailable",
            ) from error
        response_status = (
            status.HTTP_200_OK
            if outcome.duplicate
            else (
                status.HTTP_201_CREATED
                if outcome.status.value == "accepted"
                else status.HTTP_202_ACCEPTED
            )
        )
        return JSONResponse(
            status_code=response_status,
            content={"status": outcome.status.value, "duplicate": outcome.duplicate},
        )

    @app.post("/api/v1/ingestions/financial-accounts/{account_id}/reconcile", status_code=202)
    def reconcile_financial_account(
        account_id: UUID,
        request: Request,
        _identity: OwnerIdentity = browser_mutation_dependency,
        bootstrap: AccountBootstrapRuntime = account_bootstrap_dependency,
    ) -> dict[str, bool]:
        _check_upload_rate(request, "reconcile-upload")
        try:
            bootstrap.get(account_id)
        except FinancialAccountSetupError:
            raise ProblemError(
                404, "financial_account_not_found", "Financial Account not found"
            ) from None
        if not isinstance(runtime.database, Database):
            raise ProblemError(503, "job_queue_unavailable", "Job queue unavailable")
        JobQueue(runtime.database).enqueue(
            "reconcile_financial_account",
            {"financial_account_id": str(account_id)},
            dedupe_key=str(account_id),
        )
        return {"enqueued": True}

    @app.get("/api/v1/whoami", tags=["owner"])
    def whoami(identity: OwnerIdentity = owner_dependency) -> dict[str, str]:
        return {"login": identity.login, "name": identity.name}

    @app.get("/api/v1/imports", tags=["imports"], response_model=None)
    def list_imports(
        request: Request,
        include_dismissed: bool = False,
        _identity: OwnerIdentity = owner_dependency,
        catalog: ImportCatalogRuntime = imports_dependency,
    ) -> dict[str, tuple[ImportRecord, ...]]:
        return {
            "items": tuple(
                _public_import(item, request)
                for item in catalog.list(include_dismissed=include_dismissed)
            )
        }

    @app.post(
        "/api/v1/imports/dismiss-failed",
        tags=["imports"],
        response_model=ImportDismissFailedWire,
    )
    def dismiss_failed_imports(
        request: Request,
        _identity: OwnerIdentity = browser_mutation_dependency,
        catalog: ImportCatalogRuntime = imports_dependency,
    ) -> ImportDismissFailedWire:
        _check_upload_rate(request, "imports-dismiss")
        return ImportDismissFailedWire(dismissed_count=catalog.dismiss_failed())

    @app.get("/api/v1/imports/{extraction_id}", tags=["imports"], response_model=None)
    def get_import(
        request: Request,
        extraction_id: UUID,
        _identity: OwnerIdentity = owner_dependency,
        catalog: ImportCatalogRuntime = imports_dependency,
    ) -> ImportRecord:
        try:
            return _public_import(catalog.get(extraction_id), request)
        except ImportNotFoundError as error:
            raise ProblemError(
                status.HTTP_404_NOT_FOUND,
                "import_not_found",
                "Import not found",
            ) from error

    @app.post("/api/v1/imports/{extraction_id}/dismiss", tags=["imports"], response_model=None)
    def dismiss_import(
        request: Request,
        extraction_id: UUID,
        _identity: OwnerIdentity = browser_mutation_dependency,
        catalog: ImportCatalogRuntime = imports_dependency,
    ) -> ImportRecord:
        _check_upload_rate(request, "imports-dismiss")
        try:
            return _public_import(catalog.dismiss(extraction_id), request)
        except ImportNotFoundError as error:
            raise ProblemError(
                status.HTTP_404_NOT_FOUND,
                "import_not_found",
                "Import not found",
            ) from error
        except ImportNotDismissableError as error:
            raise ProblemError(
                status.HTTP_409_CONFLICT,
                "import_not_dismissable",
                "Only failed Extractions may be dismissed",
            ) from error

    @app.get(
        "/api/v1/statement-coverage",
        tags=["imports"],
        response_model=StatementCoverageWire,
    )
    def list_statement_coverage(
        months: int = DEFAULT_WINDOW_MONTHS,
        _identity: OwnerIdentity = owner_dependency,
        catalog: ImportCatalogRuntime = imports_dependency,
    ) -> StatementCoverageWire:
        try:
            return _statement_coverage(catalog.coverage(months=months))
        except StatementCoverageError as error:
            raise ProblemError(
                status.HTTP_400_BAD_REQUEST,
                "statement_coverage_invalid",
                "Statement coverage request invalid",
            ) from error

    @app.get("/api/v1/categories", tags=["owner"], response_model=OwnerCategoryPageWire)
    def list_owner_categories(
        _identity: OwnerIdentity = owner_dependency,
        catalog: CategoryCatalogRuntime = categories_dependency,
    ) -> OwnerCategoryPageWire:
        return OwnerCategoryPageWire(
            items=[_owner_category(category) for category in catalog.list()]
        )

    @app.post(
        "/api/v1/categories",
        tags=["owner"],
        status_code=status.HTTP_201_CREATED,
        response_model=OwnerCategoryWire,
    )
    def create_owner_category(
        payload: OwnerCategoryPayload,
        response: Response,
        _identity: OwnerIdentity = browser_mutation_dependency,
        catalog: CategoryCatalogRuntime = categories_dependency,
    ) -> OwnerCategoryWire:
        try:
            category = catalog.create(
                payload.name,
                parent_id=payload.parent_id,
                description=payload.description,
            )
        except CategoryError as error:
            raise _category_problem(error) from error
        _stamp_category(response, category)
        return _owner_category(category)

    @app.get(
        "/api/v1/categories/spending",
        tags=["owner"],
        response_model=CategorySpendWire,
    )
    def owner_category_spending(
        month: str = Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
        _identity: OwnerIdentity = owner_dependency,
        catalog: CategoryCatalogRuntime = categories_dependency,
    ) -> CategorySpendWire:
        try:
            report = catalog.spending(month)
        except CategorySpendError as error:
            raise ProblemError(
                status.HTTP_400_BAD_REQUEST,
                "category_spend_invalid",
                "Category spend request invalid",
            ) from error
        return _category_spend(report)

    @app.get(
        "/api/v1/categories/{category_id}",
        tags=["owner"],
        response_model=OwnerCategoryWire,
    )
    def get_owner_category(
        category_id: UUID,
        response: Response,
        _identity: OwnerIdentity = owner_dependency,
        catalog: CategoryCatalogRuntime = categories_dependency,
    ) -> OwnerCategoryWire:
        try:
            category = catalog.get(category_id)
        except CategoryError as error:
            raise _category_problem(error) from error
        _stamp_category(response, category)
        return _owner_category(category)

    @app.patch(
        "/api/v1/categories/{category_id}",
        tags=["owner"],
        response_model=OwnerCategoryWire,
    )
    def update_owner_category(
        category_id: UUID,
        payload: OwnerCategoryUpdatePayload,
        response: Response,
        _identity: OwnerIdentity = browser_mutation_dependency,
        catalog: CategoryCatalogRuntime = categories_dependency,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> OwnerCategoryWire:
        expected_version = _expected_category_version(if_match, category_id)
        try:
            category = catalog.update(
                category_id,
                CategoryUpdate(
                    expected_version=expected_version,
                    name=payload.name,
                    parent_id=payload.parent_id,
                    parent_id_set="parent_id" in payload.model_fields_set,
                    active=payload.active,
                ),
            )
        except CategoryError as error:
            raise _category_problem(error) from error
        _stamp_category(response, category)
        return _owner_category(category)

    @app.delete(
        "/api/v1/categories/{category_id}",
        tags=["owner"],
        status_code=status.HTTP_204_NO_CONTENT,
        response_model=None,
    )
    def delete_owner_category(
        category_id: UUID,
        _identity: OwnerIdentity = browser_mutation_dependency,
        catalog: CategoryCatalogRuntime = categories_dependency,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> Response:
        expected_version = _expected_category_version(if_match, category_id)
        try:
            catalog.delete(category_id, expected_version=expected_version)
        except CategoryError as error:
            raise _category_problem(error) from error
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @app.get(
        "/api/v1/statement-adapters",
        tags=["owner"],
        response_model=OwnerStatementAdapterPageWire,
    )
    def list_statement_adapters(
        _identity: OwnerIdentity = owner_dependency,
        bootstrap: AccountBootstrapRuntime = account_bootstrap_dependency,
    ) -> OwnerStatementAdapterPageWire:
        return OwnerStatementAdapterPageWire(
            items=[
                OwnerStatementAdapterWire(
                    key=adapter.key,
                    institution=adapter.institution,
                    kind=adapter.kind.value,
                )
                for adapter in bootstrap.accepted_adapters()
            ]
        )

    @app.get(
        "/api/v1/financial-accounts",
        tags=["owner"],
        response_model=OwnerFinancialAccountPageWire,
    )
    def list_owner_financial_accounts(
        _identity: OwnerIdentity = owner_dependency,
        bootstrap: AccountBootstrapRuntime = account_bootstrap_dependency,
        aliases: AccountAliasRuntime = account_aliases_dependency,
    ) -> OwnerFinancialAccountPageWire:
        grouped = _aliases_by_account(aliases.list())
        return OwnerFinancialAccountPageWire(
            items=[
                _owner_financial_account(account, grouped.get(account.id, ()))
                for account in bootstrap.list()
            ]
        )

    @app.post(
        "/api/v1/financial-accounts",
        tags=["owner"],
        status_code=status.HTTP_201_CREATED,
        response_model=OwnerFinancialAccountWire,
    )
    def create_owner_financial_account(
        payload: OwnerFinancialAccountPayload,
        _identity: OwnerIdentity = browser_mutation_dependency,
        bootstrap: AccountBootstrapRuntime = account_bootstrap_dependency,
    ) -> OwnerFinancialAccountWire:
        try:
            account = bootstrap.bootstrap(
                FinancialAccountBootstrapCommand(
                    slug=payload.slug,
                    display_name=payload.display_name,
                    institution=payload.institution,
                    kind=FinancialAccountKind(payload.kind),
                    default_currency=payload.default_currency,
                    statement_adapter_key=payload.statement_adapter_key,
                    statement_account_identifier=payload.statement_account_identifier,
                    statement_password_secret=payload.statement_password_secret,
                )
            )
        except FinancialAccountSetupError as error:
            raise ProblemError(
                status.HTTP_400_BAD_REQUEST,
                "financial_account_setup_invalid",
                "Financial Account setup invalid",
            ) from error
        if not isinstance(account, FinancialAccountRecord):
            raise ProblemError(
                status.HTTP_400_BAD_REQUEST,
                "financial_account_setup_invalid",
                "Financial Account setup invalid",
            )
        return _owner_financial_account(account, ())

    @app.get("/api/v1/financial-accounts/{account_id}", response_model=OwnerFinancialAccountWire)
    def get_owner_financial_account(
        account_id: UUID,
        _identity: OwnerIdentity = owner_dependency,
        bootstrap: AccountBootstrapRuntime = account_bootstrap_dependency,
        aliases: AccountAliasRuntime = account_aliases_dependency,
    ) -> OwnerFinancialAccountWire:
        try:
            account = bootstrap.get(account_id)
        except FinancialAccountSetupError as error:
            raise ProblemError(
                404, "financial_account_not_found", "Financial Account was not found"
            ) from error
        return _owner_financial_account(
            account, _aliases_by_account(aliases.list()).get(account_id, ())
        )

    @app.patch("/api/v1/financial-accounts/{account_id}", response_model=OwnerFinancialAccountWire)
    def patch_owner_financial_account(
        account_id: UUID,
        payload: AccountPatch,
        _identity: OwnerIdentity = browser_mutation_dependency,
        bootstrap: AccountBootstrapRuntime = account_bootstrap_dependency,
        aliases: AccountAliasRuntime = account_aliases_dependency,
    ) -> OwnerFinancialAccountWire:
        if not isinstance(runtime.database, Database):
            raise ProblemError(
                503, "financial_accounts_unavailable", "Financial Accounts unavailable"
            )
        patch_account(
            runtime.database, account_id, payload, datetime.now(ZoneInfo("Asia/Singapore")).date()
        )
        return _owner_financial_account(
            bootstrap.get(account_id), _aliases_by_account(aliases.list()).get(account_id, ())
        )

    if isinstance(runtime.database, Database):
        app.include_router(
            push_router(
                runtime.database, resolved_settings, owner_dependency, browser_mutation_dependency
            )
        )

    @app.post(
        "/api/v1/financial-accounts/{account_id}/aliases",
        tags=["owner"],
        status_code=status.HTTP_201_CREATED,
        response_model=OwnerAliasWire,
    )
    def create_owner_financial_account_alias(
        account_id: UUID,
        payload: OwnerAliasPayload,
        _identity: OwnerIdentity = browser_mutation_dependency,
        bootstrap: AccountBootstrapRuntime = account_bootstrap_dependency,
        aliases: AccountAliasRuntime = account_aliases_dependency,
    ) -> OwnerAliasWire:
        try:
            bootstrap.get(account_id)
            alias = aliases.add_apple_wallet_card_for_account(
                account_id, card_label=payload.card_label
            )
        except FinancialAccountSetupError as error:
            raise ProblemError(
                status.HTTP_404_NOT_FOUND,
                "financial_account_not_found",
                "Financial Account not found",
            ) from error
        except FinancialAccountAliasError as error:
            raise ProblemError(
                status.HTTP_400_BAD_REQUEST,
                "financial_account_alias_invalid",
                "Financial Account alias invalid",
            ) from error
        return _owner_alias(alias)

    @app.get("/api/v1/tokens", tags=["owner"], response_model=OwnerTokenPageWire)
    def list_owner_tokens(
        _identity: OwnerIdentity = owner_dependency,
        tokens: OwnerTokenRuntime = owner_tokens_dependency,
    ) -> OwnerTokenPageWire:
        return OwnerTokenPageWire(items=[_owner_token(token) for token in tokens.list_active()])

    @app.post(
        "/api/v1/tokens",
        tags=["owner"],
        status_code=status.HTTP_201_CREATED,
        response_model=OwnerIssuedTokenWire,
    )
    def issue_owner_token(
        payload: OwnerTokenIssuePayload,
        _identity: OwnerIdentity = browser_mutation_dependency,
        tokens: OwnerTokenRuntime = owner_tokens_dependency,
    ) -> OwnerIssuedTokenWire:
        try:
            issued = tokens.issue(
                name=payload.name,
                actor_kind=AuditActorKind(payload.kind),
                scopes=frozenset(payload.scopes),
            )
        except ValueError as error:
            raise ProblemError(
                status.HTTP_400_BAD_REQUEST,
                "token_request_invalid",
                "Token request invalid",
            ) from error
        return _owner_issued_token(issued)

    @app.post(
        "/api/v1/tokens/{token_id}/rotate",
        tags=["owner"],
        response_model=OwnerIssuedTokenWire,
    )
    def rotate_owner_token(
        token_id: UUID,
        _identity: OwnerIdentity = browser_mutation_dependency,
        tokens: OwnerTokenRuntime = owner_tokens_dependency,
    ) -> OwnerIssuedTokenWire:
        try:
            issued = tokens.rotate(token_id)
        except TokenRotationError as error:
            raise ProblemError(
                status.HTTP_404_NOT_FOUND,
                "token_not_found",
                "Token not found",
            ) from error
        return _owner_issued_token(issued)

    @app.post(
        "/api/v1/tokens/{token_id}/revoke",
        tags=["owner"],
        response_model=OwnerRevokedTokenWire,
    )
    def revoke_owner_token(
        token_id: UUID,
        _identity: OwnerIdentity = browser_mutation_dependency,
        tokens: OwnerTokenRuntime = owner_tokens_dependency,
    ) -> OwnerRevokedTokenWire:
        if not tokens.revoke(token_id):
            raise ProblemError(
                status.HTTP_404_NOT_FOUND,
                "token_not_found",
                "Token not found",
            )
        return OwnerRevokedTokenWire(id=token_id, revoked=True)

    @app.get("/api/v1/transactions", tags=["owner"], response_model=OwnerTransactionPageWire)
    def list_owner_transactions(
        cursor: str | None = None,
        limit: int = 50,
        financial_account_id: UUID | None = None,
        kind: TransactionKind | None = None,
        needs_review: bool | None = None,
        _identity: OwnerIdentity = owner_dependency,
        workspace: OwnerWorkspaceRuntime = owner_workspace_dependency,
    ) -> JSONResponse:
        try:
            page = workspace.list_transactions(
                cursor=cursor,
                limit=limit,
                financial_account_id=financial_account_id,
                kind=kind,
                needs_review=needs_review,
            )
        except OwnerWorkspaceError as error:
            raise _owner_workspace_problem(error) from error
        return _owner_response(
            {
                "items": [_owner_transaction(transaction) for transaction in page.items],
                "next_cursor": page.next_cursor,
            }
        )

    @app.get(
        "/api/v1/transactions/{transaction_id}",
        tags=["owner"],
        response_model=OwnerTransactionWire,
    )
    def get_owner_transaction(
        transaction_id: UUID,
        _identity: OwnerIdentity = owner_dependency,
        workspace: OwnerWorkspaceRuntime = owner_workspace_dependency,
    ) -> JSONResponse:
        try:
            transaction = workspace.get_transaction(transaction_id)
        except OwnerWorkspaceError as error:
            raise _owner_workspace_problem(error) from error
        return _owner_response(
            _owner_transaction(transaction),
            etag=_transaction_etag(transaction),
        )

    @app.put(
        "/api/v1/transactions/{transaction_id}/category",
        tags=["owner"],
        response_model=OwnerTransactionWire,
    )
    def categorize_owner_transaction(
        request: Request,
        transaction_id: UUID,
        payload: OwnerCategorizePayload,
        identity: OwnerIdentity = browser_mutation_dependency,
        actions: OwnerTransactionActionsRuntime = owner_transaction_actions_dependency,
        actors: OwnerActorRuntime = owner_actors_dependency,
        workspace: OwnerWorkspaceRuntime = owner_workspace_dependency,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> JSONResponse:
        expected_version = _expected_version(if_match, transaction_id)
        smoke = _smoke_marker(request)
        try:
            with phase("actor"):
                actor_id = actors.resolve(identity)
            with phase("write"):
                actions.categorize(
                    OwnerCategorizationCommand(
                        transaction_id=transaction_id,
                        expected_version=expected_version,
                        category_id=payload.category_id,
                        actor_id=actor_id,
                        memory_refresh=MemoryRefresh.DEFER,
                        smoke=smoke,
                    )
                )
            with phase("read"):
                transaction = workspace.get_transaction(transaction_id)
        except OwnerTransactionActionError as error:
            raise _owner_transaction_action_problem(error) from error
        except FinancialHistoryError as error:
            if str(error) != "Transaction was not found":
                raise
            raise _missing_categorize_target(workspace, transaction_id) from error
        except OwnerWorkspaceError as error:
            raise _owner_workspace_problem(error) from error
        with phase("serialize"):
            return _owner_response(
                _owner_transaction(transaction),
                etag=_transaction_etag(transaction),
            )

    @app.get("/api/v1/recurrings", tags=["recurrings"], response_model=RecurringSeriesPageWire)
    def list_recurrings(
        series_status: str | None = Query(default=None, alias="status"),
        _identity: OwnerIdentity = owner_dependency,
        catalog: RecurringCatalogRuntime = recurrings_dependency,
    ) -> RecurringSeriesPageWire:
        try:
            items = catalog.list_series(status=series_status)
        except RecurringError as error:
            raise _recurring_problem(error) from error
        return RecurringSeriesPageWire(items=[_recurring_series(item) for item in items])

    @app.get(
        "/api/v1/recurrings/proposed",
        tags=["recurrings"],
        response_model=RecurringSeriesPageWire,
    )
    def list_proposed_recurrings(
        _identity: OwnerIdentity = owner_dependency,
        catalog: RecurringCatalogRuntime = recurrings_dependency,
    ) -> RecurringSeriesPageWire:
        items = catalog.list_series(status="proposed")
        return RecurringSeriesPageWire(items=[_recurring_series(item) for item in items])

    @app.get(
        "/api/v1/recurrings/summary",
        tags=["recurrings"],
        response_model=RecurringSummaryWire,
    )
    def recurring_summary(
        limit: int = Query(default=5, ge=1, le=50),
        as_of: date | None = None,
        _identity: OwnerIdentity = owner_dependency,
        catalog: RecurringCatalogRuntime = recurrings_dependency,
    ) -> RecurringSummaryWire:
        try:
            summary = catalog.summary(limit=limit, as_of=as_of)
        except RecurringError as error:
            raise _recurring_problem(error) from error
        return _recurring_summary(summary)

    @app.post(
        "/api/v1/recurrings",
        tags=["recurrings"],
        status_code=status.HTTP_201_CREATED,
        response_model=RecurringSeriesWire,
    )
    def create_recurring(
        payload: RecurringCreatePayload,
        _identity: OwnerIdentity = browser_mutation_dependency,
        catalog: RecurringCatalogRuntime = recurrings_dependency,
    ) -> RecurringSeriesWire:
        try:
            created = catalog.create_series(
                RecurringCreate(
                    counterparty=payload.counterparty,
                    amount=Decimal(payload.amount),
                    currency=payload.currency,
                    cadence=payload.cadence,
                    next_expected_date=payload.next_expected_date,
                    amount_min=_optional_decimal(payload.amount_min),
                    amount_max=_optional_decimal(payload.amount_max),
                    interval_days=payload.interval_days,
                    category_id=payload.category_id,
                    primary_account_id=payload.primary_account_id,
                    notes=payload.notes,
                )
            )
        except RecurringError as error:
            raise _recurring_problem(error) from error
        return _recurring_series(created)

    @app.patch(
        "/api/v1/recurrings/{series_id}",
        tags=["recurrings"],
        response_model=RecurringSeriesWire,
    )
    def update_recurring(
        series_id: UUID,
        payload: RecurringPatchPayload,
        _identity: OwnerIdentity = browser_mutation_dependency,
        catalog: RecurringCatalogRuntime = recurrings_dependency,
    ) -> RecurringSeriesWire:
        try:
            updated = catalog.update_series(series_id, _recurring_update(payload))
        except RecurringError as error:
            raise _recurring_problem(error) from error
        return _recurring_series(updated)

    @app.post(
        "/api/v1/recurrings/{series_id}/dismiss",
        tags=["recurrings"],
        response_model=RecurringSeriesWire,
    )
    def dismiss_recurring(
        series_id: UUID,
        _identity: OwnerIdentity = browser_mutation_dependency,
        catalog: RecurringCatalogRuntime = recurrings_dependency,
    ) -> RecurringSeriesWire:
        try:
            dismissed = catalog.dismiss_series(series_id)
        except RecurringError as error:
            raise _recurring_problem(error) from error
        return _recurring_series(dismissed)

    @app.post(
        "/api/v1/recurrings/{series_id}/match",
        tags=["recurrings"],
        response_model=RecurringSeriesWire,
    )
    def match_recurring(
        series_id: UUID,
        payload: RecurringMatchPayload,
        _identity: OwnerIdentity = browser_mutation_dependency,
        catalog: RecurringCatalogRuntime = recurrings_dependency,
    ) -> RecurringSeriesWire:
        try:
            matched = catalog.match_series(series_id, payload.transaction_id)
        except RecurringError as error:
            raise _recurring_problem(error) from error
        return _recurring_series(matched)

    @app.get("/api/v1/reviews", tags=["owner"], response_model=OwnerReviewPageWire)
    def list_owner_reviews(
        request: Request,
        cursor: str | None = None,
        limit: int = 50,
        review_status: PendingReviewStatus = PendingReviewStatus.PENDING,
        _identity: OwnerIdentity = owner_dependency,
        workspace: OwnerWorkspaceRuntime = owner_workspace_dependency,
    ) -> JSONResponse:
        try:
            page = workspace.list_reviews(
                cursor=cursor,
                limit=limit,
                review_status=review_status,
            )
        except OwnerWorkspaceError as error:
            raise _owner_workspace_problem(error) from error
        return _owner_response(
            {
                "items": [_owner_review(review, request) for review in page.items],
                "next_cursor": page.next_cursor,
            }
        )

    @app.get("/api/v1/reviews/merchant-groups", tags=["owner"])
    def list_merchant_groups(
        _identity: OwnerIdentity = owner_dependency,
        groups: MerchantReviewGroups = merchant_groups_dependency,
    ) -> JSONResponse:
        return _owner_response(_merchant_groups_body(groups.list_groups()))

    @app.post("/api/v1/reviews/merchant-groups/apply", tags=["owner"])
    def apply_merchant_group(
        payload: MerchantGroupApplyPayload,
        identity: OwnerIdentity = browser_mutation_dependency,
        groups: MerchantReviewGroups = merchant_groups_dependency,
        actors: OwnerActorRuntime = owner_actors_dependency,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> JSONResponse:
        if if_match is None:
            raise ProblemError(
                status.HTTP_428_PRECONDITION_REQUIRED,
                "merchant_group_etag_required",
                "Merchant group ETag required",
            )
        try:
            applied = groups.apply(
                normalized_key=payload.normalized_key,
                category_id=payload.category_id,
                exclude_transaction_ids=tuple(payload.exclude_transaction_ids),
                actor_id=actors.resolve(identity),
                if_match=if_match,
                remember=payload.remember,
            )
        except ReviewGroupError as error:
            raise _review_group_problem(error) from error
        return _owner_response(_applied_group_body(applied), etag=applied.undo_etag)

    @app.post("/api/v1/reviews/merchant-groups/undo", tags=["owner"])
    def undo_merchant_group(
        payload: MerchantGroupUndoPayload,
        identity: OwnerIdentity = browser_mutation_dependency,
        groups: MerchantReviewGroups = merchant_groups_dependency,
        actors: OwnerActorRuntime = owner_actors_dependency,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> JSONResponse:
        if if_match is None:
            raise ProblemError(
                status.HTTP_428_PRECONDITION_REQUIRED,
                "merchant_group_etag_required",
                "Merchant group ETag required",
            )
        try:
            undone = groups.undo(
                normalized_key=payload.normalized_key,
                category_id=payload.category_id,
                transactions=tuple(
                    (item.transaction_id, item.version) for item in payload.transactions
                ),
                excluded_transaction_ids=tuple(payload.excluded_transaction_ids),
                actor_id=actors.resolve(identity),
                if_match=if_match,
            )
        except ReviewGroupError as error:
            raise _review_group_problem(error) from error
        return _owner_response(_undone_group_body(undone))

    @app.post("/api/v1/merchant-memory/forget", tags=["owner"])
    def forget_merchant_memory(
        payload: MerchantMemoryForgetPayload,
        _identity: OwnerIdentity = browser_mutation_dependency,
        groups: MerchantReviewGroups = merchant_groups_dependency,
    ) -> JSONResponse:
        removed = groups.forget_rule(payload.normalized_key)
        return _owner_response({"removed": removed})

    @app.get("/api/v1/merchant-memory", tags=["owner"])
    def list_merchant_memory(
        _identity: OwnerIdentity = owner_dependency,
        groups: MerchantReviewGroups = merchant_groups_dependency,
    ) -> JSONResponse:
        return _owner_response(
            {
                "items": [_memory_rule_body(rule) for rule in groups.list_rules()],
            }
        )

    @app.get("/api/v1/reviews/{review_id}", tags=["owner"], response_model=OwnerReviewWire)
    def get_owner_review(
        request: Request,
        review_id: UUID,
        _identity: OwnerIdentity = owner_dependency,
        workspace: OwnerWorkspaceRuntime = owner_workspace_dependency,
    ) -> JSONResponse:
        try:
            review = workspace.get_review(review_id)
        except OwnerWorkspaceError as error:
            raise _owner_workspace_problem(error) from error
        return _owner_response(_owner_review(review, request), etag=_review_etag(review))

    @app.post(
        "/api/v1/reviews/{review_id}/decisions",
        tags=["owner"],
        response_model=OwnerReviewWire,
    )
    def decide_owner_review(
        request: Request,
        review_id: UUID,
        payload: OwnerReviewDecisionPayload,
        identity: OwnerIdentity = browser_mutation_dependency,
        actions: ReviewActionsRuntime = review_actions_dependency,
        actors: OwnerActorRuntime = owner_actors_dependency,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> JSONResponse:
        expected_version = _expected_review_version(if_match, review_id)
        try:
            review = actions.decide(
                ReviewDecision(
                    review_id=review_id,
                    expected_version=expected_version,
                    choice=payload.choice,
                    actor_id=actors.resolve(identity),
                    category_id=payload.category_id,
                )
            )
        except (ReviewActionError, ReviewError) as error:
            raise _review_action_problem(error) from error
        return _owner_response(_owner_review(review, request), etag=_review_etag(review))

    @app.get("/api/v1/agent/transactions", tags=["agent"], response_model=AgentTransactionPageWire)
    def list_agent_transactions(
        facade: AgentFacadeRuntime = agent_dependency,
        _principal: TokenPrincipal = agent_reader_dependency,
        cursor: str | None = None,
        limit: int = 50,
    ) -> JSONResponse:
        try:
            page = facade.list_transactions(cursor=cursor, limit=limit)
        except AgentFacadeError as error:
            raise _agent_problem(error) from error
        return _agent_response(
            {"items": [item.to_wire() for item in page.items], "next_cursor": page.next_cursor}
        )

    @app.get(
        "/api/v1/agent/transactions/{transaction_id}",
        tags=["agent"],
        response_model=AgentTransactionWire,
    )
    def get_agent_transaction(
        transaction_id: UUID,
        facade: AgentFacadeRuntime = agent_dependency,
        _principal: TokenPrincipal = agent_reader_dependency,
    ) -> JSONResponse:
        try:
            transaction = facade.get_transaction(transaction_id)
        except AgentFacadeError as error:
            raise _agent_problem(error) from error
        return _agent_response(transaction.to_wire(), etag=_transaction_etag(transaction))

    @app.get("/api/v1/agent/categories", tags=["agent"], response_model=AgentCategoryPageWire)
    def list_agent_categories(
        facade: AgentFacadeRuntime = agent_dependency,
        _principal: TokenPrincipal = agent_reader_dependency,
    ) -> JSONResponse:
        return _agent_response(
            {"items": [category.to_wire() for category in facade.list_categories()]}
        )

    @app.get("/api/v1/agent/reviews", tags=["agent"], response_model=AgentReviewPageWire)
    def list_agent_reviews(
        facade: AgentFacadeRuntime = agent_dependency,
        _principal: TokenPrincipal = agent_reader_dependency,
    ) -> JSONResponse:
        return _agent_response({"items": [review.to_wire() for review in facade.list_reviews()]})

    @app.post(
        "/api/v1/agent/transactions/{transaction_id}/category",
        tags=["agent"],
        response_model=AgentTransactionWire,
    )
    def categorize_agent_transaction(
        transaction_id: UUID,
        payload: CategorizePayload,
        facade: AgentFacadeRuntime = agent_dependency,
        principal: TokenPrincipal = agent_categorizer_dependency,
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> JSONResponse:
        key = _required_idempotency_key(idempotency_key)
        expected_version = _expected_version(if_match, transaction_id)
        try:
            result = facade.categorize(
                CategorizationCommand(
                    transaction_id=transaction_id,
                    expected_version=expected_version,
                    category_id=payload.category_id,
                    actor_id=principal.actor_id,
                ),
                principal=f"token:{principal.token_id}",
                idempotency_key=key,
            )
        except AgentFacadeError as error:
            raise _agent_problem(error) from error
        return _agent_response(
            result.body,
            etag=_transaction_etag_wire(result.body),
            replayed=result.replayed,
        )

    @app.post(
        "/api/v1/agent/transactions/{transaction_id}/proposals",
        tags=["agent"],
        response_model=AgentProposalWire,
    )
    def propose_agent_change(
        transaction_id: UUID,
        payload: ProposalPayload,
        facade: AgentFacadeRuntime = agent_dependency,
        principal: TokenPrincipal = agent_proposer_dependency,
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> JSONResponse:
        key = _required_idempotency_key(idempotency_key)
        expected_version = _expected_version(if_match, transaction_id)
        try:
            result = facade.propose(
                ProposalCommand(
                    transaction_id=transaction_id,
                    expected_version=expected_version,
                    proposal_type=payload.proposal_type,
                    summary=payload.summary,
                    actor_id=principal.actor_id,
                ),
                principal=f"token:{principal.token_id}",
                idempotency_key=key,
            )
        except AgentFacadeError as error:
            raise _agent_problem(error) from error
        return _agent_response(result.body, status_code=202, replayed=result.replayed)

    if runtime.settings.web_root is not None:
        index = runtime.settings.web_root / "index.html"
        if not runtime.settings.web_root.is_dir() or not index.is_file():
            raise ValueError("web root must contain index.html")
        app.mount("/", SpaStaticFiles(directory=runtime.settings.web_root, html=True), name="web")

    # Outermost so API JSON is gzipped too; static responses that already carry a
    # build-time Content-Encoding (brotli or gzip) pass through untouched.
    # Credential-bearing routes are never compressed (BREACH).
    app.add_middleware(
        SecretSafeGZipMiddleware,
        minimum_size=500,
        excluded_prefixes=UNCOMPRESSED_CREDENTIAL_PREFIXES,
    )
    app.add_middleware(EnsureAcceptEncodingVary)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(RequestTimingMiddleware)

    @app.middleware("http")
    async def platform_owner_gate(request: Request, call_next: Any) -> Response:
        """Stopgap: only the configured owner platform identity may use data routes.

        Mirrors owner()'s credential precedence: Authorization, then the
        bzb_token_session cookie, then __Host-bill_session. Invalid credentials
        pass through so the route answers 401 as before. Tailscale header auth
        and owner-created API tokens (platform_user_id is None) are untouched.
        """
        if platform_owner_gate_applies(request.url.path):
            platform_email: str | None = None
            is_platform = False
            client_ip = request.client.host if request.client is not None else ""
            try:
                if "authorization" in request.headers or "bzb_token_session" in request.cookies:
                    if runtime.api_tokens is not None:
                        if "authorization" in request.headers:
                            scheme, _, plaintext = request.headers["authorization"].partition(" ")
                            principal = (
                                runtime.api_tokens.authenticate(plaintext, client_ip)
                                if scheme.casefold() == "bearer" and plaintext.startswith("bzp_v1_")
                                else None
                            )
                        else:
                            principal = runtime.api_tokens.authenticate_session(
                                request.cookies["bzb_token_session"], client_ip
                            )
                        if principal is not None and principal.platform_user_id is not None:
                            is_platform = True
                            platform_email = principal.owner_login
                elif BILL_SESSION_COOKIE in request.cookies and runtime.bill_sessions is not None:
                    session_rec = runtime.bill_sessions.authenticate(
                        request.cookies[BILL_SESSION_COOKIE]
                    )
                    is_platform = True
                    platform_email = session_rec.email
            except (ApiTokenAuthenticationError, BillSessionAuthenticationError):
                is_platform = False
            if is_platform and not is_platform_owner_email(
                platform_email, runtime.settings.platform_owner_email
            ):
                return JSONResponse(
                    status_code=403,
                    content=Problem(
                        type="https://billzebub.local/problems/platform_owner_required",
                        title="Bill data is restricted to the owner",
                        status=403,
                        detail="platform_owner_required",
                    ).model_dump(exclude_none=True),
                    media_type="application/problem+json",
                    headers={"Cache-Control": "no-store"},
                )
        response = cast(Response, await call_next(request))
        slid = getattr(request.state, "bill_session_cookie", None)
        if slid and not any(
            value.lower().startswith(BILL_SESSION_COOKIE.lower() + "=")
            for value in response.headers.getlist("set-cookie")
        ):
            set_bill_session_cookie(response, slid)
        return response

    return app


def _optional_decimal(value: str | None) -> Decimal | None:
    if value is None:
        return None
    return Decimal(value)


def _recurring_update(payload: RecurringPatchPayload) -> RecurringUpdate:
    fields = frozenset(payload.model_fields_set)
    return RecurringUpdate(
        set_fields=fields,
        counterparty=payload.counterparty,
        amount=_optional_decimal(payload.amount) if "amount" in fields else None,
        currency=payload.currency,
        cadence=payload.cadence,
        interval_days=payload.interval_days,
        next_expected_date=payload.next_expected_date,
        category_id=payload.category_id,
        primary_account_id=payload.primary_account_id,
        notes=payload.notes,
        status=payload.status,
        amount_min=_optional_decimal(payload.amount_min) if "amount_min" in fields else None,
        amount_max=_optional_decimal(payload.amount_max) if "amount_max" in fields else None,
    )


def _money_wire(money: Any) -> MoneyWire:
    wire = money.to_wire()
    return MoneyWire(amount=wire["amount"], currency=wire["currency"])


def _recurring_series(series: RecurringSeriesRecord) -> RecurringSeriesWire:
    confidence = None if series.confidence is None else format(series.confidence, "f")
    return RecurringSeriesWire(
        id=series.id,
        counterparty=series.counterparty,
        amount=_money_wire(series.amount),
        amount_min=None if series.amount_min is None else _money_wire(series.amount_min),
        amount_max=None if series.amount_max is None else _money_wire(series.amount_max),
        cadence=cast(Literal["weekly", "monthly", "yearly", "custom_days"], series.cadence),
        interval_days=series.interval_days,
        next_expected_date=series.next_expected_date,
        category_id=series.category_id,
        primary_account_id=series.primary_account_id,
        status=cast(
            Literal["proposed", "active", "paused", "ended", "dismissed"],
            series.status,
        ),
        source=cast(Literal["detected", "manual"], series.source),
        confidence=confidence,
        last_matched_tx_id=series.last_matched_tx_id,
        last_amount=_money_wire(series.last_amount),
        linked_count=series.linked_count,
        missed=series.missed,
        notes=series.notes,
        cluster_key=series.cluster_key,
    )


def _recurring_summary(summary: RecurringSummary) -> RecurringSummaryWire:
    return RecurringSummaryWire(
        month=summary.month,
        total=_money_wire(summary.total),
        upcoming=[_recurring_series(item) for item in summary.upcoming],
    )


def _recurring_problem(error: RecurringError) -> ProblemError:
    if isinstance(error, RecurringNotFoundError):
        return ProblemError(
            status.HTTP_404_NOT_FOUND,
            "recurring_not_found",
            "Recurring series not found",
        )
    if isinstance(error, RecurringConflictError):
        return ProblemError(
            status.HTTP_409_CONFLICT,
            "recurring_conflict",
            "Recurring series conflict",
        )
    return ProblemError(
        status.HTTP_400_BAD_REQUEST,
        "recurring_request_invalid",
        "Recurring request invalid",
    )


def _owner_transaction(transaction: Any) -> dict[str, Any]:
    return {
        "id": str(transaction.id),
        "version": transaction.version,
        "financial_account": {
            "id": str(transaction.financial_account_id),
            "name": transaction.financial_account_name,
        },
        "counterparty": transaction.counterparty,
        "posted_amount": transaction.posted_amount.to_wire(),
        "authorized_amount": (
            transaction.authorized_amount.to_wire()
            if transaction.authorized_amount is not None
            else None
        ),
        "effective_date": transaction.effective_date,
        "kind": transaction.kind.value,
        "category_splits": [
            {
                "id": str(split.category_id),
                "name": split.category_name,
                "amount": split.amount.to_wire(),
            }
            for split in transaction.category_splits
        ],
        "reviews": [
            {
                "id": str(review.id),
                "condition_code": review.condition_code,
                "severity": review.severity.value,
                "version": review.version,
                "allowed_decisions": list(review.allowed_decisions),
            }
            for review in transaction.reviews
        ],
    }


def _owner_review(review: Any, request: Request) -> dict[str, Any]:
    return {
        "id": str(review.id),
        "subject_type": review.subject_type,
        "subject_id": str(review.subject_id),
        "condition_code": review.condition_code,
        "severity": review.severity.value,
        "status": review.status.value,
        "version": review.version,
        "allowed_decisions": list(review.allowed_decisions),
        "context": _public_diagnostics(review.context, request),
        "created_at": review.created_at.isoformat(),
        "updated_at": review.updated_at.isoformat(),
    }


def _owner_category(category: CategoryRecord) -> OwnerCategoryWire:
    return OwnerCategoryWire(
        id=category.id,
        name=category.name,
        parent_id=category.parent_id,
        active=category.active,
        description=category.description,
        version=category.version,
    )


def _merchant_groups_body(groups: tuple[Any, ...]) -> dict[str, Any]:
    return {"items": [_merchant_group_body(group) for group in groups]}


def _merchant_group_body(group: Any) -> dict[str, Any]:
    return {
        "normalized_key": group.normalized_key,
        "label": group.label,
        "count": group.count,
        "etag": group.etag,
        "transactions": [
            {
                "transaction_id": str(member.transaction_id),
                "review_id": str(member.review_id),
                "version": member.version,
                "counterparty": member.counterparty,
                "amount": member.amount,
                "currency": member.currency,
                "effective_date": member.effective_date,
                "kind": member.kind,
            }
            for member in group.members
        ],
    }


def _applied_group_body(applied: Any) -> dict[str, Any]:
    return {
        "normalized_key": applied.normalized_key,
        "label": applied.label,
        "category_id": str(applied.category_id),
        "applied": [
            {"transaction_id": str(transaction_id), "version": version}
            for transaction_id, version in applied.applied
        ],
        "excluded_transaction_ids": [
            str(transaction_id) for transaction_id in applied.excluded_transaction_ids
        ],
        "memory": None if applied.memory is None else _memory_rule_body(applied.memory),
        "undo_etag": applied.undo_etag,
    }


def _undone_group_body(undone: Any) -> dict[str, Any]:
    return {
        "normalized_key": undone.normalized_key,
        "restored_transaction_ids": [
            str(transaction_id) for transaction_id in undone.restored_transaction_ids
        ],
        "memory": None if undone.memory is None else _memory_rule_body(undone.memory),
    }


def _memory_rule_body(rule: Any) -> dict[str, Any]:
    return {
        "normalized_key": rule.normalized_key,
        "category_id": str(rule.category_id),
        "category_name": rule.category_name,
        "source": rule.source,
    }


def _review_group_problem(error: ReviewGroupError) -> ProblemError:
    if error.code == "stale":
        return ProblemError(status.HTTP_412_PRECONDITION_FAILED, "merchant_group_stale", str(error))
    if error.code == "missing":
        return ProblemError(status.HTTP_404_NOT_FOUND, "merchant_group_not_found", str(error))
    return ProblemError(status.HTTP_400_BAD_REQUEST, "merchant_group_invalid", str(error))


def _category_spend(report: CategorySpendReport) -> CategorySpendWire:
    return CategorySpendWire(
        month=report.month,
        items=[
            CategorySpendGroupWire(
                id=item.id,
                name=item.name,
                parent_id=item.parent_id,
                direct=MoneyWire(**item.direct.to_wire()),
                total=MoneyWire(**item.total.to_wire()),
                children=[
                    CategorySpendChildWire(
                        id=child.id,
                        name=child.name,
                        parent_id=child.parent_id if child.parent_id is not None else item.id,
                        direct=MoneyWire(**child.direct.to_wire()),
                        total=MoneyWire(**child.total.to_wire()),
                    )
                    for child in item.children
                ],
            )
            for item in report.items
        ],
    )


def _stamp_category(response: Response, category: CategoryRecord) -> None:
    response.headers["ETag"] = _category_etag(category)
    response.headers["Cache-Control"] = "no-store"


def _category_problem(error: CategoryError) -> ProblemError:
    message = str(error)
    if message == "Category was not found":
        return ProblemError(
            status.HTTP_404_NOT_FOUND,
            "category_not_found",
            "Category not found",
        )
    if "stale" in message:
        return ProblemError(
            status.HTTP_412_PRECONDITION_FAILED,
            "resource_version_stale",
            "Resource version is stale",
        )
    if "in use" in message or "subcategories" in message:
        return ProblemError(
            status.HTTP_409_CONFLICT,
            "category_in_use",
            "Category is in use",
        )
    return ProblemError(
        status.HTTP_400_BAD_REQUEST,
        "category_request_invalid",
        "Category request invalid",
    )


def _category_etag(category: CategoryRecord) -> str:
    return f'"category:{category.id}:v{category.version}"'


def _expected_category_version(if_match: str | None, category_id: UUID) -> int:
    if if_match is None:
        raise ProblemError(
            status.HTTP_428_PRECONDITION_REQUIRED,
            "resource_version_required",
            "Resource version required",
        )
    expected_prefix = f'"category:{category_id}:v'
    if not if_match.startswith(expected_prefix) or not if_match.endswith('"'):
        raise ProblemError(
            status.HTTP_412_PRECONDITION_FAILED,
            "resource_version_stale",
            "Resource version is stale",
        )
    try:
        version = int(if_match.removeprefix(expected_prefix).removesuffix('"'))
    except ValueError as error:
        raise ProblemError(
            status.HTTP_412_PRECONDITION_FAILED,
            "resource_version_stale",
            "Resource version is stale",
        ) from error
    if version <= 0:
        raise ProblemError(
            status.HTTP_412_PRECONDITION_FAILED,
            "resource_version_stale",
            "Resource version is stale",
        )
    return version


def _statement_coverage(report: StatementCoverageReport) -> StatementCoverageWire:
    return StatementCoverageWire(
        as_of=report.as_of,
        timezone=report.timezone,
        window_months=report.window_months,
        accounts=[
            StatementCoverageAccountWire(
                id=account.financial_account_id,
                display_name=account.display_name,
                slug=account.slug,
                months=[
                    StatementCoverageMonthWire(
                        month=month.month.isoformat()[:7],
                        status=month.status.value,
                    )
                    for month in account.months
                ],
            )
            for account in report.accounts
        ],
    )


def _owner_alias(alias: FinancialAccountAliasRecord) -> OwnerAliasWire:
    return OwnerAliasWire(
        id=alias.id,
        alias_kind=alias.alias_kind,
        display_label=alias.display_label,
    )


def _aliases_by_account(
    aliases: tuple[FinancialAccountAliasRecord, ...],
) -> dict[UUID, tuple[FinancialAccountAliasRecord, ...]]:
    grouped: dict[UUID, list[FinancialAccountAliasRecord]] = {}
    for alias in aliases:
        grouped.setdefault(alias.financial_account_id, []).append(alias)
    return {account_id: tuple(items) for account_id, items in grouped.items()}


def _owner_financial_account(
    account: FinancialAccountRecord,
    aliases: tuple[FinancialAccountAliasRecord, ...],
) -> OwnerFinancialAccountWire:
    return OwnerFinancialAccountWire(
        id=account.id,
        slug=account.slug,
        display_name=account.display_name,
        institution=account.institution,
        kind=account.kind.value,
        default_currency=account.default_currency,
        statement_adapter_key=account.statement_adapter_key,
        active=account.active,
        password_configured=account.password_configured,
        inbox_ready=account.inbox_ready,
        aliases=[_owner_alias(alias) for alias in aliases],
        last4=account.last4,
        card_payment=account.card_payment,
    )


def _owner_token(token: TokenRecord) -> OwnerTokenWire:
    return OwnerTokenWire(
        id=token.id,
        name=token.name,
        prefix=token.prefix,
        scopes=list(token.scopes),
        created_at=token.created_at.isoformat(),
        last_used_at=None if token.last_used_at is None else token.last_used_at.isoformat(),
    )


def _owner_issued_token(issued: IssuedToken) -> OwnerIssuedTokenWire:
    return OwnerIssuedTokenWire(
        id=issued.id,
        name=issued.name,
        prefix=issued.prefix,
        scopes=sorted(scope.value for scope in issued.scopes),
        created_at=datetime.now(UTC).isoformat(),
        last_used_at=None,
        plaintext=issued.plaintext,
    )


def _owner_workspace_problem(error: OwnerWorkspaceError) -> ProblemError:
    if str(error) == "Transaction was not found":
        return ProblemError(
            status.HTTP_404_NOT_FOUND,
            "transaction_not_found",
            "Transaction not found",
        )
    if str(error) == "Pending Review was not found":
        return ProblemError(
            status.HTTP_404_NOT_FOUND,
            "review_not_found",
            "Pending Review not found",
        )
    return ProblemError(
        status.HTTP_400_BAD_REQUEST,
        "owner_workspace_request_invalid",
        "Owner workspace request invalid",
    )


def _missing_categorize_target(workspace: OwnerWorkspaceRuntime, target_id: UUID) -> ProblemError:
    """404 when nothing has this id; 409 when it is a provisional Claim, not a Transaction."""
    try:
        found = workspace.get_transaction(target_id)
    except OwnerWorkspaceError:
        found = None
    if found is not None:
        return ProblemError(
            status.HTTP_409_CONFLICT,
            "transaction_provisional",
            "Provisional Shortcut claim is not a Transaction yet",
        )
    return ProblemError(
        status.HTTP_404_NOT_FOUND,
        "transaction_not_found",
        "Transaction not found",
    )


def _owner_transaction_action_problem(error: OwnerTransactionActionError) -> ProblemError:
    if str(error) == "Transaction was not found":
        return ProblemError(
            status.HTTP_404_NOT_FOUND,
            "transaction_not_found",
            "Transaction not found",
        )
    if "stale" in str(error):
        return ProblemError(
            status.HTTP_412_PRECONDITION_FAILED,
            "resource_version_stale",
            "Resource version is stale",
        )
    return ProblemError(
        status.HTTP_400_BAD_REQUEST,
        "transaction_action_invalid",
        "Transaction action invalid",
    )


def _review_action_problem(error: ReviewActionError | ReviewError) -> ProblemError:
    if isinstance(error, ReviewConfigurationRequiredError):
        title = (
            "PayLah Financial Account configuration required"
            if error.problem_code == "paylah_account_configuration_required"
            else "Card alias configuration required"
        )
        return ProblemError(
            status.HTTP_409_CONFLICT,
            error.problem_code,
            title,
            extras={"next_step": error.next_step, "command": error.command},
        )
    if str(error) == "Pending Review was not found":
        return ProblemError(
            status.HTTP_404_NOT_FOUND,
            "review_not_found",
            "Pending Review not found",
        )
    if "stale" in str(error):
        return ProblemError(
            status.HTTP_412_PRECONDITION_FAILED,
            "resource_version_stale",
            "Resource version is stale",
        )
    return ProblemError(
        status.HTTP_400_BAD_REQUEST,
        "review_decision_invalid",
        "Review decision invalid",
    )


def _agent_problem(error: AgentFacadeError) -> ProblemError:
    if str(error) == "Transaction was not found":
        return ProblemError(
            status.HTTP_404_NOT_FOUND, "transaction_not_found", "Transaction not found"
        )
    if "stale" in str(error):
        return ProblemError(
            status.HTTP_412_PRECONDITION_FAILED,
            "resource_version_stale",
            "Resource version is stale",
        )
    if "idempotency key" in str(error):
        return ProblemError(
            status.HTTP_409_CONFLICT, "idempotency_key_conflict", "Idempotency key conflict"
        )
    return ProblemError(
        status.HTTP_400_BAD_REQUEST, "agent_request_invalid", "Agent request invalid"
    )


def _problem(code: str, title: str, status_code: int) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=Problem(
            type=f"https://billzebub.local/problems/{code}",
            title=title,
            status=status_code,
            detail=code,
        ).model_dump(exclude_none=True),
        media_type="application/problem+json",
    )


def _owner_response(
    body: dict[str, Any],
    *,
    etag: str | None = None,
) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    if etag is not None:
        headers["ETag"] = etag
    return JSONResponse(status_code=status.HTTP_200_OK, content=body, headers=headers)


def _agent_response(
    body: dict[str, Any],
    *,
    status_code: int = status.HTTP_200_OK,
    etag: str | None = None,
    replayed: bool = False,
) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    if etag is not None:
        headers["ETag"] = etag
    if replayed:
        headers["Idempotent-Replay"] = "true"
    return JSONResponse(status_code=status_code, content=body, headers=headers)


def _smoke_marker(request: Request) -> bool:
    """`X-Billzebub-Smoke: 1` from a bearer API token marks a no-change smoke categorize."""
    if request.headers.get("x-billzebub-smoke") != "1":
        return False
    principal = getattr(request.state, "api_token_principal", None)
    if principal is None or principal.via != "bearer":
        raise ProblemError(
            status.HTTP_403_FORBIDDEN,
            "smoke_marker_requires_bearer_token",
            "Smoke marker requires a bearer API token",
        )
    return True


def _transaction_etag(transaction: Any) -> str:
    return f'"transaction:{transaction.id}:v{transaction.version}"'


def _review_etag(review: Any) -> str:
    return f'"review:{review.id}:v{review.version}"'


def _expected_review_version(if_match: str | None, review_id: UUID) -> int:
    if if_match is None:
        raise ProblemError(
            status.HTTP_428_PRECONDITION_REQUIRED,
            "resource_version_required",
            "Resource version required",
        )
    expected_prefix = f'"review:{review_id}:v'
    if not if_match.startswith(expected_prefix) or not if_match.endswith('"'):
        raise ProblemError(
            status.HTTP_412_PRECONDITION_FAILED,
            "resource_version_stale",
            "Resource version is stale",
        )
    try:
        version = int(if_match.removeprefix(expected_prefix).removesuffix('"'))
    except ValueError as error:
        raise ProblemError(
            status.HTTP_412_PRECONDITION_FAILED,
            "resource_version_stale",
            "Resource version is stale",
        ) from error
    if version <= 0:
        raise ProblemError(
            status.HTTP_412_PRECONDITION_FAILED,
            "resource_version_stale",
            "Resource version is stale",
        )
    return version


def _transaction_etag_wire(body: dict[str, Any]) -> str:
    return f'"transaction:{body["id"]}:v{body["version"]}"'


def _expected_version(if_match: str | None, transaction_id: UUID) -> int:
    if if_match is None:
        raise ProblemError(
            status.HTTP_428_PRECONDITION_REQUIRED,
            "resource_version_required",
            "Resource version required",
        )
    expected_prefix = f'"transaction:{transaction_id}:v'
    if not if_match.startswith(expected_prefix) or not if_match.endswith('"'):
        raise ProblemError(
            status.HTTP_412_PRECONDITION_FAILED,
            "resource_version_stale",
            "Resource version is stale",
        )
    try:
        version = int(if_match.removeprefix(expected_prefix).removesuffix('"'))
    except ValueError as error:
        raise ProblemError(
            status.HTTP_412_PRECONDITION_FAILED,
            "resource_version_stale",
            "Resource version is stale",
        ) from error
    if version <= 0:
        raise ProblemError(
            status.HTTP_412_PRECONDITION_FAILED,
            "resource_version_stale",
            "Resource version is stale",
        )
    return version


def _required_idempotency_key(value: str | None) -> str:
    if value is None or not value.strip() or len(value) > 255:
        raise ProblemError(
            status.HTTP_400_BAD_REQUEST,
            "idempotency_key_required",
            "Idempotency key required",
        )
    return value.strip()


def _verify_writable_directory(path: Path) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(dir=path, prefix=".readiness-")
    try:
        os.write(descriptor, b"ready")
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
        Path(temporary_name).unlink(missing_ok=True)


def _without_credentials(value: Any) -> Any:
    """Dynamic human diagnostics must not expose password/secret properties either."""
    if isinstance(value, dict):
        return {
            key: _without_credentials(item)
            for key, item in value.items()
            if (key == "password_configured" and isinstance(item, bool))
            or ("password" not in key.casefold() and "secret" not in key.casefold())
        }
    if isinstance(value, list | tuple):
        return [_without_credentials(item) for item in value]
    return value


def _public_diagnostics(value: dict[str, Any], request: Request) -> dict[str, Any]:
    # Unstructured persisted context can contain raw statement descriptions or
    # future parser details. Do not expose it across the personal-token boundary.
    if getattr(request.state, "api_token_principal", None) is not None:
        return {}
    return _without_credentials(value)


def _public_import(record: ImportRecord, request: Request) -> ImportRecord:
    return replace(record, validation_report=_public_diagnostics(record.validation_report, request))
