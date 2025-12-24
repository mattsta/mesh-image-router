"""Prometheus exposition format exporter.

Generates Prometheus-compatible metrics output from SharedMetrics.
Implements the standard text-based exposition format without external dependencies.

Reference: https://prometheus.io/docs/instrumenting/exposition_formats/
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .metrics import REQUEST_LATENCY_BUCKETS

if TYPE_CHECKING:
    from .metrics import SharedMetrics


class PrometheusExporter:
    """Exports metrics in Prometheus exposition format.

    Generates standard Prometheus text format with HELP, TYPE, and metric lines.
    Supports Counter, Gauge, and Histogram metric types.

    Attributes:
        metrics: SharedMetrics instance with current values
        server_name: Server identifier for labels
        level_idx: Cache level index for labels
        server_idx: Server index within level for labels
    """

    def __init__(
        self,
        metrics: SharedMetrics,
        server_name: str,
        level_idx: int,
        server_idx: int,
    ):
        """Initialize Prometheus exporter.

        Args:
            metrics: Shared metrics instance
            server_name: Server name for labels
            level_idx: Level index for labels
            server_idx: Server index for labels
        """
        self.metrics = metrics
        self.server_name = server_name
        self.level_idx = level_idx
        self.server_idx = server_idx

    def generate(self) -> str:
        """Generate Prometheus exposition format output.

        Returns:
            Text in Prometheus exposition format
        """
        snapshot = self.metrics.get_snapshot()
        lines: list[str] = []

        # Common labels for all metrics
        base_labels = f'server="{self.server_name}",level="{self.level_idx}",server_idx="{self.server_idx}"'

        # === LRU Cache Metrics ===
        self._add_counter(
            lines,
            "mir_lru_hits_total",
            "Total LRU cache hits",
            snapshot["counters"].get("lru_hits", 0),
            base_labels,
        )
        self._add_counter(
            lines,
            "mir_lru_misses_total",
            "Total LRU cache misses",
            snapshot["counters"].get("lru_misses", 0),
            base_labels,
        )
        self._add_counter(
            lines,
            "mir_lru_adds_total",
            "Total LRU cache additions",
            snapshot["counters"].get("lru_adds", 0),
            base_labels,
        )
        self._add_counter(
            lines,
            "mir_lru_evictions_total",
            "Total LRU cache evictions",
            snapshot["counters"].get("lru_evictions", 0),
            base_labels,
        )

        self._add_gauge(
            lines,
            "mir_lru_size_bytes",
            "Current LRU cache size in bytes",
            snapshot["gauges"].get("lru_size_bytes", 0),
            base_labels,
        )
        self._add_gauge(
            lines,
            "mir_lru_items",
            "Current number of items in LRU",
            snapshot["gauges"].get("lru_items", 0),
            base_labels,
        )

        # === Path Cache Metrics ===
        self._add_counter(
            lines,
            "mir_path_cache_hits_total",
            "Total path cache hits",
            snapshot["counters"].get("path_cache_hits", 0),
            base_labels,
        )
        self._add_counter(
            lines,
            "mir_path_cache_misses_total",
            "Total path cache misses",
            snapshot["counters"].get("path_cache_misses", 0),
            base_labels,
        )
        self._add_gauge(
            lines,
            "mir_path_cache_size",
            "Current path cache entries",
            snapshot["gauges"].get("path_cache_size", 0),
            base_labels,
        )

        # === Request Metrics ===
        self._add_counter(
            lines,
            "mir_requests_total",
            "Total HTTP requests",
            snapshot["counters"].get("requests_total", 0),
            base_labels,
        )
        self._add_counter(
            lines,
            "mir_cross_peer_streams_total",
            "Total cross-peer content streams",
            snapshot["counters"].get("cross_peer_streams", 0),
            base_labels,
        )

        # Request duration histogram
        if "request_duration_ms" in snapshot["histograms"]:
            self._add_histogram(
                lines,
                "mir_request_duration_ms",
                "HTTP request duration in milliseconds",
                snapshot["histograms"]["request_duration_ms"],
                REQUEST_LATENCY_BUCKETS,
                base_labels,
                snapshot["counters"].get("request_duration_sum_ms", 0.0),
            )

        # === Protocol Metrics ===
        for op in [
            "heartbeats",
            "pings",
            "requests",
            "saves",
            "warms",
            "purges",
            "records",
            "rebalances",
            "errors",
            "unknown_commands",
        ]:
            self._add_counter(
                lines,
                f"mir_protocol_{op}_total",
                f"Total protocol {op} operations",
                snapshot["counters"].get(f"protocol_{op}", 0),
                base_labels,
            )

        # === Disk Metrics ===
        self._add_gauge(
            lines,
            "mir_disk_bytes_total",
            "Total disk space in bytes",
            snapshot["gauges"].get("disk_bytes_total", 0),
            base_labels,
        )
        self._add_gauge(
            lines,
            "mir_disk_bytes_used",
            "Used disk space in bytes",
            snapshot["gauges"].get("disk_bytes_used", 0),
            base_labels,
        )
        self._add_gauge(
            lines,
            "mir_disk_bytes_free",
            "Free disk space in bytes",
            snapshot["gauges"].get("disk_bytes_free", 0),
            base_labels,
        )

        # === Replication Metrics ===
        self._add_gauge(
            lines,
            "mir_replication_tracked_items",
            "Hot items currently tracked for replication",
            snapshot["gauges"].get("replication_tracked_items", 0),
            base_labels,
        )
        self._add_gauge(
            lines,
            "mir_replication_memory_bytes",
            "Memory used by hot replication system",
            snapshot["gauges"].get("replication_memory_bytes", 0),
            base_labels,
        )
        self._add_gauge(
            lines,
            "mir_replication_threshold",
            "Current adaptive hot content threshold",
            snapshot["gauges"].get("replication_threshold", 0),
            base_labels,
        )
        self._add_counter(
            lines,
            "mir_replication_triggered_total",
            "Total replication operations triggered",
            snapshot["counters"].get("replication_triggered_total", 0),
            base_labels,
        )

        # === Peer Metrics ===
        # Extract peer metrics (gauges with peer_ prefix)
        peer_metrics = {
            k: v for k, v in snapshot["gauges"].items() if k.startswith("peer_up_")
        }

        if peer_metrics:
            # Add HELP and TYPE once
            lines.append("# HELP mir_peer_up Peer connection status (1=up, 0=down)")
            lines.append("# TYPE mir_peer_up gauge")

            for metric_name, status in peer_metrics.items():
                peer_name = metric_name.replace("peer_up_", "")
                peer_labels = f'{base_labels},peer="{peer_name}"'
                lines.append(f"mir_peer_up{{{peer_labels}}} {int(status)}")

        return "\n".join(lines) + "\n"

    def _add_counter(
        self,
        lines: list[str],
        name: str,
        help_text: str,
        value: int | float,
        labels: str,
    ) -> None:
        """Add a counter metric to output.

        Args:
            lines: Output lines list
            name: Metric name
            help_text: HELP text
            value: Current value
            labels: Label string (e.g., 'key1="val1",key2="val2"')
        """
        lines.append(f"# HELP {name} {help_text}")
        lines.append(f"# TYPE {name} counter")
        lines.append(f"{name}{{{labels}}} {value}")

    def _add_gauge(
        self,
        lines: list[str],
        name: str,
        help_text: str,
        value: int | float,
        labels: str,
    ) -> None:
        """Add a gauge metric to output.

        Args:
            lines: Output lines list
            name: Metric name
            help_text: HELP text
            value: Current value
            labels: Label string
        """
        lines.append(f"# HELP {name} {help_text}")
        lines.append(f"# TYPE {name} gauge")
        lines.append(f"{name}{{{labels}}} {value}")

    def _add_histogram(
        self,
        lines: list[str],
        name: str,
        help_text: str,
        bucket_counts: list[int],
        buckets: list[float],
        labels: str,
        total_sum: float,
    ) -> None:
        """Add a histogram metric to output.

        Args:
            lines: Output lines list
            name: Metric name
            help_text: HELP text
            bucket_counts: Count for each bucket (including +Inf)
            buckets: Bucket upper bounds
            labels: Label string
            total_sum: Sum of all observed values
        """
        lines.append(f"# HELP {name} {help_text}")
        lines.append(f"# TYPE {name} histogram")

        # Cumulative buckets
        cumulative = 0
        for i, bucket in enumerate(buckets):
            if i < len(bucket_counts):
                cumulative += bucket_counts[i]
            lines.append(f'{name}_bucket{{{labels},le="{bucket}"}} {cumulative}')

        # +Inf bucket
        if len(bucket_counts) > len(buckets):
            cumulative += bucket_counts[-1]
        lines.append(f'{name}_bucket{{{labels},le="+Inf"}} {cumulative}')

        # Sum and count
        lines.append(f"{name}_sum{{{labels}}} {total_sum}")
        lines.append(f"{name}_count{{{labels}}} {cumulative}")
