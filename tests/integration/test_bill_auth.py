"""Integration tests for Slice 3: Bill platform auth, JTI replay, purpose checks, device tokens,
Tailscale cutover flag, CSRF, and bill-internal export/delete.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from jwt.algorithms import ECAlgorithm
from sqlalchemy import select

from billzebub.api import create_app
from billzebub.api_tokens import ApiTokenManager
from billzebub.config import Environment, Settings
from billzebub.persistence.database import Database
from billzebub.persistence.models import ApiToken
from billzebub.platform_auth import (
    BILL_SESSION_COOKIE,
    AssertionVerifier,
    AuthRateLimiter,
    BillAssertionPurpose,
    BillInternalAccountService,
    BillSessionManager,
    IdentityRpError,
    RpRequestCodeResult,
    RpVerifyCodeResult,
    StaticJwksProvider,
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
            headers={"Authorization": f"Bearer {plaintext}"},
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
    )
    dt = anon.post(
        "/api/auth/device-token/verify-code",
        json={"email": "owner@example.com", "code": "482913", "device_name": "Mac"},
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
