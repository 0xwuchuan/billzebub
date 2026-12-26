"""Integration tests for Slice 3: Bill platform auth, JTI replay, purpose checks, device tokens,
Tailscale cutover flag, CSRF, and bill-internal export/delete.
"""

from __future__ import annotations

import json
import re
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast
from uuid import UUID, uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from jwt.algorithms import ECAlgorithm
from pydantic import ValidationError
from sqlalchemy import select

from billzebub.api import create_app
from billzebub.api_tokens import ApiTokenManager, parse_scopes
from billzebub.config import Environment, Settings
from billzebub.persistence.database import Database
from billzebub.persistence.models import ApiToken
from billzebub.platform_auth import (
    BILL_SESSION_COOKIE,
    AssertionVerificationError,
    AssertionVerifier,
    AuthRateLimiter,
    BillAssertionPurpose,
    BillInternalAccountService,
    BillSessionManager,
    IdentityRpError,
    RpRequestCodeResult,
    RpVerifyCodeResult,
    StaticJwksProvider,
    platform_owner_gate_applies,
)

pytestmark = pytest.mark.integration

ISSUER = "https://apps.wuchuan.xyz"
ORIGIN = "https://bill.wuchuan.xyz"
CSRF_HEADERS = {
    "Origin": ORIGIN,
    "Content-Type": "application/json",
    "x-billzebub-csrf": "bzb-spa",
}


class FakeKeypair:
    def __init__(self, kid: str = "k1") -> None:
        self.kid = kid
        self.private = ec.generate_private_key(ec.SECP256R1())
        public_jwk = json.loads(ECAlgorithm.to_jwk(self.private.public_key()))
        public_jwk["kid"] = kid
        public_jwk["alg"] = "ES256"
        public_jwk["use"] = "sig"
        self.jwks = {"keys": [public_jwk]}

    def mint(
        self,
        *,
        sub: UUID,
        aud: str | list[str],
        email: str = "owner@example.com",
        purpose: str | None = None,
        scope: str | None = None,
        jti: str | None = None,
        exp_delta: timedelta = timedelta(seconds=60),
        iss: str = ISSUER,
        alg: str = "ES256",
    ) -> str:
        now = datetime.now(UTC)
        payload: dict[str, Any] = {
            "iss": iss,
            "sub": str(sub),
            "aud": aud,
            "iat": int(now.timestamp()),
            "nbf": int(now.timestamp()),
            "exp": int((now + exp_delta).timestamp()),
            "jti": jti or str(uuid4()),
            "email": email,
        }
        if purpose is not None:
            payload["purpose"] = purpose
        if scope is not None:
            payload["scope"] = scope
        if alg == "none":
            return jwt.encode(payload, "", algorithm="none")
        return jwt.encode(
            payload,
            self.private,
            algorithm=alg,
            headers={"kid": self.kid, "typ": "JWT"},
        )


class FakeIdentityRp:
    def __init__(self, keys: FakeKeypair, user_id: UUID) -> None:
        self.keys = keys
        self.user_id = user_id
        self.override_assertion: str | None = None
        self.last_code: dict[tuple[str, str], str] = {}
        self.require_turnstile = True

    def request_code(
        self,
        *,
        email: str,
        purpose: BillAssertionPurpose,
        turnstile_token: str | None,
        client_ip: str | None,
    ) -> RpRequestCodeResult:
        if self.require_turnstile and purpose in ("signin", "device_token") and not turnstile_token:
            raise IdentityRpError(400, "turnstile_failed", "Couldn't verify you're human.")
        code = "482913"
        self.last_code[(email.casefold(), purpose)] = code
        return RpRequestCodeResult(status="check_email", resend_in_s=30, expires_in_s=300)

    def verify_code(
        self,
        *,
        email: str,
        code: str,
        purpose: BillAssertionPurpose,
        client_ip: str | None,
    ) -> RpVerifyCodeResult:
        expected = self.last_code.get((email.casefold(), purpose))
        if expected != code and self.override_assertion is None:
            raise IdentityRpError(400, "wrong_code", "That code didn't work.")
        assertion = self.override_assertion or self.keys.mint(
            sub=self.user_id, aud="bill", email=email, purpose=purpose
        )
        return RpVerifyCodeResult(
            assertion=assertion,
            expires_at=(datetime.now(UTC) + timedelta(seconds=60)).isoformat(),
            user_id=str(self.user_id),
            email=email,
            display_name="Wu Chuan",
        )


@pytest.fixture
def bill_auth_env(database: Database, tmp_path: Any) -> dict[str, Any]:
    settings = Settings(
        environment=Environment.TEST,
        artifact_root=tmp_path / "artifacts",
        statement_inbox_root=tmp_path / "inbox",
        statement_password_root=tmp_path / "passwords",
        trust_tailscale_headers=True,
        tailscale_header_auth_enabled=True,
        tailscale_allowed_logins=("owner@example.com",),
        platform_owner_email="owner@example.com",
        public_origin=ORIGIN,
        identity_issuer=ISSUER,
        turnstile_site_key="test-site-key",
    )
    keys = FakeKeypair()
    user_id = uuid4()
    rp = FakeIdentityRp(keys, user_id)
    verifier = AssertionVerifier(
        database=database,
        jwks=StaticJwksProvider(keys.jwks),
        issuer=ISSUER,
    )
    sessions = BillSessionManager(database)
    api_tokens = ApiTokenManager(database)
    internal_account = BillInternalAccountService(database)
    app = create_app(
        settings=settings,
        database=database,
        api_tokens=api_tokens,
        bill_sessions=sessions,
        assertion_verifier=verifier,
        identity_rp=rp,
        auth_rate_limiter=AuthRateLimiter(limit=20, window_s=600.0),
        bill_internal_account=internal_account,
    )
    client = TestClient(app, base_url=ORIGIN)
    return {
        "client": client,
        "database": database,
        "settings": settings,
        "keys": keys,
        "user_id": user_id,
        "rp": rp,
        "verifier": verifier,
        "sessions": sessions,
        "api_tokens": api_tokens,
    }


