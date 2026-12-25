"""Personal API credentials, distinct from the integration-token trust boundary."""

from __future__ import annotations

import hashlib
import hmac
import math
import re
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Literal
from uuid import UUID

from sqlalchemy import select, update
from uuid6 import uuid7

from billzebub.config import Settings
from billzebub.persistence.database import Database
from billzebub.persistence.models import ApiToken, ApiTokenSession
from billzebub.phase_timing import phase

# last_used_at is informational; rewriting it on every request costs a commit each time.
LAST_USED_WRITE_INTERVAL = timedelta(minutes=5)


class ApiTokenScope(StrEnum):
    READ = "read"
    WRITE = "write"
    INGEST_TRIGGER = "ingest-trigger"


def parse_scopes(value: str) -> frozenset[ApiTokenScope]:
    try:
        return frozenset(ApiTokenScope(part.strip()) for part in value.split(","))
    except ValueError:
        raise ValueError("scopes must be a nonempty list of read, write, ingest-trigger") from None


def allowed_owner(
    login: str,
    settings: Settings,
    *,
    platform_user_id: UUID | None = None,
    audience: str | None = None,
) -> bool:
    if platform_user_id is not None:
        return audience == "bill" and bool(login)
    # The Tailscale flag gates header auth only; owner-created tokens stay bound
    # to the configured owner logins regardless of it.
    if settings.trust_tailscale_headers:
        allowed: tuple[str, ...] = settings.tailscale_allowed_logins
    else:
        allowed = ((settings.development_identity or "").strip().casefold(),)
    return bool(login) and login in allowed


class ApiTokenAuthenticationError(Exception):
    """Authentication failed; no credential or failure detail is disclosed."""


@dataclass(frozen=True, slots=True)
class ApiTokenRecord:
    id: UUID
    prefix: str
    name: str
    owner_login: str
    scopes: tuple[str, ...]
    created_at: datetime
    expires_at: datetime | None
    last_used_at: datetime | None
    last_used_ip: str | None
    revoked_at: datetime | None
    device_name: str | None = None
    platform_user_id: UUID | None = None
    audience: str | None = None


@dataclass(frozen=True, slots=True)
class IssuedApiToken:
    id: UUID
    prefix: str
    name: str
    owner_login: str
    scopes: frozenset[ApiTokenScope]
    expires_at: datetime | None
    plaintext: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class ApiTokenPrincipal:
    token_id: UUID
    owner_login: str
    name: str
    scopes: frozenset[ApiTokenScope]
    via: Literal["bearer", "session"]
    device_name: str | None = None
    platform_user_id: UUID | None = None
    audience: str | None = None


def _now() -> datetime:
    return datetime.now(UTC)


def _digest(value: str) -> bytes:
    return hashlib.sha256(value.encode()).digest()


def _valid_token(token: ApiToken | None, now: datetime) -> ApiToken:
    if (
        token is None
        or token.revoked_at is not None
        or (token.expires_at is not None and token.expires_at <= now)
    ):
        raise ApiTokenAuthenticationError("invalid API credential")
    return token


