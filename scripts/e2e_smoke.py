"""Stdlib-only deployed-app smoke test. Credentials are read only from a file."""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import statistics
import time
import urllib.error
import urllib.request
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

# Keep the standalone fallback synchronized with the API policy in a unit test.
HUMAN_ONLY_ROUTES_MIRROR = frozenset(
    {
        ("GET", "/api/v1/tokens"),
        ("POST", "/api/v1/tokens"),
        ("POST", "/api/v1/tokens/{token_id}/rotate"),
        ("POST", "/api/v1/tokens/{token_id}/revoke"),
        ("POST", "/api/v1/financial-accounts"),
        ("POST", "/api/v1/financial-accounts/{account_id}/aliases"),
        ("POST", "/api/v1/push-subscriptions"),
        ("DELETE", "/api/v1/push-subscriptions/{subscription_id}"),
        ("POST", "/api/v1/push-subscriptions/{subscription_id}/test"),
        ("GET", "/api/v1/device-tokens"),
        ("POST", "/api/v1/device-tokens/{token_id}/revoke"),
    }
)
READ_PATHS = tuple(
    f"/api/v1/{name}"
    for name in (
        "whoami",
        "transactions",
        "reviews",
        "categories",
        "financial-accounts",
        "imports",
        "payment-dues",
        "recurrings",
    )
)


def percentiles(samples: list[float]) -> tuple[float, float]:
    """Median and linearly interpolated inclusive 95th percentile, in milliseconds."""
    if not samples:
        raise ValueError("latency samples are required")
    if len(samples) == 1:
        return samples[0], samples[0]
    return statistics.median(samples), statistics.quantiles(samples, n=100, method="inclusive")[94]


# The server's token limit is 120 requests/minute, shared with browser sessions.
MAX_REQUESTS_PER_MINUTE = 90
CATEGORIZE_SAMPLES = 3
CATEGORIZE_SERVER_P95_BUDGET_MS = 300.0
_SERVER_TIMING = re.compile(r"(?:^|[,\s])app;dur=([0-9.]+)")