def _sign_in(client: TestClient, email: str = "owner@example.com") -> Any:
    r1 = client.post(
        "/api/auth/signin/request-code",
        json={"email": email, "turnstile_token": "ok"},
        headers=CSRF_HEADERS,
    )
    assert r1.status_code == 202
    assert r1.json()["resend_in_s"] == 30
    r2 = client.post(
        "/api/auth/signin/verify-code",
        json={"email": email, "code": "482913"},
        headers=CSRF_HEADERS,
    )
    assert r2.status_code == 200
    return r2


def test_signin_cookie_attributes_and_csrf_isolation(bill_auth_env: dict[str, Any]) -> None:
    client: TestClient = bill_auth_env["client"]
    r = _sign_in(client)
    set_cookie = r.headers.get("set-cookie", "")
    assert f"{BILL_SESSION_COOKIE}=" in set_cookie
    low = set_cookie.casefold()
    assert "httponly" in low
    assert "secure" in low
    assert "samesite=lax" in low
    assert "path=/" in low
    assert "domain=" not in low

    # Authenticated GET works with the __Host-bill_session cookie.
    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["via"] == "bill_session"
    assert me.json()["email"] == "owner@example.com"

    # Sibling origin mutation is rejected (403).
    bad_origin = client.post(
        "/api/auth/signout",
        headers={
            "Origin": "https://apps.wuchuan.xyz",
            "Content-Type": "application/json",
            "x-billzebub-csrf": "bzb-spa",
        },
    )
    assert bad_origin.status_code == 403

    # Missing CSRF header is rejected (403).
    no_csrf = client.post(
        "/api/auth/signout",
        headers={"Origin": ORIGIN, "Content-Type": "application/json"},
    )
    assert no_csrf.status_code == 403

    # Valid signout clears the cookie and revokes the session.
    out = client.post("/api/auth/signout", headers=CSRF_HEADERS)
    assert out.status_code == 204
    assert client.get("/api/auth/me").status_code == 401


def test_wrong_aud_shell_cookie_headers_and_forwarded_jwt_rejected(
    bill_auth_env: dict[str, Any],
) -> None:
    client: TestClient = bill_auth_env["client"]
    keys: FakeKeypair = bill_auth_env["keys"]
    user_id: UUID = bill_auth_env["user_id"]
    rp: FakeIdentityRp = bill_auth_env["rp"]

    # Shell's __Host-session cookie is ignored on Bill.
    r = client.get("/api/auth/me", cookies={"__Host-session": "shell-session-value"})
    assert r.status_code == 401

    # X-User-* and X-Forwarded-User headers are ignored.
    r = client.get(
        "/api/auth/me",
        headers={"X-User-Email": "owner@example.com", "X-Forwarded-User": "owner@example.com"},
    )
    assert r.status_code == 401

    # Forwarded JWT in Authorization header is rejected on normal API routes.
    jwt_tok = keys.mint(sub=user_id, aud="bill", purpose="signin")
    r = client.get("/api/v1/financial-accounts", headers={"Authorization": f"Bearer {jwt_tok}"})
    assert r.status_code == 401

    # Wrong audiences, multi-audience, and alg=none are rejected during assertion verification.
    for bad in (
        keys.mint(sub=user_id, aud="pack", purpose="signin"),
        keys.mint(sub=user_id, aud="restock", purpose="signin"),
        keys.mint(sub=user_id, aud="bill-internal", purpose="signin"),
        keys.mint(sub=user_id, aud=["bill", "pack"], purpose="signin"),
        keys.mint(sub=user_id, aud="bill", purpose="signin", alg="none"),
    ):
        rp.override_assertion = bad
        resp = client.post(
            "/api/auth/signin/verify-code",
            json={"email": "owner@example.com", "code": "482913"},
            headers=CSRF_HEADERS,
        )
        assert resp.status_code == 401


