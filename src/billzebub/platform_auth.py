"""Bill platform authentication: ES256 JWKS verification, single-use JTI, sessions, RP client."""

from __future__ import annotations

import hashlib
import math
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol, cast
from uuid import UUID

import httpx
import jwt
from fastapi import Response
from jwt.algorithms import ECAlgorithm
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import CursorResult
from uuid6 import uuid7

from billzebub.persistence.database import Database
from billzebub.persistence.models import (
    ApiToken,
    BillSession,
    BillSpentJti,
    Category,
    Extraction,
    FinancialAccount,
    FinancialTransaction,
    RecurringSeries,
)

BILL_SESSION_COOKIE = "__Host-bill_session"
IDLE_TTL = timedelta(days=30)
ABSOLUTE_TTL = timedelta(days=180)
STEP_UP_TTL = timedelta(minutes=5)
JWKS_CACHE_TTL_S = 300.0
JWKS_NEGATIVE_TTL_S = 60.0
JWT_LEEWAY_S = 30

BillAssertionPurpose = Literal["signin", "step_up", "device_token"]
BillInternalScope = Literal["export", "delete"]


class AssertionVerificationError(Exception):
    """JWT assertion failed signature, audience, purpose, expiry, or replay verification."""


class BillSessionAuthenticationError(Exception):
    """Browser session cookie is missing, expired, or revoked."""


