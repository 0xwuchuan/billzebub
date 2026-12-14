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

    def __init__(self, *, fail_on_put: int | None = None, slow_ms: float = 20.0) -> None:
        super().__init__("http://fake", "t")
        self.category = "cat-original"
        self.version = 1
        self.puts: list[str] = []
        self.fail_on_put = fail_on_put
        self.slow_ms = slow_ms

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
        if path == "/api/v1/categories":
            items = [
                {"id": "cat-original", "name": "Groceries", "active": True},
                {"id": "cat-none", "name": "Uncategorized", "active": True},
                {"id": "cat-other", "name": "Dining", "active": True},
            ]
            return 200, {"items": items}, {}
        if path == "/api/v1/transactions":
            item = {
                "id": "tx",
                "kind": "expense",
                "reviews": [],
                "category_splits": [{"id": self.category, "name": "Groceries"}],
            }
            return 200, {"items": [item]}, {}
        if method == "GET":
            return 200, {}, {"ETag": etag}
        assert headers is not None
        assert headers["If-Match"] == etag
        assert payload is not None
        self.puts.append(payload["category_id"])
        if self.fail_on_put == len(self.puts):
            return 500, None, {}
        self.category = payload["category_id"]
        self.version += 1
        return (
            200,
            {"id": "tx", "category_splits": []},
            {
                "ETag": f'"transaction:tx:v{self.version}"',
                "Server-Timing": f"app;dur={self.slow_ms}",
            },
        )


def test_categorize_latency_alternates_and_ends_on_the_original_category(
    capsys: pytest.CaptureFixture[str],
) -> None:
    smoke = _FakeServer()

    smoke.categorize_latency()

    assert smoke.category == "cat-original"
    assert smoke.puts == ["cat-other", "cat-original"] * (e2e_smoke.CATEGORIZE_SAMPLES // 2)
    output = capsys.readouterr().out
    assert "categorize server time: p50=20.0ms p95=20.0ms" in output
    assert "round trip" in output


def test_categorize_latency_restores_the_original_when_a_sample_fails() -> None:
    smoke = _FakeServer(fail_on_put=2)

    with pytest.raises(AssertionError, match="categorize HTTP 500"):
        smoke.categorize_latency()

    assert smoke.category == "cat-original"
    assert smoke.puts == ["cat-other", "cat-original", "cat-original"]


def test_categorize_latency_fails_when_server_time_exceeds_the_budget() -> None:
    smoke = _FakeServer(slow_ms=e2e_smoke.CATEGORIZE_SERVER_P95_BUDGET_MS + 50)

    with pytest.raises(AssertionError, match="server p95"):
        smoke.categorize_latency()

    assert smoke.category == "cat-original"
