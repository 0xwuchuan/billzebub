"""Strict per-request Content Security Policy and security headers."""

from __future__ import annotations

import re
import secrets

from starlette.types import ASGIApp, Message, Receive, Scope, Send

TURNSTILE_ORIGIN = "https://challenges.cloudflare.com"

API_CSP = "default-src 'none'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'"

_SCRIPT_TAG_RE = re.compile(r"<script\b(?![^>]*\bnonce\s*=)", re.IGNORECASE)


def is_signin_path(path: str) -> bool:
    """True only for the /signin route (with or without a trailing slash)."""
    return path.rstrip("/") == "/signin"


def generate_nonce() -> str:
    """Generate a fresh per-request cryptographic CSP nonce."""
    return secrets.token_urlsafe(18)


def build_html_csp(nonce: str, *, allow_turnstile: bool = False) -> str:
    """Build the strict CSP header for an HTML page response."""
    script_src = f"'nonce-{nonce}' 'strict-dynamic'"
    connect_src = "'self'"
    frame_src = "'none'"
    trusted_types = "billzebub-sw"
    if allow_turnstile:
        script_src = f"{script_src} {TURNSTILE_ORIGIN}"
        connect_src = f"'self' {TURNSTILE_ORIGIN}"
        frame_src = TURNSTILE_ORIGIN
        trusted_types = "billzebub-turnstile"

    directives = (
        "default-src 'none'",
        "base-uri 'none'",
        "object-src 'none'",
        "frame-ancestors 'none'",
        "form-action 'self'",
        f"script-src {script_src}",
        "style-src 'self'",
        "img-src 'self'",
        "font-src 'self'",
        f"connect-src {connect_src}",
        f"frame-src {frame_src}",
        "manifest-src 'self'",
        "worker-src 'self'",
        "require-trusted-types-for 'script'",
        f"trusted-types {trusted_types}",
    )
    return "; ".join(directives)


def inject_script_nonce(html: str, nonce: str) -> str:
    """Attach the per-request nonce attribute to every <script> tag in HTML."""
    return _SCRIPT_TAG_RE.sub(f'<script nonce="{nonce}"', html)


class SecurityHeadersMiddleware:
    """Ensure every HTTP response carries CSP and baseline hardening headers."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers: list[tuple[bytes, bytes]] = list(message.get("headers", []))
                present = {name.lower() for name, _value in headers}
                if b"content-security-policy" not in present:
                    headers.append((b"content-security-policy", API_CSP.encode("latin-1")))
                if b"x-content-type-options" not in present:
                    headers.append((b"x-content-type-options", b"nosniff"))
                if b"x-frame-options" not in present:
                    headers.append((b"x-frame-options", b"DENY"))
                if b"referrer-policy" not in present:
                    headers.append((b"referrer-policy", b"same-origin"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)
