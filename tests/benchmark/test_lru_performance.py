"""Pytest-integrated LRU performance benchmarks.

Run with:
    pytest tests/benchmark/test_lru_performance.py -v -s

For quick smoke test:
    pytest tests/benchmark/test_lru_performance.py -v -s -k "small"

For full benchmark:
    pytest tests/benchmark/test_lru_performance.py -v -s --benchmark-full
"""

from __future__ import annotations

import gc
import math
import random
import statistics
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass

import pytest

from mir.cache import LRUDictSimple

# ============================================================================
# Benchmark Configuration
# ============================================================================


@dataclass
class BenchmarkConfig:
    """Configuration for a benchmark run."""

    name: str
    cache_size: int
    total_items: int
    num_operations: int
    warmup_ops: int


# Size tier configurations
CONFIGS = {
    "small": BenchmarkConfig(
        name="small",
        cache_size=1_000,
        total_items=2_000,
        num_operations=10_000,
        warmup_ops=1_000,
    ),
    "medium": BenchmarkConfig(
        name="medium",
        cache_size=10_000,
        total_items=20_000,
        num_operations=100_000,
        warmup_ops=10_000,
    ),
    "large": BenchmarkConfig(
        name="large",
        cache_size=100_000,
        total_items=200_000,
        num_operations=500_000,
        warmup_ops=50_000,
    ),
}


# ============================================================================
# Traffic Pattern Generators
# ============================================================================


class ZipfGenerator:
    """Generates Zipf-distributed random numbers for realistic traffic."""

    def __init__(self, n: int, alpha: float = 1.0, seed: int = 42):
        self.n = n
        self.alpha = alpha
        self.rng = random.Random(seed)
        self._compute_cdf()

    def _compute_cdf(self) -> None:
        self.harmonics = [0.0]
        total = 0.0
        for k in range(1, self.n + 1):
            total += 1.0 / (k**self.alpha)
            self.harmonics.append(total)
        self.cdf = [h / total for h in self.harmonics]

    def sample(self) -> int:
        u = self.rng.random()
        lo, hi = 1, self.n
        while lo < hi:
            mid = (lo + hi) // 2
            if self.cdf[mid] < u:
                lo = mid + 1
            else:
                hi = mid
        return lo - 1


def uniform_pattern(total_items: int, num_ops: int, seed: int = 42) -> Iterator[str]:
    """Uniform random access pattern."""
    rng = random.Random(seed)
    for _ in range(num_ops):
        yield f"key{rng.randint(0, total_items - 1)}"


def zipf_pattern(total_items: int, num_ops: int, seed: int = 42) -> Iterator[str]:
    """Zipf distribution (realistic web traffic)."""
    zipf = ZipfGenerator(total_items, alpha=1.0, seed=seed)
    for _ in range(num_ops):
        yield f"key{zipf.sample()}"


def hotcold_pattern(total_items: int, num_ops: int, seed: int = 42) -> Iterator[str]:
    """80/20 hot/cold split."""
    rng = random.Random(seed)
    hot_size = total_items // 5

    for _ in range(num_ops):
        if rng.random() < 0.8:
            yield f"key{rng.randint(0, hot_size - 1)}"
        else:
            yield f"key{rng.randint(hot_size, total_items - 1)}"


def sequential_pattern(total_items: int, num_ops: int, seed: int = 42) -> Iterator[str]:
    """Sequential scan pattern (worst case for LRU)."""
    for i in range(num_ops):
        yield f"key{i % total_items}"


def working_set_pattern(
    total_items: int, num_ops: int, seed: int = 42
) -> Iterator[str]:
    """Working set that fits in cache with occasional misses."""
    rng = random.Random(seed)
    working_set_size = total_items // 4  # 25% of items are "working set"

    for _ in range(num_ops):
        if rng.random() < 0.9:  # 90% working set access
            yield f"key{rng.randint(0, working_set_size - 1)}"
        else:
            yield f"key{rng.randint(working_set_size, total_items - 1)}"


# ============================================================================
# Benchmark Utilities
# ============================================================================