class RequestBudget:
    """Sliding-window pacing that keeps a run well under the server's rate limit."""

    def __init__(
        self,
        limit: int = MAX_REQUESTS_PER_MINUTE,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._limit = limit
        self._clock = clock
        self._sleep = sleep
        self._sent: deque[float] = deque()

    def acquire(self) -> None:
        now = self._clock()
        while self._sent and self._sent[0] <= now - 60:
            self._sent.popleft()
        if len(self._sent) >= self._limit:
            self._sleep(self._sent[0] + 60 - now)
            now = self._clock()
            while self._sent and self._sent[0] <= now - 60:
                self._sent.popleft()
        self._sent.append(now)


def is_provisional(item: dict[str, Any]) -> bool:
    """A provisional Shortcut claim has no Transaction row; the list API shows it with posted 0.

    Confirmed Transactions always have a nonzero Posted Amount (database constraint), so a
    zero posted amount identifies a claim-only row, which categorizing cannot target.
    """
    amount = item.get("posted_amount")
    if not isinstance(amount, dict):
        return True
    try:
        return float(amount["amount"]) == 0
    except (KeyError, TypeError, ValueError):
        return True


def server_time_ms(headers: Any) -> float | None:
    """Server time from the Server-Timing header, which excludes the network round trip."""
    value = headers.get("Server-Timing") if headers is not None else None
    match = _SERVER_TIMING.search(value) if value else None
    return float(match.group(1)) if match else None


def redact(text: str, token: str) -> str:
    if token:
        text = text.replace(token, "[REDACTED]")
    return re.sub(r"bzp_v1_[A-Za-z0-9_-]+", "[REDACTED]", text)


def assert_safe_json(value: Any) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if "password" in key.casefold() or "secret" in key.casefold():
                if key != "password_configured" or not isinstance(item, bool):
                    raise AssertionError("response contains a forbidden credential property")
            assert_safe_json(item)
    elif isinstance(value, list):
        for item in value:
            assert_safe_json(item)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> None:
        # Never forward a bearer credential to a redirect target.
        return None


class Smoke:
    def __init__(self, url: str, token: str) -> None:
        self.url = url.rstrip("/")
        self.token = token
        self.failures = 0
        self.opener = urllib.request.build_opener(NoRedirect())
        self.budget = RequestBudget()

    def request(
        self,
        method: str,
        path: str,
        *,
        payload: Any = None,
        headers: dict[str, str] | None = None,
        bearer: bool = True,
    ) -> tuple[int, Any, Any]:
        self.budget.acquire()
        outgoing = {"Accept": "application/json"}
        if bearer:
            outgoing["Authorization"] = f"Bearer {self.token}"
        if payload is not None:
            outgoing["Content-Type"] = "application/json"
        outgoing.update(headers or {})
        request = urllib.request.Request(
            self.url + path,
            method=method,
            headers=outgoing,
            data=None if payload is None else json.dumps(payload).encode(),
        )
        try:
            response = self.opener.open(request, timeout=30)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            body = response.read()
            result = json.loads(body) if body else None
            return response.code, result, response.headers

    def check(self, label: str, action: Callable[[], None]) -> None:
        try:
            action()
        except Exception as error:
            self.failures += 1
            print(f"FAIL {label}: {redact(str(error), self.token)}")
        else:
            print(f"PASS {label}")

    def read(self, path: str, *, bearer: bool = True) -> None:
        code, body, _ = self.request("GET", path, bearer=bearer)
        if code != 200:
            raise AssertionError(f"HTTP {code}")
        assert_safe_json(body)

    def category_round_trip(self) -> None:
        category_path: str | None = None
        etag: str | None = None
        try:
            name = "e2e-smoke-" + secrets.token_hex(6)
            code, created, headers = self.request(
                "POST", "/api/v1/categories", payload={"name": name}
            )
            if code != 201:
                raise AssertionError(f"create HTTP {code}")
            category_path = "/api/v1/categories/" + created["id"]
            etag = headers.get("ETag")
            code, found, headers = self.request("GET", category_path)
            if code != 200 or found["name"] != name:
                raise AssertionError("category read-back failed")
            assert_safe_json(found)
            etag = headers["ETag"]
            code, _, _ = self.request("DELETE", category_path, headers={"If-Match": etag})
            if code != 204:
                raise AssertionError(f"delete HTTP {code}")
            code, _, _ = self.request("GET", category_path)
            if code != 404:
                raise AssertionError("deleted category is still available")
            category_path = None
        finally:
            if category_path is not None:
                if etag is None:
                    _, _, headers = self.request("GET", category_path)
                    etag = headers.get("ETag")
                if etag is not None:
                    code, _, _ = self.request("DELETE", category_path, headers={"If-Match": etag})
                    if code not in {204, 404}:
                        raise AssertionError(f"cleanup HTTP {code}")
                else:
                    raise AssertionError("cleanup could not obtain category ETag")

    def categorize_latency(self) -> None:
        """Time the categorize write path without changing any Category.

        Each sample re-applies the Transaction's current Category with the smoke
        marker, so the server records the Correction as `source=smoke`: merchant
        memory ignores it and no refresh is queued. The server rejects the marker
        if the Category would change, so an older server that ignores the header
        fails the run instead of recategorizing a real Transaction.
        """
        code, page, _ = self.request("GET", "/api/v1/transactions")
        if code != 200:
            raise AssertionError(f"transactions HTTP {code}")
        target = next(
            (
                item
                for item in page["items"]
                if not is_provisional(item)
                and item["kind"] == "expense"
                and not item["reviews"]
                and len(item["category_splits"]) == 1
                and item["category_splits"][0]["name"] != "Uncategorized"
            ),
            None,
        )
        if target is None:
            raise AssertionError("no singly categorized expense to time")
        original = target["category_splits"][0]["id"]
        path = f"/api/v1/transactions/{target['id']}"
        code, _, headers = self.request("GET", path)
        if code != 200:
            raise AssertionError(f"transaction HTTP {code}")
        etag = headers["ETag"]
        round_trips: list[float] = []
        server: list[float] = []
        for _ in range(CATEGORIZE_SAMPLES):
            started = time.perf_counter()
            code, body, headers = self.request(
                "PUT",
                path + "/category",
                payload={"category_id": original},
                headers={"If-Match": etag, "X-Billzebub-Smoke": "1"},
            )
            round_trips.append((time.perf_counter() - started) * 1000)
            if code != 200:
                raise AssertionError(f"categorize HTTP {code}")
            assert_safe_json(body)
            splits = body.get("category_splits", []) if isinstance(body, dict) else []
            if [split.get("id") for split in splits] != [original]:
                raise AssertionError("smoke categorize changed the Category")
            etag = headers["ETag"]
            elapsed = server_time_ms(headers)
            if elapsed is not None:
                server.append(elapsed)
        code, after, _ = self.request("GET", path)
        if code != 200 or [split["id"] for split in after["category_splits"]] != [original]:
            raise AssertionError("transaction Category changed during the smoke run")
        p50, p95 = percentiles(round_trips)
        print(f"categorize round trip: p50={p50:.1f}ms p95={p95:.1f}ms n={len(round_trips)}")
        if not server:
            raise AssertionError("no Server-Timing header on categorize responses")
        server_p50, server_p95 = percentiles(server)
        print(f"categorize server time: p50={server_p50:.1f}ms p95={server_p95:.1f}ms")
        if server_p95 > CATEGORIZE_SERVER_P95_BUDGET_MS:
            raise AssertionError(
                f"categorize server p95 {server_p95:.0f}ms exceeds "
                f"{CATEGORIZE_SERVER_P95_BUDGET_MS:.0f}ms"
            )

    def deny(self, method: str, path: str) -> None:
        path = re.sub(r"\{[^}]+\}", "00000000-0000-0000-0000-000000000000", path)
        # Deliberately includes a synthetic reference; no real password is read.
        payload = (
            {"statement_password_secret": "synthetic-smoke-reference"}  # pragma: allowlist secret
            if path == "/api/v1/financial-accounts"
            else {}
        )
        code, _, _ = self.request(method, path, payload=payload if method != "GET" else None)
        if code not in {401, 403}:
            raise AssertionError(f"expected denial, got HTTP {code}")

    def deny_cookie(self, name: str) -> None:
        code, _, _ = self.request(
            "GET", "/api/v1/whoami", bearer=False, headers={"Cookie": f"{name}={self.token}"}
        )
        if code != 401:
            raise AssertionError(f"expected HTTP 401, got {code}")

    def latency(self, path: str) -> None:
        samples = []
        for _ in range(10):
            started = time.perf_counter()
            self.read(path)
            samples.append((time.perf_counter() - started) * 1000)
        p50, p95 = percentiles(samples)
        print(f"{path}: p50={p50:.1f}ms p95={p95:.1f}ms")

    def run(self) -> int:
        try:
            from billzebub.api import HUMAN_ONLY_ROUTES
        except ImportError:
            human_routes = HUMAN_ONLY_ROUTES_MIRROR
        else:
            human_routes = HUMAN_ONLY_ROUTES
        self.check("readiness", lambda: self.read("/health/ready", bearer=False))
        for path in READ_PATHS[:2]:
            self.check(f"signed-in read {path}", lambda path=path: self.read(path))
        self.check("category write round-trip", self.category_round_trip)
        self.check("categorize latency", self.categorize_latency)
        for method, path in sorted(human_routes):
            self.check(
                f"denial {method} {path}", lambda method=method, path=path: self.deny(method, path)
            )
        # Only the session cookie name is consulted; it must fail closed for a raw
        # token. Other cookie names are ignored, so on a tailnet or loopback dev
        # host the request falls back to the human identity path (covered by tests).
        self.check(
            "raw token cookie bzb_token_session", lambda: self.deny_cookie("bzb_token_session")
        )
        for path in READ_PATHS:
            self.check(f"latency {path}", lambda path=path: self.latency(path))
        return int(self.failures > 0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("token_file", nargs="?", default=os.environ.get("BILLZEBUB_TOKEN_FILE"))
    args = parser.parse_args(argv)
    token = ""
    try:
        url = os.environ["BILLZEBUB_URL"]
        if not url.startswith(("http://", "https://")) or not args.token_file:
            raise ValueError("BILLZEBUB_URL and a token file are required")
        token = Path(args.token_file).read_text().strip()
        if not re.fullmatch(r"bzp_v1_[0-9a-f]{12}_[A-Za-z0-9_-]{43}", token):
            raise ValueError("invalid token file")
        return Smoke(url, token).run()
    except Exception as error:
        print(f"FAIL setup: {redact(str(error), token)}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
