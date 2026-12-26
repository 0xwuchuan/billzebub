import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from billzebub.api import create_app
from billzebub.config import Settings
from billzebub.web_static import accepted_encodings, cache_control_for

JS = b"console.log('billzebub');\n" * 400
CSS = b".a{color:red}\n" * 400
HTML = b"<!doctype html><main>Billzebub</main>" + b"<!-- pad -->" * 100
SW = b"self.addEventListener('push', () => {});\n" * 40
SVG = b'<svg xmlns="http://www.w3.org/2000/svg">' + b"<g></g>" * 100 + b"</svg>"
PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 8

IMMUTABLE = "public, max-age=31536000, immutable"


class FakeDatabase:
    def ping(self) -> None:
        return None

    def close(self) -> None:
        return None


def _precompress(root: Path) -> None:
    node = shutil.which("node")
    script = Path(__file__).resolve().parents[2] / "web" / "scripts" / "precompress.mjs"
    assert node is not None, "node is needed to precompress test assets"
    assert script.is_file()
    subprocess.run([node, str(script), str(root)], check=True, capture_output=True)


@pytest.fixture
def web_root(tmp_path: Path) -> Path:
    root = tmp_path / "web"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_bytes(HTML)
    (root / "sw.js").write_bytes(SW)
    (root / "icon.svg").write_bytes(SVG)
    (root / "icon-192.png").write_bytes(PNG)
    (root / "assets" / "index-abc123.js").write_bytes(JS)
    (root / "assets" / "index-abc123.css").write_bytes(CSS)
    _precompress(root)
    return root


@pytest.fixture
def client(tmp_path: Path, web_root: Path) -> TestClient:
    app = create_app(
        Settings(artifact_root=tmp_path / "artifacts", web_root=web_root), FakeDatabase()
    )
    return TestClient(app)


def _decode(response_content: bytes, encoding: str | None) -> bytes:
    if encoding == "br":
        node = shutil.which("node")
        assert node is not None
        result = subprocess.run(
            [
                node,
                "-e",
                "process.stdout.write(require('zlib').brotliDecompressSync(require('fs').readFileSync(0)))",
            ],
            input=response_content,
            check=True,
            capture_output=True,
        )
        return result.stdout
    return response_content


@pytest.mark.parametrize(
    ("accept", "expected"),
    [
        ("gzip, br", "br"),
        ("br", "br"),
        ("gzip", "gzip"),
        ("gzip, deflate, br, zstd", "br"),
        ("br;q=0, gzip", "gzip"),
        ("gzip;q=0.5, br;q=0.9", "br"),
        ("gzip;q=1, br;q=0.5", "gzip"),
    ],
)
def test_static_assets_use_best_accepted_precompressed_variant(
    client: TestClient, web_root: Path, accept: str, expected: str
) -> None:
    for path, original in (("/assets/index-abc123.js", JS), ("/assets/index-abc123.css", CSS)):
        response = client.get(path, headers={"Accept-Encoding": accept})
        assert response.status_code == 200
        assert response.headers["content-encoding"] == expected
        assert response.headers["vary"] == "Accept-Encoding"
        wire_size = int(response.headers["content-length"])
        assert wire_size < len(original)
        suffix = ".br" if expected == "br" else ".gz"
        assert wire_size == (web_root / (path.lstrip("/") + suffix)).stat().st_size
        # The test client transparently decodes gzip, but not brotli.
        decoded = response.content if expected == "gzip" else _decode(response.content, expected)
        assert decoded == original


def test_static_assets_keep_original_content_type_when_precompressed(client: TestClient) -> None:
    js = client.get("/assets/index-abc123.js", headers={"Accept-Encoding": "br"})
    css = client.get("/assets/index-abc123.css", headers={"Accept-Encoding": "br"})
    assert js.headers["content-type"].startswith("text/javascript")
    assert css.headers["content-type"].startswith("text/css")


def test_static_assets_are_uncompressed_without_accept_encoding(client: TestClient) -> None:
    response = client.get("/assets/index-abc123.js", headers={"Accept-Encoding": "identity"})
    assert response.status_code == 200
    assert "content-encoding" not in response.headers
    assert response.content == JS
    assert response.headers["vary"] == "Accept-Encoding"