@dataclass
class BenchmarkMetrics:
    """Collected metrics from a benchmark run."""

    total_time_sec: float
    ops_per_second: float
    hit_rate: float
    evictions: int
    latencies_us: list[float]

    @property
    def avg_latency_us(self) -> float:
        return statistics.mean(self.latencies_us)

    @property
    def p50_latency_us(self) -> float:
        return self.latencies_us[int(len(self.latencies_us) * 0.50)]

    @property
    def p95_latency_us(self) -> float:
        return self.latencies_us[int(len(self.latencies_us) * 0.95)]

    @property
    def p99_latency_us(self) -> float:
        return self.latencies_us[int(len(self.latencies_us) * 0.99)]


def run_benchmark(
    config: BenchmarkConfig,
    pattern_generator: Callable[[int, int, int], Iterator[str]],
    seed: int = 42,
) -> BenchmarkMetrics:
    """Run a benchmark with the given configuration and pattern."""
    cache = LRUDictSimple(elements=config.cache_size)

    # Pre-populate cache
    for i in range(config.cache_size):
        cache[f"key{i}"] = f"value{i}"

    # Warmup
    warmup_gen = pattern_generator(config.total_items, config.warmup_ops, seed)
    for key in warmup_gen:
        if key in cache:
            _ = cache[key]
        else:
            cache[key] = f"value_{key}"

    gc.collect()

    # Main benchmark
    latencies: list[float] = []
    hits = 0
    misses = 0
    evictions = 0

    main_gen = pattern_generator(config.total_items, config.num_operations, seed + 1)

    start_time = time.perf_counter()

    for key in main_gen:
        op_start = time.perf_counter()

        if key in cache:
            _ = cache[key]
            hits += 1
        else:
            before_len = len(cache)
            cache[key] = f"value_{key}"
            if len(cache) <= before_len:
                evictions += 1
            misses += 1

        latencies.append((time.perf_counter() - op_start) * 1_000_000)

    total_time = time.perf_counter() - start_time
    latencies.sort()

    return BenchmarkMetrics(
        total_time_sec=total_time,
        ops_per_second=(hits + misses) / total_time,
        hit_rate=hits / (hits + misses) if (hits + misses) > 0 else 0,
        evictions=evictions,
        latencies_us=latencies,
    )


def print_metrics(name: str, metrics: BenchmarkMetrics) -> None:
    """Print benchmark metrics."""
    print(f"\n{'─' * 50}")
    print(f"  {name}")
    print(f"{'─' * 50}")
    print(f"  Ops/second:   {metrics.ops_per_second:>12,.0f}")
    print(f"  Hit rate:     {metrics.hit_rate * 100:>12.1f}%")
    print(f"  Evictions:    {metrics.evictions:>12,}")
    print(f"  Avg latency:  {metrics.avg_latency_us:>12.2f} μs")
    print(f"  P50 latency:  {metrics.p50_latency_us:>12.2f} μs")
    print(f"  P95 latency:  {metrics.p95_latency_us:>12.2f} μs")
    print(f"  P99 latency:  {metrics.p99_latency_us:>12.2f} μs")


# ============================================================================
# Performance Assertion Thresholds
# ============================================================================

# Minimum acceptable ops/second for each size tier
MIN_OPS_PER_SECOND = {
    "small": 100_000,  # 100K ops/sec minimum
    "medium": 50_000,  # 50K ops/sec minimum
    "large": 20_000,  # 20K ops/sec minimum
}

# Maximum acceptable P99 latency in microseconds
MAX_P99_LATENCY_US = {
    "small": 100,  # 100 μs
    "medium": 200,  # 200 μs
    "large": 500,  # 500 μs
}


# ============================================================================
# Benchmark Tests - Small Tier
# ============================================================================


