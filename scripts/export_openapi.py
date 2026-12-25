"""Export the FastAPI OpenAPI schema to openapi.json deterministically."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from billzebub.api import create_app
from billzebub.config import Settings

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = ROOT / "openapi.json"


def render_openapi() -> str:
    app = create_app(Settings())
    document = app.openapi()
    return json.dumps(document, indent=2, sort_keys=True) + "\n"


def main(argv: list[str]) -> int:
    rendered = render_openapi()
    if "--check" in argv:
        if not SCHEMA_PATH.is_file():
            sys.stderr.write(f"missing {SCHEMA_PATH}; run 'make openapi'\n")
            return 1
        current = SCHEMA_PATH.read_text(encoding="utf-8")
        if current != rendered:
            sys.stderr.write(
                "openapi.json is out of date with the FastAPI app; run 'make openapi'\n"
            )
            return 1
        return 0
    SCHEMA_PATH.write_text(rendered, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
