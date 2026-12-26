"""Static SPA serving with precompressed variants and cache headers."""

from __future__ import annotations

import os
import stat
from mimetypes import guess_type
from pathlib import Path, PurePosixPath

from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.middleware.gzip import GZipMiddleware
from starlette.responses import FileResponse, Response
from starlette.staticfiles import NotModifiedResponse, StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from billzebub.csp import build_html_csp, generate_nonce, inject_script_nonce, is_signin_path

IMMUTABLE_CACHE_CONTROL = "public, max-age=31536000, immutable"
REVALIDATE_CACHE_CONTROL = "no-cache"

# Preference order when the client accepts several encodings equally.
_ENCODINGS: tuple[tuple[str, str], ...] = (("br", ".br"), ("gzip", ".gz"))

_COMPRESSIBLE_SUFFIXES = frozenset(
    {".html", ".js", ".mjs", ".css", ".json", ".webmanifest", ".svg", ".txt", ".xml", ".map"}
)
_COMPRESSIBLE_MEDIA_TYPES = frozenset(
    {
        "application/javascript",
        "application/json",
        "application/manifest+json",
        "image/svg+xml",
    }
)


def is_compressible(path: str) -> bool:
    """True for text-like SPA files worth compressing (JS, CSS, HTML, JSON, SVG)."""
    suffix = PurePosixPath(path).suffix.lower()
    if suffix in _COMPRESSIBLE_SUFFIXES:
        return True
    media_type = (guess_type(path)[0] or "").lower()
    return media_type.startswith("text/") or media_type in _COMPRESSIBLE_MEDIA_TYPES


def cache_control_for(url_path: str) -> str | None:
    """Cache policy for an SPA URL path, or None to leave caching to the browser."""
    path = PurePosixPath("/" + url_path.lstrip("/"))
    if path.parts[1:2] == ("assets",):
        return IMMUTABLE_CACHE_CONTROL
    if url_path.endswith("/") or path.name in {"index.html", "sw.js"}:
        return REVALIDATE_CACHE_CONTROL
    return None


def accepted_encodings(header: str) -> list[str]:
    """Encodings the client accepts, best first (ties prefer brotli, then gzip)."""
    qualities: dict[str, float] = {}
    for item in header.split(","):
        parts = [part.strip() for part in item.split(";")]
        name = parts[0].lower()
        if not name:
            continue
        quality = 1.0
        for param in parts[1:]:
            if param.lower().startswith("q="):
                try:
                    quality = float(param[2:])
                except ValueError:
                    quality = 0.0
        qualities[name] = quality
    wildcard = qualities.get("*", 0.0)
    ranked: list[tuple[float, int, str]] = []
    for preference, (encoding, _suffix) in enumerate(_ENCODINGS):
        quality = qualities.get(encoding, wildcard)
        if quality > 0:
            ranked.append((-quality, preference, encoding))
    ranked.sort()
    return [encoding for _quality, _preference, encoding in ranked]


_NON_SPA_PREFIXES = ("api", "internal", "health", "assets")


def _is_spa_client_path(path: str) -> bool:
    """Client-side routes (e.g. /signin) get index.html; API and asset misses stay 404."""
    clean = path.strip("/")
    if not clean or clean == ".":
        return False
    first = clean.split("/", 1)[0]
    if first in _NON_SPA_PREFIXES:
        return False
    return "." not in clean.rsplit("/", 1)[-1]


