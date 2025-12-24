"""Integration tests for cache flow.

Tests the interaction between CacheManager, paths, and file operations.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from mir.cache import CacheManager, LRUDictSimple, PathCacheEntry
from mir.paths import (
    ContentId,
    LocalFullSystemPath,
    RelativeSystemPath,
    RemoteFullSystemPath,
    full_path_to_relative_prefix_path_and_content_id,
)


@pytest.mark.integration
class TestCacheManagerIntegration:
    """Integration tests for CacheManager with real filesystem."""

    def test_full_path_resolution_roundtrip(self, temp_cache_dir):
        """Should resolve content ID to path and back."""
        cm = CacheManager(cacheDir=temp_cache_dir)

        # Start with a content ID
        content_id = ContentId(
            "abcdef1234567890abcdef1234567890abcdef1234567890abcdef1234567890ab"
        )

        # Resolve to full path
        full_path = cm.content_id_resolution_to_full_path(content_id, "md", "jpg")

        # Extract back using utility function
        rel_path, extracted_id = full_path_to_relative_prefix_path_and_content_id(
            full_path
        )

        assert extracted_id == content_id
        assert "md" in rel_path
        assert content_id in rel_path

    def test_remote_to_local_with_file_creation(self, temp_cache_dir):
        """Should convert remote path and allow file creation."""
        cm = CacheManager(cacheDir=temp_cache_dir)

        remote = RemoteFullSystemPath("/other/server/ab/cd/ef/lg/abcdef123.jpg")
        local_path, content_id = cm.remote_path_to_local_path(remote)

        # Directory should exist
        assert os.path.isdir(os.path.dirname(local_path))

        # Should be able to write to this path
        Path(local_path).write_bytes(b"test image data")

        assert os.path.isfile(local_path)
        assert os.path.getsize(local_path) > 0

    def test_makedirs_creates_nested_structure(self, temp_cache_dir):
        """Should create deeply nested directory structure."""
        cm = CacheManager(cacheDir=temp_cache_dir)

        rel_path = RelativeSystemPath("aa/bb/cc/dd/file.jpg")
        full_path = cm.makedirs_for_inbound_file(rel_path)

        # All intermediate directories should exist
        expected_dir = temp_cache_dir / "aa" / "bb" / "cc" / "dd"
        assert expected_dir.exists()
        assert expected_dir.is_dir()

    def test_multiple_sizes_same_content(self, temp_cache_dir):
        """Should handle multiple sizes for the same content."""
        cm = CacheManager(cacheDir=temp_cache_dir)

        content_id = ContentId(
            "multicontent123456789012345678901234567890123456789012345678901234"
        )

        paths = {}
        for size in ["sm", "md", "lg", "orig"]:
            path = cm.content_id_resolution_to_full_path(content_id, size, "jpg")
            paths[size] = path

            # Create the directory and file
            os.makedirs(os.path.dirname(path), exist_ok=True)
            Path(path).write_bytes(f"content for {size}".encode())

        # All paths should be different
        assert len(set(paths.values())) == 4

        # All files should exist
        for size, path in paths.items():
            assert os.path.isfile(path), f"Missing file for {size}"


@pytest.mark.integration
class TestLRUDictIntegration:
    """Integration tests for LRUDictSimple with caching scenarios."""

    def test_web_path_cache_simulation(self):
        """Simulate web path caching behavior."""
        cache = LRUDictSimple(elements=1000)

        # Simulate caching path lookups
        for i in range(500):
            web_path = f"/puddle/asset{i}/md/image.jpg"
            fs_path = LocalFullSystemPath(f"/cache/ab/cd/ef/md/asset{i}.jpg")
            cache[web_path] = fs_path

        # All should be cached
        assert len(cache) == 500

        # Access some paths to make them "hot" BEFORE adding more items
        hot_paths = [f"/puddle/asset{i}/md/image.jpg" for i in range(100, 200)]
        for path in hot_paths:
            _ = cache[path]  # These are now at the end (most recent)

        # Add more paths to trigger eviction
        for i in range(500, 1100):
            web_path = f"/puddle/asset{i}/md/image.jpg"
            fs_path = LocalFullSystemPath(f"/cache/ab/cd/ef/md/asset{i}.jpg")
            cache[web_path] = fs_path

        # Current size: we added 600 new items to 500 existing = 1100 total
        # Cache limit is 1000, so 100 oldest items were evicted (asset0-99)

        # Should be at capacity
        assert len(cache) == 1000

        # Hot paths (asset100-199) should still be present since they were accessed
        # and moved to end before the evictions
        hot_still_present = sum(1 for p in hot_paths if p in cache)
        assert hot_still_present == 100, (
            f"All hot paths should be preserved, got {hot_still_present}"
        )

        # Cold paths (asset0-99) should have been evicted
        cold_paths = [f"/puddle/asset{i}/md/image.jpg" for i in range(100)]
        cold_still_present = sum(1 for p in cold_paths if p in cache)
        assert cold_still_present == 0, (
            f"Cold paths should be evicted, got {cold_still_present}"
        )

    def test_negative_cache_entries(self):
        """Should handle False entries for negative caching."""
        cache = LRUDictSimple(elements=100)

        # Cache some successful lookups
        for i in range(50):
            cache[f"valid_{i}"] = PathCacheEntry(f"content{i}", "jpg", "jpg")

        # Cache some failures (negative entries)
        for i in range(50):
            cache[f"invalid_{i}"] = False

        assert len(cache) == 100

        # Should be able to distinguish hits from misses
        assert cache["valid_0"] != False
        assert cache["invalid_0"] == False


@pytest.mark.integration
class TestPathSecurityIntegration:
    """Integration tests for path security across components."""

    def test_cache_manager_rejects_traversal(self, temp_cache_dir):
        """CacheManager should reject path traversal attempts."""
        cm = CacheManager(cacheDir=temp_cache_dir)

        # Attempt to create a path with traversal
        with pytest.raises(ValueError):
            malicious = RelativeSystemPath("../../../etc/passwd")
            cm.makedirs_for_inbound_file(malicious)

    def test_remote_path_requires_absolute(self, temp_cache_dir):
        """Remote paths must be absolute."""
        cm = CacheManager(cacheDir=temp_cache_dir)

        with pytest.raises(ValueError):
            cm.remote_path_to_local_path(RemoteFullSystemPath("relative/path"))

    def test_content_id_sharding_isolation(self, temp_cache_dir):
        """Different content IDs should be isolated in filesystem."""
        cm = CacheManager(cacheDir=temp_cache_dir)

        # Two content IDs with different first 6 chars
        id1 = ContentId(
            "aaaaaa1111111111111111111111111111111111111111111111111111111111"
        )
        id2 = ContentId(
            "bbbbbb2222222222222222222222222222222222222222222222222222222222"
        )

        path1 = cm.content_id_resolution_to_full_path(id1, "md", "jpg")
        path2 = cm.content_id_resolution_to_full_path(id2, "md", "jpg")

        # Paths should be in different directories
        assert os.path.dirname(path1) != os.path.dirname(path2)

        # First shards should be different
        assert "/aa/aa/aa/" in path1
        assert "/bb/bb/bb/" in path2


@pytest.mark.integration
class TestHashRingCacheIntegration:
    """Integration tests for hash ring with cache operations."""

    def test_consistent_routing(self, temp_cache_dir):
        """Hash ring should consistently route content."""
        from mir.servers import create_ring

        ring = create_ring(nodes=[0, 1, 2, 3])
        cm = CacheManager(cacheDir=temp_cache_dir)

        # Generate paths and check routing
        content_ids = [ContentId(f"{i:066d}") for i in range(100)]

        routing = {}
        for cid in content_ids:
            node = ring.get_node(cid)
            routing[cid] = node

        # Second pass should give same results
        for cid in content_ids:
            assert ring.get_node(cid) == routing[cid]

    def test_routing_with_node_changes(self):
        """Cache routing should handle node changes gracefully."""
        from mir.servers import create_ring

        ring = create_ring(nodes=[0, 1, 2])

        # Record initial routing
        content_ids = [ContentId(f"content{i:060d}") for i in range(1000)]
        initial_routing = {cid: ring.get_node(cid) for cid in content_ids}

        # Add a node
        ring.add_node(3)

        # Check how many keys changed
        changed = sum(
            1 for cid in content_ids if ring.get_node(cid) != initial_routing[cid]
        )

        # Should be roughly 1/4 of keys (new node gets ~25%)
        assert changed < 400, f"Too many keys changed: {changed}"
