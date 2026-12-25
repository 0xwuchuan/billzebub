from __future__ import annotations

import hashlib
import json
import re
import stat
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from scripts.e2e_smoke import assert_safe_json
from sqlalchemy import select

from billzebub.api import HUMAN_ONLY_ROUTES, TOKEN_ROUTE_SCOPES, create_app
from billzebub.api_tokens import (
    ApiTokenAuthenticationError,
    ApiTokenManager,
    ApiTokenScope,
    IssuedApiToken,
)
from billzebub.api_tokens_cli import main
from billzebub.config import Settings
from billzebub.identity import OwnerIdentity
from billzebub.owner_actors import OwnerActors
from billzebub.persistence.database import Database
from billzebub.persistence.models import (
    ApiToken,
    ApiTokenSession,
    AuditActor,
    DurableJob,
    Extraction,
    PendingReview,
    SourceArtifact,
)

pytestmark = pytest.mark.integration
OWNER = "owner@example.test"
CSRF = {
    "Origin": "http://testserver",
    "Content-Type": "application/json",
    "X-Billzebub-CSRF": "bzb-spa",
}
HUMAN = {**CSRF, "Tailscale-User-Login": OWNER, "Tailscale-User-Name": "Synthetic Owner"}


@dataclass
class Harness:
    app: FastAPI
    client: TestClient
    manager: ApiTokenManager
    now: list[datetime]

    def issue(self, *scopes: ApiTokenScope, expires_at: datetime | None = None) -> IssuedApiToken:
        return self.manager.create(
            OWNER, "Synthetic agent", frozenset(scopes or ApiTokenScope), expires_at
        )


@pytest.fixture
def harness(database: Database, tmp_path: Path) -> Iterator[Harness]:
    now = [datetime.now(UTC)]
    manager = ApiTokenManager(database, clock=lambda: now[0])
    app = create_app(
        Settings(
            trust_tailscale_headers=True,
            tailscale_allowed_logins=(OWNER,),
            artifact_root=tmp_path / "artifacts",
            statement_inbox_root=tmp_path / "inbox",
            statement_password_root=tmp_path / "passwords",
        ),
        database,
        api_tokens=manager,
    )
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        yield Harness(app, client, manager, now)


def bearer(token: IssuedApiToken) -> dict[str, str]:
    return {"Authorization": f"Bearer {token.plaintext}"}


def test_hash_metadata_revocation_and_session_parent(harness: Harness, database: Database) -> None:
    token = harness.issue()
    cookie, expires = harness.manager.create_session(token.id)
    assert expires == harness.now[0] + timedelta(minutes=30)
    assert token.plaintext not in repr(token)
    with database.read() as session:
        stored = session.get(ApiToken, token.id)
        assert stored is not None
        assert stored.token_digest == hashlib.sha256(token.plaintext.encode()).digest()
        stored_session = session.scalar(select(ApiTokenSession))
        assert stored_session is not None
        assert stored_session.session_digest == hashlib.sha256(cookie.encode()).digest()
    assert harness.manager.authenticate(token.plaintext, "127.0.0.2").via == "bearer"
    assert harness.manager.authenticate_session(cookie, "127.0.0.3").via == "session"
    record = harness.manager.list()[0]
    # last_used is throttled: the session auth seconds later does not rewrite it.
    assert record.last_used_ip == "127.0.0.2"
    assert record.last_used_at == harness.now[0]
    assert not hasattr(record, "token_digest")
    assert token.plaintext not in repr(record)
    # Even a direct parent revocation, without touching sessions, closes access.
    with database.transaction() as session:
        stored = session.get(ApiToken, token.id)
        assert stored is not None
        stored.revoked_at = harness.now[0]
    with pytest.raises(ApiTokenAuthenticationError):
        harness.manager.authenticate_session(cookie, "127.0.0.1")
    assert harness.manager.list() == ()
    assert len(harness.manager.list(include_revoked=True)) == 1


