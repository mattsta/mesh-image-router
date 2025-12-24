"""Tests for hot content replication system."""

import math
import time

import pytest

from mir.replication import (
    AdaptiveThreshold,
    HotItemTracker,
    ReplicationMetadata,
)


class TestHotItemTracker:
    """Tests for time-decayed access tracking."""

    def test_create(self):
        """HotItemTracker creates with initial values."""
        tracker = HotItemTracker(content_id="abc123")
        assert tracker.content_id == "abc123"
        assert tracker.access_count == 0
        assert tracker.decay_score == 0.0

    def test_increment(self):
        """Increment updates count and score."""
        tracker = HotItemTracker(content_id="test", access_count=5, last_access=1000.0)

        tracker.increment(current_time=1000.0, half_life=300.0)

        assert tracker.access_count == 6
        assert tracker.last_access == 1000.0

    def test_decay_no_time_elapsed(self):
        """Score with no time elapsed equals access count."""
        tracker = HotItemTracker(content_id="test", access_count=10, last_access=1000.0)

        score = tracker.update_score(current_time=1000.0, half_life=300.0)

        assert score == 10.0

    def test_decay_half_life(self):
        """Score halves after one half-life."""
        tracker = HotItemTracker(content_id="test", access_count=10, last_access=1000.0)

        # 300 seconds later (one half-life)
        score = tracker.update_score(current_time=1300.0, half_life=300.0)

        assert 4.9 < score < 5.1  # Approximately 5.0

    def test_decay_two_half_lives(self):
        """Score quarters after two half-lives."""
        tracker = HotItemTracker(content_id="test", access_count=10, last_access=1000.0)

        # 600 seconds later (two half-lives)
        score = tracker.update_score(current_time=1600.0, half_life=300.0)

        assert 2.4 < score < 2.6  # Approximately 2.5

    def test_decay_long_time(self):
        """Score approaches zero after long time."""
        tracker = HotItemTracker(
            content_id="test", access_count=100, last_access=1000.0
        )

        # 3000 seconds later (10 half-lives)
        score = tracker.update_score(current_time=4000.0, half_life=300.0)

        assert score < 0.1  # Nearly zero

    def test_replicated_to_set(self):
        """replicated_to tracks peer indices as set (unlimited)."""
        tracker = HotItemTracker(content_id="test")

        # Mark as replicated to peer 0
        tracker.replicated_to.add(0)
        assert 0 in tracker.replicated_to

        # Mark as replicated to peer 3
        tracker.replicated_to.add(3)
        assert 3 in tracker.replicated_to

        # Peer 1 not replicated
        assert 1 not in tracker.replicated_to

    def test_replicated_to_supports_100_peers(self):
        """replicated_to supports 100+ peers (no 64-peer limit)."""
        tracker = HotItemTracker(content_id="test")

        # Mark as replicated to 100 peers
        for i in range(100):
            tracker.replicated_to.add(i)

        assert len(tracker.replicated_to) == 100
        assert 0 in tracker.replicated_to
        assert 99 in tracker.replicated_to


class TestAdaptiveThreshold:
    """Tests for adaptive threshold calculation."""

    def test_min_threshold_low_traffic(self):
        """Returns min_threshold for very low traffic."""
        adaptive = AdaptiveThreshold(min_threshold=5.0, percentile=0.99)

        # 1 request in 300 seconds = very low traffic
        threshold = adaptive.calculate(
            total_requests=1, elapsed_seconds=300.0, decay_half_life=300.0
        )

        assert threshold == 5.0  # Returns minimum

    def test_scales_with_traffic(self):
        """Threshold scales with request rate."""
        adaptive = AdaptiveThreshold(min_threshold=5.0, percentile=0.99)

        # 60,000 requests in 60 seconds = 1000 req/sec = 60K req/min
        threshold = adaptive.calculate(
            total_requests=60_000, elapsed_seconds=60.0, decay_half_life=300.0
        )

        # Expected: 0.99 × 60,000 × (300/60) = 0.99 × 60,000 × 5 = 297,000
        assert 295_000 < threshold < 300_000

    def test_high_traffic_high_threshold(self):
        """High traffic produces high threshold."""
        adaptive = AdaptiveThreshold(min_threshold=5.0, percentile=0.99)

        # 1M requests in 60 seconds
        threshold = adaptive.calculate(
            total_requests=1_000_000, elapsed_seconds=60.0, decay_half_life=300.0
        )

        # Should be ~4.95M
        assert threshold > 1_000_000

    def test_zero_elapsed_returns_min(self):
        """Zero elapsed time returns min_threshold."""
        adaptive = AdaptiveThreshold(min_threshold=5.0)

        threshold = adaptive.calculate(
            total_requests=1000, elapsed_seconds=0.0, decay_half_life=300.0
        )

        assert threshold == 5.0

    def test_percentile_affects_threshold(self):
        """Different percentiles produce different thresholds."""
        adaptive_99 = AdaptiveThreshold(min_threshold=5.0, percentile=0.99)
        adaptive_95 = AdaptiveThreshold(min_threshold=5.0, percentile=0.95)

        threshold_99 = adaptive_99.calculate(60_000, 60.0, 300.0)
        threshold_95 = adaptive_95.calculate(60_000, 60.0, 300.0)

        # 99th percentile should be higher than 95th
        assert threshold_99 > threshold_95