class SpaStaticFiles(StaticFiles):
    """Serve the built SPA, preferring build-time .br/.gz siblings when accepted."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        # Precompressed HTML siblings are build artifacts, not pages: serving
        # them directly would return compressed bytes as text/html without a nonce.
        if path.lower().endswith((".html.br", ".html.gz", ".htm.br", ".htm.gz")):
            raise HTTPException(status_code=404)
        try:
            response = await super().get_response(path, scope)
        except HTTPException as error:
            if error.status_code != 404:
                raise
            response = None
        if response is not None and response.status_code != 404:
            return response
        if scope.get("method") in ("GET", "HEAD") and _is_spa_client_path(path):
            return await super().get_response("index.html", scope)
        if response is None:
            raise HTTPException(status_code=404)
        return response

    def file_response(
        self,
        full_path: str | os.PathLike[str],
        stat_result: os.stat_result,
        scope: Scope,
        status_code: int = 200,
    ) -> Response:
        request_headers = Headers(scope=scope)
        original = os.fspath(full_path)
        url_path = str(scope.get("path", ""))

        if Path(original).suffix.lower() in {".html", ".htm"}:
            raw_html = Path(original).read_text(encoding="utf-8")
            nonce = generate_nonce()
            rendered = inject_script_nonce(raw_html, nonce)
            csp = build_html_csp(nonce, allow_turnstile=is_signin_path(url_path))
            return Response(
                content=rendered.encode("utf-8"),
                status_code=status_code,
                media_type="text/html; charset=utf-8",
                headers={
                    "Cache-Control": REVALIDATE_CACHE_CONTROL,
                    "Content-Security-Policy": csp,
                    "X-Content-Type-Options": "nosniff",
                    "X-Frame-Options": "DENY",
                    "Referrer-Policy": "same-origin",
                },
            )

        compressible = is_compressible(original) and not original.endswith((".br", ".gz"))
        encoding: str | None = None
        response_path = original
        response_stat = stat_result
        if compressible and "range" not in request_headers:
            suffixes = dict(_ENCODINGS)
            for candidate in accepted_encodings(request_headers.get("accept-encoding", "")):
                variant = original + suffixes[candidate]
                try:
                    variant_stat = os.stat(variant)
                except OSError:
                    continue
                if stat.S_ISREG(variant_stat.st_mode):
                    encoding = candidate
                    response_path = variant
                    response_stat = variant_stat
                    break

        media_type = guess_type(original)[0] or "application/octet-stream"
        response = FileResponse(
            response_path,
            status_code=status_code,
            stat_result=response_stat,
            media_type=media_type,
        )
        if encoding is not None:
            response.headers["Content-Encoding"] = encoding
        cache_control = cache_control_for(url_path)
        if cache_control is not None:
            response.headers["Cache-Control"] = cache_control

        if self.is_not_modified(response.headers, request_headers):
            return NotModifiedResponse(response.headers)
        return response


class EnsureAcceptEncodingVary:
    """Guarantee a single ``Vary: Accept-Encoding`` on compressible responses.

    Starlette's GZipMiddleware appends its own ``Vary`` even when a response
    already carries one, and skips it for responses that already carry a
    build-time ``Content-Encoding`` (brotli), so normalise on the way out.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_vary(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers: list[tuple[bytes, bytes]] = list(message.get("headers", []))
                varies = [value for name, value in headers if name.lower() == b"vary"]
                unique: list[str] = []
                for value in varies:
                    for token in value.decode("latin-1").split(","):
                        token = token.strip()
                        if token and token.lower() not in {item.lower() for item in unique}:
                            unique.append(token)
                content_type = next(
                    (v.decode("latin-1") for n, v in headers if n.lower() == b"content-type"), ""
                )
                media_type = content_type.partition(";")[0].strip().lower()
                compressible = media_type.startswith("text/") or media_type in (
                    _COMPRESSIBLE_MEDIA_TYPES | {"application/xml"}
                )
                if compressible and "accept-encoding" not in {t.lower() for t in unique}:
                    unique.append("Accept-Encoding")
                if unique and (varies or compressible):
                    headers = [(n, v) for n, v in headers if n.lower() != b"vary"]
                    headers.append((b"vary", ", ".join(unique).encode("latin-1")))
                    message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_vary)


class SecretSafeGZipMiddleware:
    """Gzip responses except those that can carry credentials (BREACH defence).

    Compressing a response that reflects attacker-influenced input next to a
    secret (token, session value, CSRF value) leaks the secret through the
    compressed length. Routes under excluded_prefixes therefore bypass the
    gzip layer entirely, whatever the client's Accept-Encoding.
    """

    def __init__(
        self, app: ASGIApp, *, minimum_size: int, excluded_prefixes: tuple[str, ...]
    ) -> None:
        self.app = app
        self.gzip = GZipMiddleware(app, minimum_size=minimum_size)
        self.excluded_prefixes = excluded_prefixes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and str(scope.get("path", "")).startswith(
            self.excluded_prefixes
        ):
            await self.app(scope, receive, send)
            return
        await self.gzip(scope, receive, send)
