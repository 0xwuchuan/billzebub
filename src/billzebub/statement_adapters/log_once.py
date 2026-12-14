"""Show each distinct adapter warning once per extraction.

One extraction reads the same statement text through several code paths (account
discovery, per-card metadata, the payment-field helpers), and each path may log the
same warning. ``once_per_scope`` opens a scope in which a logger fitted with
``drop_repeats`` passes each distinct message a single time.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps

_SEEN: ContextVar[set[tuple[str, int, str]] | None] = ContextVar(
    "statement_warnings_seen", default=None
)


class _DropRepeats(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        seen = _SEEN.get()
        if seen is None:
            return True
        key = (record.name, record.levelno, record.getMessage())
        if key in seen:
            return False
        seen.add(key)
        return True


def drop_repeats(logger: logging.Logger) -> None:
    """Make ``logger`` skip a message already logged in the current scope."""
    logger.addFilter(_DropRepeats())


def once_per_call[**P, R](function: Callable[P, R]) -> Callable[P, R]:
    """Run ``function`` inside a ``once_per_scope``."""

    @wraps(function)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        with once_per_scope():
            return function(*args, **kwargs)

    return wrapper


@contextmanager
def once_per_scope() -> Generator[None]:
    """Open a scope; a nested scope shares the outer one so repeats stay dropped."""
    if _SEEN.get() is not None:
        yield
        return
    token = _SEEN.set(set())
    try:
        yield
    finally:
        _SEEN.reset(token)
