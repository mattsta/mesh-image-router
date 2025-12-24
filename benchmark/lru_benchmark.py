#!/usr/bin/env python3
"""LRU Benchmark Framework

Comprehensive benchmarking system for LRU cache performance with:
- Multiple size tiers (small, medium, large, huge)
- Production traffic pattern simulation
- Zipf distribution for realistic access patterns
- Hot/cold data separation
- Detailed performance reporting

Usage:
    python -m benchmark.lru_benchmark [--size TIER] [--pattern PATTERN] [--report FORMAT]

Size tiers:
    small:  1K items, 10K operations
    medium: 10K items, 100K operations
    large:  100K items, 1M operations
    huge:   1M items, 10M operations

Traffic patterns:
    uniform:  Uniform random access
    zipf:     Zipf distribution (realistic web traffic)
    hotcold:  80/20 hot/cold split
    temporal: Time-based locality
    burst:    Bursty access patterns
    mixed:    Combination of patterns
"""

from __future__ import annotations

import argparse
import gc
import json
import math
import random
import statistics
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from mir.cache import LRUDictSimple


class SizeTier(Enum):
    """Benchmark size tiers."""

    SMALL = "small"
    MEDIUM = "medium"
    LARGE = "large"
    HUGE = "huge"


class TrafficPattern(Enum):
    """Traffic pattern types."""

    UNIFORM = "uniform"
    ZIPF = "zipf"
    HOTCOLD = "hotcold"
    TEMPORAL = "temporal"
    BURST = "burst"
    MIXED = "mixed"


@dataclass
class SizeConfig:
    """Configuration for a size tier."""

    cache_size: int
    total_items: int
    num_operations: int
    warmup_ops: int


@dataclass
class BenchmarkResult:
    """Results from a benchmark run."""

    name: str
    size_tier: str
    pattern: str
    cache_size: int
    total_items: int
    num_operations: int

    # Timing metrics (in seconds)
    total_time: float
    warmup_time: float
    ops_per_second: float

    # Cache metrics
    hit_rate: float
    miss_rate: float
    eviction_count: int

    # Latency metrics (in microseconds)
    avg_latency_us: float
    p50_latency_us: float
    p95_latency_us: float
    p99_latency_us: float
    max_latency_us: float

    # Memory metrics
    memory_mb: float

    # Additional stats
    unique_keys_accessed: int
    hot_key_hits: int = 0
    cold_key_hits: int = 0

    def to_dict(self) -> dict:
        """Convert to dictionary for JSON serialization."""
        return {
            "name": self.name,
            "size_tier": self.size_tier,
            "pattern": self.pattern,
            "cache_size": self.cache_size,
            "total_items": self.total_items,
            "num_operations": self.num_operations,
            "total_time_sec": round(self.total_time, 4),
            "warmup_time_sec": round(self.warmup_time, 4),
            "ops_per_second": round(self.ops_per_second, 2),
            "hit_rate": round(self.hit_rate, 4),
            "miss_rate": round(self.miss_rate, 4),
            "eviction_count": self.eviction_count,
            "latency_us": {
                "avg": round(self.avg_latency_us, 2),
                "p50": round(self.p50_latency_us, 2),
                "p95": round(self.p95_latency_us, 2),
                "p99": round(self.p99_latency_us, 2),
                "max": round(self.max_latency_us, 2),
            },
            "memory_mb": round(self.memory_mb, 2),
            "unique_keys_accessed": self.unique_keys_accessed,
        }


# Size tier configurations
SIZE_CONFIGS = {
    SizeTier.SMALL: SizeConfig(
        cache_size=1_000,
        total_items=2_000,
        num_operations=10_000,
        warmup_ops=1_000,
    ),
    SizeTier.MEDIUM: SizeConfig(
        cache_size=10_000,
        total_items=20_000,
        num_operations=100_000,
        warmup_ops=10_000,
    ),
    SizeTier.LARGE: SizeConfig(
        cache_size=100_000,
        total_items=200_000,
        num_operations=1_000_000,
        warmup_ops=100_000,
    ),
    SizeTier.HUGE: SizeConfig(
        cache_size=1_000_000,
        total_items=2_000_000,
        num_operations=10_000_000,
        warmup_ops=1_000_000,
    ),
}