def test_gzip_is_applied_on_the_fly_when_no_precompressed_sibling_exists(
    tmp_path: Path,
) -> None:
    root = tmp_path / "web"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_bytes(HTML)
    (root / "assets" / "index-plain.js").write_bytes(JS)
    app = create_app(Settings(artifact_root=tmp_path / "artifacts", web_root=root), FakeDatabase())
    with TestClient(app) as plain:
        response = plain.get("/assets/index-plain.js", headers={"Accept-Encoding": "gzip"})
        index = plain.get("/", headers={"Accept-Encoding": "gzip"})
    assert response.headers["content-encoding"] == "gzip"
    assert "accept-encoding" in response.headers["vary"].lower()
    assert response.content == JS  # test client decodes gzip transparently
    assert int(response.headers["content-length"]) < len(JS)
    assert index.headers["content-encoding"] == "gzip"
    assert index.content == HTML


def test_api_json_is_gzipped_when_large_enough(tmp_path: Path) -> None:
    app = create_app(Settings(artifact_root=tmp_path / "artifacts"), FakeDatabase())

    @app.get("/api/v1/big-json")
    def big_json() -> dict[str, list[str]]:
        return {"items": ["transaction"] * 200}

    with TestClient(app) as api:
        compressed = api.get("/api/v1/big-json", headers={"Accept-Encoding": "gzip"})
        plain = api.get("/api/v1/big-json", headers={"Accept-Encoding": "identity"})
        health = api.get("/health/live")
    assert compressed.headers["content-encoding"] == "gzip"
    assert compressed.json() == plain.json()
    assert "content-encoding" not in plain.headers
    assert health.json() == {"status": "ok"}


def test_svg_is_compressed(client: TestClient) -> None:
    response = client.get("/icon.svg", headers={"Accept-Encoding": "gzip, br"})
    assert response.headers["content-encoding"] == "br"
    assert _decode(response.content, "br") == SVG


def test_png_is_not_compressed(client: TestClient) -> None:
    response = client.get("/icon-192.png", headers={"Accept-Encoding": "gzip, br"})
    assert "content-encoding" not in response.headers
    assert response.content == PNG


@pytest.mark.parametrize("accept", ["gzip, br", "gzip", "identity"])
def test_cache_headers(client: TestClient, accept: str) -> None:
    headers = {"Accept-Encoding": accept}
    for path in ("/assets/index-abc123.js", "/assets/index-abc123.css"):
        assert client.get(path, headers=headers).headers["cache-control"] == IMMUTABLE
    for path in ("/", "/index.html", "/sw.js"):
        assert client.get(path, headers=headers).headers["cache-control"] == "no-cache"
    assert "cache-control" not in client.get("/icon-192.png", headers=headers).headers


def test_index_and_service_worker_are_compressed_but_revalidated(client: TestClient) -> None:
    index = client.get("/", headers={"Accept-Encoding": "gzip, br"})
    assert index.headers["cache-control"] == "no-cache"
    # index.html is rendered per-request for CSP nonces, so it is gzipped on the fly.
    assert index.headers["content-encoding"] == "gzip"
    assert index.content == HTML
    assert "content-security-policy" in index.headers

    sw = client.get("/sw.js", headers={"Accept-Encoding": "gzip, br"})
    assert sw.headers["cache-control"] == "no-cache"
    assert sw.headers["content-encoding"] == "br"
    assert _decode(sw.content, "br") == SW
    assert sw.headers["content-type"].startswith("text/javascript")


def test_conditional_request_returns_304_with_cache_headers(client: TestClient) -> None:
    first = client.get("/assets/index-abc123.js", headers={"Accept-Encoding": "br"})
    again = client.get(
        "/assets/index-abc123.js",
        headers={"Accept-Encoding": "br", "If-None-Match": first.headers["etag"]},
    )
    assert again.status_code == 304
    assert again.headers["cache-control"] == IMMUTABLE