def test_single_use_jti_replay_and_purpose_isolation(bill_auth_env: dict[str, Any]) -> None:
    client: TestClient = bill_auth_env["client"]
    keys: FakeKeypair = bill_auth_env["keys"]
    user_id: UUID = bill_auth_env["user_id"]
    rp: FakeIdentityRp = bill_auth_env["rp"]

    # Single-use jti: first use succeeds, exact replay is rejected.
    fixed_jti = str(uuid4())
    rp.override_assertion = keys.mint(sub=user_id, aud="bill", purpose="signin", jti=fixed_jti)
    first = client.post(
        "/api/auth/signin/verify-code",
        json={"email": "owner@example.com", "code": "482913"},
        headers=CSRF_HEADERS,
    )
    assert first.status_code == 200
    replay = client.post(
        "/api/auth/signin/verify-code",
        json={"email": "owner@example.com", "code": "482913"},
        headers=CSRF_HEADERS,
    )
    assert replay.status_code == 401

    # Purpose isolation: signin assertion cannot satisfy step-up.
    rp.override_assertion = keys.mint(sub=user_id, aud="bill", purpose="signin")
    bad_stepup = client.post(
        "/api/auth/step-up/verify-code",
        json={"code": "482913"},
        headers=CSRF_HEADERS,
    )
    assert bad_stepup.status_code == 401

    # Step-up assertion satisfies step-up, and cannot open a session.
    rp.override_assertion = keys.mint(sub=user_id, aud="bill", purpose="step_up")
    ok_stepup = client.post(
        "/api/auth/step-up/verify-code",
        json={"code": "482913"},
        headers=CSRF_HEADERS,
    )
    assert ok_stepup.status_code == 200
    assert client.get("/api/auth/me").json()["step_up_active"] is True

    rp.override_assertion = keys.mint(sub=user_id, aud="bill", purpose="step_up")
    stepup_as_signin = client.post(
        "/api/auth/signin/verify-code",
        json={"email": "owner@example.com", "code": "482913"},
        headers=CSRF_HEADERS,
    )
    assert stepup_as_signin.status_code == 401

    # Signin assertion cannot mint a device token; device_token assertion cannot open a session.
    anon = TestClient(client.app, base_url=ORIGIN)
    rp.override_assertion = keys.mint(sub=user_id, aud="bill", purpose="signin")
    bad_dt = anon.post(
        "/api/auth/device-token/verify-code",
        json={"email": "owner@example.com", "code": "482913", "device_name": "iPhone"},
        headers=CSRF_HEADERS,
    )
    assert bad_dt.status_code == 401

    rp.override_assertion = keys.mint(sub=user_id, aud="bill", purpose="device_token")
    dt_as_signin = anon.post(
        "/api/auth/signin/verify-code",
        json={"email": "owner@example.com", "code": "482913"},
        headers=CSRF_HEADERS,
    )
    assert dt_as_signin.status_code == 401


def test_tailscale_header_auth_flag_default_on_and_off(database: Database, tmp_path: Any) -> None:
    # Default ON: Tailscale header works when trust_tailscale_headers=True.
    on_settings = Settings(
        environment=Environment.TEST,
        artifact_root=tmp_path / "a1",
        statement_inbox_root=tmp_path / "i1",
        statement_password_root=tmp_path / "p1",
        trust_tailscale_headers=True,
        tailscale_allowed_logins=("owner@example.com",),
    )
    assert on_settings.tailscale_header_auth_enabled is True
    on_client = TestClient(create_app(settings=on_settings, database=database), base_url=ORIGIN)
    r_on = on_client.get(
        "/api/auth/me",
        headers={"Tailscale-User-Login": "owner@example.com", "Tailscale-User-Name": "Owner"},
    )
    assert r_on.status_code == 200
    assert r_on.json()["via"] == "tailscale"

    # Flag OFF: Tailscale headers are completely ignored even if trust_tailscale_headers=True.
    off_settings = Settings(
        environment=Environment.TEST,
        artifact_root=tmp_path / "a2",
        statement_inbox_root=tmp_path / "i2",
        statement_password_root=tmp_path / "p2",
        trust_tailscale_headers=True,
        tailscale_header_auth_enabled=False,
        tailscale_allowed_logins=("owner@example.com",),
    )
    off_client = TestClient(create_app(settings=off_settings, database=database), base_url=ORIGIN)
    r_off = off_client.get(
        "/api/auth/me",
        headers={"Tailscale-User-Login": "owner@example.com", "Tailscale-User-Name": "Owner"},
    )
    assert r_off.status_code == 401


def test_device_token_lifecycle_scope_and_rejections(bill_auth_env: dict[str, Any]) -> None:
    client: TestClient = bill_auth_env["client"]
    database: Database = bill_auth_env["database"]
    anon = TestClient(client.app, base_url=ORIGIN)

    # 1. Request + verify device-token OTP (never sets a cookie).
    req = anon.post(
        "/api/auth/device-token/request-code",
        json={"email": "owner@example.com", "turnstile_token": "ok"},
        headers=CSRF_HEADERS,
    )
    assert req.status_code == 202
    issued = anon.post(
        "/api/auth/device-token/verify-code",
        json={
            "email": "owner@example.com",
            "code": "482913",
            "device_name": "Wu Chuan iPhone",
            "scopes": ["read"],
            "expires_in_days": 30,
        },
        headers=CSRF_HEADERS,
    )
    assert issued.status_code == 201
    assert "set-cookie" not in {k.casefold() for k in issued.headers}
    body = issued.json()
    plaintext = body["token"]
    token_id = body["id"]
    assert plaintext.startswith("bzp_v1_")
    assert body["audience"] == "bill"
    assert body["device_name"] == "Wu Chuan iPhone"

    # Plaintext is never stored in DB (only SHA-256 digest).
    with database.read() as session:
        row = session.scalar(select(ApiToken).where(ApiToken.id == UUID(token_id)))
        assert row is not None
        assert row.device_name == "Wu Chuan iPhone"
        assert row.audience == "bill"
        assert plaintext.encode() not in row.token_digest

    # 2. Works on allowed read route.
    ok = anon.get("/api/v1/financial-accounts", headers={"Authorization": f"Bearer {plaintext}"})
    assert ok.status_code == 200

    # 3. Rejected on out-of-scope / human-only routes and on device-token sign-in endpoint.
    assert (
        anon.get(
            "/api/v1/device-tokens", headers={"Authorization": f"Bearer {plaintext}"}
        ).status_code
        == 403
    )
    assert (
        anon.post(
            "/api/auth/device-token/request-code",
            json={"email": "owner@example.com", "turnstile_token": "ok"},
            headers={"Authorization": f"Bearer {plaintext}", **CSRF_HEADERS},
        ).status_code
        == 403
    )

    # 4. Listed & revocable in settings via browser session.
    _sign_in(client)
    listed = client.get("/api/v1/device-tokens")
    assert listed.status_code == 200
    assert any(
        item["id"] == token_id and item["device_name"] == "Wu Chuan iPhone"
        for item in listed.json()["items"]
    )

    rev = client.post(f"/api/v1/device-tokens/{token_id}/revoke", headers=CSRF_HEADERS)
    assert rev.status_code == 200
    assert rev.json()["revoked"] is True

    # Revoked token is immediately rejected.
    assert (
        anon.get(
            "/api/v1/financial-accounts", headers={"Authorization": f"Bearer {plaintext}"}
        ).status_code
        == 401
    )