class IdentityRpError(Exception):
    """Structured error propagated from the identity service relying-party API."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.retry_after = retry_after


@dataclass(frozen=True, slots=True)
class VerifiedAssertion:
    user_id: UUID
    email: str | None
    purpose: str | None
    scope: str | None
    jti: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class RpRequestCodeResult:
    status: str
    resend_in_s: int
    expires_in_s: int


@dataclass(frozen=True, slots=True)
class RpVerifyCodeResult:
    assertion: str
    expires_at: str
    user_id: str
    email: str
    display_name: str


@dataclass(frozen=True, slots=True)
class BillSessionRecord:
    id: UUID
    user_id: UUID
    email: str
    display_name: str
    created_at: datetime
    last_seen_at: datetime
    idle_expires_at: datetime
    absolute_expires_at: datetime
    step_up_until: datetime | None


class JwksProvider(Protocol):
    def get_key(self, kid: str) -> Any | None: ...


class StaticJwksProvider:
    """In-memory JWKS provider for tests."""

    def __init__(self, jwks: dict[str, Any]) -> None:
        self._keys: dict[str, Any] = {}
        for entry in jwks.get("keys", ()):
            kid = entry.get("kid")
            if isinstance(kid, str) and entry.get("kty") == "EC" and entry.get("crv") == "P-256":
                self._keys[kid] = ECAlgorithm.from_jwk(entry)

    def get_key(self, kid: str) -> Any | None:
        return self._keys.get(kid)


class HttpJwksProvider:
    """Fetches and caches ES256 public keys from the identity service JWKS endpoint."""

    def __init__(
        self,
        jwks_url: str,
        *,
        client: httpx.Client | None = None,
        cache_ttl_s: float = JWKS_CACHE_TTL_S,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._jwks_url = jwks_url
        self._client = client or httpx.Client(timeout=10.0)
        self._cache_ttl_s = cache_ttl_s
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._fetched_at: float = 0.0
        self._keys: dict[str, Any] = {}
        self._unknown_kids: dict[str, float] = {}

    def _refresh(self) -> None:
        try:
            response = self._client.get(self._jwks_url)
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise AssertionVerificationError("jwks unavailable") from error
        parsed: dict[str, Any] = {}
        for entry in payload.get("keys", ()):
            kid = entry.get("kid")
            if isinstance(kid, str) and entry.get("kty") == "EC" and entry.get("crv") == "P-256":
                parsed[kid] = ECAlgorithm.from_jwk(entry)
        self._keys = parsed
        self._fetched_at = self._monotonic()

    def get_key(self, kid: str) -> Any | None:
        with self._lock:
            now = self._monotonic()
            if not self._keys or (now - self._fetched_at) >= self._cache_ttl_s:
                self._refresh()
            key = self._keys.get(kid)
            if key is None:
                # One refresh on unknown kid to pick up key rotation, but a kid that
                # stayed unknown is negatively cached so bogus kids can't force fetches.
                now = self._monotonic()
                missed_at = self._unknown_kids.get(kid)
                if missed_at is not None and (now - missed_at) < JWKS_NEGATIVE_TTL_S:
                    return None
                self._refresh()
                key = self._keys.get(kid)
                if key is None:
                    if len(self._unknown_kids) > 1024:
                        self._unknown_kids.clear()
                    self._unknown_kids[kid] = self._monotonic()
                else:
                    self._unknown_kids.pop(kid, None)
            return key


class IdentityRpClient(Protocol):
    def request_code(
        self,
        *,
        email: str,
        purpose: BillAssertionPurpose,
        turnstile_token: str | None,
        client_ip: str | None,
    ) -> RpRequestCodeResult: ...

    def verify_code(
        self,
        *,
        email: str,
        code: str,
        purpose: BillAssertionPurpose,
        client_ip: str | None,
    ) -> RpVerifyCodeResult: ...


class HttpIdentityRpClient:
    """Server-to-server client for apps-platform's /internal/v1/rp/bill/* endpoints."""

    def __init__(
        self,
        base_url: str,
        client_secret: str,
        *,
        client: httpx.Client | None = None,
    ) -> None:
        self._client = client or httpx.Client(base_url=base_url, timeout=15.0)
        self._secret = client_secret

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._client.post(
                path,
                json=payload,
                headers={"X-Bill-Client-Secret": self._secret},
            )
        except httpx.HTTPError as error:
            raise IdentityRpError(
                503,
                "identity_unavailable",
                "Sign-in service is temporarily unavailable. Try again.",
            ) from error
        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.status_code >= 400:
            retry_raw = response.headers.get("retry-after")
            retry_after = int(retry_raw) if retry_raw and retry_raw.isdigit() else None
            code = str(body.get("error") or "identity_error")
            message = str(body.get("message") or "Sign-in request failed.")
            raise IdentityRpError(response.status_code, code, message, retry_after=retry_after)
        return body

    def request_code(
        self,
        *,
        email: str,
        purpose: BillAssertionPurpose,
        turnstile_token: str | None,
        client_ip: str | None,
    ) -> RpRequestCodeResult:
        payload: dict[str, Any] = {
            "purpose": purpose,
            "email": email,
            "client_ip": client_ip,
        }
        if turnstile_token is not None:
            payload["turnstile_token"] = turnstile_token
        body = self._post("/internal/v1/rp/bill/request-code", payload)
        return RpRequestCodeResult(
            status=str(body.get("status", "check_email")),
            resend_in_s=int(body.get("resend_in_s", 30)),
            expires_in_s=int(body.get("expires_in_s", 300)),
        )

    def verify_code(
        self,
        *,
        email: str,
        code: str,
        purpose: BillAssertionPurpose,
        client_ip: str | None,
    ) -> RpVerifyCodeResult:
        body = self._post(
            "/internal/v1/rp/bill/verify-code",
            {
                "purpose": purpose,
                "email": email,
                "code": code,
                "client_ip": client_ip,
            },
        )
        user = body.get("user") or {}
        return RpVerifyCodeResult(
            assertion=str(body["assertion"]),
            expires_at=str(body.get("expires_at", "")),
            user_id=str(user.get("id", "")),
            email=str(user.get("email", email)),
            display_name=str(user.get("display_name", email)),
        )


def _now() -> datetime:
    return datetime.now(UTC)


def _digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


