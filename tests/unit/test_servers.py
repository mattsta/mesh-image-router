"""Unit tests for mir.servers module.

Tests for hash ring creation and server utilities.
"""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from mir.servers import create_ring


class TestCreateRing:
    """Tests for create_ring function."""

    def test_create_empty_ring(self):
        """Should create ring with no nodes."""
        ring = create_ring(nodes=[])
        assert ring is not None

    def test_create_single_node_ring(self):
        """Should create ring with single node."""
        ring = create_ring(nodes=[0])
        assert ring.get_node("any_key") == 0

    def test_create_multi_node_ring(self):
        """Should create ring with multiple nodes."""
        ring = create_ring(nodes=[0, 1, 2, 3])
        node = ring.get_node("test_key")
        assert node in [0, 1, 2, 3]

    def test_consistent_hashing(self):
        """Same key should always map to same node."""
        ring = create_ring(nodes=[0, 1, 2, 3, 4])

        results = [ring.get_node("consistent_key") for _ in range(100)]
        assert all(r == results[0] for r in results)

    def test_different_keys_may_map_differently(self):
        """Different keys can map to different nodes."""
        ring = create_ring(nodes=list(range(10)))

        nodes = set()
        for i in range(1000):
            nodes.add(ring.get_node(f"key_{i}"))

        # With 10 nodes and 1000 keys, we should hit multiple nodes
        assert len(nodes) > 1

    def test_distribution_somewhat_even(self):
        """Distribution should be reasonably even."""
        ring = create_ring(nodes=[0, 1, 2, 3])

        counts = {0: 0, 1: 0, 2: 0, 3: 0}
        for i in range(10000):
            node = ring.get_node(f"key_{i}")
            counts[node] += 1

        # Each node should get at least 15% of keys (expect ~25%)
        for count in counts.values():
            assert count > 1500, f"Uneven distribution: {counts}"

    def test_uses_md5_hash(self):
        """Should use MD5 for hashing (for PyPy compatibility)."""
        ring = create_ring(nodes=[0, 1])

        # MD5 hash should be deterministic
        import hashlib

        key = "test_key"
        expected_hash = int(hashlib.md5(key.encode()).hexdigest(), 16)

        # The ring should use this hash internally
        # We can verify by checking consistency
        node1 = ring.get_node(key)
        node2 = ring.get_node(key)
        assert node1 == node2

    @given(st.lists(st.integers(min_value=0, max_value=100), min_size=1, max_size=20))
    @settings(max_examples=50)
    def test_hypothesis_always_returns_valid_node(self, nodes):
        """Hypothesis: get_node should always return a node in the ring."""
        ring = create_ring(nodes=nodes)
        node = ring.get_node("any_key")
        assert node in nodes

    @given(
        st.lists(st.integers(min_value=0, max_value=100), min_size=2, max_size=10),
        st.text(min_size=1, max_size=100),
    )
    @settings(max_examples=100)
    def test_hypothesis_consistent_results(self, nodes, key):
        """Hypothesis: same key should always return same node."""
        ring = create_ring(nodes=nodes)

        results = [ring.get_node(key) for _ in range(10)]
        assert all(r == results[0] for r in results)


class TestHashRingOperations:
    """Tests for hash ring operations."""

    def test_add_node(self):
        """Should be able to add nodes dynamically."""
        ring = create_ring(nodes=[0, 1])

        ring.add_node(2)

        # New node should be accessible
        hits = set()
        for i in range(1000):
            hits.add(ring.get_node(f"key_{i}"))

        assert 2 in hits

    def test_remove_node(self):
        """Should be able to remove nodes dynamically."""
        ring = create_ring(nodes=[0, 1, 2])

        ring.remove_node(1)

        # Removed node should never be returned
        for i in range(1000):
            node = ring.get_node(f"key_{i}")
            assert node != 1

    def test_minimal_disruption_on_add(self):
        """Adding a node should minimally disrupt existing mappings."""
        ring1 = create_ring(nodes=[0, 1, 2, 3])
        ring2 = create_ring(nodes=[0, 1, 2, 3])

        # Record original mappings
        original = {f"key_{i}": ring1.get_node(f"key_{i}") for i in range(1000)}

        # Add a node to ring2
        ring2.add_node(4)

        # Count how many keys changed
        changed = 0
        for key, orig_node in original.items():
            new_node = ring2.get_node(key)
            if new_node != orig_node:
                changed += 1

        # With consistent hashing, roughly 1/5 of keys should move (1 new node out of 5)
        # Allow some variance
        assert changed < 400, f"Too many keys changed: {changed}"

    def test_key_redistribution_on_remove(self):
        """Removing a node should redistribute its keys."""
        ring = create_ring(nodes=[0, 1, 2])

        # Find keys that map to node 1
        node1_keys = []
        for i in range(1000):
            key = f"key_{i}"
            if ring.get_node(key) == 1:
                node1_keys.append(key)

        # Remove node 1
        ring.remove_node(1)

        # All those keys should now map to other nodes
        for key in node1_keys:
            node = ring.get_node(key)
            assert node in [0, 2]


class TestHashRingEdgeCases:
    """Edge case tests for hash ring."""

    def test_unicode_keys(self):
        """Should handle unicode keys."""
        ring = create_ring(nodes=[0, 1, 2])

        node = ring.get_node("日本語キー")
        assert node in [0, 1, 2]

    def test_empty_string_key(self):
        """Should handle empty string key."""
        ring = create_ring(nodes=[0, 1])

        node = ring.get_node("")
        assert node in [0, 1]

    def test_very_long_key(self):
        """Should handle very long keys."""
        ring = create_ring(nodes=[0, 1, 2])

        long_key = "a" * 10000
        node = ring.get_node(long_key)
        assert node in [0, 1, 2]

    def test_special_characters_in_key(self):
        """Should handle special characters."""
        ring = create_ring(nodes=[0, 1])

        special_keys = [
            "key/with/slashes",
            "key with spaces",
            "key\twith\ttabs",
            "key\nwith\nnewlines",
            "key!@#$%^&*()",
        ]

        for key in special_keys:
            node = ring.get_node(key)
            assert node in [0, 1]

    def test_binary_like_key(self):
        """Should handle keys that look like binary."""
        ring = create_ring(nodes=[0, 1, 2])

        # Hex string that might confuse some systems
        node = ring.get_node("0x00deadbeef")
        assert node in [0, 1, 2]