class TestLRUBenchmarkSmall:
    """Benchmark tests for small cache size (1K items)."""

    config = CONFIGS["small"]

    def test_uniform_pattern(self):
        """Benchmark with uniform random access."""
        metrics = run_benchmark(self.config, uniform_pattern)
        print_metrics("Small / Uniform", metrics)

        assert metrics.ops_per_second >= MIN_OPS_PER_SECOND["small"]
        assert metrics.p99_latency_us <= MAX_P99_LATENCY_US["small"]

    def test_zipf_pattern(self):
        """Benchmark with Zipf distribution (realistic traffic)."""
        metrics = run_benchmark(self.config, zipf_pattern)
        print_metrics("Small / Zipf", metrics)

        # Zipf should have higher hit rate than uniform
        assert metrics.hit_rate > 0.3
        assert metrics.ops_per_second >= MIN_OPS_PER_SECOND["small"]

    def test_hotcold_pattern(self):
        """Benchmark with 80/20 hot/cold split."""
        metrics = run_benchmark(self.config, hotcold_pattern)
        print_metrics("Small / Hot-Cold", metrics)

        # Hot-cold should have good hit rate
        assert metrics.hit_rate > 0.5
        assert metrics.ops_per_second >= MIN_OPS_PER_SECOND["small"]

    def test_sequential_pattern(self):
        """Benchmark with sequential scan (worst case)."""
        metrics = run_benchmark(self.config, sequential_pattern)
        print_metrics("Small / Sequential", metrics)

        # Sequential is worst case - just check it doesn't crash
        assert metrics.ops_per_second >= MIN_OPS_PER_SECOND["small"] / 2

    def test_working_set_pattern(self):
        """Benchmark with working set pattern."""
        metrics = run_benchmark(self.config, working_set_pattern)
        print_metrics("Small / Working Set", metrics)

        # Working set should have very high hit rate
        assert metrics.hit_rate > 0.7
        assert metrics.ops_per_second >= MIN_OPS_PER_SECOND["small"]


# ============================================================================
# Benchmark Tests - Medium Tier
# ============================================================================


class TestLRUBenchmarkMedium:
    """Benchmark tests for medium cache size (10K items)."""

    config = CONFIGS["medium"]

    def test_uniform_pattern(self):
        """Benchmark with uniform random access."""
        metrics = run_benchmark(self.config, uniform_pattern)
        print_metrics("Medium / Uniform", metrics)

        assert metrics.ops_per_second >= MIN_OPS_PER_SECOND["medium"]

    def test_zipf_pattern(self):
        """Benchmark with Zipf distribution."""
        metrics = run_benchmark(self.config, zipf_pattern)
        print_metrics("Medium / Zipf", metrics)

        assert metrics.hit_rate > 0.3
        assert metrics.ops_per_second >= MIN_OPS_PER_SECOND["medium"]

    def test_hotcold_pattern(self):
        """Benchmark with hot/cold split."""
        metrics = run_benchmark(self.config, hotcold_pattern)
        print_metrics("Medium / Hot-Cold", metrics)

        assert metrics.hit_rate > 0.5

    def test_working_set_pattern(self):
        """Benchmark with working set."""
        metrics = run_benchmark(self.config, working_set_pattern)
        print_metrics("Medium / Working Set", metrics)

        assert metrics.hit_rate > 0.7


# ============================================================================
# Benchmark Tests - Large Tier (slower, opt-in)
# ============================================================================


@pytest.mark.slow
class TestLRUBenchmarkLarge:
    """Benchmark tests for large cache size (100K items).

    These tests are slower and marked with @pytest.mark.slow.
    Run with: pytest -m slow
    """

    config = CONFIGS["large"]

    def test_uniform_pattern(self):
        """Benchmark with uniform random access."""
        metrics = run_benchmark(self.config, uniform_pattern)
        print_metrics("Large / Uniform", metrics)

        assert metrics.ops_per_second >= MIN_OPS_PER_SECOND["large"]

    def test_zipf_pattern(self):
        """Benchmark with Zipf distribution."""
        metrics = run_benchmark(self.config, zipf_pattern)
        print_metrics("Large / Zipf", metrics)

        assert metrics.ops_per_second >= MIN_OPS_PER_SECOND["large"]

    def test_hotcold_pattern(self):
        """Benchmark with hot/cold split."""
        metrics = run_benchmark(self.config, hotcold_pattern)
        print_metrics("Large / Hot-Cold", metrics)

        assert metrics.hit_rate > 0.5


# ============================================================================
# Eviction Correctness Tests
# ============================================================================


