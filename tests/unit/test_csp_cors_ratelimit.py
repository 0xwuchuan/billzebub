"""Unit tests for strict CSP, no-CORS enforcement, and auth/upload rate limits."""

from __future__ import annotations

import re
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from billzebub.api import create_app
from billzebub.config import Settings
from billzebub.csp import TURNSTILE_ORIGIN
from billzebub.platform_auth import AuthRateLimiter

SPA_HTML = """<!doctype html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <script type="module" crossorigin src="/assets/index-abc123.js"></script>
  </head>
  <body><div id="root"></div></body>
</html>
"""


class FakeDatabase:
    def ping(self) -> None:
        return None

    def close(self) -> None:
        return None


@pytest.fixture
def spa_web_root(tmp_path: Path) -> Path:
    root = tmp_path / "web"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text(SPA_HTML, encoding="utf-8")
    (root / "assets" / "index-abc123.js").write_text("console.log('ok');", encoding="utf-8")
    return root


def _extract_nonce(csp: str) -> str:
    match = re.search(r"'nonce-([^']+)'", csp)
    assert match is not None, f"missing nonce in CSP: {csp}"
    return match.group(1)


def test_html_pages_emit_per_request_nonces_and_strict_csp(
    tmp_path: Path, spa_web_root: Path
) -> None:
    app = create_app(
        Settings(artifact_root=tmp_path / "artifacts", web_root=spa_web_root), FakeDatabase()
    )
    with TestClient(app) as client:
        first = client.get("/")
        second = client.get("/")
        fallback = client.get("/transactions")

    assert first.status_code == 200
    assert second.status_code == 200
    assert fallback.status_code == 200

    nonces = []
    for resp in (first, second, fallback):
        csp = resp.headers["content-security-policy"]
        nonce = _extract_nonce(csp)
        nonces.append(nonce)
        assert f'<script nonce="{nonce}" type="module"' in resp.text
        assert "default-src 'none'" in csp
        assert "base-uri 'none'" in csp
        assert "object-src 'none'" in csp
        assert "frame-ancestors 'none'" in csp
        assert "require-trusted-types-for 'script'" in csp
        assert "trusted-types billzebub-sw" in csp
        assert "frame-src 'none'" in csp
        assert TURNSTILE_ORIGIN not in csp
        assert "billzebub-turnstile" not in csp
        assert resp.headers["x-content-type-options"] == "nosniff"
        assert resp.headers["x-frame-options"] == "DENY"
        assert resp.headers["referrer-policy"] == "same-origin"
        assert resp.headers["cache-control"] == "no-cache"

    # Every request gets a distinct cryptographic nonce.
    assert len(set(nonces)) == 3


def test_turnstile_carveout_only_on_signin(tmp_path: Path, spa_web_root: Path) -> None:
    app = create_app(
        Settings(artifact_root=tmp_path / "artifacts", web_root=spa_web_root), FakeDatabase()
    )
    with TestClient(app) as client:
        signin = client.get("/signin")
        signin_slash = client.get("/signin/")
        root = client.get("/")
        other = client.get("/signin-other")
        api_cfg = client.get("/api/auth/config")

    for resp in (signin, signin_slash):
        assert resp.status_code == 200
        csp = resp.headers["content-security-policy"]
        nonce = _extract_nonce(csp)
        assert f'<script nonce="{nonce}" type="module"' in resp.text
        assert f"script-src 'nonce-{nonce}' 'strict-dynamic' {TURNSTILE_ORIGIN}" in csp
        assert f"connect-src 'self' {TURNSTILE_ORIGIN}" in csp
        assert f"frame-src {TURNSTILE_ORIGIN}" in csp
        assert "trusted-types billzebub-turnstile" in csp
        assert "require-trusted-types-for 'script'" in csp
        assert "frame-ancestors 'none'" in csp
        assert "base-uri 'none'" in csp
        assert "object-src 'none'" in csp

    for resp in (root, other, api_cfg):
        csp = resp.headers["content-security-policy"]
        assert TURNSTILE_ORIGIN not in csp
        assert "billzebub-turnstile" not in csp


