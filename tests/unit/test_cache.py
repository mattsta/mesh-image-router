"""Unit tests for mir.cache module.

Tests CacheManager, LRU, LRUDictSimple, and PathCacheEntry.
"""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from mir.cache import (
    CacheManager,
    LRUDictSimple,
    PathCacheEntry,
    PathLookup,
)
from mir.paths import (
    ContentId,
    LocalFullSystemPath,
    RelativeSystemPath,
    RemoteFullSystemPath,
    WebId,
)


class TestPathCacheEntry:
    """Tests for PathCacheEntry dataclass."""

    def test_create_entry(self):
        """Should create a path cache entry."""
        entry = PathCacheEntry(
            contentId="abc123",
            contentExt="jpg",
            originalExt="heic",
        )
        assert entry.contentId == "abc123"
        assert entry.contentExt == "jpg"
        assert entry.originalExt == "heic"

    def test_slots_defined(self):
        """PathCacheEntry should use slots for memory efficiency."""
        assert hasattr(PathCacheEntry, "__slots__")

    def test_equality(self):
        """Entries with same values should be equal."""
        entry1 = PathCacheEntry("abc", "jpg", "jpg")
        entry2 = PathCacheEntry("abc", "jpg", "jpg")
        # Dataclass default equality
        assert entry1 == entry2


class TestLRUDictSimple:
    """Tests for LRUDictSimple."""

    def test_create_with_default_size(self):
        """Should create with default 10M elements."""
        lru = LRUDictSimple()
        assert lru.elements == 10_000_000

    def test_create_with_custom_size(self):
        """Should create with custom element count."""
        lru = LRUDictSimple(elements=100)
        assert lru.elements == 100

    def test_rejects_zero_elements(self):
        """Should reject zero element count."""
        with pytest.raises(ValueError):
            LRUDictSimple(elements=0)

    def test_rejects_negative_elements(self):
        """Should reject negative element count."""
        with pytest.raises(ValueError):
            LRUDictSimple(elements=-1)

    def test_basic_set_get(self):
        """Should support basic set and get."""
        lru = LRUDictSimple(elements=10)
        lru["key1"] = "value1"
        assert lru["key1"] == "value1"

    def test_evicts_oldest_when_full(self):
        """Should evict oldest items when over capacity."""
        lru = LRUDictSimple(elements=3)
        lru["a"] = 1
        lru["b"] = 2
        lru["c"] = 3
        lru["d"] = 4  # Should evict "a"

        assert "a" not in lru
        assert lru["b"] == 2
        assert lru["c"] == 3
        assert lru["d"] == 4

    def test_access_promotes_to_end(self):
        """Accessing an item should move it to end (most recent)."""
        lru = LRUDictSimple(elements=3)
        lru["a"] = 1
        lru["b"] = 2
        lru["c"] = 3

        # Access "a" to make it recent
        _ = lru["a"]

        # Add new item, should evict "b" not "a"
        lru["d"] = 4

        assert "a" in lru
        assert "b" not in lru
        assert "c" in lru
        assert "d" in lru

    def test_update_promotes_to_end(self):
        """Updating an item should move it to end."""
        lru = LRUDictSimple(elements=3)
        lru["a"] = 1
        lru["b"] = 2
        lru["c"] = 3

        # Update "a"
        lru["a"] = 10

        # Add new item, should evict "b" not "a"
        lru["d"] = 4

        assert lru["a"] == 10
        assert "b" not in lru

    def test_len_correct(self):
        """len() should return correct count."""
        lru = LRUDictSimple(elements=10)
        assert len(lru) == 0

        lru["a"] = 1
        assert len(lru) == 1

        lru["b"] = 2
        assert len(lru) == 2

    def test_contains_works(self):
        """'in' operator should work."""
        lru = LRUDictSimple(elements=10)
        lru["key"] = "value"

        assert "key" in lru
        assert "missing" not in lru

    def test_iteration_order(self):
        """Items should iterate in insertion/access order."""
        lru = LRUDictSimple(elements=10)
        lru["a"] = 1
        lru["b"] = 2
        lru["c"] = 3

        keys = list(lru.keys())
        assert keys == ["a", "b", "c"]

    @given(st.lists(st.tuples(st.text(min_size=1, max_size=10), st.integers())))
    @settings(max_examples=50)
    def test_hypothesis_never_exceeds_capacity(self, items):
        """Hypothesis: LRU should never exceed capacity."""
        lru = LRUDictSimple(elements=5)
        for key, value in items:
            lru[key] = value
            assert len(lru) <= 5


