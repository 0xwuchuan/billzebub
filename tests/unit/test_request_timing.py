from __future__ import annotations

import logging
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from billzebub.request_timing import RequestTimingMiddleware


def _app() -> FastAPI:
    app = FastAPI()

    @app.get("/items/{item_id}")
    def item(item_id: str) -> dict[str, str]:
        return {"id": item_id}

    @app.get("/health/ready")
    def ready() -> dict[str, bool]:
        return {"ok": True}

    app.add_middleware(RequestTimingMiddleware)
    return app


def test_logs_route_template_status_and_duration_only(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="billzebub.request"):
        response = TestClient(_app()).get(
            "/items/secret-id-123?token=query-secret",
            headers={"Authorization": "Bearer bzp_v1_secret"},
        )

    assert response.status_code == 200
    [message] = caplog.messages
    assert re.fullmatch(
        r"request method=GET route=/items/\{item_id\} status=200 duration_ms=\d+\.\d", message
    )
    assert "secret" not in message


def test_adds_server_timing_header() -> None:
    response = TestClient(_app()).get("/items/1")

    assert re.fullmatch(r"app;dur=\d+\.\d", response.headers["server-timing"])


def test_unmatched_routes_log_a_fixed_label(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="billzebub.request"):
        response = TestClient(_app()).get("/nope/with-an-id-9f8e")

    assert response.status_code == 404
    assert "route=unmatched status=404" in caplog.messages[0]
    assert "9f8e" not in caplog.messages[0]


def test_health_probes_are_not_logged(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="billzebub.request"):
        TestClient(_app()).get("/health/ready")

    assert caplog.messages == []