def test_expired_revoked_unknown_and_scope_denials(harness: Harness) -> None:
    token = harness.issue(ApiTokenScope.READ, expires_at=harness.now[0] + timedelta(seconds=20))
    client = harness.client
    assert client.get("/api/v1/whoami", headers=bearer(token)).status_code == 200
    denied = client.post("/api/v1/categories", headers=bearer(token), json={"name": "test"})
    assert denied.status_code == 403
    assert denied.json()["detail"] == "api_token_scope_insufficient"
    writer = harness.issue(ApiTokenScope.WRITE)
    reconcile = f"/api/v1/ingestions/financial-accounts/{uuid4()}/reconcile"
    assert client.post(reconcile, headers=bearer(writer)).status_code == 403
    harness.now[0] += timedelta(seconds=20)
    assert client.get("/api/v1/whoami", headers=bearer(token)).status_code == 401
    assert harness.manager.revoke(writer.id)
    assert not harness.manager.revoke(writer.id)
    assert client.get("/api/v1/whoami", headers=bearer(writer)).status_code == 401
    for value in (
        "",
        "Basic xyz",
        "Bearer bzb_v1_abcdef",
        "Bearer bzp_v1_invalid",
        "Bearer bzp_v1_" + "0" * 12 + "_" + "a" * 43,
    ):
        assert (
            client.get("/api/v1/whoami", headers={**HUMAN, "Authorization": value}).status_code
            == 401
        )
    stranger = harness.manager.create("removed@example.test", "removed", frozenset(ApiTokenScope))
    assert client.get("/api/v1/whoami", headers=bearer(stranger)).status_code == 401


@pytest.mark.parametrize("via", ["bearer", "session"])
@pytest.mark.parametrize(("method", "path"), sorted(HUMAN_ONLY_ROUTES))
def test_all_human_routes_deny_tokens(harness: Harness, via: str, method: str, path: str) -> None:
    token = harness.issue()
    if via == "session":
        cookie, _ = harness.manager.create_session(token.id)
        harness.client.cookies.set("bzb_token_session", cookie)
        headers = CSRF
    else:
        headers = bearer(token)
    path = path.format(token_id=uuid4(), account_id=uuid4(), subscription_id=uuid4())
    response = harness.client.request(method, path, headers=headers, json={})
    assert response.status_code == 403
    assert response.json()["detail"] == "api_token_forbidden"


def test_session_csrf_bearer_precedence_and_logout(harness: Harness) -> None:
    client = harness.client
    token = harness.issue()
    assert client.post("/api/auth/token-session", headers=HUMAN).status_code == 401
    login = client.post("/api/auth/token-session", headers=bearer(token))
    assert login.status_code == 201
    assert set(login.json()) == {"expires_at", "scopes"}
    cookie_header = login.headers["set-cookie"]
    assert "HttpOnly" in cookie_header
    assert "SameSite=strict" in cookie_header
    assert "Path=/" in cookie_header
    assert "Secure" not in cookie_header
    assert "Max-Age=" in cookie_header
    assert token.plaintext not in login.text + cookie_header
    assert client.post("/api/auth/token-session").status_code == 401
    assert client.post("/api/v1/categories", json={"name": "no csrf"}).status_code == 403
    assert (
        client.post("/api/v1/categories", headers=CSRF, json={"name": "session"}).status_code == 201
    )
    assert (
        client.post(
            "/api/v1/categories", headers=bearer(token), json={"name": "bearer"}
        ).status_code
        == 201
    )
    assert client.get("/api/v1/whoami", headers={"Authorization": "Basic nope"}).status_code == 401
    assert client.delete("/api/auth/token-session").status_code == 403
    saved = client.cookies.get("bzb_token_session")
    logout = client.delete("/api/auth/token-session", headers=CSRF)
    assert logout.status_code == 204
    assert "Max-Age=0" in logout.headers["set-cookie"]
    assert saved is not None
    with pytest.raises(ApiTokenAuthenticationError):
        harness.manager.authenticate_session(saved, "127.0.0.1")
    assert (
        client.delete("/api/auth/token-session", headers={**CSRF, **bearer(token)}).status_code
        == 401
    )
    # The human path still requires the original complete CSRF protection.
    assert (
        client.post(
            "/api/v1/categories",
            headers={"Tailscale-User-Login": OWNER},
            json={"name": "human blocked"},
        ).status_code
        == 403
    )
    assert (
        client.post("/api/v1/categories", headers=HUMAN, json={"name": "human"}).status_code == 201
    )


