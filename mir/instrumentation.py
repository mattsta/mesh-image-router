"""Request instrumentation for metrics collection.

Provides decorators and utilities for tracking request latency and throughput.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from functools import wraps

from .metrics import REQUEST_LATENCY_BUCKETS


def track_request_latency(handler: Callable) -> Callable:
    """Decorator to track HTTP request latency and count.

    Measures request duration and records:
    - Total request count
    - Request duration sum (for average calculation)
    - Duration histogram (for percentiles)

    Args:
        handler: Async request handler function

    Returns:
        Wrapped handler with timing instrumentation
    """

    @wraps(handler)
    async def wrapped(self, req):
        """Wrapped handler with latency tracking."""
        start = time.perf_counter()

        try:
            return await handler(self, req)

        finally:
            # Calculate duration in milliseconds
            duration_ms = (time.perf_counter() - start) * 1000.0

            # Update metrics
            try:
                self.mesh.sharedMetrics.inc_counter("requests_total")
                self.mesh.sharedMetrics.inc_counter(
                    "request_duration_sum_ms", int(duration_ms)
                )
                self.mesh.sharedMetrics.observe_histogram(
                    "request_duration_ms",
                    duration_ms,
                    REQUEST_LATENCY_BUCKETS,
                )
            except Exception:
                # Don't fail request if metrics fail
                pass

    return wrapped
