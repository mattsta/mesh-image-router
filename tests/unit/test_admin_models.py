"""Tests for admin API response dataclasses."""

import json

import pytest

from mir.admin.models import (
    BatchWarmResult,
    CacheStats,
    ContentLocation,
    PeerStatus,
    PeerStatusList,
    PurgeResult,
    WarmResult,
)


class TestCacheStats:
    """Tests for CacheStats dataclass."""

    def test_create_valid(self):
        """Valid CacheStats creates successfully."""
        stats = CacheStats(
            capacity_bytes=100_000_000,
            current_usage_bytes=50_000_000,
            usage_percent=50.0,
            total_items=1000,
        )
        assert stats.capacity_bytes == 100_000_000
        assert stats.usage_percent == 50.0

    def test_to_dict(self):
        """to_dict converts to dictionary."""
        stats = CacheStats(
            capacity_bytes=1000,
            current_usage_bytes=500,
            usage_percent=50.0,
            total_items=10,
            hit_rate=0.85,
        )
        d = stats.to_dict()
        assert d["capacity_bytes"] == 1000
        assert d["hit_rate"] == 0.85

    def test_to_json(self):
        """to_json serializes to JSON string."""
        stats = CacheStats(
            capacity_bytes=1000,
            current_usage_bytes=500,
            usage_percent=50.0,
            total_items=10,
        )
        j = stats.to_json()
        assert isinstance(j, str)
        parsed = json.loads(j)
        assert parsed["capacity_bytes"] == 1000


class TestContentLocation:
    """Tests for ContentLocation dataclass."""

    def test_create_found(self):
        """ContentLocation for found content."""
        loc = ContentLocation(
            content_id="abc123",
            found=True,
            local_path="/cache/ab/c1/23/md/abc123.jpg",
            size_bytes=524288,
        )
        assert loc.found
        assert loc.local_path is not None

    def test_create_not_found(self):
        """ContentLocation for missing content."""
        loc = ContentLocation(content_id="missing", found=False)
        assert not loc.found
        assert loc.local_path is None

    def test_to_dict(self):
        """to_dict includes all fields."""
        loc = ContentLocation(
            content_id="test",
            found=True,
            local_path="/path",
            size_bytes=1024,
            owner_peer=3,
        )
        d = loc.to_dict()
        assert d["content_id"] == "test"
        assert d["owner_peer"] == 3


class TestPurgeResult:
    """Tests for PurgeResult dataclass."""

    def test_create_successful(self):
        """PurgeResult for successful purge."""
        result = PurgeResult(
            content_id="abc123",
            purged=True,
            deleted_paths=["/cache/file1.jpg", "/cache/file2.jpg"],
            propagated_to_peers=["peer1", "peer2"],
        )
        assert result.purged
        assert len(result.deleted_paths) == 2

    def test_create_failed(self):
        """PurgeResult for failed purge."""
        result = PurgeResult(
            content_id="missing",
            purged=False,
            errors=["File not found"],
        )
        assert not result.purged
        assert len(result.errors) == 1

    def test_to_dict(self):
        """to_dict serializes correctly."""
        result = PurgeResult(
            content_id="test",
            purged=True,
            deleted_paths=["/file"],
        )
        d = result.to_dict()
        assert d["purged"] is True
        assert "/file" in d["deleted_paths"]


class TestPeerStatus:
    """Tests for PeerStatus dataclass."""

    def test_create_healthy(self):
        """PeerStatus for healthy peer."""
        status = PeerStatus(
            peer_name="edge1",
            level_idx=0,
            server_idx=0,
            host="edge1.internal",
            port=5556,
            is_up=True,
            heartbeat_valid=True,
        )
        assert status.is_up
        assert status.heartbeat_valid

    def test_create_unhealthy(self):
        """PeerStatus for unhealthy peer."""
        status = PeerStatus(
            peer_name="edge2",
            level_idx=0,
            server_idx=1,
            host="edge2.internal",
            port=5557,
            is_up=False,
            heartbeat_valid=False,
        )
        assert not status.is_up

    def test_to_dict(self):
        """to_dict includes all fields."""
        status = PeerStatus(
            peer_name="test",
            level_idx=1,
            server_idx=2,
            host="localhost",
            port=5556,
            is_up=True,
            heartbeat_valid=True,
        )
        d = status.to_dict()
        assert d["peer_name"] == "test"
        assert d["level_idx"] == 1


class TestPeerStatusList:
    """Tests for PeerStatusList dataclass."""

    def test_create_empty(self):
        """PeerStatusList with no peers."""
        peer_list = PeerStatusList(peers=[], total_peers=0, healthy_peers=0)
        assert len(peer_list.peers) == 0
        assert peer_list.total_peers == 0

    def test_create_with_peers(self):
        """PeerStatusList with multiple peers."""
        peers = [
            PeerStatus("peer1", 0, 0, "host1", 5556, True, True),
            PeerStatus("peer2", 0, 1, "host2", 5557, False, False),
        ]
        peer_list = PeerStatusList(peers=peers, total_peers=2, healthy_peers=1)
        assert peer_list.total_peers == 2
        assert peer_list.healthy_peers == 1

    def test_to_dict(self):
        """to_dict serializes peers correctly."""
        peers = [PeerStatus("test", 0, 0, "localhost", 5556, True, True)]
        peer_list = PeerStatusList(peers=peers, total_peers=1, healthy_peers=1)

        d = peer_list.to_dict()
        assert d["total_peers"] == 1
        assert len(d["peers"]) == 1
        assert d["peers"][0]["peer_name"] == "test"


class TestWarmResult:
    """Tests for WarmResult dataclass."""

    def test_create_success(self):
        """WarmResult for successful warm."""
        result = WarmResult(content_id="abc123", success=True)
        assert result.success
        assert not result.already_cached

    def test_create_already_cached(self):
        """WarmResult for already cached content."""
        result = WarmResult(content_id="abc123", success=True, already_cached=True)
        assert result.success
        assert result.already_cached

    def test_create_failed(self):
        """WarmResult for failed warm."""
        result = WarmResult(content_id="abc123", success=False, error="Not found")
        assert not result.success
        assert result.error == "Not found"


class TestBatchWarmResult:
    """Tests for BatchWarmResult dataclass."""

    def test_create_empty(self):
        """BatchWarmResult with no items."""
        result = BatchWarmResult(
            total_requested=0,
            successful=0,
            failed=0,
            already_cached=0,
            results=[],
        )
        assert result.total_requested == 0

    def test_create_with_results(self):
        """BatchWarmResult with mixed results."""
        results = [
            WarmResult("id1", True, already_cached=True),
            WarmResult("id2", True),
            WarmResult("id3", False, error="Failed"),
        ]
        batch = BatchWarmResult(
            total_requested=3,
            successful=2,
            failed=1,
            already_cached=1,
            results=results,
        )
        assert batch.successful == 2
        assert batch.failed == 1

    def test_to_dict(self):
        """to_dict serializes results correctly."""
        results = [WarmResult("test", True)]
        batch = BatchWarmResult(
            total_requested=1,
            successful=1,
            failed=0,
            already_cached=0,
            results=results,
        )
        d = batch.to_dict()
        assert d["total_requested"] == 1
        assert len(d["results"]) == 1
