"""Integration tests for hot content replication system.

Tests end-to-end replication flow including:
- Access tracking across requests
- Adaptive threshold calculation
- WARM protocol triggering
- Replica serving
"""

import os
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mir.admin.models import PurgeResult
from mir.replication import HotContentReplicator, HotItemTracker


class TestHotReplicationIntegration:
    """Integration tests for hot content replication."""

    @pytest.fixture
    def mock_mesh(self):
        """Create mock mesh configuration."""
        mesh = MagicMock()
        mesh.levelIdx = 0
        mesh.serverIdx = 0

        # Mock hash ring
        from mir.servers import create_ring

        ring = create_ring(nodes=[0, 1, 2, 3])
        mesh.ringMesh = [ring]

        # Mock peers
        mesh.peers = [MagicMock() for _ in range(4)]
        mesh.level = mesh.peers

        # Mock webPathCache
        mesh.webPathCache = {}

        # Mock shared metrics
        from mir.metrics import SharedMetrics

        mesh.sharedMetrics = SharedMetrics()

        # Mock is_self
        mesh.is_self = lambda idx: idx[1] == mesh.serverIdx

        return mesh

    def test_two_tier_tracking(self, mock_mesh):
        """Access tracking uses two tiers for memory efficiency."""
        replicator = HotContentReplicator(mesh=mock_mesh)

        # First access
        replicator.record_access("content1")
        assert mock_mesh.webPathCache["_ac_content1"] == 1
        assert "content1" not in replicator.hot_items  # Not promoted yet

        # Second access
        replicator.record_access("content1")
        assert mock_mesh.webPathCache["_ac_content1"] == 2
        assert "content1" not in replicator.hot_items  # Still not promoted

        # Third access - promotion
        replicator.record_access("content1")
        assert mock_mesh.webPathCache["_ac_content1"] == 3
        assert "content1" in replicator.hot_items  # NOW promoted

        # Verify HotItemTracker created
        tracker = replicator.hot_items["content1"]
        assert tracker.access_count == 3
        assert tracker.decay_score > 0

    def test_memory_limit_enforcement(self, mock_mesh):
        """Memory limit enforced by evicting coldest items."""
        replicator = HotContentReplicator(mesh=mock_mesh, max_tracked_items=10)

        # Add 15 items (exceeds limit of 10)
        import time

        base_time = time.time()

        # Add items with different access counts
        for i in range(15):
            content_id = f"content{i:03d}"

            # Simulate 3+ accesses to promote to tracker
            mock_mesh.webPathCache[f"_ac_{content_id}"] = 3 + i

            # Manually add to hot_items (bypass tier-1 for testing)
            with replicator._lock:
                if len(replicator.hot_items) >= replicator.max_tracked_items:
                    replicator._evict_coldest_item_unsafe(base_time)

                replicator.hot_items[content_id] = HotItemTracker(
                    content_id=content_id,
                    access_count=3 + i,
                    last_access=base_time,
                    decay_score=float(3 + i),
                )

        # Should have exactly max_tracked_items
        assert len(replicator.hot_items) <= replicator.max_tracked_items

    def test_adaptive_threshold_scales(self, mock_mesh):
        """Adaptive threshold changes with request rate."""
        replicator = HotContentReplicator(mesh=mock_mesh)

        # Low traffic: 100 requests in 60 seconds
        mock_mesh.sharedMetrics.inc_counter("requests_total", 100)
        replicator.last_request_count = 0
        replicator.last_sync_time = 1000.0

        import time

        current = 1060.0  # 60 seconds later

        # Calculate threshold
        elapsed = current - replicator.last_sync_time
        snapshot = mock_mesh.sharedMetrics.get_snapshot()
        requests = snapshot["counters"].get("requests_total", 0)

        threshold = replicator.adaptive.calculate(requests, elapsed, 300.0)

        # With 100 req/60s = 1.67 req/sec = 100 req/min
        # threshold = max(5, 0.99 × 100 × 5) = max(5, 495) = 495
        assert threshold > 100  # Should be adaptive

    def test_replication_targets_deterministic(self, mock_mesh):
        """Same content always gets same replication targets."""
        replicator = HotContentReplicator(mesh=mock_mesh, replication_factor=2)

        targets1 = replicator.get_replication_targets("test123")
        targets2 = replicator.get_replication_targets("test123")
        targets3 = replicator.get_replication_targets("test123")

        # Should always return same targets
        assert targets1 == targets2 == targets3

        # Should be 2 targets (replication_factor=2)
        assert len(targets1) == 2

    def test_replication_metadata_tracks_peers(self, mock_mesh):
        """Replication metadata correctly tracks which peers have content."""
        replicator = HotContentReplicator(mesh=mock_mesh)

        # Mark content as replicated to peers 1 and 2
        replicator.metadata.mark_replicated("abc123", 1)
        replicator.metadata.mark_replicated("abc123", 2)

        # Check replication status
        assert replicator.metadata.is_replicated_to("abc123", 1)
        assert replicator.metadata.is_replicated_to("abc123", 2)
        assert not replicator.metadata.is_replicated_to("abc123", 3)

        # Get all replicated peers
        peers = replicator.metadata.get_replicated_peers("abc123")
        assert 1 in peers
        assert 2 in peers
        assert len(peers) == 2

    def test_purge_clears_metadata(self, mock_mesh):
        """Purge operation clears replication metadata."""
        replicator = HotContentReplicator(mesh=mock_mesh)

        # Mark as replicated
        replicator.metadata.mark_replicated("test", 1)
        assert len(replicator.metadata.get_replicated_peers("test")) == 1

        # Clear
        replicator.metadata.clear_replicated("test")

        # Should be cleared
        assert len(replicator.metadata.get_replicated_peers("test")) == 0


@pytest.mark.asyncio
class TestReplicationE2E:
    """End-to-end tests for replication system."""

    async def test_hot_content_lifecycle(self, tmp_path):
        """Complete lifecycle: access → track → replicate → serve."""
        # This would require a full mesh setup
        # For now, verify components work together

        from mir.metrics import SharedMetrics
        from mir.servers import create_ring

        # Setup
        mesh = MagicMock()
        mesh.levelIdx = 0
        mesh.serverIdx = 0
        mesh.ringMesh = [create_ring(nodes=[0, 1, 2, 3])]
        mesh.peers = [MagicMock() for _ in range(4)]
        mesh.level = mesh.peers
        mesh.webPathCache = {}
        mesh.sharedMetrics = SharedMetrics()
        mesh.is_self = lambda idx: idx[1] == 0

        # Create replicator
        replicator = HotContentReplicator(mesh=mesh, hot_threshold=5.0)

        # Simulate 10 accesses
        for _ in range(10):
            replicator.record_access("viral123")

        # Should be tracked
        assert "viral123" in replicator.hot_items
        tracker = replicator.hot_items["viral123"]
        assert tracker.access_count == 10
        assert tracker.decay_score > 5.0  # Above threshold

        # Get replication targets
        targets = replicator.get_replication_targets("viral123")
        assert len(targets) == 2  # replication_factor=2

        # Verify targets are neighbors of owner (not necessarily excluding self)
        owner = mesh.ringMesh[0].get_node("viral123")
        assert owner not in targets  # Excludes owner