class TestReplicationMetadata:
    """Tests for bloom filter and replication metadata."""

    def test_create(self):
        """ReplicationMetadata initializes with empty state."""
        metadata = ReplicationMetadata()

        assert len(metadata.bloom_bits) > 0
        assert metadata.bloom_hash_count == 7
        assert len(metadata.replication_map) == 0

    def test_mark_and_check_replicated(self):
        """mark_replicated and is_replicated_to work correctly."""
        metadata = ReplicationMetadata()

        # Mark content as replicated to peer 0
        metadata.mark_replicated("abc123", 0)

        # Should be marked
        assert metadata.is_replicated_to("abc123", 0)

        # Other peers should not be marked
        assert not metadata.is_replicated_to("abc123", 1)
        assert not metadata.is_replicated_to("abc123", 2)

    def test_multiple_peers_same_content(self):
        """Same content can be marked on multiple peers."""
        metadata = ReplicationMetadata()

        metadata.mark_replicated("content1", 0)
        metadata.mark_replicated("content1", 1)
        metadata.mark_replicated("content1", 3)

        assert metadata.is_replicated_to("content1", 0)
        assert metadata.is_replicated_to("content1", 1)
        assert metadata.is_replicated_to("content1", 3)
        assert not metadata.is_replicated_to("content1", 2)

    def test_different_content_independent(self):
        """Different content IDs tracked independently."""
        metadata = ReplicationMetadata()

        metadata.mark_replicated("content1", 0)
        metadata.mark_replicated("content2", 1)

        assert metadata.is_replicated_to("content1", 0)
        assert not metadata.is_replicated_to("content1", 1)
        assert not metadata.is_replicated_to("content2", 0)
        assert metadata.is_replicated_to("content2", 1)

    def test_get_replicated_peers(self):
        """get_replicated_peers returns list of peers."""
        metadata = ReplicationMetadata()

        metadata.mark_replicated("test", 0)
        metadata.mark_replicated("test", 2)
        metadata.mark_replicated("test", 5)

        peers = metadata.get_replicated_peers("test")

        assert 0 in peers
        assert 2 in peers
        assert 5 in peers
        assert 1 not in peers

    def test_clear_replicated(self):
        """clear_replicated removes content from map."""
        metadata = ReplicationMetadata()

        metadata.mark_replicated("test", 0)
        metadata.mark_replicated("test", 1)

        # Clear it
        metadata.clear_replicated("test")

        # Map should be empty (but bloom may have false positives)
        peers = metadata.get_replicated_peers("test")
        assert len(peers) == 0

    def test_memory_usage(self):
        """memory_usage_bytes returns reasonable estimate."""
        metadata = ReplicationMetadata()

        # Add some entries
        for i in range(100):
            metadata.mark_replicated(f"content{i}", 0)

        usage = metadata.memory_usage_bytes()

        # Should be ~2MB (bloom) + ~1.6KB (map)
        assert usage > 2_000_000  # At least 2MB
        assert usage < 3_000_000  # Less than 3MB

    def test_bloom_filter_no_false_negatives(self):
        """Bloom filter never gives false negatives."""
        metadata = ReplicationMetadata()

        # Mark 1000 items
        for i in range(1000):
            content_id = f"content{i:04d}"
            metadata.mark_replicated(content_id, 0)

        # All should be found
        for i in range(1000):
            content_id = f"content{i:04d}"
            assert metadata.is_replicated_to(content_id, 0)


class TestReplicationTargeting:
    """Tests for consistent hash + N neighbors targeting."""

    @pytest.fixture
    def mock_mesh(self):
        """Create mock mesh with 4 peers."""
        from unittest.mock import MagicMock

        from mir.servers import create_ring

        mesh = MagicMock()
        mesh.levelIdx = 0
        mesh.peers = [MagicMock() for _ in range(4)]  # 4 peers

        # Create real hash ring
        ring = create_ring(nodes=[0, 1, 2, 3])
        mesh.ringMesh = [ring]

        return mesh

    def test_replication_targets_excludes_owner(self, mock_mesh):
        """Replication targets don't include owner."""
        from mir.replication import HotContentReplicator

        replicator = HotContentReplicator(mesh=mock_mesh, replication_factor=2)

        # Hash to find owner
        owner = mock_mesh.ringMesh[0].get_node("test123")

        # Get replication targets
        targets = replicator.get_replication_targets("test123")

        # Should return 2 peers (excluding owner)
        assert len(targets) == 2
        assert owner not in targets

    def test_targets_are_neighbors(self, mock_mesh):
        """Targets are clockwise neighbors in ring."""
        from mir.replication import HotContentReplicator

        replicator = HotContentReplicator(mesh=mock_mesh, replication_factor=2)

        # If owner is peer 1, targets should be [2, 3]
        # (clockwise neighbors)
        owner = mock_mesh.ringMesh[0].get_node("test123")
        targets = replicator.get_replication_targets("test123")

        # Targets should be successive indices
        all_peers = [0, 1, 2, 3]
        owner_idx = all_peers.index(owner)

        expected = []
        for i in range(1, 3):  # replication_factor=2
            expected.append((owner_idx + i) % 4)

        assert targets == expected

    def test_wraps_around_ring(self, mock_mesh):
        """Targeting wraps around ring correctly."""
        from mir.replication import HotContentReplicator

        replicator = HotContentReplicator(mesh=mock_mesh, replication_factor=2)

        # Find content that hashes to peer 3 (last peer)
        for i in range(1000):
            content_id = f"test{i}"
            owner = mock_mesh.ringMesh[0].get_node(content_id)
            if owner == 3:
                # Neighbors should wrap: [0, 1]
                targets = replicator.get_replication_targets(content_id)
                assert targets == [0, 1]
                break
