"""Per-request phase timings, exposed as extra Server-Timing entries."""

from __future__ import annotations

import time
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar

_phases: ContextVar[dict[str, float] | None] = ContextVar("billzebub_phases", default=None)


def start_phases() -> dict[str, float]:
    """Begin collecting phases for this request; the returned dict is shared with its thread."""
    phases: dict[str, float] = {}
    _phases.set(phases)
    return phases


@contextmanager
def phase(name: str) -> Generator[None]:
    """Add the elapsed time of the block to `name`; a no-op outside a request."""
    phases = _phases.get()
    if phases is None:
        yield
        return
    started = time.perf_counter()
    try:
        yield
    finally:
        phases[name] = phases.get(name, 0.0) + (time.perf_counter() - started) * 1000


def add_phase(name: str, elapsed_ms: float) -> None:
    """Accumulate `elapsed_ms` into `name`; creates the entry even for 0 so counts show."""
    phases = _phases.get()
    if phases is not None:
        phases[name] = phases.get(name, 0.0) + elapsed_ms


def format_phases(phases: dict[str, float]) -> str:
    return "".join(f", {name};dur={value:.1f}" for name, value in phases.items())