def test_api_responses_carry_strict_default_none_csp(tmp_path: Path) -> None:
    app = create_app(Settings(artifact_root=tmp_path / "artifacts"), FakeDatabase())
    with TestClient(app) as client:
        for path in ("/health/live", "/api/auth/config", "/api/v1/does-not-exist"):
            resp = client.get(path)
            csp = resp.headers["content-security-policy"]
            assert "default-src 'none'" in csp
            assert "frame-ancestors 'none'" in csp
            assert "base-uri 'none'" in csp
            assert "object-src 'none'" in csp
            assert resp.headers["x-content-type-options"] == "nosniff"
            assert resp.headers["x-frame-options"] == "DENY"


@pytest.mark.parametrize(
    "origin",
    [
        "https://evil.example",
        "https://apps.wuchuan.xyz",
        "https://bill.wuchuan.xyz",
    ],
)
def test_no_cors_headers_on_api_auth_and_preflight(
    tmp_path: Path, spa_web_root: Path, origin: str
) -> None:
    app = create_app(
        Settings(
            artifact_root=tmp_path / "artifacts",
            web_root=spa_web_root,
            development_identity="owner@example.com",
        ),
        FakeDatabase(),
    )
    with TestClient(app) as client:
        responses = [
            client.get("/", headers={"Origin": origin}),
            client.get("/signin", headers={"Origin": origin}),
            client.get("/api/v1/whoami", headers={"Origin": origin}),
            client.get("/api/auth/config", headers={"Origin": origin}),
            client.get("/api/auth/me", headers={"Origin": origin}),
            client.post(
                "/api/auth/signin/request-code",
                json={"email": "owner@example.com"},
                headers={"Origin": origin, "x-billzebub-csrf": "1"},
            ),
            client.options(
                "/api/v1/whoami",
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "GET",
                    "Access-Control-Request-Headers": "authorization, x-billzebub-csrf",
                },
            ),
            client.options(
                "/api/auth/signin/request-code",
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "content-type, x-billzebub-csrf",
                },
            ),
        ]
    for resp in responses:
        cors_headers = [name for name in resp.headers if name.lower().startswith("access-control-")]
        assert cors_headers == [], f"unexpected CORS headers on {resp.request.url}: {cors_headers}"


def test_auth_endpoints_enforce_rate_limits_with_retry_after(tmp_path: Path) -> None:
    app = create_app(
        Settings(
            artifact_root=tmp_path / "artifacts",
            trust_tailscale_headers=True,
            tailscale_allowed_logins=("owner@example.com",),
            auth_rate_limit_per_10min=2,
        ),
        FakeDatabase(),
        auth_rate_limiter=AuthRateLimiter(limit=2, window_s=600),
    )
    origin_headers = {
        "Origin": "http://testserver",
        "Content-Type": "application/json",
        "x-billzebub-csrf": "bzb-spa",
        "Tailscale-User-Login": "owner@example.com",
        "Tailscale-User-Name": "Owner",
    }
    token_id = uuid4()
    cases: list[tuple[str, str, dict[str, object] | None, dict[str, str]]] = [
        ("POST", "/api/auth/signin/request-code", {"email": "a@example.com"}, origin_headers),
        (
            "POST",
            "/api/auth/signin/verify-code",
            {"email": "a@example.com", "code": "123456"},
            origin_headers,
        ),
        ("POST", "/api/auth/step-up/request-code", None, origin_headers),
        ("POST", "/api/auth/step-up/verify-code", {"code": "123456"}, origin_headers),
        (
            "POST",
            "/api/auth/device-token/request-code",
            {"email": "a@example.com"},
            origin_headers,
        ),
        (
            "POST",
            "/api/auth/device-token/verify-code",
            {"email": "a@example.com", "code": "123456", "device_name": "iPhone"},
            origin_headers,
        ),
        ("POST", "/api/auth/token-session", None, {}),
        ("POST", "/api/auth/signout", None, origin_headers),
        ("POST", f"/api/v1/device-tokens/{token_id}/revoke", None, origin_headers),
    ]
    with TestClient(app) as client:
        for method, path, payload, headers in cases:
            for _ in range(2):
                resp = client.request(method, path, json=payload, headers=headers)
                assert resp.status_code != 429, f"premature 429 on {method} {path}"
            limited = client.request(method, path, json=payload, headers=headers)
            assert limited.status_code == 429, (
                f"expected 429 on {method} {path}, got {limited.status_code}"
            )
            assert int(limited.headers["retry-after"]) >= 1
            assert limited.json()["detail"] == "rate_limited"