class ZipfGenerator:
    """Generates Zipf-distributed random numbers.

    Zipf distribution models the "80/20 rule" where a small number of items
    receive most of the accesses, which is typical of web traffic.
    """

    def __init__(self, n: int, alpha: float = 1.0, seed: int | None = None):
        """
        Args:
            n: Number of items
            alpha: Zipf parameter (higher = more skewed)
            seed: Random seed for reproducibility
        """
        self.n = n
        self.alpha = alpha
        self.rng = random.Random(seed)

        # Precompute CDF for efficient sampling
        self._compute_cdf()

    def _compute_cdf(self) -> None:
        """Compute cumulative distribution function."""
        # Harmonic number H_n,alpha
        self.harmonics = [0.0]
        total = 0.0
        for k in range(1, self.n + 1):
            total += 1.0 / (k**self.alpha)
            self.harmonics.append(total)

        # Normalize to get CDF
        self.cdf = [h / total for h in self.harmonics]

    def sample(self) -> int:
        """Sample a value from the Zipf distribution (1-indexed)."""
        u = self.rng.random()

        # Binary search for the value
        lo, hi = 1, self.n
        while lo < hi:
            mid = (lo + hi) // 2
            if self.cdf[mid] < u:
                lo = mid + 1
            else:
                hi = mid

        return lo - 1  # Convert to 0-indexed


