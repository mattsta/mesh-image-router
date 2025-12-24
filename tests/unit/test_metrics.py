"""Tests for metrics collection system."""

import pytest

from mir.metrics import (
    REQUEST_LATENCY_BUCKETS,
    CacheMetrics,
    RequestMetrics,
    SharedMetrics,
)


class TestSharedMetrics:
    """Tests for SharedMetrics class."""

    def test_init(self):
        """SharedMetrics initializes with empty dicts."""
        metrics = SharedMetrics()
        assert metrics.counters == {}
        assert metrics.gauges == {}
        assert metrics.histograms == {}

    def test_inc_counter(self):
        """Counter increments correctly."""
        metrics = SharedMetrics()

        metrics.inc_counter("test", 1)
        assert metrics.counters["test"] == 1

        metrics.inc_counter("test", 5)
        assert metrics.counters["test"] == 6

    def test_inc_counter_default_value(self):
        """Counter increments by 1 when no value provided."""
        metrics = SharedMetrics()

        metrics.inc_counter("test")
        assert metrics.counters["test"] == 1

    def test_set_gauge(self):
        """Gauge sets correctly."""
        metrics = SharedMetrics()

        metrics.set_gauge("temperature", 98.6)
        assert metrics.gauges["temperature"] == 98.6

        metrics.set_gauge("temperature", 99.0)
        assert metrics.gauges["temperature"] == 99.0

    def test_observe_histogram(self):
        """Histogram observations bucket correctly."""
        metrics = SharedMetrics()
        buckets = [1.0, 5.0, 10.0]

        # Value 0.5 goes in first bucket (≤ 1.0)
        metrics.observe_histogram("latency", 0.5, buckets)
        assert metrics.histograms["latency"][0] == 1
        assert metrics.histograms["latency"][1] == 0

        # Value 3.0 goes in second bucket (≤ 5.0)
        metrics.observe_histogram("latency", 3.0, buckets)
        assert metrics.histograms["latency"][0] == 1  # Still 1 in first bucket
        assert metrics.histograms["latency"][1] == 1  # Now 1 in second bucket

        # Value 7.0 goes in third bucket (≤ 10.0)
        metrics.observe_histogram("latency", 7.0, buckets)
        assert metrics.histograms["latency"][2] == 1

        # Value 15.0 goes in +Inf bucket (> 10.0)
        metrics.observe_histogram("latency", 15.0, buckets)
        assert metrics.histograms["latency"][3] == 1

    def test_get_snapshot(self):
        """Snapshot returns copy of all metrics."""
        metrics = SharedMetrics()

        metrics.inc_counter("requests", 10)
        metrics.set_gauge("memory", 1024.5)
        metrics.observe_histogram("latency", 5.0, [10.0])

        snapshot = metrics.get_snapshot()

        assert snapshot["counters"]["requests"] == 10
        assert snapshot["gauges"]["memory"] == 1024.5
        assert "latency" in snapshot["histograms"]

    def test_snapshot_is_copy(self):
        """Snapshot modifications don't affect original."""
        metrics = SharedMetrics()
        metrics.inc_counter("test", 5)

        snapshot = metrics.get_snapshot()
        snapshot["counters"]["test"] = 999

        # Original unchanged
        assert metrics.counters["test"] == 5

    def test_reset(self):
        """Reset clears all metrics."""
        metrics = SharedMetrics()

        metrics.inc_counter("requests", 100)
        metrics.set_gauge("memory", 512.0)
        metrics.observe_histogram("latency", 5.0, [10.0])

        metrics.reset()

        assert metrics.counters == {}
        assert metrics.gauges == {}
        assert metrics.histograms == {}


class TestCacheMetrics:
    """Tests for CacheMetrics dataclass."""

    def test_hit_rate_lru(self):
        """LRU hit rate calculates correctly."""
        metrics = CacheMetrics(lru_hits=80, lru_misses=20)
        assert metrics.hit_rate_lru() == 0.8

    def test_hit_rate_lru_zero_requests(self):
        """LRU hit rate returns 0 with no requests."""
        metrics = CacheMetrics()
        assert metrics.hit_rate_lru() == 0.0

    def test_hit_rate_path_cache(self):
        """Path cache hit rate calculates correctly."""
        metrics = CacheMetrics(path_cache_hits=90, path_cache_misses=10)
        assert metrics.hit_rate_path_cache() == 0.9

    def test_hit_rate_path_cache_perfect(self):
        """Path cache hit rate with 100% hits."""
        metrics = CacheMetrics(path_cache_hits=100, path_cache_misses=0)
        assert metrics.hit_rate_path_cache() == 1.0


class TestRequestMetrics:
    """Tests for RequestMetrics dataclass."""

    def test_avg_latency_ms(self):
        """Average latency calculates correctly."""
        metrics = RequestMetrics(total_requests=100, total_duration_ms=500.0)
        assert metrics.avg_latency_ms() == 5.0

    def test_avg_latency_ms_zero_requests(self):
        """Average latency returns 0 with no requests."""
        metrics = RequestMetrics()
        assert metrics.avg_latency_ms() == 0.0


class TestHistogramBuckets:
    """Tests for histogram bucket configuration."""

    def test_request_latency_buckets_defined(self):
        """REQUEST_LATENCY_BUCKETS is defined."""
        assert len(REQUEST_LATENCY_BUCKETS) > 0

    def test_request_latency_buckets_sorted(self):
        """REQUEST_LATENCY_BUCKETS is sorted ascending."""
        assert REQUEST_LATENCY_BUCKETS == sorted(REQUEST_LATENCY_BUCKETS)

    def test_request_latency_buckets_reasonable(self):
        """REQUEST_LATENCY_BUCKETS covers reasonable range."""
        # Should cover microseconds to seconds
        assert REQUEST_LATENCY_BUCKETS[0] < 10  # Small (< 10ms)
        assert REQUEST_LATENCY_BUCKETS[-1] > 1000  # Large (> 1s)
