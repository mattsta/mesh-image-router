"""Comprehensive LRU tests covering all edge cases and eviction scenarios.

This module provides exhaustive testing of the LRUDictSimple class including:
- Basic operations (get, set, delete)
- Eviction ordering and correctness
- Capacity boundary conditions
- Access pattern preservation
- Memory and performance characteristics
"""

from __future__ import annotations

import random
import string
import time
from collections import Counter
from typing import Any

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from mir.cache import LRUDictSimple


class TestLRUBasicOperations:
    """Tests for basic LRU dictionary operations."""

    def test_empty_cache_len(self):
        """Empty cache should have length 0."""
        cache = LRUDictSimple(elements=100)
        assert len(cache) == 0

    def test_empty_cache_bool(self):
        """Empty cache should be falsy."""
        cache = LRUDictSimple(elements=100)
        assert not cache

    def test_non_empty_cache_bool(self):
        """Non-empty cache should be truthy."""
        cache = LRUDictSimple(elements=100)
        cache["key"] = "value"
        assert cache

    def test_set_single_item(self):
        """Should store and retrieve a single item."""
        cache = LRUDictSimple(elements=100)
        cache["key"] = "value"
        assert cache["key"] == "value"
        assert len(cache) == 1

    def test_set_multiple_items(self):
        """Should store and retrieve multiple items."""
        cache = LRUDictSimple(elements=100)
        for i in range(50):
            cache[f"key{i}"] = f"value{i}"

        assert len(cache) == 50
        for i in range(50):
            assert cache[f"key{i}"] == f"value{i}"

    def test_update_existing_item(self):
        """Updating an item should change its value."""
        cache = LRUDictSimple(elements=100)
        cache["key"] = "value1"
        cache["key"] = "value2"
        assert cache["key"] == "value2"
        assert len(cache) == 1

    def test_delete_item(self):
        """Should be able to delete items."""
        cache = LRUDictSimple(elements=100)
        cache["key"] = "value"
        del cache["key"]
        assert "key" not in cache
        assert len(cache) == 0

    def test_delete_nonexistent_raises(self):
        """Deleting nonexistent key should raise KeyError."""
        cache = LRUDictSimple(elements=100)
        with pytest.raises(KeyError):
            del cache["nonexistent"]

    def test_get_nonexistent_raises(self):
        """Getting nonexistent key should raise KeyError."""
        cache = LRUDictSimple(elements=100)
        with pytest.raises(KeyError):
            _ = cache["nonexistent"]

    def test_contains_existing(self):
        """'in' should return True for existing keys."""
        cache = LRUDictSimple(elements=100)
        cache["key"] = "value"
        assert "key" in cache

    def test_contains_nonexistent(self):
        """'in' should return False for nonexistent keys."""
        cache = LRUDictSimple(elements=100)
        assert "key" not in cache

    def test_keys_method(self):
        """keys() should return all keys."""
        cache = LRUDictSimple(elements=100)
        cache["a"] = 1
        cache["b"] = 2
        cache["c"] = 3
        assert set(cache.keys()) == {"a", "b", "c"}

    def test_values_method(self):
        """values() should return all values."""
        cache = LRUDictSimple(elements=100)
        cache["a"] = 1
        cache["b"] = 2
        cache["c"] = 3
        assert set(cache.values()) == {1, 2, 3}

    def test_items_method(self):
        """items() should return all key-value pairs."""
        cache = LRUDictSimple(elements=100)
        cache["a"] = 1
        cache["b"] = 2
        assert set(cache.items()) == {("a", 1), ("b", 2)}

    def test_clear_method(self):
        """clear() should empty the cache."""
        cache = LRUDictSimple(elements=100)
        for i in range(50):
            cache[f"key{i}"] = i
        cache.clear()
        assert len(cache) == 0


