"""Latency measurement with an explicit per-query budget.

Autocomplete lives or dies on tail latency: the budget is checked against
p95, not the mean, because one slow keystroke in twenty is exactly what
users feel. Samples are kept in a bounded ring so a long-lived process
does not grow memory without limit.
"""

from __future__ import annotations

import math
from collections import deque


class LatencyTracker:
    def __init__(self, budget_ms: float = 50.0, max_samples: int = 10_000) -> None:
        if budget_ms <= 0:
            raise ValueError("budget_ms must be positive")
        self.budget_ms = budget_ms
        self._samples: deque[float] = deque(maxlen=max_samples)
        self.violations = 0

    def record(self, elapsed_ms: float) -> bool:
        """Record one sample; returns True when it breached the budget."""
        self._samples.append(elapsed_ms)
        breached = elapsed_ms > self.budget_ms
        if breached:
            self.violations += 1
        return breached

    def percentile(self, pct: float) -> float:
        """Nearest-rank percentile. 0.0 when there are no samples."""
        if not self._samples:
            return 0.0
        ordered = sorted(self._samples)
        rank = max(1, math.ceil(pct / 100.0 * len(ordered)))
        return ordered[min(rank, len(ordered)) - 1]

    @property
    def count(self) -> int:
        return len(self._samples)

    def summary(self) -> dict[str, float | int | bool]:
        p95 = self.percentile(95)
        return {
            "count": self.count,
            "p50_ms": round(self.percentile(50), 3),
            "p95_ms": round(p95, 3),
            "p99_ms": round(self.percentile(99), 3),
            "max_ms": round(max(self._samples), 3) if self._samples else 0.0,
            "budget_ms": self.budget_ms,
            "violations": self.violations,
            "within_budget": p95 <= self.budget_ms,
        }