class AssertionVerifier:
    """Verifies ES256 assertions from apps-platform and enforces single-use JTI."""

    def __init__(
        self,
        *,
        database: Database,
        jwks: JwksProvider,
        issuer: str,
        clock: Callable[[], datetime] = _now,
    ) -> None:
        self._database = database
        self._jwks = jwks
        self._issuer = issuer
        self._clock = clock

    def verify_bill_assertion(
        self,
        token: str,
        *,
        expected_purpose: BillAssertionPurpose,
    ) -> VerifiedAssertion:
        claims = self._decode(token, expected_audience="bill")
        purpose = claims.get("purpose")
        if purpose != expected_purpose:
            raise AssertionVerificationError("assertion purpose mismatch")
        return self._consume(claims, purpose_label=expected_purpose)

    def verify_internal_assertion(
        self,
        token: str,
        *,
        expected_scope: BillInternalScope,
        expected_user_id: UUID,
    ) -> VerifiedAssertion:
        claims = self._decode(token, expected_audience="bill-internal")
        scope = claims.get("scope")
        if scope != expected_scope:
            raise AssertionVerificationError("internal assertion scope mismatch")
        if claims.get("sub") != str(expected_user_id):
            raise AssertionVerificationError("internal assertion subject mismatch")
        return self._consume(claims, purpose_label=f"internal:{expected_scope}")

    def _decode(self, token: str, *, expected_audience: str) -> dict[str, Any]:
        if not token or token.count(".") != 2:
            raise AssertionVerificationError("malformed assertion")
        try:
            header = jwt.get_unverified_header(token)
        except jwt.InvalidTokenError as error:
            raise AssertionVerificationError("invalid header") from error
        if header.get("alg") != "ES256":
            raise AssertionVerificationError("unsupported algorithm")
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid:
            raise AssertionVerificationError("missing kid")
        key = self._jwks.get_key(kid)
        if key is None:
            raise AssertionVerificationError("unknown signing key")
        try:
            claims = jwt.decode(
                token,
                key,
                algorithms=["ES256"],
                audience=expected_audience,
                issuer=self._issuer,
                leeway=JWT_LEEWAY_S,
                options={
                    "require": ["iss", "sub", "aud", "exp", "nbf", "iat", "jti"],
                    "verify_signature": True,
                    "verify_exp": True,
                    "verify_nbf": True,
                    "verify_iat": True,
                    "verify_aud": True,
                    "verify_iss": True,
                },
            )
        except jwt.InvalidTokenError as error:
            raise AssertionVerificationError("invalid assertion") from error
        # Reject multi-audience tokens: aud must be an exact single string.
        if claims.get("aud") != expected_audience:
            raise AssertionVerificationError("audience must be single exact match")
        return dict(claims)

    def _consume(self, claims: dict[str, Any], *, purpose_label: str) -> VerifiedAssertion:
        try:
            user_id = UUID(str(claims["sub"]))
        except ValueError as error:
            raise AssertionVerificationError("invalid subject") from error
        jti = str(claims["jti"])
        if not jti or len(jti) > 64:
            raise AssertionVerificationError("invalid jti")
        exp_ts = claims["exp"]
        if not isinstance(exp_ts, int | float):
            raise AssertionVerificationError("invalid exp")
        expires_at = datetime.fromtimestamp(float(exp_ts), tz=UTC)
        now = self._clock()
        if expires_at + timedelta(seconds=JWT_LEEWAY_S) <= now:
            raise AssertionVerificationError("assertion expired")

        with self._database.transaction() as session:
            # Opportunistically prune already-expired JTIs so the table stays bounded.
            session.execute(delete(BillSpentJti).where(BillSpentJti.expires_at <= now))
            inserted = session.execute(
                insert(BillSpentJti)
                .values(
                    jti=jti,
                    purpose=purpose_label,
                    # Keep the jti until the token can no longer pass the leeway check,
                    # otherwise pruning would reopen replay between exp and exp + leeway.
                    expires_at=expires_at + timedelta(seconds=JWT_LEEWAY_S),
                    spent_at=now,
                )
                .on_conflict_do_nothing(index_elements=(BillSpentJti.jti,))
                .returning(BillSpentJti.jti)
            ).scalar_one_or_none()
            if inserted is None:
                raise AssertionVerificationError("assertion replay rejected")

        email = claims.get("email")
        purpose = claims.get("purpose")
        scope = claims.get("scope")
        return VerifiedAssertion(
            user_id=user_id,
            email=email if isinstance(email, str) else None,
            purpose=purpose if isinstance(purpose, str) else None,
            scope=scope if isinstance(scope, str) else None,
            jti=jti,
            expires_at=expires_at,
        )


