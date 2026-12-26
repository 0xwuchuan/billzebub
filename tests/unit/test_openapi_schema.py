"""Fail CI when the checked-in openapi.json drifts from the FastAPI app."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

from billzebub.api import create_app
from billzebub.config import Settings

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT / "openapi.json"
SCRIPT_PATH = ROOT / "scripts" / "export_openapi.py"


def _load_export_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("export_openapi", SCRIPT_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_checked_in_openapi_matches_app() -> None:
    assert SCHEMA_PATH.is_file(), "openapi.json is missing; run 'make openapi'"
    app = create_app(Settings())
    expected = json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n"
    actual = SCHEMA_PATH.read_text(encoding="utf-8")
    assert actual == expected, "openapi.json is out of date; run 'make openapi'"


def test_openapi_check_script_passes_and_fails_on_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    script = _load_export_script()
    assert script.main(["--check"]) == 0

    drifted = tmp_path / "openapi.json"
    drifted.write_text('{"openapi": "3.1.0", "paths": {}}\n', encoding="utf-8")
    monkeypatch.setattr(script, "SCHEMA_PATH", drifted)
    assert script.main(["--check"]) == 1
    assert "out of date" in capsys.readouterr().err

    missing = tmp_path / "missing.json"
    monkeypatch.setattr(script, "SCHEMA_PATH", missing)
    assert script.main(["--check"]) == 1
    assert "missing" in capsys.readouterr().err