def test_head_request_reports_compressed_length(client: TestClient) -> None:
    get = client.get("/assets/index-abc123.js", headers={"Accept-Encoding": "gzip"})
    head = client.head("/assets/index-abc123.js", headers={"Accept-Encoding": "gzip"})
    assert head.status_code == 200
    assert head.headers["content-encoding"] == "gzip"
    assert head.headers["content-length"] == get.headers["content-length"]


def test_range_request_gets_identity_bytes(client: TestClient) -> None:
    response = client.get(
        "/assets/index-abc123.js", headers={"Accept-Encoding": "gzip, br", "Range": "bytes=0-9"}
    )
    assert response.status_code == 206
    assert "content-encoding" not in response.headers
    assert response.content == JS[:10]


def test_api_routes_are_not_shadowed_by_the_spa_mount(client: TestClient) -> None:
    health = client.get("/health/live")
    assert health.json() == {"status": "ok"}
    assert "cache-control" not in health.headers
    missing = client.get("/api/v1/does-not-exist")
    assert missing.status_code == 404
    assert missing.headers["content-type"].startswith("application/json")


def test_encoding_and_cache_helpers() -> None:
    assert accepted_encodings("") == []
    assert accepted_encodings("*;q=0") == []
    assert accepted_encodings("*") == ["br", "gzip"]
    assert accepted_encodings("gzip;q=bogus") == []
    assert cache_control_for("/assets/x.js") == IMMUTABLE
    assert cache_control_for("/assetsfoo/x.js") is None
    assert cache_control_for("/") == "no-cache"
    assert cache_control_for("/sw.js") == "no-cache"
    assert cache_control_for("/site.webmanifest") is None


def test_credential_routes_bypass_gzip_but_other_json_is_compressed() -> None:
    from starlette.applications import Starlette
    from starlette.requests import Request
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    from billzebub.api import UNCOMPRESSED_CREDENTIAL_PREFIXES
    from billzebub.web_static import SecretSafeGZipMiddleware

    def big(_request: Request) -> JSONResponse:
        return JSONResponse({"value": "x" * 5000})

    paths = ["/api/auth/token-session", "/api/v1/tokens", "/api/v1/tokens/abc/rotate"]
    inner = Starlette(routes=[Route(path, big) for path in [*paths, "/api/v1/transactions"]])
    app = SecretSafeGZipMiddleware(
        inner, minimum_size=500, excluded_prefixes=UNCOMPRESSED_CREDENTIAL_PREFIXES
    )
    client = TestClient(app)
    for path in paths:
        response = client.get(path, headers={"Accept-Encoding": "gzip"})
        assert response.status_code == 200
        assert "content-encoding" not in response.headers, path
    control = client.get("/api/v1/transactions", headers={"Accept-Encoding": "gzip"})
    assert control.headers["content-encoding"] == "gzip"


def test_every_credential_route_is_under_an_uncompressed_prefix() -> None:
    from fastapi.routing import APIRoute

    from billzebub.api import UNCOMPRESSED_CREDENTIAL_PREFIXES

    app = create_app(Settings(), FakeDatabase())
    paths = {route.path for route in app.routes if isinstance(route, APIRoute)}
    credential_paths = {path for path in paths if path.startswith(("/api/auth", "/api/v1/tokens"))}
    assert {
        "/api/auth/token-session",
        "/api/v1/tokens",
        "/api/v1/tokens/{token_id}/rotate",
        "/api/v1/tokens/{token_id}/revoke",
    } <= credential_paths
    for path in credential_paths:
        assert path.startswith(UNCOMPRESSED_CREDENTIAL_PREFIXES), path


def test_precompressed_index_variants_are_not_served_directly(
    client: TestClient, web_root: Path
) -> None:
    assert (web_root / "index.html.br").is_file()
    assert (web_root / "index.html.gz").is_file()
    for path in ("/index.html.br", "/index.html.gz"):
        response = client.get(path, headers={"Accept-Encoding": "gzip, br"})
        assert response.status_code == 404, path
    # The page itself still serves nonced HTML and negotiates compression normally.
    index = client.get("/", headers={"Accept-Encoding": "gzip, br"})
    assert index.status_code == 200
    assert index.headers["content-type"].startswith("text/html")
    assert "content-security-policy" in index.headers