def test_bill_internal_export_and_delete(bill_auth_env: dict[str, Any]) -> None:
    client: TestClient = bill_auth_env["client"]
    keys: FakeKeypair = bill_auth_env["keys"]
    user_id: UUID = bill_auth_env["user_id"]
    anon = TestClient(client.app, base_url=ORIGIN)

    # Create both a browser session and a device token for this user.
    _sign_in(client)
    anon.post(
        "/api/auth/device-token/request-code",
        json={"email": "owner@example.com", "turnstile_token": "ok"},
        headers=CSRF_HEADERS,
    )
    dt = anon.post(
        "/api/auth/device-token/verify-code",
        json={"email": "owner@example.com", "code": "482913", "device_name": "Mac"},
        headers=CSRF_HEADERS,
    ).json()["token"]

    # Wrong aud (aud=bill), wrong scope, and wrong user_id are all rejected.
    assert (
        anon.post(
            f"/internal/v1/users/{user_id}/export",
            headers={
                "Authorization": f"Bearer {keys.mint(sub=user_id, aud='bill', scope='export')}"
            },
        ).status_code
        == 401
    )
    assert (
        anon.post(
            f"/internal/v1/users/{user_id}/export",
            headers={
                "Authorization": "Bearer "
                + keys.mint(sub=user_id, aud="bill-internal", scope="delete")
            },
        ).status_code
        == 401
    )
    assert (
        anon.post(
            f"/internal/v1/users/{uuid4()}/export",
            headers={
                "Authorization": "Bearer "
                + keys.mint(sub=user_id, aud="bill-internal", scope="export")
            },
        ).status_code
        == 401
    )

    # Valid export works once; replaying the same jti is rejected.
    exp_tok = keys.mint(sub=user_id, aud="bill-internal", scope="export")
    exp = anon.post(
        f"/internal/v1/users/{user_id}/export",
        headers={"Authorization": f"Bearer {exp_tok}"},
    )
    assert exp.status_code == 200
    assert exp.json()["user_id"] == str(user_id)
    assert len(exp.json()["sessions"]) == 1
    assert len(exp.json()["device_tokens"]) == 1

    assert (
        anon.post(
            f"/internal/v1/users/{user_id}/export",
            headers={"Authorization": f"Bearer {exp_tok}"},
        ).status_code
        == 401
    )

    # Valid delete removes both sessions and device tokens immediately.
    del_tok = keys.mint(sub=user_id, aud="bill-internal", scope="delete")
    deleted = anon.post(
        f"/internal/v1/users/{user_id}/delete",
        headers={"Authorization": f"Bearer {del_tok}"},
    )
    assert deleted.status_code == 200
    assert deleted.json()["sessions_deleted"] == 1
    assert deleted.json()["device_tokens_deleted"] == 1

    assert client.get("/api/auth/me").status_code == 401
    assert (
        anon.get(
            "/api/v1/financial-accounts", headers={"Authorization": f"Bearer {dt}"}
        ).status_code
        == 401
    )


OTHER = "someone-else@example.com"


def _owner_env(bill_auth_env: dict[str, Any], owner_email: str | None) -> TestClient:
    base: Settings = bill_auth_env["settings"]
    settings = base.model_copy(update={"platform_owner_email": owner_email})
    app = create_app(
        settings=settings,
        database=bill_auth_env["database"],
        api_tokens=bill_auth_env["api_tokens"],
        bill_sessions=bill_auth_env["sessions"],
        assertion_verifier=bill_auth_env["verifier"],
        identity_rp=bill_auth_env["rp"],
        auth_rate_limiter=AuthRateLimiter(limit=50, window_s=600.0),
    )
    return TestClient(app, base_url=ORIGIN)


def _session_cookie(bill_auth_env: dict[str, Any], email: str) -> str:
    sessions: BillSessionManager = bill_auth_env["sessions"]
    cookie, _ = sessions.create(user_id=uuid4(), email=email, display_name="Test")
    return cookie