class BillSessionManager:
    """Issues, validates, slides, and revokes Bill's own host-only browser sessions."""

    def __init__(
        self,
        database: Database,
        *,
        clock: Callable[[], datetime] = _now,
    ) -> None:
        self._database = database
        self._clock = clock

    def create(
        self,
        *,
        user_id: UUID,
        email: str,
        display_name: str,
        user_agent: str | None = None,
    ) -> tuple[str, BillSessionRecord]:
        now = self._clock()
        plaintext = secrets.token_urlsafe(32)
        session_id = uuid7()
        idle_expires_at = now + IDLE_TTL
        absolute_expires_at = now + ABSOLUTE_TTL
        clean_ua = (user_agent or "")[:512] or None
        clean_name = (display_name.strip() or email.strip())[:120]
        clean_email = email.strip().casefold()[:320]
        with self._database.transaction() as session:
            session.add(
                BillSession(
                    id=session_id,
                    user_id=user_id,
                    email=clean_email,
                    display_name=clean_name,
                    token_digest=_digest(plaintext),
                    created_at=now,
                    last_seen_at=now,
                    idle_expires_at=idle_expires_at,
                    absolute_expires_at=absolute_expires_at,
                    user_agent=clean_ua,
                )
            )
        return plaintext, BillSessionRecord(
            id=session_id,
            user_id=user_id,
            email=clean_email,
            display_name=clean_name,
            created_at=now,
            last_seen_at=now,
            idle_expires_at=idle_expires_at,
            absolute_expires_at=absolute_expires_at,
            step_up_until=None,
        )

    def authenticate(self, cookie_value: str) -> BillSessionRecord:
        if not cookie_value or len(cookie_value) > 256:
            raise BillSessionAuthenticationError("missing session cookie")
        now = self._clock()
        digest = _digest(cookie_value)
        with self._database.transaction() as session:
            row = session.scalar(select(BillSession).where(BillSession.token_digest == digest))
            if (
                row is None
                or row.revoked_at is not None
                or row.idle_expires_at <= now
                or row.absolute_expires_at <= now
            ):
                raise BillSessionAuthenticationError("invalid or expired session")
            new_idle = min(now + IDLE_TTL, row.absolute_expires_at)
            row.last_seen_at = now
            row.idle_expires_at = new_idle
            return BillSessionRecord(
                id=row.id,
                user_id=row.user_id,
                email=row.email,
                display_name=row.display_name,
                created_at=row.created_at,
                last_seen_at=now,
                idle_expires_at=new_idle,
                absolute_expires_at=row.absolute_expires_at,
                step_up_until=row.step_up_until,
            )

    def rotate(self, cookie_value: str) -> tuple[str, BillSessionRecord] | None:
        if not cookie_value or len(cookie_value) > 256:
            return None
        now = self._clock()
        plaintext = secrets.token_urlsafe(32)
        session_id = uuid7()
        with self._database.transaction() as session:
            row = session.scalar(
                select(BillSession)
                .where(BillSession.token_digest == _digest(cookie_value))
                .with_for_update()
            )
            if (
                row is None
                or row.revoked_at is not None
                or row.idle_expires_at <= now
                or row.absolute_expires_at <= now
            ):
                return None
            row.revoked_at = now
            idle = min(now + IDLE_TTL, row.absolute_expires_at)
            session.add(
                BillSession(
                    id=session_id,
                    user_id=row.user_id,
                    email=row.email,
                    display_name=row.display_name,
                    token_digest=_digest(plaintext),
                    created_at=row.created_at,
                    last_seen_at=now,
                    idle_expires_at=idle,
                    absolute_expires_at=row.absolute_expires_at,
                    user_agent=row.user_agent,
                )
            )
            record = BillSessionRecord(
                id=session_id,
                user_id=row.user_id,
                email=row.email,
                display_name=row.display_name,
                created_at=row.created_at,
                last_seen_at=now,
                idle_expires_at=idle,
                absolute_expires_at=row.absolute_expires_at,
                step_up_until=None,
            )
        return plaintext, record

    def mark_step_up(self, session_id: UUID) -> datetime:
        now = self._clock()
        with self._database.transaction() as session:
            row = session.get(BillSession, session_id)
            if row is None or row.revoked_at is not None:
                raise BillSessionAuthenticationError("session not active")
            until = min(now + STEP_UP_TTL, row.absolute_expires_at)
            row.step_up_until = until
            return until

    def revoke(self, cookie_value: str) -> None:
        if not cookie_value:
            return
        now = self._clock()
        with self._database.transaction() as session:
            session.execute(
                update(BillSession)
                .where(
                    BillSession.token_digest == _digest(cookie_value),
                    BillSession.revoked_at.is_(None),
                )
                .values(revoked_at=now)
            )

    def revoke_all_for_user(self, user_id: UUID) -> int:
        now = self._clock()
        with self._database.transaction() as session:
            result = session.execute(
                update(BillSession)
                .where(BillSession.user_id == user_id, BillSession.revoked_at.is_(None))
                .values(revoked_at=now)
            )
            return int(cast(CursorResult[Any], result).rowcount or 0)


def set_bill_session_cookie(response: Response, token: str) -> None:
    """Host-only __Host- session cookie: HttpOnly, Secure, SameSite=Lax, Path=/, no Domain."""
    response.set_cookie(
        key=BILL_SESSION_COOKIE,
        value=token,
        max_age=int(IDLE_TTL.total_seconds()),
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )


def clear_bill_session_cookie(response: Response) -> None:
    response.delete_cookie(
        key=BILL_SESSION_COOKIE,
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )


