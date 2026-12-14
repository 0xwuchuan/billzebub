"""Per-request timing: one log line and a Server-Timing header, never request content."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("billzebub.request")
_QUIET_PREFIXES = ("/health",)


class RequestTimingMiddleware:
    """Log method, route template, status and duration_ms for each HTTP request.

    Only the matched route template is logged (never the URL, query string, headers
    or bodies), so ids and credentials cannot reach the log. The same duration up to
    the first response byte is exposed as `Server-Timing: app;dur=…` so clients can
    separate server time from network round trip.
    """

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        started = time.perf_counter()
        status = 0

        async def timed_send(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
                elapsed_ms = (time.perf_counter() - started) * 1000
                headers = list(message.get("headers", []))
                headers.append((b"server-timing", f"app;dur={elapsed_ms:.1f}".encode()))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self._app(scope, receive, timed_send)
        finally:
            path = str(scope.get("path", ""))
            if not path.startswith(_QUIET_PREFIXES):
                route = scope.get("route")
                template = getattr(route, "path", None) or "unmatched"
                logger.info(
                    "request method=%s route=%s status=%s duration_ms=%.1f",
                    scope.get("method", ""),
                    template,
                    status,
                    (time.perf_counter() - started) * 1000,
                )


def configure_request_logging() -> None:
    """Send request lines to stderr without changing any other logger."""
    if logger.handlers:
        return
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
