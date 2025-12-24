"""Metrics collection and aggregation for MIR.

Provides process-shared metrics collection for observability.
Uses multiprocessing.Manager for cross-worker aggregation.
"""

from __future__ import annotations

import multiprocessing
import multiprocessing.managers
import threading
from dataclasses import dataclass, field


@dataclass(slots=True)
class CacheMetrics:
    """Cache operation metrics.

    Tracks hits, misses, and operations for both LRU and path cache.
    """

    # LRU metrics
    lru_hits: int = 0
    lru_misses: int = 0
    lru_adds: int = 0
    lru_evictions: int = 0

    # Path cache metrics (webPathCache)
    path_cache_hits: int = 0
    path_cache_misses: int = 0

    def hit_rate_lru(self) -> float:
        """Calculate LRU hit rate."""
        total = self.lru_hits + self.lru_misses
        return self.lru_hits / total if total > 0 else 0.0

    def hit_rate_path_cache(self) -> float:
        """Calculate path cache hit rate."""
        total = self.path_cache_hits + self.path_cache_misses
        return self.path_cache_hits / total if total > 0 else 0.0


@dataclass(slots=True)
class RequestMetrics:
    """HTTP request metrics."""

    total_requests: int = 0
    total_duration_ms: float = 0.0

    def avg_latency_ms(self) -> float:
        """Calculate average latency."""
        return (
            self.total_duration_ms / self.total_requests
            if self.total_requests > 0
            else 0.0
        )


@dataclass(slots=True)
class ProtocolMetricsSnapshot:
    """Snapshot of protocol operation counts."""

    heartbeats: int = 0
    pings: int = 0
    requests: int = 0
    saves: int = 0
    warms: int = 0
    purges: int = 0
    records: int = 0
    rebalances: int = 0
    errors: int = 0
    unknown_commands: int = 0


class SharedMetrics:
    """Thread-safe shared metrics storage.

    Uses simple dict types compatible with multiprocessing.Manager proxy.
    All operations are thread-safe via locking.

    Storage structure:
        counters: dict[metric_name, value]
        gauges: dict[metric_name, value]
        histograms: dict[metric_name, list[bucket_counts]]
    """

    def __init__(self) -> None:
        """Initialize empty metrics storage."""
        self._lock = threading.Lock()
        self.counters: dict[str, int] = {}
        self.gauges: dict[str, float] = {}
        self.histograms: dict[str, list[int]] = {}

    def inc_counter(self, name: str, value: int = 1) -> None:
        """Increment a counter metric.

        Args:
            name: Metric name
            value: Amount to increment (default: 1)
        """
        with self._lock:
            self.counters[name] = self.counters.get(name, 0) + value

    def set_gauge(self, name: str, value: float) -> None:
        """Set a gauge metric.

        Args:
            name: Metric name
            value: Current value
        """
        with self._lock:
            self.gauges[name] = value

    def observe_histogram(self, name: str, value: float, buckets: list[float]) -> None:
        """Record a histogram observation.

        Args:
            name: Metric name
            value: Observed value
            buckets: Bucket boundaries (e.g., [0.005, 0.01, 0.025, ...])
        """
        with self._lock:
            # Initialize histogram if first observation
            if name not in self.histograms:
                self.histograms[name] = [0] * (len(buckets) + 1)

            # Find appropriate bucket
            for i, bucket in enumerate(buckets):
                if value <= bucket:
                    self.histograms[name][i] += 1
                    return

            # +Inf bucket (values larger than all buckets)
            self.histograms[name][-1] += 1

    def get_snapshot(self) -> dict[str, dict[str, int | float | list[int]]]:
        """Get snapshot of all metrics.

        Returns:
            Dictionary with counters, gauges, histograms
        """
        with self._lock:
            return {
                "counters": self.counters.copy(),
                "gauges": self.gauges.copy(),
                "histograms": {k: v.copy() for k, v in self.histograms.items()},
            }

    def reset(self) -> None:
        """Reset all metrics to zero (for testing)."""
        with self._lock:
            self.counters.clear()
            self.gauges.clear()
            self.histograms.clear()


class MetricsManager(multiprocessing.managers.BaseManager):
    """Manager for shared metrics across worker processes.

    Register SharedMetrics class to make it accessible via multiprocessing.
    """

    pass


# Register SharedMetrics with the manager
MetricsManager.register("SharedMetrics", SharedMetrics)


# Standard Prometheus histogram buckets for latency (in milliseconds)
REQUEST_LATENCY_BUCKETS = [
    5.0,
    10.0,
    25.0,
    50.0,
    100.0,
    250.0,
    500.0,
    1000.0,
    2500.0,
    5000.0,
    10000.0,
]