class TestLRUEvictionCorrectness:
    """Tests to verify eviction behavior is correct under load."""

    def test_eviction_preserves_recent_items(self):
        """Recently accessed items should survive eviction."""
        cache = LRUDictSimple(elements=100)

        # Fill cache
        for i in range(100):
            cache[f"key{i}"] = i

        # Access first 10 items to make them "recent"
        recent_keys = [f"key{i}" for i in range(10)]
        for key in recent_keys:
            _ = cache[key]

        # Add 50 new items to trigger eviction
        for i in range(100, 150):
            cache[f"key{i}"] = i

        # All recent items should still be present
        for key in recent_keys:
            assert key in cache, f"{key} should be preserved"

    def test_eviction_removes_oldest_items(self):
        """Oldest items should be evicted first."""
        cache = LRUDictSimple(elements=100)

        # Fill cache
        for i in range(100):
            cache[f"key{i}"] = i

        # Add 50 new items
        for i in range(100, 150):
            cache[f"key{i}"] = i

        # First 50 items should be evicted
        for i in range(50):
            assert f"key{i}" not in cache

        # Last 50 original + 50 new should be present
        for i in range(50, 150):
            assert f"key{i}" in cache

    def test_eviction_under_zipf_load(self):
        """Hot items should survive under Zipf traffic."""
        cache = LRUDictSimple(elements=100)

        # Pre-populate
        for i in range(200):
            cache[f"key{i}"] = i

        # Simulate Zipf access (item 0 most popular)
        zipf = ZipfGenerator(200, alpha=1.5, seed=42)
        access_count = [0] * 200

        for _ in range(10000):
            idx = zipf.sample()
            key = f"key{idx}"
            access_count[idx] += 1
            if key in cache:
                _ = cache[key]
            else:
                cache[key] = idx

        # Most accessed items should be in cache
        sorted_by_access = sorted(
            range(200), key=lambda i: access_count[i], reverse=True
        )
        top_accessed = sorted_by_access[:50]  # Top 50 most accessed

        in_cache = sum(1 for i in top_accessed if f"key{i}" in cache)
        assert in_cache >= 40, f"Expected >=40 hot items in cache, got {in_cache}"

    def test_eviction_count_accuracy(self):
        """Track eviction count accurately."""
        cache = LRUDictSimple(elements=100)

        # Fill cache
        for i in range(100):
            cache[f"key{i}"] = i

        evictions = 0
        for i in range(100, 200):
            before_len = len(cache)
            cache[f"key{i}"] = i
            if len(cache) <= before_len:
                evictions += 1

        assert evictions == 100, f"Expected 100 evictions, got {evictions}"


# ============================================================================
# Stress Tests
# ============================================================================


class TestLRUStress:
    """Stress tests for LRU cache under extreme conditions."""

    def test_rapid_churn(self):
        """Test rapid add/evict cycles."""
        cache = LRUDictSimple(elements=100)

        # Rapidly add items that will be immediately evicted
        for i in range(10000):
            cache[f"key{i}"] = i

        assert len(cache) == 100

    def test_single_hot_key(self):
        """Test with single very hot key accessed during evictions."""
        cache = LRUDictSimple(elements=100)

        for i in range(100):
            cache[f"key{i}"] = i

        # Add new items while accessing hot key frequently
        # This simulates a realistic scenario where hot keys are accessed
        # continuously during the eviction process
        for i in range(100, 200):
            cache[f"key{i}"] = i
            # Access hot key multiple times between each new insert
            for _ in range(10):
                _ = cache["key50"]

        # Hot key should still be present due to frequent access
        assert "key50" in cache

    def test_alternating_hot_cold(self):
        """Test alternating between hot and cold phases."""
        cache = LRUDictSimple(elements=100)

        for i in range(200):
            cache[f"key{i}"] = i

        # Alternate between accessing hot set and cold set
        for phase in range(10):
            if phase % 2 == 0:
                # Hot phase - access keys 0-49
                for i in range(50):
                    if f"key{i}" in cache:
                        _ = cache[f"key{i}"]
            else:
                # Cold phase - access keys 100-149
                for i in range(100, 150):
                    if f"key{i}" in cache:
                        _ = cache[f"key{i}"]

        # Cache should be valid
        assert len(cache) == 100