def test_upload_and_ingestion_endpoints_enforce_rate_limits_with_retry_after(
    tmp_path: Path,
) -> None:
    from typing import Any, cast

    class FakeImports:
        def dismiss_failed(self) -> int:
            return 0

        def dismiss(self, _extraction_id: Any) -> Any:
            raise AssertionError("not expected to succeed")

    class FakeAppleWallet:
        def ingest(self, *_args: Any, **_kwargs: Any) -> Any:
            raise AssertionError("not expected to run")

    class FakeBootstrap:
        def get(self, _account_id: Any) -> Any:
            return None

    app = create_app(
        Settings(
            artifact_root=tmp_path / "artifacts",
            trust_tailscale_headers=True,
            tailscale_allowed_logins=("owner@example.com",),
            upload_rate_limit_per_10min=2,
        ),
        FakeDatabase(),
        import_catalog=cast(Any, FakeImports()),
        account_bootstrap=cast(Any, FakeBootstrap()),
        apple_wallet_ingestion=cast(Any, FakeAppleWallet()),
        upload_rate_limiter=AuthRateLimiter(limit=2, window_s=600),
    )
    origin_headers = {
        "Origin": "http://testserver",
        "Content-Type": "application/json",
        "x-billzebub-csrf": "bzb-spa",
        "Tailscale-User-Login": "owner@example.com",
        "Tailscale-User-Name": "Owner",
    }
    account_id = uuid4()
    extraction_id = uuid4()
    with TestClient(app) as client:
        # 1. Reconcile endpoint
        for _ in range(2):
            resp = client.post(
                f"/api/v1/ingestions/financial-accounts/{account_id}/reconcile",
                headers=origin_headers,
            )
            assert resp.status_code != 429
        limited = client.post(
            f"/api/v1/ingestions/financial-accounts/{account_id}/reconcile",
            headers=origin_headers,
        )
        assert limited.status_code == 429
        assert int(limited.headers["retry-after"]) >= 1

        # 2. Imports dismiss endpoints share the imports-dismiss upload bucket
        for _ in range(2):
            resp = client.post("/api/v1/imports/dismiss-failed", headers=origin_headers)
            assert resp.status_code == 200
        limited_dismiss = client.post(
            f"/api/v1/imports/{extraction_id}/dismiss",
            headers=origin_headers,
        )
        assert limited_dismiss.status_code == 429
        assert int(limited_dismiss.headers["retry-after"]) >= 1

        # 3. Apple Wallet ingestion endpoint (override bearer dependency to isolate upload limiter)
        from fastapi.routing import APIRoute

        from billzebub.tokens import TokenPrincipal

        wallet_route = next(
            route
            for route in app.routes
            if isinstance(route, APIRoute) and route.path == "/api/v1/ingestions/apple-wallet"
        )
        wallet_dep = wallet_route.dependant.dependencies[0].call
        assert wallet_dep is not None
        app.dependency_overrides[wallet_dep] = lambda: TokenPrincipal(
            token_id=uuid4(),
            actor_id=uuid4(),
            scopes=frozenset(),
        )
        for _ in range(2):
            resp = client.post(
                "/api/v1/ingestions/apple-wallet",
                content=b"not-json",
                headers={"Content-Type": "text/plain"},
            )
            assert resp.status_code == 415
        limited_wallet = client.post(
            "/api/v1/ingestions/apple-wallet",
            content=b"{}",
            headers={"Content-Type": "application/json"},
        )
        assert limited_wallet.status_code == 429
        assert int(limited_wallet.headers["retry-after"]) >= 1