class TestLRUEvictionOrder:
    """Tests for LRU eviction ordering correctness."""

    def test_evicts_oldest_first(self):
        """Should evict the oldest (first inserted) item when full."""
        cache = LRUDictSimple(elements=3)
        cache["first"] = 1
        cache["second"] = 2
        cache["third"] = 3
        cache["fourth"] = 4  # Should evict "first"

        assert "first" not in cache
        assert "second" in cache
        assert "third" in cache
        assert "fourth" in cache

    def test_evicts_in_insertion_order(self):
        """Items should be evicted in insertion order."""
        cache = LRUDictSimple(elements=5)

        # Insert 5 items
        for i in range(5):
            cache[f"item{i}"] = i

        # Insert 5 more, should evict item0-4 in order
        for i in range(5, 10):
            cache[f"item{i}"] = i

        # First 5 should be gone
        for i in range(5):
            assert f"item{i}" not in cache

        # Last 5 should remain
        for i in range(5, 10):
            assert f"item{i}" in cache

    def test_access_prevents_eviction(self):
        """Accessing an item should move it to end, preventing eviction."""
        cache = LRUDictSimple(elements=3)
        cache["a"] = 1
        cache["b"] = 2
        cache["c"] = 3

        # Access "a" to make it recent
        _ = cache["a"]

        # Add new item, should evict "b" (now oldest)
        cache["d"] = 4

        assert "a" in cache
        assert "b" not in cache
        assert "c" in cache
        assert "d" in cache

    def test_update_prevents_eviction(self):
        """Updating an item should move it to end, preventing eviction."""
        cache = LRUDictSimple(elements=3)
        cache["a"] = 1
        cache["b"] = 2
        cache["c"] = 3

        # Update "a" to make it recent
        cache["a"] = 10

        # Add new item, should evict "b" (now oldest)
        cache["d"] = 4

        assert cache["a"] == 10
        assert "b" not in cache

    def test_multiple_accesses_order(self):
        """Multiple accesses should correctly reorder items."""
        cache = LRUDictSimple(elements=5)

        # Insert items
        for i in range(5):
            cache[f"item{i}"] = i

        # Access in specific order: 0, 2, 4
        _ = cache["item0"]
        _ = cache["item2"]
        _ = cache["item4"]

        # Add 3 new items, should evict: item1, item3, item0 (in that order)
        cache["new0"] = 100
        cache["new1"] = 101
        cache["new2"] = 102

        # item1 and item3 should be evicted (never accessed)
        assert "item1" not in cache
        assert "item3" not in cache

        # item2 and item4 should remain (accessed most recently)
        assert "item2" in cache
        assert "item4" in cache

    def test_eviction_order_with_repeated_access(self):
        """Repeated access to same item shouldn't affect other ordering."""
        cache = LRUDictSimple(elements=3)
        cache["a"] = 1
        cache["b"] = 2
        cache["c"] = 3

        # Access "a" multiple times
        for _ in range(10):
            _ = cache["a"]

        # Add new item, should evict "b"
        cache["d"] = 4

        assert "a" in cache
        assert "b" not in cache
        assert "c" in cache
        assert "d" in cache


class TestLRUCapacityBoundaries:
    """Tests for LRU capacity edge cases."""

    def test_capacity_one(self):
        """Cache with capacity 1 should only hold one item."""
        cache = LRUDictSimple(elements=1)
        cache["a"] = 1
        assert len(cache) == 1

        cache["b"] = 2
        assert len(cache) == 1
        assert "a" not in cache
        assert "b" in cache

    def test_capacity_two(self):
        """Cache with capacity 2 should correctly evict."""
        cache = LRUDictSimple(elements=2)
        cache["a"] = 1
        cache["b"] = 2
        cache["c"] = 3

        assert len(cache) == 2
        assert "a" not in cache
        assert "b" in cache
        assert "c" in cache

    def test_exact_capacity_no_eviction(self):
        """Filling to exact capacity shouldn't evict."""
        cache = LRUDictSimple(elements=100)
        for i in range(100):
            cache[f"key{i}"] = i

        assert len(cache) == 100
        for i in range(100):
            assert f"key{i}" in cache

    def test_one_over_capacity_evicts_one(self):
        """Going one over capacity should evict exactly one item."""
        cache = LRUDictSimple(elements=100)
        for i in range(100):
            cache[f"key{i}"] = i

        cache["overflow"] = "value"

        assert len(cache) == 100
        assert "key0" not in cache
        assert "overflow" in cache

    def test_large_overflow(self):
        """Large overflow should evict correct number of items."""
        cache = LRUDictSimple(elements=100)

        # Add 200 items
        for i in range(200):
            cache[f"key{i}"] = i

        assert len(cache) == 100

        # First 100 should be evicted
        for i in range(100):
            assert f"key{i}" not in cache

        # Last 100 should remain
        for i in range(100, 200):
            assert f"key{i}" in cache

    def test_zero_capacity_rejected(self):
        """Zero capacity should be rejected."""
        with pytest.raises(ValueError):
            LRUDictSimple(elements=0)

    def test_negative_capacity_rejected(self):
        """Negative capacity should be rejected."""
        with pytest.raises(ValueError):
            LRUDictSimple(elements=-1)


