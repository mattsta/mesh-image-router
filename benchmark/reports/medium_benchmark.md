# LRU Benchmark Report

Generated: 2025-12-20 20:00:07

## Summary

| Size   | Pattern  | Ops/s     | Hit Rate | P50 (μs) | P99 (μs) | Memory  |
| ------ | -------- | --------- | -------- | -------- | -------- | ------- |
| medium | uniform  | 1,012,090 | 49.7%    | 0.17     | 3.04     | -1.0 MB |
| medium | zipf     | 890,342   | 90.0%    | 0.13     | 3.25     | -1.0 MB |
| medium | hotcold  | 1,295,991 | 86.9%    | 0.13     | 2.96     | -1.0 MB |
| medium | temporal | 536,649   | 44.8%    | 0.21     | 3.62     | -1.0 MB |
| medium | burst    | 926,191   | 95.0%    | 0.08     | 3.04     | -1.0 MB |
| medium | mixed    | 1,134,177 | 68.7%    | 0.21     | 1.92     | -1.0 MB |