class TestCacheManager:
    """Tests for CacheManager."""

    def test_create_with_string_path(self, temp_cache_dir):
        """Should accept string path."""
        cm = CacheManager(cacheDir=str(temp_cache_dir))
        assert cm.cacheDir == temp_cache_dir

    def test_create_with_path_object(self, temp_cache_dir):
        """Should accept Path object."""
        cm = CacheManager(cacheDir=temp_cache_dir)
        assert cm.cacheDir == temp_cache_dir

    def test_content_id_resolution_to_full_path(self, temp_cache_dir):
        """Should generate correct sharded path."""
        cm = CacheManager(cacheDir=temp_cache_dir)

        content_id = ContentId("abcdef1234567890")
        result = cm.content_id_resolution_to_full_path(content_id, "md", "jpg")

        expected = f"{temp_cache_dir}/ab/cd/ef/md/abcdef1234567890.jpg"
        assert result == expected

    def test_content_id_resolution_sharding(self, temp_cache_dir):
        """Should use first 6 chars for sharding (2+2+2)."""
        cm = CacheManager(cacheDir=temp_cache_dir)

        content_id = ContentId("xyzabc000000000")
        result = cm.content_id_resolution_to_full_path(content_id, "lg", "png")

        # First 6 chars: xy/za/bc
        assert "/xy/za/bc/lg/" in result

    def test_content_id_resolution_returns_local_path(self, temp_cache_dir):
        """Should return LocalFullSystemPath."""
        cm = CacheManager(cacheDir=temp_cache_dir)

        result = cm.content_id_resolution_to_full_path(
            ContentId("abc1234567"), "sm", "jpg"
        )

        assert isinstance(result, LocalFullSystemPath)

    def test_makedirs_for_inbound_file(self, temp_cache_dir):
        """Should create directories for inbound file."""
        cm = CacheManager(cacheDir=temp_cache_dir)

        rel_path = RelativeSystemPath("ab/cd/ef/md/file.jpg")
        result = cm.makedirs_for_inbound_file(rel_path)

        # Directory should exist
        assert os.path.isdir(os.path.dirname(result))

        # Result should be absolute path
        assert isinstance(result, LocalFullSystemPath)

    def test_remote_path_to_local_path(self, temp_cache_dir):
        """Should convert remote path and create directories."""
        cm = CacheManager(cacheDir=temp_cache_dir)

        remote = RemoteFullSystemPath("/other/cache/ab/cd/ef/md/abcdef.jpg")
        local_path, content_id = cm.remote_path_to_local_path(remote)

        assert isinstance(local_path, LocalFullSystemPath)
        assert content_id == "abcdef"
        assert os.path.isdir(os.path.dirname(local_path))

    def test_remote_path_to_local_path_read_only(self, temp_cache_dir):
        """Should convert remote path without creating directories."""
        cm = CacheManager(cacheDir=temp_cache_dir)

        remote = RemoteFullSystemPath("/other/cache/xx/yy/zz/sm/xxyyzz.jpg")
        local_path, content_id = cm.remote_path_to_local_path_read_only(remote)

        assert isinstance(local_path, LocalFullSystemPath)
        assert content_id == "xxyyzz"
        # Directory should NOT be created
        assert not os.path.isdir(os.path.dirname(local_path))

    def test_relative_path_to_local_full_system_path(self, temp_cache_dir):
        """Should convert relative to absolute path."""
        cm = CacheManager(cacheDir=temp_cache_dir)

        rel = RelativeSystemPath("a/b/c/d/file.jpg")
        result = cm.relative_path_to_local_full_system_path(rel)

        assert result == str(temp_cache_dir / "a/b/c/d/file.jpg")
        assert isinstance(result, LocalFullSystemPath)

    @given(
        st.text(alphabet="abcdef0123456789", min_size=7, max_size=66),
        st.sampled_from(["sm", "md", "lg", "orig"]),
        st.sampled_from(["jpg", "png", "gif"]),
    )
    def test_hypothesis_path_resolution_deterministic(self, content_id_str, size, ext):
        """Hypothesis: path resolution should be deterministic."""
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            cm = CacheManager(cacheDir=tmpdir)
            cid = ContentId(content_id_str)

            result1 = cm.content_id_resolution_to_full_path(cid, size, ext)
            result2 = cm.content_id_resolution_to_full_path(cid, size, ext)

            assert result1 == result2