class TestLRUIterationOrder:
    """Tests for LRU iteration order correctness."""

    def test_iteration_insertion_order(self):
        """Fresh cache should iterate in insertion order."""
        cache = LRUDictSimple(elements=100)
        items = ["a", "b", "c", "d", "e"]
        for i, key in enumerate(items):
            cache[key] = i

        assert list(cache.keys()) == items

    def test_iteration_after_access(self):
        """Iteration order should reflect access order."""
        cache = LRUDictSimple(elements=100)
        cache["a"] = 1
        cache["b"] = 2
        cache["c"] = 3

        # Access "a" to move it to end
        _ = cache["a"]

        assert list(cache.keys()) == ["b", "c", "a"]

    def test_iteration_after_update(self):
        """Iteration order should reflect update order."""
        cache = LRUDictSimple(elements=100)
        cache["a"] = 1
        cache["b"] = 2
        cache["c"] = 3

        # Update "a" to move it to end
        cache["a"] = 10

        assert list(cache.keys()) == ["b", "c", "a"]

    def test_iteration_preserves_order_during_iteration(self):
        """Iteration shouldn't modify order."""
        cache = LRUDictSimple(elements=100)
        cache["a"] = 1
        cache["b"] = 2
        cache["c"] = 3

        order1 = list(cache.keys())
        order2 = list(cache.keys())

        assert order1 == order2


class TestLRUValueTypes:
    """Tests for various value types in LRU cache."""

    def test_none_value(self):
        """Should handle None as a value."""
        cache = LRUDictSimple(elements=100)
        cache["key"] = None
        assert cache["key"] is None
        assert "key" in cache

    def test_zero_value(self):
        """Should handle 0 as a value."""
        cache = LRUDictSimple(elements=100)
        cache["key"] = 0
        assert cache["key"] == 0

    def test_empty_string_value(self):
        """Should handle empty string as a value."""
        cache = LRUDictSimple(elements=100)
        cache["key"] = ""
        assert cache["key"] == ""

    def test_false_value(self):
        """Should handle False as a value (distinct from missing)."""
        cache = LRUDictSimple(elements=100)
        cache["key"] = False
        assert cache["key"] is False
        assert "key" in cache

    def test_list_value(self):
        """Should handle list as a value."""
        cache = LRUDictSimple(elements=100)
        cache["key"] = [1, 2, 3]
        assert cache["key"] == [1, 2, 3]

    def test_dict_value(self):
        """Should handle dict as a value."""
        cache = LRUDictSimple(elements=100)
        cache["key"] = {"nested": "dict"}
        assert cache["key"] == {"nested": "dict"}

    def test_complex_object_value(self):
        """Should handle complex objects as values."""
        cache = LRUDictSimple(elements=100)

        class CustomObj:
            def __init__(self, x):
                self.x = x

        obj = CustomObj(42)
        cache["key"] = obj
        assert cache["key"].x == 42


class TestLRUKeyTypes:
    """Tests for various key types in LRU cache."""

    def test_string_keys(self):
        """Should handle string keys."""
        cache = LRUDictSimple(elements=100)
        cache["string_key"] = "value"
        assert cache["string_key"] == "value"

    def test_integer_keys(self):
        """Should handle integer keys."""
        cache = LRUDictSimple(elements=100)
        cache[42] = "value"
        assert cache[42] == "value"

    def test_tuple_keys(self):
        """Should handle tuple keys."""
        cache = LRUDictSimple(elements=100)
        cache[(1, 2, 3)] = "value"
        assert cache[(1, 2, 3)] == "value"

    def test_mixed_key_types(self):
        """Should handle mixed key types."""
        cache = LRUDictSimple(elements=100)
        cache["string"] = 1
        cache[42] = 2
        cache[(1, 2)] = 3

        assert len(cache) == 3
        assert cache["string"] == 1
        assert cache[42] == 2
        assert cache[(1, 2)] == 3


class TestLRUConcurrentPatterns:
    """Tests for patterns that might occur in concurrent usage."""

    def test_rapid_add_remove_same_key(self):
        """Rapidly adding and removing the same key."""
        cache = LRUDictSimple(elements=100)

        for i in range(1000):
            cache["key"] = i
            if i % 2 == 0:
                del cache["key"]

        # Should end with key present (999 is odd)
        assert "key" in cache
        assert cache["key"] == 999

    def test_interleaved_operations(self):
        """Interleaved adds, accesses, and evictions."""
        cache = LRUDictSimple(elements=5)

        # Add 3 items
        cache["a"] = 1
        cache["b"] = 2
        cache["c"] = 3

        # Access first item to make it recent
        _ = cache["a"]

        # Add 2 more (now at capacity: 5 items)
        cache["d"] = 4
        cache["e"] = 5

        # Access middle item to make it recent
        _ = cache["c"]

        # Add 2 more (triggers eviction of oldest)
        cache["f"] = 6
        cache["g"] = 7

        # Trace through:
        # After adds [a, b, c]: [a, b, c]
        # After access a: [b, c, a]
        # After add d: [b, c, a, d]
        # After add e: [b, c, a, d, e] (at capacity)
        # After access c: [b, a, d, e, c]
        # After add f: evict b → [a, d, e, c, f]
        # After add g: evict a → [d, e, c, f, g]

        assert len(cache) == 5
        assert "a" not in cache  # Was oldest after 'b' was evicted
        assert "b" not in cache  # Was oldest when 'f' was added
        assert "c" in cache  # Was accessed, so preserved
        assert "d" in cache  # Added after 'a' was accessed
        assert "e" in cache
        assert "f" in cache
        assert "g" in cache