def _platform_token(bill_auth_env: dict[str, Any], email: str) -> str:
    manager: ApiTokenManager = bill_auth_env["api_tokens"]
    issued = manager.create(
        email,
        "device",
        parse_scopes("read,write"),
        expires_at=datetime.now(UTC) + timedelta(days=1),
        device_name="device",
        platform_user_id=uuid4(),
        audience="bill",
    )
    return issued.plaintext


REPRESENTATIVE = [
    ("GET", "/api/v1/transactions"),
    ("GET", "/api/v1/financial-accounts"),
    ("GET", "/api/v1/categories"),
    ("GET", "/api/v1/whoami"),
    ("GET", "/api/v1/imports"),
    ("GET", "/api/v1/reviews"),
    ("PUT", "/api/v1/transactions/{id}/category"),
]


def test_non_owner_platform_session_gets_403_on_financial_routes(
    bill_auth_env: dict[str, Any],
) -> None:
    client = _owner_env(bill_auth_env, "owner@example.com")
    client.cookies.set(BILL_SESSION_COOKIE, _session_cookie(bill_auth_env, OTHER))
    for method, path in REPRESENTATIVE:
        r = client.request(
            method, path.replace("{id}", str(uuid4())), headers=CSRF_HEADERS, json={}
        )
        assert r.status_code == 403, (method, path, r.status_code)
        assert r.json()["detail"] == "platform_owner_required"
    # Its own auth/session endpoints still work.
    assert client.get("/api/auth/me").status_code == 200
    assert client.post("/api/auth/signout", headers=CSRF_HEADERS).status_code == 204


def test_non_owner_platform_device_token_gets_403(bill_auth_env: dict[str, Any]) -> None:
    client = _owner_env(bill_auth_env, "owner@example.com")
    token = _platform_token(bill_auth_env, OTHER)
    headers = {"Authorization": "Bearer " + token}
    for method, path in REPRESENTATIVE:
        r = client.request(method, path.replace("{id}", str(uuid4())), headers=headers, json={})
        assert r.status_code == 403, (method, path, r.status_code)
        assert r.json()["detail"] == "platform_owner_required"
    # A device-token bearer cannot open a browser token session at all.
    ts = client.post("/api/auth/token-session", headers=headers)
    assert ts.status_code == 403
    assert ts.json()["detail"] == "device_token_session_forbidden"


def test_owner_platform_session_and_token_get_200(bill_auth_env: dict[str, Any]) -> None:
    client = _owner_env(bill_auth_env, "Owner@Example.com")
    assert _sign_in(client).status_code == 200
    for path in ("/api/v1/transactions", "/api/v1/financial-accounts", "/api/v1/whoami"):
        assert client.get(path).status_code == 200, path
    anon = TestClient(client.app, base_url=ORIGIN)
    token = _platform_token(bill_auth_env, "owner@example.com")
    headers = {"Authorization": "Bearer " + token}
    for path in ("/api/v1/transactions", "/api/v1/financial-accounts", "/api/v1/whoami"):
        assert anon.get(path, headers=headers).status_code == 200, path


def test_tailscale_owner_and_owner_api_token_unaffected(bill_auth_env: dict[str, Any]) -> None:
    for configured in ("owner@example.com", None):
        client = _owner_env(bill_auth_env, configured)
        ts_headers = {"Tailscale-User-Login": "owner@example.com", "Tailscale-User-Name": "Owner"}
        for path in ("/api/v1/transactions", "/api/v1/financial-accounts", "/api/v1/whoami"):
            assert client.get(path, headers=ts_headers).status_code == 200, (configured, path)
        manager: ApiTokenManager = bill_auth_env["api_tokens"]
        issued = manager.create(
            "owner@example.com",
            "cli",
            parse_scopes("read,write"),
            expires_at=datetime.now(UTC) + timedelta(days=1),
        )
        for path in ("/api/v1/transactions", "/api/v1/financial-accounts"):
            r = client.get(path, headers={"Authorization": "Bearer " + issued.plaintext})
            assert r.status_code == 200, (configured, path)


def test_unconfigured_owner_denies_every_platform_identity(bill_auth_env: dict[str, Any]) -> None:
    client = _owner_env(bill_auth_env, None)
    client.cookies.set(BILL_SESSION_COOKIE, _session_cookie(bill_auth_env, "owner@example.com"))
    assert client.get("/api/v1/transactions").status_code == 403
    anon = TestClient(client.app, base_url=ORIGIN)
    token = _platform_token(bill_auth_env, "owner@example.com")
    assert (
        anon.get("/api/v1/transactions", headers={"Authorization": "Bearer " + token}).status_code
        == 403
    )
    anon.post(
        "/api/auth/signin/request-code",
        json={"email": "owner@example.com", "turnstile_token": "ok"},
        headers=CSRF_HEADERS,
    )
    r = anon.post(
        "/api/auth/signin/verify-code",
        json={"email": "owner@example.com", "code": "482913"},
        headers=CSRF_HEADERS,
    )
    assert r.status_code == 403