class ApiTokenManager:
    def __init__(
        self,
        database: Database,
        clock: Callable[[], datetime] = _now,
        *,
        session_minutes: int = 30,
    ) -> None:
        if not 1 <= session_minutes <= 30:
            raise ValueError("session minutes must be between 1 and 30")
        self._database = database
        self._clock = clock
        self._session_minutes = session_minutes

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
    ) -> IssuedApiToken:
        owner_login = owner_login.strip().casefold()
        name = name.strip()
        if not owner_login or len(owner_login) > 320 or not name or len(name) > 120:
            raise ValueError("valid owner and name are required")
        scopes = parse_scopes(",".join(scopes))
        now = self._clock()
        if expires_at is not None and (expires_at.tzinfo is None or expires_at <= now):
            raise ValueError("expiry must be a future timezone-aware timestamp")
        token_id, prefix = uuid7(), secrets.token_hex(6)
        plaintext = f"bzp_v1_{prefix}_{secrets.token_urlsafe(32)}"
        with self._database.transaction() as session:
            session.add(
                ApiToken(
                    id=token_id,
                    owner_login=owner_login,
                    name=name,
                    scopes=sorted(scopes),
                    token_prefix=prefix,
                    token_digest=_digest(plaintext),
                    expires_at=expires_at,
                    created_at=now,
                    device_name=device_name.strip()[:120] if device_name else None,
                    platform_user_id=platform_user_id,
                    audience=audience,
                )
            )
        return IssuedApiToken(token_id, prefix, name, owner_login, scopes, expires_at, plaintext)

    def list(self, include_revoked: bool = False) -> tuple[ApiTokenRecord, ...]:
        with self._database.read() as session:
            query = select(ApiToken).order_by(ApiToken.created_at, ApiToken.id)
            if not include_revoked:
                query = query.where(ApiToken.revoked_at.is_(None))
            return tuple(
                ApiTokenRecord(
                    token.id,
                    token.token_prefix,
                    token.name,
                    token.owner_login,
                    tuple(token.scopes),
                    token.created_at,
                    token.expires_at,
                    token.last_used_at,
                    token.last_used_ip,
                    token.revoked_at,
                    token.device_name,
                    token.platform_user_id,
                    token.audience,
                )
                for token in session.scalars(query)
            )

    def revoke(self, token_id: UUID) -> bool:
        with self._database.transaction() as session:
            token = session.scalar(
                select(ApiToken).where(ApiToken.id == token_id).with_for_update()
            )
            if token is None or token.revoked_at is not None:
                return False
            token.revoked_at = self._clock()
            session.execute(
                update(ApiTokenSession)
                .where(
                    ApiTokenSession.token_id == token_id,
                    ApiTokenSession.revoked_at.is_(None),
                )
                .values(revoked_at=token.revoked_at)
            )
            return True

    def list_for_owner(
        self,
        owner_login: str,
        *,
        include_revoked: bool = False,
        device_tokens_only: bool = False,
    ) -> tuple[ApiTokenRecord, ...]:
        clean = owner_login.strip().casefold()
        with self._database.read() as session:
            query = (
                select(ApiToken)
                .where(ApiToken.owner_login == clean)
                .order_by(ApiToken.created_at, ApiToken.id)
            )
            if device_tokens_only:
                query = query.where(
                    ApiToken.platform_user_id.is_not(None), ApiToken.audience == "bill"
                )
            if not include_revoked:
                query = query.where(ApiToken.revoked_at.is_(None))
            return tuple(
                ApiTokenRecord(
                    token.id,
                    token.token_prefix,
                    token.name,
                    token.owner_login,
                    tuple(token.scopes),
                    token.created_at,
                    token.expires_at,
                    token.last_used_at,
                    token.last_used_ip,
                    token.revoked_at,
                    token.device_name,
                    token.platform_user_id,
                    token.audience,
                )
                for token in session.scalars(query)
            )

    def revoke_for_owner(
        self, token_id: UUID, owner_login: str, *, device_tokens_only: bool = False
    ) -> bool:
        clean = owner_login.strip().casefold()
        with self._database.transaction() as session:
            token = session.scalar(
                select(ApiToken)
                .where(
                    ApiToken.id == token_id,
                    ApiToken.owner_login == clean,
                    *(
                        (ApiToken.platform_user_id.is_not(None), ApiToken.audience == "bill")
                        if device_tokens_only
                        else ()
                    ),
                )
                .with_for_update()
            )
            if token is None or token.revoked_at is not None:
                return False
            token.revoked_at = self._clock()
            session.execute(
                update(ApiTokenSession)
                .where(
                    ApiTokenSession.token_id == token_id,
                    ApiTokenSession.revoked_at.is_(None),
                )
                .values(revoked_at=token.revoked_at)
            )
            return True

    def authenticate(self, plaintext: str, client_ip: str) -> ApiTokenPrincipal:
        with phase("auth"):
            return self._authenticate(plaintext, client_ip)

    def _authenticate(self, plaintext: str, client_ip: str) -> ApiTokenPrincipal:
        match = re.fullmatch(r"bzp_v1_([0-9a-f]{12})_[A-Za-z0-9_-]{43}", plaintext)
        if match is None:
            raise ApiTokenAuthenticationError("invalid API credential")
        with self._database.transaction() as session:
            token = session.scalar(
                select(ApiToken)
                .where(
                    ApiToken.token_prefix == match[1],
                )
                .with_for_update()
            )
            now = self._clock()
            token = _valid_token(token, now)
            if not hmac.compare_digest(token.token_digest, _digest(plaintext)):
                raise ApiTokenAuthenticationError("invalid API credential")
            principal = self._principal(token, client_ip, now, "bearer")
            if not session.dirty:
                session.rollback()
            return principal

    def create_session(self, token_id: UUID) -> tuple[str, datetime]:
        with self._database.transaction() as session:
            token = session.scalar(
                select(ApiToken).where(ApiToken.id == token_id).with_for_update()
            )
            now = self._clock()
            token = _valid_token(token, now)
            expires_at = now + timedelta(minutes=self._session_minutes)
            if token.expires_at is not None:
                expires_at = min(expires_at, token.expires_at)
            cookie = secrets.token_urlsafe(32)
            session.add(
                ApiTokenSession(
                    token_id=token.id,
                    session_digest=_digest(cookie),
                    created_at=now,
                    expires_at=expires_at,
                )
            )
            return cookie, expires_at

    def authenticate_session(self, cookie_value: str, client_ip: str) -> ApiTokenPrincipal:
        with phase("auth"):
            return self._authenticate_session(cookie_value, client_ip)

    def _authenticate_session(self, cookie_value: str, client_ip: str) -> ApiTokenPrincipal:
        if re.fullmatch(r"[A-Za-z0-9_-]{43}", cookie_value) is None:
            raise ApiTokenAuthenticationError("invalid API credential")
        with self._database.transaction() as session:
            cookie = session.scalar(
                select(ApiTokenSession).where(
                    ApiTokenSession.session_digest == _digest(cookie_value),
                )
            )
            now = self._clock()
            if cookie is None or cookie.revoked_at is not None or cookie.expires_at <= now:
                raise ApiTokenAuthenticationError("invalid API credential")
            token = _valid_token(
                session.scalar(
                    select(ApiToken)
                    .where(
                        ApiToken.id == cookie.token_id,
                    )
                    .with_for_update()
                ),
                now,
            )
            principal = self._principal(token, client_ip, now, "session")
            if not session.dirty:
                session.rollback()
            return principal

    def revoke_session(self, cookie_value: str) -> None:
        with self._database.transaction() as session:
            session.execute(
                update(ApiTokenSession)
                .where(
                    ApiTokenSession.session_digest == _digest(cookie_value),
                    ApiTokenSession.revoked_at.is_(None),
                )
                .values(revoked_at=self._clock())
            )

    @staticmethod
    def _principal(
        token: ApiToken,
        client_ip: str,
        now: datetime,
        via: Literal["bearer", "session"],
    ) -> ApiTokenPrincipal:
        try:
            scopes = parse_scopes(",".join(token.scopes))
        except ValueError:
            raise ApiTokenAuthenticationError("invalid API credential") from None
        if token.last_used_at is None or now - token.last_used_at >= LAST_USED_WRITE_INTERVAL:
            token.last_used_at, token.last_used_ip = now, client_ip[:64]
        return ApiTokenPrincipal(
            token.id,
            token.owner_login,
            token.name,
            scopes,
            via,
            device_name=token.device_name,
            platform_user_id=token.platform_user_id,
            audience=token.audience,
        )


class ApiTokenRateLimiter:
    """Process-local sliding window, shared by all sessions of a token."""

    def __init__(self, limit: int = 120, clock: Callable[[], float] = time.monotonic) -> None:
        if limit < 1:
            raise ValueError("rate limit must be positive")
        self._limit = limit
        self._clock = clock
        self._lock = threading.Lock()
        self._buckets: dict[UUID, deque[float]] = {}

    def check(self, token_id: UUID) -> int:
        """Consume a request or return Retry-After seconds (zero means allowed)."""
        with self._lock:
            now = self._clock()
            # Remove idle buckets as well, so revoked credentials do not accumulate forever.
            for key in list(self._buckets):
                bucket = self._buckets[key]
                while bucket and bucket[0] <= now - 60:
                    bucket.popleft()
                if not bucket:
                    del self._buckets[key]
            bucket = self._buckets.setdefault(token_id, deque())
            if len(bucket) >= self._limit:
                return max(1, math.ceil(60 - (now - bucket[0])))
            bucket.append(now)
            return 0
