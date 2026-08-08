"""Small helpers for structured duration logs."""

from __future__ import annotations

from time import perf_counter


def timing_start() -> float:
    return perf_counter()


def elapsed_ms(start: float) -> float:
    return round((perf_counter() - start) * 1000, 2)