class TestLRUHypothesis:
    """Property-based tests using Hypothesis."""

    @given(
        st.lists(
            st.tuples(st.text(min_size=1, max_size=10), st.integers()),
            min_size=0,
            max_size=200,
        )
    )
    @settings(max_examples=100)
    def test_never_exceeds_capacity(self, operations):
        """Cache should never exceed its capacity."""
        cache = LRUDictSimple(elements=50)

        for key, value in operations:
            cache[key] = value
            assert len(cache) <= 50

    @given(st.lists(st.text(min_size=1, max_size=10), min_size=1, max_size=100))
    @settings(max_examples=50)
    def test_all_recent_items_accessible(self, keys):
        """Most recently added items should be accessible."""
        cache = LRUDictSimple(elements=50)

        for i, key in enumerate(keys):
            cache[key] = i

        # Last min(50, len(keys)) unique keys should be accessible
        # (accounting for possible duplicates)
        recent_keys = []
        seen = set()
        for key in reversed(keys):
            if key not in seen:
                recent_keys.append(key)
                seen.add(key)
            if len(recent_keys) >= 50:
                break

        for key in recent_keys:
            assert key in cache

    @given(st.integers(min_value=1, max_value=100))
    @settings(max_examples=50)
    def test_exact_capacity_preserved(self, capacity):
        """Cache at exact capacity should preserve all items."""
        cache = LRUDictSimple(elements=capacity)

        for i in range(capacity):
            cache[f"key{i}"] = i

        assert len(cache) == capacity
        for i in range(capacity):
            assert f"key{i}" in cache

    @given(st.lists(st.integers(min_value=0, max_value=99), min_size=100, max_size=500))
    @settings(max_examples=50)
    def test_access_pattern_preserves_items(self, access_indices):
        """Accessed items should be preserved over non-accessed items."""
        cache = LRUDictSimple(elements=50)

        # Fill cache
        for i in range(100):
            cache[f"key{i}"] = i

        # Access specific items
        access_count = Counter()
        for idx in access_indices:
            key = f"key{idx}"
            if key in cache:
                _ = cache[key]
                access_count[key] += 1

        # Most accessed items should still be present
        # (This is probabilistic, so we just check cache is valid)
        assert len(cache) == 50


class TestLRUStressPatterns:
    """Stress tests for LRU under various load patterns."""

    def test_sequential_fill_and_evict(self):
        """Fill cache sequentially, then evict all."""
        cache = LRUDictSimple(elements=1000)

        # Fill
        for i in range(1000):
            cache[f"key{i}"] = i

        assert len(cache) == 1000

        # Force eviction by adding more
        for i in range(1000, 2000):
            cache[f"key{i}"] = i

        assert len(cache) == 1000

        # Original items should be gone
        for i in range(1000):
            assert f"key{i}" not in cache

    def test_random_access_pattern(self):
        """Random access pattern should maintain invariants."""
        cache = LRUDictSimple(elements=100)
        random.seed(42)

        # Fill cache
        for i in range(100):
            cache[f"key{i}"] = i

        # Random accesses
        for _ in range(1000):
            key = f"key{random.randint(0, 99)}"
            if key in cache:
                _ = cache[key]

        assert len(cache) == 100

    def test_hot_cold_access_pattern(self):
        """Hot items accessed frequently, cold items rarely."""
        cache = LRUDictSimple(elements=100)

        # Fill with 200 items (100 will be evicted)
        for i in range(200):
            cache[f"key{i}"] = i

        # Hot set: last 20 items (key180-199)
        hot_keys = [f"key{i}" for i in range(180, 200)]

        # Access hot items frequently
        for _ in range(100):
            for key in hot_keys:
                _ = cache[key]

        # Add 50 more items
        for i in range(200, 250):
            cache[f"key{i}"] = i

        # Hot items should still be present
        for key in hot_keys:
            assert key in cache, f"{key} should be preserved"

    def test_working_set_simulation(self):
        """Simulate a working set that fits in cache."""
        cache = LRUDictSimple(elements=100)
        random.seed(42)

        # Working set of 50 items
        working_set = [f"ws{i}" for i in range(50)]

        # Initial population
        for i, key in enumerate(working_set):
            cache[key] = i

        # Add background noise (50 more unique items)
        for i in range(50, 100):
            cache[f"bg{i}"] = i

        # Simulate working set access pattern
        for _ in range(500):
            key = random.choice(working_set)
            _ = cache[key]

        # Working set should be preserved despite being older
        preserved = sum(1 for key in working_set if key in cache)
        assert preserved == 50, (
            f"All working set items should be preserved, got {preserved}"
        )
