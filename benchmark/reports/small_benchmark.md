# LRU Benchmark Report

Generated: 2025-12-20 19:59:45

## Summary

| Size  | Pattern  | Ops/s   | Hit Rate | P50 (μs) | P99 (μs) | Memory  |
| ----- | -------- | ------- | -------- | -------- | -------- | ------- |
| small | uniform  | 387,971 | 49.2%    | 0.17     | 3.25     | -1.0 MB |
| small | zipf     | 285,603 | 87.7%    | 0.13     | 3.37     | -1.0 MB |
| small | hotcold  | 293,319 | 87.3%    | 0.13     | 3.71     | -1.0 MB |
| small | temporal | 156,659 | 78.4%    | 0.29     | 4.62     | -1.0 MB |
| small | burst    | 401,965 | 94.8%    | 0.08     | 3.13     | -1.0 MB |
| small | mixed    | 311,615 | 66.4%    | 0.17     | 3.50     | -1.0 MB |