class AuthRateLimiter:
    """In-process sliding-window rate limiter for public auth and device-token endpoints."""

    def __init__(
        self,
        *,
        limit: int = 30,
        window_s: float = 600.0,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._limit = limit
        self._window_s = window_s
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def check(self, key: str) -> int:
        now = self._monotonic()
        cutoff = now - self._window_s
        with self._lock:
            bucket = self._hits.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self._limit:
                return max(1, math.ceil(self._window_s - (now - bucket[0])))
            bucket.append(now)
            return 0


class BillInternalAccountService:
    """User-scoped export and delete invoked by apps-platform with aud=bill-internal."""

    def __init__(self, database: Database, *, clock: Callable[[], datetime] = _now) -> None:
        self._database = database
        self._clock = clock

    def export_user(self, user_id: UUID) -> dict[str, Any]:
        with self._database.transaction() as session:
            sessions = session.scalars(
                select(BillSession)
                .where(BillSession.user_id == user_id)
                .order_by(BillSession.created_at)
            ).all()
            device_tokens = session.scalars(
                select(ApiToken)
                .where(ApiToken.platform_user_id == user_id)
                .order_by(ApiToken.created_at)
            ).all()
            accounts = session.scalars(
                select(FinancialAccount).order_by(FinancialAccount.created_at)
            ).all()
            categories = session.scalars(select(Category).order_by(Category.name)).all()
            transactions = session.scalars(
                select(FinancialTransaction).order_by(
                    FinancialTransaction.created_at, FinancialTransaction.id
                )
            ).all()
            imports = session.scalars(select(Extraction).order_by(Extraction.created_at)).all()
            recurrings = session.scalars(
                select(RecurringSeries).order_by(RecurringSeries.created_at)
            ).all()

            return {
                "user_id": str(user_id),
                "exported_at": self._clock().isoformat(),
                "sessions": [
                    {
                        "id": str(s.id),
                        "created_at": s.created_at.isoformat(),
                        "last_seen_at": s.last_seen_at.isoformat(),
                        "revoked": s.revoked_at is not None,
                    }
                    for s in sessions
                ],
                "device_tokens": [
                    {
                        "id": str(t.id),
                        "name": t.name,
                        "device_name": t.device_name,
                        "prefix": t.token_prefix,
                        "scopes": list(t.scopes),
                        "audience": t.audience,
                        "created_at": t.created_at.isoformat(),
                        "expires_at": t.expires_at.isoformat() if t.expires_at else None,
                        "revoked": t.revoked_at is not None,
                    }
                    for t in device_tokens
                ],
                "accounts": [
                    {
                        "id": str(a.id),
                        "display_name": a.display_name,
                        "kind": str(a.kind),
                    }
                    for a in accounts
                ],
                "categories": [
                    {
                        "id": str(c.id),
                        "name": c.name,
                        "active": bool(c.active),
                    }
                    for c in categories
                ],
                "transactions_count": len(transactions),
                "imports_count": len(imports),
                "recurrings_count": len(recurrings),
            }

    def delete_user(self, user_id: UUID) -> dict[str, Any]:
        with self._database.transaction() as session:
            sessions_deleted = cast(
                CursorResult[Any],
                session.execute(delete(BillSession).where(BillSession.user_id == user_id)),
            ).rowcount
            tokens_deleted = cast(
                CursorResult[Any],
                session.execute(delete(ApiToken).where(ApiToken.platform_user_id == user_id)),
            ).rowcount
        return {
            "status": "deleted",
            "user_id": str(user_id),
            "sessions_deleted": int(sessions_deleted or 0),
            "device_tokens_deleted": int(tokens_deleted or 0),
        }


def is_platform_owner_email(email: str | None, owner_email: str | None) -> bool:
    """Fail closed: an unconfigured owner email matches nobody."""
    if not owner_email:
        return False
    return bool(email) and (email or "").strip().casefold() == owner_email.strip().casefold()


def platform_owner_gate_applies(path: str) -> bool:
    """Data routes a non-owner platform identity must not reach.

    Exempt: bill's own auth/session/sign-out endpoints under /api/auth/ and the
    device-token self-management endpoints (already human-only). Everything else
    under /api/ is gated, so a new route is covered by default.
    """
    if not path.startswith("/api/"):
        return False
    if path.startswith("/api/auth/"):
        return False
    if path == "/api/v1/device-tokens" or path.startswith("/api/v1/device-tokens/"):
        return False
    return True
