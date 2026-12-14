from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import uuid4

import pytest
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, iter_route_contexts
from pydantic import ValidationError
from scripts.e2e_smoke import HUMAN_ONLY_ROUTES_MIRROR, assert_safe_json, percentiles, redact

from billzebub.api import HUMAN_ONLY_ROUTES, TOKEN_ROUTE_SCOPES, create_app
from billzebub.api_tokens import ApiTokenRateLimiter, ApiTokenScope, parse_scopes
from billzebub.config import Settings


def _has_owner(dependency: Dependant) -> bool:
    return getattr(dependency.call, "__name__", "") in {"owner", "browser_mutation"} or any(
        _has_owner(child) for child in dependency.dependencies
    )


def test_every_owner_route_has_exactly_one_explicit_policy() -> None:
    app = create_app(Settings())
    try:
        owner_routes = {
            (method, route.path)
            for route in iter_route_contexts(app.routes)
            if isinstance(route.original_route, APIRoute) and _has_owner(route.dependant)
            for method in route.methods or ()
        }
        assert owner_routes
        assert not HUMAN_ONLY_ROUTES.intersection(TOKEN_ROUTE_SCOPES)
        assert owner_routes == set(TOKEN_ROUTE_SCOPES) | HUMAN_ONLY_ROUTES
        assert HUMAN_ONLY_ROUTES_MIRROR == HUMAN_ONLY_ROUTES
    finally:
        app.state.runtime.database.close()


def test_openapi_response_schemas_never_expose_password_or_secret_properties() -> None:
    app = create_app(Settings())
    try:
        schema = app.openapi()
    finally:
        app.state.runtime.database.close()
    visited: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for child in node:
                walk(child)
        elif isinstance(node, dict):
            ref = node.get("$ref")
            if ref and ref not in visited:
                visited.add(ref)
                target = schema
                for part in ref.removeprefix("#/").split("/"):
                    target = target[part]
                walk(target)
            for key, value in node.get("properties", {}).items():
                if "password" in key.casefold() or "secret" in key.casefold():
                    assert key == "password_configured"
                    assert value["type"] == "boolean"
            for value in node.values():
                walk(value)

    for path in schema["paths"].values():
        for operation in path.values():
            walk(operation["responses"])
    assert "#/components/schemas/OwnerFinancialAccountWire" in visited


@pytest.mark.parametrize("raw", ["", "unknown", "read,", ",read", "read,,write"])
def test_invalid_scopes(raw: str) -> None:
    with pytest.raises(ValueError, match="scopes"):
        parse_scopes(raw)


def test_scopes_and_session_settings() -> None:
    assert parse_scopes("read,write,read") == {ApiTokenScope.READ, ApiTokenScope.WRITE}
    for minutes in (0, 31):
        with pytest.raises(ValidationError):
            Settings(api_token_session_minutes=minutes)


def test_limiter_sliding_window_and_threads() -> None:
    now = [0.0]
    limiter = ApiTokenRateLimiter(3, clock=lambda: now[0])
    token_id = uuid4()
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: limiter.check(token_id), range(20)))
    assert results.count(0) == 3
    assert results.count(60) == 17
    now[0] = 59.5
    assert limiter.check(token_id) == 1
    assert limiter.check(uuid4()) == 0
    now[0] = 60
    assert limiter.check(token_id) == 0


def test_smoke_percentiles_and_redaction() -> None:
    assert percentiles([10]) == (10, 10)
    assert percentiles(list(range(1, 11))) == (5.5, 9.55)
    with pytest.raises(ValueError, match="samples"):
        percentiles([])
    token = "bzp_v1_" + "a" * 12 + "_" + "b" * 43
    assert token not in redact(f"failed: {token}", token)
    assert "[REDACTED]" in redact(f"failed: {token}", "")
    assert_safe_json({"items": [{"password_configured": True}]})
    # Synthetic sentinel exercises the response audit.
    sentinel = {"statement_password_secret": "synthetic"}  # pragma: allowlist secret
    with pytest.raises(AssertionError, match="credential"):
        assert_safe_json({"items": [sentinel]})
