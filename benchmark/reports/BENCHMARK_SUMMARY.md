# LRU Cache Benchmark Summary

Generated: 2025-12-20

## Overview

Comprehensive benchmark results for `LRUDictSimple` across multiple size tiers and traffic patterns.

## Size Tiers

| Tier   | Cache Size | Total Items | Operations | Use Case                        |
| ------ | ---------- | ----------- | ---------- | ------------------------------- |
| Small  | 1K         | 2K          | 10K        | Unit testing, edge cases        |
| Medium | 10K        | 20K         | 100K       | Development, CI/CD              |
| Large  | 100K       | 200K        | 1M         | Staging, performance validation |
| Huge   | 1M         | 2M          | 10M        | Production simulation           |

## Traffic Patterns

| Pattern  | Description                    | Realistic Scenario           |
| -------- | ------------------------------ | ---------------------------- |
| Uniform  | Random uniform distribution    | Synthetic baseline           |
| Zipf     | Power-law distribution (α=1.0) | Web traffic, API calls       |
| Hot-Cold | 80% access to 20% of items     | CDN edge caches              |
| Temporal | Time-based locality windows    | Session data, recent content |
| Burst    | Periodic focused access bursts | Viral content, flash crowds  |
| Mixed    | Cycling through patterns       | Real-world mixed workloads   |

## Results Summary

### Small Tier (1K cache, 10K ops)

| Pattern  | Ops/s   | Hit Rate | P50 (μs) | P99 (μs) |
| -------- | ------- | -------- | -------- | -------- |
| uniform  | 387,971 | 49.2%    | 0.17     | 3.25     |
| zipf     | 285,603 | 87.7%    | 0.13     | 3.37     |
| hotcold  | 293,319 | 87.3%    | 0.13     | 3.71     |
| temporal | 156,659 | 78.4%    | 0.29     | 4.62     |
| burst    | 401,965 | 94.8%    | 0.08     | 3.13     |
| mixed    | 311,615 | 66.4%    | 0.17     | 3.50     |

### Medium Tier (10K cache, 100K ops)

| Pattern  | Ops/s     | Hit Rate | P50 (μs) | P99 (μs) |
| -------- | --------- | -------- | -------- | -------- |
| uniform  | 1,012,090 | 49.7%    | 0.17     | 3.04     |
| zipf     | 890,342   | 90.0%    | 0.13     | 3.25     |
| hotcold  | 1,295,991 | 86.9%    | 0.13     | 2.96     |
| temporal | 536,649   | 44.8%    | 0.21     | 3.62     |
| burst    | 926,191   | 95.0%    | 0.08     | 3.04     |
| mixed    | 1,134,177 | 68.7%    | 0.21     | 1.92     |

### Large Tier (100K cache, 1M ops)

| Pattern  | Ops/s     | Hit Rate | P50 (μs) | P99 (μs) |
| -------- | --------- | -------- | -------- | -------- |
| uniform  | 759,409   | 50.0%    | 0.37     | 1.13     |
| zipf     | 963,633   | 91.7%    | 0.17     | 2.54     |
| hotcold  | 854,071   | 87.0%    | 0.29     | 1.04     |
| temporal | 648,808   | 49.2%    | 0.38     | 3.67     |
| burst    | 1,583,170 | 95.1%    | 0.08     | 1.08     |
| mixed    | 798,595   | 68.8%    | 0.29     | 1.08     |

## Key Insights

### Throughput

- **Peak throughput**: 1.58M ops/sec (large/burst pattern)
- **Realistic workload**: 800K-1M ops/sec (zipf/hotcold patterns)
- **Scales well**: Large tier maintains >600K ops/sec across all patterns

### Hit Rates

- **Burst pattern**: 95% hit rate (excellent locality)
- **Zipf pattern**: 88-92% hit rate (realistic web traffic)
- **Uniform pattern**: ~50% hit rate (theoretical baseline)

### Latency

- **P50**: 0.08-0.38 μs (sub-microsecond median)
- **P99**: 1-4 μs (consistent tail latency)
- **Max**: Occasional spikes to 1-7 ms (GC pauses, context switches)

## Running Benchmarks

```bash
# Run specific tier and pattern
poetry run python -m benchmark.lru_benchmark --size medium --pattern zipf

# Run all patterns for a tier
poetry run python -m benchmark.lru_benchmark --size large --pattern all

# Generate JSON report
poetry run python -m benchmark.lru_benchmark --size medium --pattern all --report json --output report.json

# Run full suite (warning: huge tier takes ~10 minutes)
poetry run python -m benchmark.lru_benchmark --size all --pattern all --report markdown
```

## Report Formats

- **text**: Human-readable terminal output
- **markdown**: GitHub-compatible tables
- **json**: Machine-readable for CI/CD integration