class TrafficGenerator:
    """Generates access patterns for benchmarking."""

    def __init__(
        self,
        total_items: int,
        num_operations: int,
        pattern: TrafficPattern,
        seed: int = 42,
    ):
        self.total_items = total_items
        self.num_operations = num_operations
        self.pattern = pattern
        self.rng = random.Random(seed)

    def generate(self) -> Iterator[tuple[str, bool]]:
        """Generate access keys and whether they're "hot" keys.

        Yields:
            Tuple of (key, is_hot_key)
        """
        if self.pattern == TrafficPattern.UNIFORM:
            yield from self._uniform()
        elif self.pattern == TrafficPattern.ZIPF:
            yield from self._zipf()
        elif self.pattern == TrafficPattern.HOTCOLD:
            yield from self._hotcold()
        elif self.pattern == TrafficPattern.TEMPORAL:
            yield from self._temporal()
        elif self.pattern == TrafficPattern.BURST:
            yield from self._burst()
        elif self.pattern == TrafficPattern.MIXED:
            yield from self._mixed()
        else:
            raise ValueError(f"Unknown pattern: {self.pattern}")

    def _uniform(self) -> Iterator[tuple[str, bool]]:
        """Uniform random access."""
        for _ in range(self.num_operations):
            idx = self.rng.randint(0, self.total_items - 1)
            yield f"key{idx}", False

    def _zipf(self) -> Iterator[tuple[str, bool]]:
        """Zipf distribution (power law)."""
        zipf = ZipfGenerator(self.total_items, alpha=1.0, seed=42)
        hot_threshold = self.total_items // 10  # Top 10% are "hot"

        for _ in range(self.num_operations):
            idx = zipf.sample()
            is_hot = idx < hot_threshold
            yield f"key{idx}", is_hot

    def _hotcold(self) -> Iterator[tuple[str, bool]]:
        """80/20 hot/cold split."""
        hot_size = self.total_items // 5  # 20% of items are hot
        hot_access_prob = 0.8  # 80% of accesses go to hot items

        for _ in range(self.num_operations):
            if self.rng.random() < hot_access_prob:
                idx = self.rng.randint(0, hot_size - 1)
                yield f"key{idx}", True
            else:
                idx = self.rng.randint(hot_size, self.total_items - 1)
                yield f"key{idx}", False

    def _temporal(self) -> Iterator[tuple[str, bool]]:
        """Temporal locality - recent items more likely to be accessed."""
        window_size = self.total_items // 10
        current_center = 0

        for i in range(self.num_operations):
            # Slowly move the "hot" window
            if i % 1000 == 0:
                current_center = (current_center + window_size // 2) % self.total_items

            # 70% chance to access within window
            if self.rng.random() < 0.7:
                offset = self.rng.randint(-window_size // 2, window_size // 2)
                idx = (current_center + offset) % self.total_items
                yield f"key{idx}", True
            else:
                idx = self.rng.randint(0, self.total_items - 1)
                yield f"key{idx}", False

    def _burst(self) -> Iterator[tuple[str, bool]]:
        """Bursty access - periods of focused access on specific keys."""
        burst_keys: list[int] = []
        burst_remaining = 0

        for _ in range(self.num_operations):
            if burst_remaining <= 0:
                # Start new burst
                burst_size = self.rng.randint(5, 20)
                burst_keys = [
                    self.rng.randint(0, self.total_items - 1) for _ in range(burst_size)
                ]
                burst_remaining = self.rng.randint(50, 200)

            idx = self.rng.choice(burst_keys)
            burst_remaining -= 1
            yield f"key{idx}", True

    def _mixed(self) -> Iterator[tuple[str, bool]]:
        """Mix of patterns - cycles through different traffic patterns."""
        generated = 0
        while generated < self.num_operations:
            # Uniform phase
            for _ in range(min(1000, self.num_operations - generated)):
                idx = self.rng.randint(0, self.total_items - 1)
                yield f"key{idx}", False
                generated += 1
            if generated >= self.num_operations:
                break

            # Zipf-like phase (simple approximation)
            for _ in range(min(1000, self.num_operations - generated)):
                # Exponential distribution favoring lower indices
                idx = (
                    int(self.rng.expovariate(5.0 / self.total_items)) % self.total_items
                )
                yield f"key{idx}", idx < self.total_items // 10
                generated += 1
            if generated >= self.num_operations:
                break

            # Hot-cold phase
            hot_size = self.total_items // 5
            for _ in range(min(1000, self.num_operations - generated)):
                if self.rng.random() < 0.8:
                    idx = self.rng.randint(0, hot_size - 1)
                    yield f"key{idx}", True
                else:
                    idx = self.rng.randint(hot_size, self.total_items - 1)
                    yield f"key{idx}", False
                generated += 1


class LRUBenchmark:
    """Benchmark runner for LRU cache."""

    def __init__(
        self,
        size_tier: SizeTier,
        pattern: TrafficPattern,
        seed: int = 42,
    ):
        self.size_tier = size_tier
        self.pattern = pattern
        self.config = SIZE_CONFIGS[size_tier]
        self.seed = seed

    def run(self) -> BenchmarkResult:
        """Run the benchmark and return results."""
        print(f"\n{'=' * 60}")
        print(f"Benchmark: {self.size_tier.value} / {self.pattern.value}")
        print(f"Cache: {self.config.cache_size:,} items")
        print(f"Total items: {self.config.total_items:,}")
        print(f"Operations: {self.config.num_operations:,}")
        print(f"{'=' * 60}")

        # Create cache
        cache = LRUDictSimple(elements=self.config.cache_size)

        # Pre-populate cache
        print("Pre-populating cache...")
        for i in range(self.config.cache_size):
            cache[f"key{i}"] = f"value{i}"

        # Generate traffic
        print("Generating traffic pattern...")
        traffic_gen = TrafficGenerator(
            total_items=self.config.total_items,
            num_operations=self.config.num_operations + self.config.warmup_ops,
            pattern=self.pattern,
            seed=self.seed,
        )

        # Warmup
        print(f"Warming up ({self.config.warmup_ops:,} ops)...")
        warmup_start = time.perf_counter()
        warmup_gen = traffic_gen.generate()

        for i in range(self.config.warmup_ops):
            key, _ = next(warmup_gen)
            if key in cache:
                _ = cache[key]
            else:
                cache[key] = f"value_{key}"

        warmup_time = time.perf_counter() - warmup_start

        # Force GC before benchmark
        gc.collect()

        # Main benchmark
        print(f"Running benchmark ({self.config.num_operations:,} ops)...")
        latencies: list[float] = []
        hits = 0
        misses = 0
        evictions = 0
        hot_hits = 0
        cold_hits = 0
        unique_keys: set[str] = set()
        initial_len = len(cache)

        start_time = time.perf_counter()

        for i in range(self.config.num_operations):
            key, is_hot = next(warmup_gen)
            unique_keys.add(key)

            op_start = time.perf_counter()

            if key in cache:
                _ = cache[key]
                hits += 1
                if is_hot:
                    hot_hits += 1
                else:
                    cold_hits += 1
            else:
                before_len = len(cache)
                cache[key] = f"value_{key}"
                after_len = len(cache)

                if after_len <= before_len:
                    evictions += 1

                misses += 1

            op_end = time.perf_counter()
            latencies.append((op_end - op_start) * 1_000_000)  # Convert to us

            # Progress reporting
            if (i + 1) % (self.config.num_operations // 10) == 0:
                progress = (i + 1) / self.config.num_operations * 100
                print(f"  Progress: {progress:.0f}%")

        total_time = time.perf_counter() - start_time

        # Calculate metrics
        total_ops = hits + misses
        hit_rate = hits / total_ops if total_ops > 0 else 0
        miss_rate = misses / total_ops if total_ops > 0 else 0
        ops_per_second = total_ops / total_time if total_time > 0 else 0

        # Latency percentiles
        latencies.sort()
        avg_latency = statistics.mean(latencies)
        p50_idx = int(len(latencies) * 0.50)
        p95_idx = int(len(latencies) * 0.95)
        p99_idx = int(len(latencies) * 0.99)

        # Measure actual memory usage (pympler not available on PyPy)
        try:
            from pympler import asizeof

            memory_bytes = asizeof.asizeof(cache)
            memory_mb = memory_bytes / (1024 * 1024)
        except (ImportError, KeyError):
            memory_mb = -1  # Not available on this runtime

        result = BenchmarkResult(
            name=f"{self.size_tier.value}_{self.pattern.value}",
            size_tier=self.size_tier.value,
            pattern=self.pattern.value,
            cache_size=self.config.cache_size,
            total_items=self.config.total_items,
            num_operations=self.config.num_operations,
            total_time=total_time,
            warmup_time=warmup_time,
            ops_per_second=ops_per_second,
            hit_rate=hit_rate,
            miss_rate=miss_rate,
            eviction_count=evictions,
            avg_latency_us=avg_latency,
            p50_latency_us=latencies[p50_idx],
            p95_latency_us=latencies[p95_idx],
            p99_latency_us=latencies[p99_idx],
            max_latency_us=latencies[-1],
            memory_mb=memory_mb,
            unique_keys_accessed=len(unique_keys),
            hot_key_hits=hot_hits,
            cold_key_hits=cold_hits,
        )

        self._print_result(result)
        return result

    def _print_result(self, result: BenchmarkResult) -> None:
        """Print benchmark results."""
        print(f"\n{'─' * 40}")
        print("RESULTS:")
        print(f"{'─' * 40}")
        print(f"Total time:      {result.total_time:.3f}s")
        print(f"Ops/second:      {result.ops_per_second:,.0f}")
        print(f"Hit rate:        {result.hit_rate * 100:.2f}%")
        print(f"Evictions:       {result.eviction_count:,}")
        print(f"\nLatency (μs):")
        print(f"  Average:       {result.avg_latency_us:.2f}")
        print(f"  P50:           {result.p50_latency_us:.2f}")
        print(f"  P95:           {result.p95_latency_us:.2f}")
        print(f"  P99:           {result.p99_latency_us:.2f}")
        print(f"  Max:           {result.max_latency_us:.2f}")
        print(f"\nMemory:          {result.memory_mb:.1f} MB")
        print(f"Unique keys:     {result.unique_keys_accessed:,}")


class BenchmarkSuite:
    """Run a suite of benchmarks."""

    def __init__(self):
        self.results: list[BenchmarkResult] = []

    def run_all(self, sizes: list[SizeTier] | None = None) -> None:
        """Run all benchmark combinations."""
        if sizes is None:
            sizes = [SizeTier.SMALL, SizeTier.MEDIUM]

        patterns = list(TrafficPattern)

        for size in sizes:
            for pattern in patterns:
                benchmark = LRUBenchmark(size, pattern)
                result = benchmark.run()
                self.results.append(result)

    def run_size_tier(self, size: SizeTier) -> None:
        """Run all patterns for a specific size tier."""
        for pattern in TrafficPattern:
            benchmark = LRUBenchmark(size, pattern)
            result = benchmark.run()
            self.results.append(result)

    def generate_report(self, format: str = "text") -> str:
        """Generate a report of all results."""
        if format == "json":
            return self._json_report()
        elif format == "markdown":
            return self._markdown_report()
        else:
            return self._text_report()

    def _text_report(self) -> str:
        """Generate text report."""
        lines = [
            "",
            "=" * 80,
            "LRU BENCHMARK REPORT",
            "=" * 80,
            "",
        ]

        # Group by size tier
        by_size: dict[str, list[BenchmarkResult]] = {}
        for r in self.results:
            by_size.setdefault(r.size_tier, []).append(r)

        for size, results in by_size.items():
            lines.append(f"\n{'─' * 40}")
            lines.append(f"Size Tier: {size.upper()}")
            lines.append(f"{'─' * 40}")

            # Header
            lines.append(
                f"{'Pattern':<12} {'Ops/s':>12} {'Hit Rate':>10} "
                f"{'P50 μs':>10} {'P99 μs':>10}"
            )
            lines.append("-" * 60)

            for r in results:
                lines.append(
                    f"{r.pattern:<12} {r.ops_per_second:>12,.0f} "
                    f"{r.hit_rate * 100:>9.1f}% "
                    f"{r.p50_latency_us:>10.2f} {r.p99_latency_us:>10.2f}"
                )

        lines.append("")
        return "\n".join(lines)

    def _markdown_report(self) -> str:
        """Generate Markdown report."""
        lines = [
            "# LRU Benchmark Report",
            "",
            f"Generated: {time.strftime('%Y-%m-%d %H:%M:%S')}",
            "",
        ]

        # Summary table
        lines.extend(
            [
                "## Summary",
                "",
                "| Size | Pattern | Ops/s | Hit Rate | P50 (μs) | P99 (μs) | Memory |",
                "|------|---------|-------|----------|----------|----------|--------|",
            ]
        )

        for r in self.results:
            lines.append(
                f"| {r.size_tier} | {r.pattern} | "
                f"{r.ops_per_second:,.0f} | {r.hit_rate * 100:.1f}% | "
                f"{r.p50_latency_us:.2f} | {r.p99_latency_us:.2f} | "
                f"{r.memory_mb:.1f} MB |"
            )

        lines.append("")
        return "\n".join(lines)

    def _json_report(self) -> str:
        """Generate JSON report."""
        return json.dumps(
            {
                "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
                "results": [r.to_dict() for r in self.results],
            },
            indent=2,
        )

    def save_report(self, path: Path, format: str = "text") -> None:
        """Save report to file."""
        report = self.generate_report(format)
        path.write_text(report)
        print(f"\nReport saved to: {path}")


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="LRU Benchmark Framework",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )

    parser.add_argument(
        "--size",
        type=str,
        choices=["small", "medium", "large", "huge", "all"],
        default="small",
        help="Size tier to benchmark (default: small)",
    )

    parser.add_argument(
        "--pattern",
        type=str,
        choices=["uniform", "zipf", "hotcold", "temporal", "burst", "mixed", "all"],
        default="all",
        help="Traffic pattern (default: all)",
    )

    parser.add_argument(
        "--report",
        type=str,
        choices=["text", "markdown", "json"],
        default="text",
        help="Report format (default: text)",
    )

    parser.add_argument(
        "--output",
        type=str,
        help="Output file for report",
    )

    args = parser.parse_args()

    suite = BenchmarkSuite()

    # Determine sizes to run
    if args.size == "all":
        sizes = list(SizeTier)
    else:
        sizes = [SizeTier(args.size)]

    # Determine patterns to run
    if args.pattern == "all":
        patterns = list(TrafficPattern)
    else:
        patterns = [TrafficPattern(args.pattern)]

    # Run benchmarks
    for size in sizes:
        for pattern in patterns:
            benchmark = LRUBenchmark(size, pattern)
            result = benchmark.run()
            suite.results.append(result)

    # Generate report
    report = suite.generate_report(args.report)
    print(report)

    # Save if output specified
    if args.output:
        suite.save_report(Path(args.output), args.report)


if __name__ == "__main__":
    main()
