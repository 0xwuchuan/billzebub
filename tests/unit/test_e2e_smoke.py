from __future__ import annotations

from typing import Any

import pytest
from scripts import e2e_smoke
from scripts.e2e_smoke import RequestBudget, Smoke, server_time_ms


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def test_request_budget_never_exceeds_the_window_limit() -> None:
    clock = _Clock()
    budget = RequestBudget(limit=5, clock=clock.time, sleep=clock.sleep)
    for _ in range(12):
        budget.acquire()
        clock.now += 1.0

    assert clock.slept
    assert sum(clock.slept) >= 60  # 12 requests at 5/minute span at least three windows


def test_request_budget_does_not_sleep_under_the_limit() -> None:
    clock = _Clock()
    budget = RequestBudget(limit=5, clock=clock.time, sleep=clock.sleep)
    for _ in range(5):
        budget.acquire()

    assert clock.slept == []


@pytest.mark.parametrize(
    ("header", "expected"),
    [("app;dur=12.5", 12.5), ("db;dur=1, app;dur=3.25", 3.25), ("other;dur=9", None), (None, None)],
)
def test_server_time_ms_reads_the_app_entry(header: str | None, expected: float | None) -> None:
    headers = {} if header is None else {"Server-Timing": header}

    assert server_time_ms(headers) == expected


class _FakeServer(Smoke):
    """In-memory stand-in for the categorize routes."""

    def __init__(
        self,
        *,
        fail_on_put: int | None = None,
        slow_ms: float = 20.0,
        honors_marker: bool = True,
        provisional_first: bool = False,
    ) -> None:
        super().__init__("http://fake", "t")
        self.category = "cat-original"
        self.version = 1
        self.puts: list[tuple[str, bool]] = []
        self.fail_on_put = fail_on_put
        self.slow_ms = slow_ms
        self.honors_marker = honors_marker
        self.provisional_first = provisional_first

    def request(
        self,
        method: str,
        path: str,
        *,
        payload: Any = None,
        headers: dict[str, str] | None = None,
        bearer: bool = True,
    ) -> tuple[int, Any, Any]:
        etag = f'"transaction:tx:v{self.version}"'
        body = {"id": "tx", "category_splits": [{"id": self.category, "name": "Groceries"}]}
        if path == "/api/v1/transactions":
            item = {
                **body,
                "kind": "expense",
                "reviews": [],
                "posted_amount": {"amount": "-12.34", "currency": "SGD"},
            }
            provisional = {
                "id": "claim-provisional",
                "kind": "expense",
                "reviews": [],
                "posted_amount": {"amount": "0", "currency": "SGD"},
                "category_splits": [{"id": "cat-original", "name": "Groceries"}],
            }
            items = [provisional, item] if self.provisional_first else [item]
            return 200, {"items": items}, {}
        if method == "GET":
            return 200, body, {"ETag": etag}
        assert headers is not None
        assert headers["If-Match"] == etag
        assert payload is not None
        assert "/claim-provisional/" not in path
        marked = headers.get("X-Billzebub-Smoke") == "1"
        self.puts.append((payload["category_id"], marked))
        if self.fail_on_put == len(self.puts):
            return 500, None, {}
        if not (marked and self.honors_marker) or payload["category_id"] == self.category:
            self.category = payload["category_id"]
        else:
            return 400, None, {}
        self.version += 1
        return (
            200,
            {"id": "tx", "category_splits": [{"id": self.category, "name": "x"}]},
            {
                "ETag": f'"transaction:tx:v{self.version}"',
                "Server-Timing": f"app;dur={self.slow_ms}",
            },
        )


def test_categorize_latency_marks_every_sample_and_keeps_the_category(
    capsys: pytest.CaptureFixture[str],
) -> None:
    smoke = _FakeServer()

    smoke.categorize_latency()

    assert smoke.category == "cat-original"
    assert smoke.puts == [("cat-original", True)] * e2e_smoke.CATEGORIZE_SAMPLES
    output = capsys.readouterr().out
    assert "categorize server time: p50=20.0ms p95=20.0ms" in output
    assert "round trip" in output


def test_categorize_latency_stops_on_a_failed_sample() -> None:
    smoke = _FakeServer(fail_on_put=2)

    with pytest.raises(AssertionError, match="categorize HTTP 500"):
        smoke.categorize_latency()

    assert smoke.category == "cat-original"
    assert len(smoke.puts) == 2


def test_categorize_latency_fails_when_the_server_rejects_the_marker() -> None:
    smoke = _FakeServer()
    smoke.honors_marker = True
    original = smoke.request

    def rejecting(method: str, path: str, **kwargs: Any) -> tuple[int, Any, Any]:
        if method == "PUT":
            return 403, None, {}
        return original(method, path, **kwargs)

    smoke.request = rejecting  # type: ignore[method-assign]

    with pytest.raises(AssertionError, match="categorize HTTP 403"):
        smoke.categorize_latency()


def test_categorize_latency_fails_when_server_time_exceeds_the_budget() -> None:
    smoke = _FakeServer(slow_ms=e2e_smoke.CATEGORIZE_SERVER_P95_BUDGET_MS + 50)

    with pytest.raises(AssertionError, match="server p95"):
        smoke.categorize_latency()

    assert smoke.category == "cat-original"


def test_categorize_latency_skips_provisional_claims() -> None:
    smoke = _FakeServer(provisional_first=True)

    smoke.categorize_latency()

    assert len(smoke.puts) == e2e_smoke.CATEGORIZE_SAMPLES


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        ({"posted_amount": {"amount": "0", "currency": "SGD"}}, True),
        ({"posted_amount": {"amount": "0.00", "currency": "SGD"}}, True),
        ({"posted_amount": {"amount": "-12.34", "currency": "SGD"}}, False),
        ({}, True),
    ],
)
def test_is_provisional_uses_the_zero_posted_amount(
    item: dict[str, object], expected: bool
) -> None:
    assert e2e_smoke.is_provisional(item) is expected