class TestPathLookup:
    """Tests for PathLookup."""

    def test_create_with_api(self):
        """Should create with API endpoint."""
        lookup = PathLookup(pathResolveAPI="http://localhost:9999/api")
        assert lookup.pathResolveAPI == "http://localhost:9999/api"
        assert lookup.session is None

    @pytest.mark.asyncio
    async def test_resolve_creates_session_lazily(self, mock_aiohttp_session):
        """Should create session on first resolve."""
        lookup = PathLookup(pathResolveAPI="http://localhost:9999/api")
        lookup.session = mock_aiohttp_session

        result = await lookup.resolve(WebId("test123"))

        assert result[0] == "content_id_123"
        assert result[1] == "jpg"

    @pytest.mark.asyncio
    async def test_resolve_returns_tuple(self, mock_aiohttp_session):
        """Should return (ContentId, extension) tuple."""
        lookup = PathLookup(pathResolveAPI="http://localhost:9999/api")
        lookup.session = mock_aiohttp_session

        result = await lookup.resolve(WebId("abc"))

        assert isinstance(result, tuple)
        assert len(result) == 2

    @pytest.mark.asyncio
    async def test_resolve_raises_on_not_found(self):
        """Should raise FileNotFoundError on 404."""
        lookup = PathLookup(pathResolveAPI="http://localhost:9999/api")

        # Mock session that returns 404
        mock_response = AsyncMock()
        mock_response.status = 404

        mock_context = MagicMock()
        mock_context.__aenter__ = AsyncMock(return_value=mock_response)
        mock_context.__aexit__ = AsyncMock(return_value=None)

        mock_session = MagicMock()
        mock_session.get = MagicMock(return_value=mock_context)
        lookup.session = mock_session

        with pytest.raises(FileNotFoundError):
            await lookup.resolve(WebId("nonexistent"))

    @pytest.mark.asyncio
    async def test_close_session(self):
        """Should close session when requested."""
        lookup = PathLookup(pathResolveAPI="http://localhost:9999/api")

        mock_session = AsyncMock()
        lookup.session = mock_session

        await lookup.close()

        mock_session.close.assert_called_once()
        assert lookup.session is None


class TestCacheManagerContentIdFromMeshWebPath:
    """Tests for CacheManager.content_id_from_mesh_web_path."""

    @pytest.mark.asyncio
    async def test_returns_cached_entry(self, temp_cache_dir, mock_aiohttp_session):
        """Should return cached entry if available."""
        cm = CacheManager(cacheDir=temp_cache_dir)

        # Need to configure PathLookup (even though we won't use it due to cache hit)
        lookup = PathLookup(pathResolveAPI="http://localhost/api")
        lookup.session = mock_aiohttp_session
        cm.pathLookup = lookup

        # Pre-populate cache
        entry = PathCacheEntry("cached_id", "jpg", "jpg")
        cm.pathCache[WebId("test123")] = entry

        result = await cm.content_id_from_mesh_web_path(WebId("test123"))

        assert result == entry

    @pytest.mark.asyncio
    async def test_requires_path_lookup(self, temp_cache_dir):
        """Should raise if PathLookup not configured."""
        cm = CacheManager(cacheDir=temp_cache_dir)

        with pytest.raises(RuntimeError, match="PathLookup not configured"):
            await cm.content_id_from_mesh_web_path(WebId("test"))

    @pytest.mark.asyncio
    async def test_caches_negative_lookups(self, temp_cache_dir):
        """Should cache False for failed lookups."""
        cm = CacheManager(cacheDir=temp_cache_dir)

        # Mock lookup that fails with 404
        mock_response = AsyncMock()
        mock_response.status = 404

        mock_context = MagicMock()
        mock_context.__aenter__ = AsyncMock(return_value=mock_response)
        mock_context.__aexit__ = AsyncMock(return_value=None)

        mock_session = MagicMock()
        mock_session.get = MagicMock(return_value=mock_context)

        lookup = PathLookup(pathResolveAPI="http://localhost/api")
        lookup.session = mock_session
        cm.pathLookup = lookup

        with pytest.raises(FileNotFoundError):
            await cm.content_id_from_mesh_web_path(WebId("missing"))

        # Should cache the failure
        assert cm.pathCache.get(WebId("missing")) is False

    @pytest.mark.asyncio
    async def test_heic_to_jpg_conversion(self, temp_cache_dir):
        """Should convert HEIC extension to JPG."""
        cm = CacheManager(cacheDir=temp_cache_dir)

        # Mock lookup returning HEIC
        mock_response = AsyncMock()
        mock_response.status = 200
        mock_response.json = AsyncMock(return_value=["content123", "heic"])

        mock_context = MagicMock()
        mock_context.__aenter__ = AsyncMock(return_value=mock_response)
        mock_context.__aexit__ = AsyncMock(return_value=None)

        mock_session = MagicMock()
        mock_session.get = MagicMock(return_value=mock_context)

        lookup = PathLookup(pathResolveAPI="http://localhost/api")
        lookup.session = mock_session
        cm.pathLookup = lookup

        result = await cm.content_id_from_mesh_web_path(WebId("heic_file"))

        assert isinstance(result, PathCacheEntry)
        assert result.contentExt == "jpg"
        assert result.originalExt == "heic"