def test_non_owner_cannot_be_issued_session_or_device_token(bill_auth_env: dict[str, Any]) -> None:
    client = _owner_env(bill_auth_env, "owner@example.com")
    rp = bill_auth_env["rp"]
    rp.override_assertion = bill_auth_env["keys"].mint(
        sub=uuid4(), aud="bill", purpose="signin", email=OTHER
    )
    client.post(
        "/api/auth/signin/request-code",
        json={"email": OTHER, "turnstile_token": "ok"},
        headers=CSRF_HEADERS,
    )
    r = client.post(
        "/api/auth/signin/verify-code",
        json={"email": OTHER, "code": "482913"},
        headers=CSRF_HEADERS,
    )
    assert r.status_code == 403
    assert "set-cookie" not in {k.casefold() for k in r.headers}
    rp.override_assertion = bill_auth_env["keys"].mint(
        sub=uuid4(), aud="bill", purpose="device_token", email=OTHER
    )
    r = client.post(
        "/api/auth/device-token/verify-code",
        json={"email": OTHER, "code": "482913", "device_name": "phone"},
        headers=CSRF_HEADERS,
    )
    assert r.status_code == 403
    assert "token" not in r.json()


def test_every_non_auth_api_route_is_gated_for_non_owner_platform_session(
    bill_auth_env: dict[str, Any],
) -> None:
    import re

    from fastapi import FastAPI
    from fastapi.routing import APIRoute, iter_route_contexts

    client = _owner_env(bill_auth_env, "owner@example.com")
    client.cookies.set(BILL_SESSION_COOKIE, _session_cookie(bill_auth_env, OTHER))
    checked = 0
    exempt: set[str] = set()
    app = cast(FastAPI, client.app)
    for route in iter_route_contexts(app.routes):
        if not isinstance(route.original_route, APIRoute):
            continue
        path = str(route.path)
        if not path.startswith("/api/"):
            continue
        if not platform_owner_gate_applies(path):
            exempt.add(path)
            continue
        concrete = re.sub(r"[{][^}]+[}]", str(uuid4()), path)
        for method in route.methods or ():
            r = client.request(method, concrete, headers=CSRF_HEADERS, json={})
            assert r.status_code == 403, (method, path, r.status_code, r.text[:200])
            assert r.json()["detail"] == "platform_owner_required", (method, path)
            checked += 1
    assert checked > 40
    assert exempt == {
        "/api/auth/config",
        "/api/auth/me",
        "/api/auth/signin/request-code",
        "/api/auth/signin/verify-code",
        "/api/auth/signout",
        "/api/auth/step-up/request-code",
        "/api/auth/step-up/verify-code",
        "/api/auth/device-token/request-code",
        "/api/auth/device-token/verify-code",
        "/api/auth/token-session",
        "/api/v1/device-tokens",
        "/api/v1/device-tokens/{token_id}/revoke",
    }


# --- bob review fixes -------------------------------------------------------


def _cookie_from(response: Any) -> str | None:
    for value in response.headers.get_list("set-cookie"):
        if value.startswith(BILL_SESSION_COOKIE + "="):
            return value.split(";", 1)[0].split("=", 1)[1]
    return None


def test_spa_fallback_serves_signin_from_built_dist(tmp_path: Any) -> None:
    dist = Path(__file__).resolve().parents[2] / "web" / "dist"
    if not (dist / "index.html").is_file():
        # CI runs pytest before the web build; produce the real bundle here.
        subprocess.run(["pnpm", "--dir", "web", "build"], cwd=dist.parents[1], check=True)
    assert (dist / "index.html").is_file(), "build web/dist first"
    client = TestClient(
        create_app(
            Settings(
                environment=Environment.TEST,
                artifact_root=tmp_path / "artifacts",
                web_root=dist,
            )
        ),
        base_url=ORIGIN,
    )
    index = (dist / "index.html").read_bytes()
    for path in ("/signin", "/signin/", "/settings"):
        r = client.get(path)
        assert r.status_code == 200, path
        csp = r.headers["content-security-policy"]
        assert "script-src 'nonce-" in csp
        stripped = re.sub(r' nonce="[^"]+"', "", r.text).encode("utf-8")
        assert stripped == index, path
        assert r.headers["content-type"].startswith("text/html")
    assert client.get("/assets/does-not-exist.js").status_code == 404
    assert client.get("/missing.png").status_code == 404
    assert client.get("/api/v1/does-not-exist").status_code == 404
    assert client.get("/internal/v1/does-not-exist").status_code == 404
    assert client.post("/signin").status_code in (404, 405)


