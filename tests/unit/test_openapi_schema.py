"""Fail CI when the checked-in openapi.json drifts from the FastAPI app."""

from __future__ import annotations

import json
from pathlib import Path

from billzebub.api import create_app
from billzebub.config import Settings

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "openapi.json"


def test_checked_in_openapi_matches_app() -> None:
    assert SCHEMA_PATH.is_file(), "openapi.json is missing; run 'make openapi'"
    app = create_app(Settings())
    expected = json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n"
    actual = SCHEMA_PATH.read_text(encoding="utf-8")
    assert actual == expected, "openapi.json is out of date; run 'make openapi'"