def test_session_expiry_clamp_revocation_and_raw_cookies(
    harness: Harness, database: Database
) -> None:
    token = harness.issue(expires_at=harness.now[0] + timedelta(minutes=5))
    cookie, expires = harness.manager.create_session(token.id)
    assert expires == token.expires_at
    for name in ("bzb_token_session", "arbitrary"):
        harness.client.cookies.clear()
        harness.client.cookies.set(name, token.plaintext)
        assert harness.client.get("/api/v1/whoami").status_code == 401
    harness.client.cookies.clear()
    harness.client.cookies.set("bzb_token_session", cookie)
    harness.now[0] += timedelta(minutes=5)
    assert harness.client.get("/api/v1/whoami", headers=HUMAN).status_code == 401
    long_lived = harness.issue()
    other_cookie, _ = harness.manager.create_session(long_lived.id)
    harness.client.cookies.set("bzb_token_session", other_cookie)
    assert harness.client.get("/api/v1/whoami").status_code == 200
    assert harness.manager.revoke(long_lived.id)
    assert harness.client.get("/api/v1/whoami", headers=HUMAN).status_code == 401
    with database.read() as session:
        rows = session.scalars(
            select(ApiTokenSession).where(ApiTokenSession.token_id == long_lived.id)
        ).all()
        assert rows
        assert all(row.revoked_at == harness.now[0] for row in rows)
    session_token = harness.issue()
    session_cookie, _ = harness.manager.create_session(session_token.id)
    harness.now[0] += timedelta(minutes=30)
    with pytest.raises(ApiTokenAuthenticationError):
        harness.manager.authenticate_session(session_cookie, "127.0.0.1")


def test_rate_limit_shares_bearer_and_session_bucket(database: Database, tmp_path: Path) -> None:
    settings = Settings(
        development_identity=OWNER, artifact_root=tmp_path, api_token_rate_limit_per_minute=2
    )
    app = create_app(settings, database)
    manager = app.state.runtime.api_tokens
    token = manager.create(OWNER, "limit", frozenset(ApiTokenScope))
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        assert client.post("/api/auth/token-session", headers=bearer(token)).status_code == 201
        assert client.get("/api/v1/whoami").status_code == 200
        response = client.get("/api/v1/whoami", headers=bearer(token))
        assert response.status_code == 429
        assert 1 <= int(response.headers["Retry-After"]) <= 60
        assert response.json()["detail"] == "api_token_rate_limited"


def test_secure_session_cookie(harness: Harness) -> None:
    token = harness.issue()
    response = harness.client.post(
        "https://testserver/api/auth/token-session", headers=bearer(token)
    )
    assert response.status_code == 201
    assert "Secure" in response.headers["set-cookie"]


def test_password_audit_and_reconcile(harness: Harness, database: Database) -> None:
    root = harness.app.state.runtime.settings.statement_password_root
    root.mkdir()
    reference = "synthetic-statement-reference"
    fake_value = "synthetic-password-for-api-audit"
    private = root / reference
    private.write_text(fake_value)
    private.chmod(0o600)
    created = harness.client.post(
        "/api/v1/financial-accounts",
        headers=HUMAN,
        json={
            "slug": "synthetic-card",
            "display_name": "Synthetic card",
            "institution": "dbs",
            "kind": "credit_card",
            "default_currency": "SGD",
            "statement_adapter_key": "dbs-credit-card",
            "statement_account_identifier": "synthetic-account",
            "statement_password_secret": reference,
        },
    )
    assert created.status_code == 201
    assert created.json()["password_configured"] is True
    token = harness.issue()
    account_id = created.json()["id"]
    account_path = f"/api/v1/financial-accounts/{account_id}"
    responses = [created]
    for headers in (HUMAN, bearer(token)):
        responses.extend(
            [
                harness.client.get("/api/v1/financial-accounts", headers=headers),
                harness.client.get(account_path, headers=headers),
                harness.client.patch(
                    account_path, headers=headers, json={"display_name": "Updated synthetic"}
                ),
            ]
        )
    for response in responses:
        assert response.status_code in {200, 201}
        assert fake_value not in response.text
        assert reference not in response.text
        assert_safe_json(response.json())
    reconcile = f"/api/v1/ingestions/financial-accounts/{account_id}/reconcile"
    for headers in (bearer(token), HUMAN):
        response = harness.client.post(reconcile, headers=headers)
        assert response.status_code == 202
        assert response.json() == {"enqueued": True}
    missing = harness.client.post(
        f"/api/v1/ingestions/financial-accounts/{uuid4()}/reconcile", headers=bearer(token)
    )
    assert missing.status_code == 404
    with database.read() as session:
        jobs = session.scalars(
            select(DurableJob).where(DurableJob.kind == "reconcile_financial_account")
        ).all()
        assert len(jobs) == 1
        assert jobs[0].payload == {"financial_account_id": account_id}
        assert jobs[0].dedupe_key == account_id
    actors = OwnerActors(database)
    actor_id = actors.resolve(OwnerIdentity(OWNER, "Original human name"))
    assert actors.resolve(OwnerIdentity(OWNER, OWNER)) == actor_id
    with database.read() as session:
        actor = session.get(AuditActor, actor_id)
        assert actor is not None
        assert actor.label == "Original human name"