def test_owner_tokens_work_with_tailscale_flag_off(
    bill_auth_env: dict[str, Any], database: Database
) -> None:
    base: Settings = bill_auth_env["settings"]
    settings = base.model_copy(update={"tailscale_header_auth_enabled": False})
    client = TestClient(
        create_app(settings=settings, database=database, api_tokens=bill_auth_env["api_tokens"]),
        base_url=ORIGIN,
    )
    manager: ApiTokenManager = bill_auth_env["api_tokens"]
    issued = manager.create(
        "owner@example.com",
        "agent-smoke",
        parse_scopes("read,write"),
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    r = client.get(
        "/api/v1/financial-accounts", headers={"Authorization": "Bearer " + issued.plaintext}
    )
    assert r.status_code == 200
    # Header auth itself stays off.
    assert (
        client.get(
            "/api/auth/me", headers={"Tailscale-User-Login": "owner@example.com"}
        ).status_code
        == 401
    )


def test_nas_platform_auth_requires_public_origin(tmp_path: Any) -> None:
    secret = tmp_path / "db-url"
    secret.write_text("postgresql+psycopg://x@localhost/x\n")
    secret.chmod(0o600)
    kwargs: dict[str, Any] = {
        "environment": Environment.NAS,
        "database_url_file": secret,
        "identity_service_url": "https://apps.wuchuan.xyz",
        "identity_client_secret": "s",
        "tailscale_header_auth_enabled": False,
    }
    with pytest.raises(ValidationError, match="public_origin"):
        Settings(**kwargs)
    assert Settings(**kwargs, public_origin=ORIGIN).public_origin == ORIGIN


def test_device_token_endpoints_require_origin_and_json(bill_auth_env: dict[str, Any]) -> None:
    client: TestClient = bill_auth_env["client"]
    anon = TestClient(client.app, base_url=ORIGIN)
    for path, body in (
        ("/api/auth/device-token/request-code", {"email": "owner@example.com"}),
        (
            "/api/auth/device-token/verify-code",
            {"email": "owner@example.com", "code": "482913", "device_name": "x"},
        ),
    ):
        assert anon.post(path, json=body).status_code == 403, path
        bad = dict(CSRF_HEADERS, Origin="https://evil.example")
        assert anon.post(path, json=body, headers=bad).status_code == 403, path
        no_csrf = {k: v for k, v in CSRF_HEADERS.items() if k != "x-billzebub-csrf"}
        assert anon.post(path, json=body, headers=no_csrf).status_code == 403, path


def test_device_token_cannot_open_token_session(bill_auth_env: dict[str, Any]) -> None:
    client = TestClient(bill_auth_env["client"].app, base_url=ORIGIN)
    token = _platform_token(bill_auth_env, "owner@example.com")
    r = client.post("/api/auth/token-session", headers={"Authorization": "Bearer " + token})
    assert r.status_code == 403
    assert r.json()["detail"] == "device_token_session_forbidden"
    manager: ApiTokenManager = bill_auth_env["api_tokens"]
    owner_token = manager.create("owner@example.com", "cli", parse_scopes("read,write"))
    r = client.post(
        "/api/auth/token-session", headers={"Authorization": "Bearer " + owner_token.plaintext}
    )
    assert r.status_code == 201


def test_device_list_and_revoke_only_cover_device_tokens(bill_auth_env: dict[str, Any]) -> None:
    client: TestClient = bill_auth_env["client"]
    manager: ApiTokenManager = bill_auth_env["api_tokens"]
    agent = manager.create("owner@example.com", "agent", parse_scopes("read,write"))
    device = _platform_token(bill_auth_env, "owner@example.com")
    assert device
    _sign_in(client)
    items = client.get("/api/v1/device-tokens").json()["items"]
    ids = {item["id"] for item in items}
    assert str(agent.id) not in ids
    assert len(items) == 1
    r = client.post("/api/v1/device-tokens/" + str(agent.id) + "/revoke", headers=CSRF_HEADERS)
    assert r.status_code == 404
    anon = TestClient(client.app, base_url=ORIGIN)
    assert (
        anon.get(
            "/api/v1/financial-accounts",
            headers={"Authorization": "Bearer " + agent.plaintext},
        ).status_code
        == 200
    )


def test_session_cookie_resent_on_slide_and_rotated_on_signin_and_step_up(
    bill_auth_env: dict[str, Any],
) -> None:
    client: TestClient = bill_auth_env["client"]
    first = _cookie_from(_sign_in(client))
    assert first
    me = client.get("/api/auth/me")
    assert me.status_code == 200
    resent = _cookie_from(me)
    assert resent == first
    assert "max-age=" in me.headers.get("set-cookie", "").lower()

    # Sign-in again while holding a session revokes the old one.
    second = _cookie_from(_sign_in(client))
    assert second is not None
    assert second != first
    stale = TestClient(client.app, base_url=ORIGIN)
    stale.cookies.set(BILL_SESSION_COOKIE, first)
    assert stale.get("/api/auth/me").status_code == 401

    rp = bill_auth_env["rp"]
    client.post("/api/auth/step-up/request-code", headers=CSRF_HEADERS)
    rp.override_assertion = bill_auth_env["keys"].mint(
        sub=bill_auth_env["user_id"], aud="bill", purpose="step_up"
    )
    step = client.post(
        "/api/auth/step-up/verify-code", json={"code": "482913"}, headers=CSRF_HEADERS
    )
    assert step.status_code == 200, step.text
    third = _cookie_from(step)
    assert third is not None
    assert third != second
    stale.cookies.clear()
    stale.cookies.set(BILL_SESSION_COOKIE, second)
    assert stale.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me").status_code == 200


def test_invalid_bill_cookie_falls_through_to_tailscale(bill_auth_env: dict[str, Any]) -> None:
    client: TestClient = bill_auth_env["client"]
    ts = {"Tailscale-User-Login": "owner@example.com", "Tailscale-User-Name": "Owner"}
    c = TestClient(client.app, base_url=ORIGIN)
    c.cookies.set(BILL_SESSION_COOKIE, "not-a-real-session")
    r = c.get("/api/v1/transactions", headers=ts)
    assert r.status_code == 200
    assert c.get("/api/v1/transactions").status_code == 401
    base: Settings = bill_auth_env["settings"]
    off = TestClient(
        create_app(
            settings=base.model_copy(update={"tailscale_header_auth_enabled": False}),
            database=bill_auth_env["database"],
            bill_sessions=bill_auth_env["sessions"],
        ),
        base_url=ORIGIN,
    )
    off.cookies.set(BILL_SESSION_COOKIE, "not-a-real-session")
    assert off.get("/api/v1/transactions", headers=ts).status_code == 401


def test_client_ip_uses_forwarded_for_only_behind_trusted_proxy(
    bill_auth_env: dict[str, Any],
) -> None:
    rp = bill_auth_env["rp"]
    seen: list[str | None] = []
    original = rp.request_code

    def spy(**kwargs: Any) -> Any:
        seen.append(kwargs.get("client_ip"))
        return original(**kwargs)

    rp.request_code = spy
    client: TestClient = bill_auth_env["client"]
    client.post(
        "/api/auth/signin/request-code",
        json={"email": "owner@example.com", "turnstile_token": "ok"},
        headers=dict(CSRF_HEADERS, **{"X-Forwarded-For": "198.51.100.7, 203.0.113.9"}),
    )
    assert seen[-1] == "203.0.113.9"
    base: Settings = bill_auth_env["settings"]
    untrusted = TestClient(
        create_app(
            settings=base.model_copy(update={"trust_tailscale_headers": False}),
            database=bill_auth_env["database"],
            identity_rp=rp,
            assertion_verifier=bill_auth_env["verifier"],
            bill_sessions=bill_auth_env["sessions"],
        ),
        base_url=ORIGIN,
    )
    untrusted.post(
        "/api/auth/signin/request-code",
        json={"email": "owner@example.com", "turnstile_token": "ok"},
        headers=dict(CSRF_HEADERS, **{"X-Forwarded-For": "203.0.113.9"}),
    )
    assert seen[-1] != "203.0.113.9"


def test_jwks_unknown_kid_negative_cache_and_clock_leeway(bill_auth_env: dict[str, Any]) -> None:
    import httpx

    from billzebub.platform_auth import HttpJwksProvider

    keys: FakeKeypair = bill_auth_env["keys"]
    calls = {"n": 0}
    clock = {"t": 1000.0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(200, json=keys.jwks)

    provider = HttpJwksProvider(
        "https://apps.wuchuan.xyz/jwks",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        monotonic=lambda: clock["t"],
    )
    assert provider.get_key(keys.kid) is not None
    base_calls = calls["n"]
    assert provider.get_key("bogus") is None
    assert calls["n"] == base_calls + 1
    for _ in range(5):
        assert provider.get_key("bogus") is None
    assert calls["n"] == base_calls + 1
    clock["t"] += 61
    assert provider.get_key("bogus") is None
    assert calls["n"] == base_calls + 2

    verifier: AssertionVerifier = bill_auth_env["verifier"]
    skewed = keys.mint(
        sub=bill_auth_env["user_id"],
        aud="bill",
        purpose="signin",
        exp_delta=timedelta(seconds=-15),
    )
    assert verifier.verify_bill_assertion(skewed, expected_purpose="signin").user_id
    too_old = keys.mint(
        sub=bill_auth_env["user_id"],
        aud="bill",
        purpose="signin",
        exp_delta=timedelta(seconds=-120),
    )
    with pytest.raises(AssertionVerificationError):
        verifier.verify_bill_assertion(too_old, expected_purpose="signin")


def test_jti_replay_after_exp_within_leeway_is_rejected(
    bill_auth_env: dict[str, Any], database: Database
) -> None:
    keys: FakeKeypair = bill_auth_env["keys"]
    user_id: UUID = bill_auth_env["user_id"]
    clock = {"now": datetime.now(UTC)}
    verifier = AssertionVerifier(
        database=database,
        jwks=StaticJwksProvider(keys.jwks),
        issuer=ISSUER,
        clock=lambda: clock["now"],
    )
    replayed = keys.mint(sub=user_id, aud="bill", purpose="signin", exp_delta=timedelta(seconds=5))
    assert verifier.verify_bill_assertion(replayed, expected_purpose="signin").user_id == user_id

    # Past exp but inside the 30 s leeway: the token still verifies, so its jti must stay spent.
    clock["now"] = clock["now"] + timedelta(seconds=10)
    # Another verification runs the opportunistic prune.
    other = keys.mint(sub=user_id, aud="bill", purpose="signin", exp_delta=timedelta(seconds=60))
    verifier.verify_bill_assertion(other, expected_purpose="signin")
    with pytest.raises(AssertionVerificationError, match="replay"):
        verifier.verify_bill_assertion(replayed, expected_purpose="signin")

    # Past exp + leeway the token itself is rejected.
    clock["now"] = clock["now"] + timedelta(seconds=30)
    with pytest.raises(AssertionVerificationError):
        verifier.verify_bill_assertion(replayed, expected_purpose="signin")


def test_public_origin_is_normalized() -> None:
    assert Settings(public_origin="HTTPS://Bill.Wuchuan.xyz/").public_origin == ORIGIN
    assert Settings(public_origin="  https://bill.wuchuan.xyz  ").public_origin == ORIGIN
    assert Settings(public_origin="").public_origin is None


def test_device_token_endpoints_document_required_headers() -> None:
    schema = create_app(Settings()).openapi()
    for path in (
        "/api/auth/device-token/request-code",
        "/api/auth/device-token/verify-code",
    ):
        description = schema["paths"][path]["post"]["description"]
        assert "Origin" in description
        assert "Content-Type: application/json" in description
        assert "x-billzebub-csrf: bzb-spa" in description
