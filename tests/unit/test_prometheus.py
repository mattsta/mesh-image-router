"""Tests for Prometheus exporter."""

import pytest

from mir.metrics import REQUEST_LATENCY_BUCKETS, SharedMetrics
from mir.prometheus import PrometheusExporter


class TestPrometheusExporter:
    """Tests for PrometheusExporter class."""

    @pytest.fixture
    def shared_metrics(self):
        """Create SharedMetrics instance."""
        return SharedMetrics()

    @pytest.fixture
    def exporter(self, shared_metrics):
        """Create PrometheusExporter instance."""
        return PrometheusExporter(
            shared_metrics,
            server_name="test-server",
            level_idx=0,
            server_idx=0,
        )

    def test_init(self, shared_metrics):
        """Exporter initializes with correct attributes."""
        exporter = PrometheusExporter(
            shared_metrics,
            server_name="edge1",
            level_idx=2,
            server_idx=3,
        )
        assert exporter.server_name == "edge1"
        assert exporter.level_idx == 2
        assert exporter.server_idx == 3

    def test_generate_empty(self, exporter):
        """Generate with empty metrics produces valid output."""
        output = exporter.generate()

        assert isinstance(output, str)
        assert "mir_lru_hits_total" in output
        assert "mir_lru_misses_total" in output

    def test_generate_with_counters(self, shared_metrics, exporter):
        """Generate includes counter values."""
        shared_metrics.inc_counter("lru_hits", 100)
        shared_metrics.inc_counter("lru_misses", 25)

        output = exporter.generate()

        assert "mir_lru_hits_total" in output
        assert "100" in output
        assert "mir_lru_misses_total" in output
        assert "25" in output

    def test_generate_with_gauges(self, shared_metrics, exporter):
        """Generate includes gauge values."""
        shared_metrics.set_gauge("lru_size_bytes", 1048576)
        shared_metrics.set_gauge("lru_items", 500)

        output = exporter.generate()

        assert "mir_lru_size_bytes" in output
        assert "1048576" in output
        assert "mir_lru_items" in output
        assert "500" in output

    def test_generate_includes_labels(self, exporter):
        """Generate includes server labels."""
        output = exporter.generate()

        assert 'server="test-server"' in output
        assert 'level="0"' in output
        assert 'server_idx="0"' in output

    def test_generate_includes_help_text(self, exporter):
        """Generate includes HELP lines."""
        output = exporter.generate()

        assert "# HELP mir_lru_hits_total" in output
        assert "# HELP mir_path_cache_hits_total" in output
        assert "# HELP mir_requests_total" in output

    def test_generate_includes_type(self, exporter):
        """Generate includes TYPE lines."""
        output = exporter.generate()

        assert "# TYPE mir_lru_hits_total counter" in output
        assert "# TYPE mir_lru_size_bytes gauge" in output

    def test_generate_protocol_metrics(self, shared_metrics, exporter):
        """Generate includes all protocol metrics."""
        shared_metrics.inc_counter("protocol_heartbeats", 100)
        shared_metrics.inc_counter("protocol_requests", 50)
        shared_metrics.inc_counter("protocol_saves", 10)
        shared_metrics.inc_counter("protocol_purges", 5)

        output = exporter.generate()

        assert "mir_protocol_heartbeats_total" in output
        assert "mir_protocol_requests_total" in output
        assert "mir_protocol_saves_total" in output
        assert "mir_protocol_purges_total" in output

    def test_generate_disk_metrics(self, shared_metrics, exporter):
        """Generate includes disk metrics."""
        shared_metrics.set_gauge("disk_bytes_total", 1_000_000_000_000)
        shared_metrics.set_gauge("disk_bytes_used", 500_000_000_000)
        shared_metrics.set_gauge("disk_bytes_free", 500_000_000_000)

        output = exporter.generate()

        assert "mir_disk_bytes_total" in output
        assert "1000000000000" in output

    def test_generate_peer_metrics(self, shared_metrics, exporter):
        """Generate includes per-peer metrics."""
        shared_metrics.set_gauge("peer_up_edge1", 1.0)
        shared_metrics.set_gauge("peer_up_edge2", 0.0)

        output = exporter.generate()

        assert "mir_peer_up" in output
        assert 'peer="edge1"' in output
        assert 'peer="edge2"' in output

    def test_histogram_format(self, shared_metrics, exporter):
        """Histogram generates correct Prometheus format."""
        # Add some observations to request_duration_ms histogram
        buckets = REQUEST_LATENCY_BUCKETS
        shared_metrics.histograms["request_duration_ms"] = [
            5,
            10,
            15,
            8,
            2,
            1,
            0,
            0,
            0,
            0,
            0,
            1,
        ]
        shared_metrics.inc_counter("request_duration_sum_ms", 1234.5)

        output = exporter.generate()

        # Should have histogram with buckets
        assert "# TYPE mir_request_duration_ms histogram" in output
        assert "mir_request_duration_ms_bucket" in output
        assert 'le="5.0"' in output
        assert 'le="+Inf"' in output
        assert "mir_request_duration_ms_sum" in output
        assert "mir_request_duration_ms_count" in output

    def test_output_ends_with_newline(self, exporter):
        """Output ends with newline (Prometheus requirement)."""
        output = exporter.generate()
        assert output.endswith("\n")

    def test_no_empty_lines_between_metrics(self, exporter):
        """Metrics have no blank lines between them (compact format)."""
        output = exporter.generate()
        lines = output.split("\n")

        # No consecutive empty lines
        for i in range(len(lines) - 1):
            if not lines[i]:
                assert lines[i + 1], "Found consecutive empty lines"