def test_cli_private_output_metadata_and_failure_cleanup(
    database: Database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("BILLZEBUB_DEVELOPMENT_IDENTITY", OWNER)
    output = tmp_path / "token"
    args = [
        "create",
        "--user",
        OWNER,
        "--name",
        "agent-e2e",
        "--scopes",
        "read,write",
        "--out",
        str(output),
        "--expires-days",
        "1",
    ]
    assert main(args) == 0
    plaintext = output.read_text().strip()
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    manager = ApiTokenManager(database)
    token_id = manager.authenticate(plaintext, "127.0.0.1").token_id
    captured = capsys.readouterr()
    assert plaintext not in captured.out + captured.err
    assert json.loads(captured.out)["id"] == str(token_id)
    assert main(["list"]) == 0
    captured = capsys.readouterr()
    assert plaintext not in captured.out + captured.err
    assert "token_digest" not in captured.out
    assert main(args) == 1
    assert output.read_text().strip() == plaintext
    assert len(manager.list()) == 1
    assert main([*args, "--force"]) == 0
    assert output.read_text().strip() != plaintext
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    assert main(["revoke", str(token_id)]) == 0
    assert main(["list", "--all"]) == 0
    assert plaintext not in capsys.readouterr().out
    # O_EXCL/O_NOFOLLOW rejects symlinks; --force replaces the link, never its target.
    target = tmp_path / "target"
    target.write_text("untouched synthetic content")
    output.unlink()
    output.symlink_to(target)
    assert main(args) == 1
    assert main([*args, "--force"]) == 0
    assert not output.is_symlink()
    assert target.read_text() == "untouched synthetic content"
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    assert main([*args[:-2], "--out", str(tmp_path / "absent" / "token")]) == 1
    assert main([*args, "--user", "outsider@example.test"]) == 1


@pytest.mark.parametrize(("method", "path"), sorted(TOKEN_ROUTE_SCOPES))
def test_every_allowed_route_enforces_its_scope(harness: Harness, method: str, path: str) -> None:
    required = TOKEN_ROUTE_SCOPES[method, path]
    token = harness.issue(
        ApiTokenScope.WRITE if required == ApiTokenScope.READ else ApiTokenScope.READ
    )
    path = re.sub(r"\{[^}]+\}", str(uuid4()), path)
    response = harness.client.request(method, path, headers=bearer(token), json={})
    assert response.status_code == 403
    assert response.json()["detail"] == "api_token_scope_insufficient"


def test_dynamic_diagnostics_are_filtered_at_every_response_seam(
    harness: Harness, database: Database
) -> None:
    artifact_id, extraction_id, review_id = uuid4(), uuid4(), uuid4()
    sentinel = "synthetic-sensitive-diagnostic"
    context = {
        "nested": [{"statement_password_secret": sentinel}],
        "raw_description": "synthetic raw statement description",
    }
    with database.transaction() as session:
        session.add(
            SourceArtifact(
                id=artifact_id,
                sha256="a" * 64,
                size=0,
                media_type="application/pdf",
                content_path="synthetic-unused-path",
                captured_at=harness.now[0],
            )
        )
        session.flush()
        session.add(
            Extraction(
                id=extraction_id,
                artifact_id=artifact_id,
                parser_version="synthetic",
                status="failed",
                failure_code="synthetic_failure",
                validation_report=context,
            )
        )
        session.add(
            PendingReview(
                id=review_id,
                subject_type="extraction",
                subject_id=extraction_id,
                condition_code="synthetic_failure",
                severity="attention",
                status="pending",
                allowed_decisions=["retry"],
                context=context,
            )
        )
    token = harness.issue()
    for headers in (HUMAN, bearer(token)):
        for path in (
            "/api/v1/reviews",
            f"/api/v1/reviews/{review_id}",
            "/api/v1/imports",
            f"/api/v1/imports/{extraction_id}",
        ):
            response = harness.client.get(path, headers=headers)
            assert response.status_code == 200
            assert sentinel not in response.text
            assert_safe_json(response.json())
            if headers != HUMAN:
                assert "synthetic raw statement description" not in response.text
    dismissed = harness.client.post(
        f"/api/v1/imports/{extraction_id}/dismiss", headers=bearer(token)
    )
    assert dismissed.status_code == 200
    assert dismissed.json()["validation_report"] == {}


def test_credential_responses_are_never_gzipped(harness: Harness) -> None:
    gzip = {"Accept-Encoding": "gzip"}
    client = harness.client
    issued = []
    for index in range(8):
        response = client.post(
            "/api/v1/tokens",
            headers={**HUMAN, **gzip},
            json={"name": f"synthetic-{index}", "kind": "agent", "scopes": ["agent:read"]},
        )
        assert response.status_code == 201, response.text
        assert "content-encoding" not in response.headers
        issued.append(response.json()["id"])
    listing = client.get("/api/v1/tokens", headers={**HUMAN, **gzip})
    assert listing.status_code == 200
    # Large enough that the gzip layer would compress it if it were not excluded.
    assert len(listing.content) > 500
    assert "content-encoding" not in listing.headers
    rotated = client.post(f"/api/v1/tokens/{issued[0]}/rotate", headers={**HUMAN, **gzip})
    assert rotated.status_code in {200, 201}, rotated.text
    assert "content-encoding" not in rotated.headers
    revoked = client.post(f"/api/v1/tokens/{issued[1]}/revoke", headers={**HUMAN, **gzip})
    assert revoked.status_code < 300, revoked.text
    assert "content-encoding" not in revoked.headers

    token = harness.issue()
    session = client.post("/api/auth/token-session", headers={**bearer(token), **gzip})
    assert session.status_code == 201
    assert "content-encoding" not in session.headers
    logout = client.delete("/api/auth/token-session", headers={**CSRF, **gzip})
    assert logout.status_code == 204
    assert "content-encoding" not in logout.headers


def test_cli_stdout_pipe_writes_token_and_refuses_terminal(
    database: Database,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("BILLZEBUB_DEVELOPMENT_IDENTITY", OWNER)
    args = [
        "create",
        "--user",
        OWNER,
        "--name",
        "agent-e2e",
        "--scopes",
        "read,write",
        "--out",
        "-",
    ]
    manager = ApiTokenManager(database)

    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    capsys.readouterr()
    assert main(args) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "terminal" in captured.err
    assert manager.list() == ()

    monkeypatch.setattr(sys.stdout, "isatty", lambda: False)
    assert main(args) == 0
    captured = capsys.readouterr()
    lines = captured.out.splitlines(keepends=True)
    assert len(lines) == 1
    assert lines[0].endswith("\n")
    plaintext = lines[0].rstrip("\n")
    token_id = manager.authenticate(plaintext, "127.0.0.1").token_id
    metadata = json.loads(captured.err)
    assert metadata["id"] == str(token_id)
    assert metadata["out"] == "-"
    assert plaintext not in captured.err
    assert len(manager.list()) == 1


def test_last_used_is_written_at_most_every_five_minutes(
    harness: Harness, database: Database
) -> None:
    token = harness.issue()
    cookie, _expires = harness.manager.create_session(token.id)
    start = harness.now[0]

    def stored() -> tuple[datetime | None, str | None]:
        with database.read() as session:
            row = session.get(ApiToken, token.id)
            assert row is not None
            return row.last_used_at, row.last_used_ip

    harness.manager.authenticate(token.plaintext, "127.0.0.1")
    assert stored() == (start, "127.0.0.1")

    harness.now[0] = start + timedelta(minutes=4)
    harness.manager.authenticate(token.plaintext, "127.0.0.2")
    harness.manager.authenticate_session(cookie, "127.0.0.3")
    assert stored() == (start, "127.0.0.1")

    harness.now[0] = start + timedelta(minutes=5)
    harness.manager.authenticate_session(cookie, "127.0.0.4")
    assert stored() == (start + timedelta(minutes=5), "127.0.0.4")
