"""Tests for LRU wrapper class (disk-backed S4LRU integration).

These tests mock the S4LRU dependency to test the LRU wrapper logic independently.
"""

import os
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import pytest


class TestLRUInit:
    """Tests for LRU initialization."""

    @pytest.fixture
    def mock_s4lru(self):
        """Mock S4LRU class."""
        with patch("mir.cache.S4LRU") as mock_class:
            mock_instance = MagicMock()
            mock_instance.evictCheck.return_value = False
            mock_instance.evict.return_value = []
            mock_class.return_value = mock_instance
            yield mock_class, mock_instance

    @pytest.fixture
    def mock_disk_usage(self):
        """Mock shutil.disk_usage."""
        with patch("mir.cache.shutil.disk_usage") as mock:
            # 100GB total, 50GB used, 50GB free
            mock.return_value = (100 * (1 << 30), 50 * (1 << 30), 50 * (1 << 30))
            yield mock

    def test_creates_node_name(self, tmp_path, mock_s4lru, mock_disk_usage):
        """Node name is formatted as levelIdx-serverIdx."""
        from mir.cache import LRU

        lru = LRU(levelIdx=2, serverIdx=5, cacheDir=tmp_path)
        assert lru.nodeName == "2-5"

    def test_node_name_zero_indices(self, tmp_path, mock_s4lru, mock_disk_usage):
        """Node name works with zero indices."""
        from mir.cache import LRU

        lru = LRU(levelIdx=0, serverIdx=0, cacheDir=tmp_path)
        assert lru.nodeName == "0-0"

    def test_calculates_capacity_from_disk(self, tmp_path, mock_s4lru, mock_disk_usage):
        """Capacity = free + current_used - buffer."""
        from mir.cache import LRU

        # Create some files in cache dir
        (tmp_path / "file1.dat").write_bytes(b"x" * 1024)
        (tmp_path / "file2.dat").write_bytes(b"y" * 2048)

        lru = LRU(levelIdx=0, serverIdx=0, cacheDir=tmp_path)

        # Expected: 50GB free + 3072 bytes used - 1GB buffer
        expected = (50 * (1 << 30)) + 3072 - (1 << 30)

        mock_s4lru[0].assert_called_once()
        call_kwargs = mock_s4lru[0].call_args
        assert call_kwargs[1]["capacity"] == expected

    def test_respects_free_geebees_buffer(self, tmp_path, mock_s4lru, mock_disk_usage):
        """Default 1GB buffer is reserved."""
        from mir.cache import LRU

        lru = LRU(levelIdx=0, serverIdx=0, cacheDir=tmp_path, freeGeeBees=1)

        # With empty cache: 50GB - 1GB = 49GB
        expected = 50 * (1 << 30) - 1 * (1 << 30)

        call_kwargs = mock_s4lru[0].call_args
        assert call_kwargs[1]["capacity"] == expected

    def test_custom_free_geebees(self, tmp_path, mock_s4lru, mock_disk_usage):
        """Custom buffer values work."""
        from mir.cache import LRU

        lru = LRU(levelIdx=0, serverIdx=0, cacheDir=tmp_path, freeGeeBees=5)

        # With empty cache: 50GB - 5GB = 45GB
        expected = 50 * (1 << 30) - 5 * (1 << 30)

        call_kwargs = mock_s4lru[0].call_args
        assert call_kwargs[1]["capacity"] == expected

    def test_handles_empty_cache_dir(self, tmp_path, mock_s4lru, mock_disk_usage):
        """Works with empty directory."""
        from mir.cache import LRU

        lru = LRU(levelIdx=0, serverIdx=0, cacheDir=tmp_path)

        # Should not raise
        assert lru.added == 0

    def test_handles_populated_cache_dir(self, tmp_path, mock_s4lru, mock_disk_usage):
        """Correctly sums existing file sizes including subdirs."""
        from mir.cache import LRU

        # Create nested structure
        subdir = tmp_path / "subdir"
        subdir.mkdir()
        (tmp_path / "file1.dat").write_bytes(b"x" * 1000)
        (subdir / "file2.dat").write_bytes(b"y" * 2000)

        lru = LRU(levelIdx=0, serverIdx=0, cacheDir=tmp_path)

        # Capacity should include 3000 bytes used
        call_kwargs = mock_s4lru[0].call_args
        capacity = call_kwargs[1]["capacity"]
        # 50GB + 3000 - 1GB
        expected = (50 * (1 << 30)) + 3000 - (1 << 30)
        assert capacity == expected

    def test_creates_s4lru_with_name(self, tmp_path, mock_s4lru, mock_disk_usage):
        """S4LRU is instantiated with node name."""
        from mir.cache import LRU

        lru = LRU(levelIdx=3, serverIdx=7, cacheDir=tmp_path)

        call_kwargs = mock_s4lru[0].call_args
        assert call_kwargs[1]["name"] == "3-7"


class TestLRUIncrement:
    """Tests for LRU increment method."""

    @pytest.fixture
    def mock_s4lru(self):
        """Mock S4LRU class."""
        with patch("mir.cache.S4LRU") as mock_class:
            mock_instance = MagicMock()
            mock_instance.evictCheck.return_value = False
            mock_instance.evict.return_value = []
            mock_class.return_value = mock_instance
            yield mock_class, mock_instance

    @pytest.fixture
    def mock_disk_usage(self):
        """Mock shutil.disk_usage."""
        with patch("mir.cache.shutil.disk_usage") as mock:
            mock.return_value = (100 * (1 << 30), 50 * (1 << 30), 50 * (1 << 30))
            yield mock

    @pytest.fixture
    def lru(self, tmp_path, mock_s4lru, mock_disk_usage):
        """Create LRU instance with mocked S4LRU."""
        from mir.cache import LRU

        return LRU(levelIdx=0, serverIdx=0, cacheDir=tmp_path)

    def test_increments_s4lru(self, lru, mock_s4lru):
        """Calls through to S4LRU.increment."""
        lru.increment("key1", 1024)

        mock_s4lru[1].increment.assert_called_once_with("key1", 1024)

    def test_coerces_key_to_string(self, lru, mock_s4lru):
        """Path objects converted to strings."""
        path_key = Path("/some/path/file.dat")
        lru.increment(path_key, 512)

        mock_s4lru[1].increment.assert_called_once_with("/some/path/file.dat", 512)

    def test_tracks_add_count(self, lru, mock_s4lru):
        """self.added counter increments."""
        assert lru.added == 0

        lru.increment("key1", 100)
        assert lru.added == 1

        lru.increment("key2", 200)
        assert lru.added == 2

    def test_triggers_evict_check(self, lru, mock_s4lru):
        """Calls S4LRU.evictCheck after increment."""
        lru.increment("key1", 100)

        mock_s4lru[1].evictCheck.assert_called_once()

    def test_calls_expire_when_evict_needed(
        self, tmp_path, mock_s4lru, mock_disk_usage
    ):
        """Triggers expire() when evictCheck returns True."""
        mock_s4lru[1].evictCheck.return_value = True
        mock_s4lru[1].evict.return_value = ["file1.dat"]

        # Create the file that will be evicted
        (tmp_path / "file1.dat").write_bytes(b"x" * 100)

        from mir.cache import LRU

        lru = LRU(levelIdx=0, serverIdx=0, cacheDir=tmp_path)

        lru.increment("key1", 100)

        # File should be deleted
        assert not (tmp_path / "file1.dat").exists()

    def test_no_expire_when_not_needed(self, lru, mock_s4lru):
        """No expire when evictCheck returns False."""
        mock_s4lru[1].evictCheck.return_value = False

        lru.increment("key1", 100)

        mock_s4lru[1].evict.assert_not_called()

    def test_flushes_every_1024_updates(self, lru, mock_s4lru):
        """flush_counters called at 1024 intervals."""
        for i in range(1024):
            lru.increment(f"key{i}", 100)

        mock_s4lru[1].flushCounters.assert_called_once()

    def test_no_flush_before_1024(self, lru, mock_s4lru):
        """No flush at 1023 updates."""
        for i in range(1023):
            lru.increment(f"key{i}", 100)

        mock_s4lru[1].flushCounters.assert_not_called()

    def test_flushes_at_multiples_of_1024(self, lru, mock_s4lru):
        """Flush happens at each 1024 multiple."""
        for i in range(2048):
            lru.increment(f"key{i}", 100)

        assert mock_s4lru[1].flushCounters.call_count == 2


class TestLRUEviction:
    """Tests for LRU eviction methods."""

    @pytest.fixture
    def mock_s4lru(self):
        """Mock S4LRU class."""
        with patch("mir.cache.S4LRU") as mock_class:
            mock_instance = MagicMock()
            mock_instance.evictCheck.return_value = False
            mock_instance.evict.return_value = []
            mock_class.return_value = mock_instance
            yield mock_class, mock_instance

    @pytest.fixture
    def mock_disk_usage(self):
        """Mock shutil.disk_usage."""
        with patch("mir.cache.shutil.disk_usage") as mock:
            mock.return_value = (100 * (1 << 30), 50 * (1 << 30), 50 * (1 << 30))
            yield mock

    def test_evict_returns_paths(self, tmp_path, mock_s4lru, mock_disk_usage):
        """Returns list of evicted paths from S4LRU."""
        mock_s4lru[1].evict.return_value = ["file1.dat", "file2.dat"]

        from mir.cache import LRU

        lru = LRU(levelIdx=0, serverIdx=0, cacheDir=tmp_path)

        result = lru.evict()

        assert result == ["file1.dat", "file2.dat"]

    def test_expire_deletes_files(self, tmp_path, mock_s4lru, mock_disk_usage):
        """Files are removed from filesystem."""
        # Create files
        (tmp_path / "file1.dat").write_bytes(b"x" * 100)
        (tmp_path / "file2.dat").write_bytes(b"y" * 100)

        mock_s4lru[1].evict.return_value = ["file1.dat", "file2.dat"]

        from mir.cache import LRU

        lru = LRU(levelIdx=0, serverIdx=0, cacheDir=tmp_path)

        lru.expire()

        assert not (tmp_path / "file1.dat").exists()
        assert not (tmp_path / "file2.dat").exists()

    def test_expire_handles_missing_files(self, tmp_path, mock_s4lru, mock_disk_usage):
        """FileNotFoundError is caught silently."""
        mock_s4lru[1].evict.return_value = ["nonexistent.dat"]

        from mir.cache import LRU

        lru = LRU(levelIdx=0, serverIdx=0, cacheDir=tmp_path)

        # Should not raise
        lru.expire()

    def test_expire_partial_missing(self, tmp_path, mock_s4lru, mock_disk_usage):
        """Continues deleting after missing file."""
        (tmp_path / "file2.dat").write_bytes(b"y" * 100)

        mock_s4lru[1].evict.return_value = ["missing.dat", "file2.dat"]

        from mir.cache import LRU

        lru = LRU(levelIdx=0, serverIdx=0, cacheDir=tmp_path)

        lru.expire()

        # file2.dat should still be deleted even though missing.dat failed
        assert not (tmp_path / "file2.dat").exists()

    def test_expire_joins_cache_dir(self, tmp_path, mock_s4lru, mock_disk_usage):
        """Paths are joined with cacheDir."""
        (tmp_path / "subpath" / "file.dat").parent.mkdir(parents=True)
        (tmp_path / "subpath" / "file.dat").write_bytes(b"x" * 100)

        mock_s4lru[1].evict.return_value = ["subpath/file.dat"]

        from mir.cache import LRU

        lru = LRU(levelIdx=0, serverIdx=0, cacheDir=tmp_path)

        lru.expire()

        assert not (tmp_path / "subpath" / "file.dat").exists()


class TestLRUFlush:
    """Tests for LRU flush methods."""

    @pytest.fixture
    def mock_s4lru(self):
        """Mock S4LRU class."""
        with patch("mir.cache.S4LRU") as mock_class:
            mock_instance = MagicMock()
            mock_instance.evictCheck.return_value = False
            mock_instance.evict.return_value = []
            mock_class.return_value = mock_instance
            yield mock_class, mock_instance

    @pytest.fixture
    def mock_disk_usage(self):
        """Mock shutil.disk_usage."""
        with patch("mir.cache.shutil.disk_usage") as mock:
            mock.return_value = (100 * (1 << 30), 50 * (1 << 30), 50 * (1 << 30))
            yield mock

    def test_flush_counters_calls_s4lru(self, tmp_path, mock_s4lru, mock_disk_usage):
        """Calls S4LRU.flushCounters."""
        from mir.cache import LRU

        lru = LRU(levelIdx=0, serverIdx=0, cacheDir=tmp_path)

        lru.flush_counters()

        mock_s4lru[1].flushCounters.assert_called_once()

    def test_shutdown_flushes(self, tmp_path, mock_s4lru, mock_disk_usage):
        """shutdown() calls flush_counters."""
        from mir.cache import LRU

        lru = LRU(levelIdx=0, serverIdx=0, cacheDir=tmp_path)

        lru.shutdown()

        mock_s4lru[1].flushCounters.assert_called_once()

    def test_repr_calls_s4lru(self, tmp_path, mock_s4lru, mock_disk_usage):
        """repr() calls S4LRU.repr."""
        from mir.cache import LRU

        lru = LRU(levelIdx=0, serverIdx=0, cacheDir=tmp_path)

        lru.repr()

        mock_s4lru[1].repr.assert_called_once()


class TestLRUIntegration:
    """Integration tests for LRU lifecycle."""

    @pytest.fixture
    def mock_s4lru(self):
        """Mock S4LRU class."""
        with patch("mir.cache.S4LRU") as mock_class:
            mock_instance = MagicMock()
            mock_instance.evictCheck.return_value = False
            mock_instance.evict.return_value = []
            mock_class.return_value = mock_instance
            yield mock_class, mock_instance

    @pytest.fixture
    def mock_disk_usage(self):
        """Mock shutil.disk_usage."""
        with patch("mir.cache.shutil.disk_usage") as mock:
            mock.return_value = (100 * (1 << 30), 50 * (1 << 30), 50 * (1 << 30))
            yield mock

    def test_full_lifecycle(self, tmp_path, mock_s4lru, mock_disk_usage):
        """Init -> increments -> eviction -> shutdown."""
        from mir.cache import LRU

        # Create some cache files
        for i in range(3):
            (tmp_path / f"file{i}.dat").write_bytes(b"x" * 1024)

        # Initialize
        lru = LRU(levelIdx=1, serverIdx=2, cacheDir=tmp_path)
        assert lru.nodeName == "1-2"

        # Add items
        for i in range(100):
            lru.increment(f"key{i}", 512)

        assert lru.added == 100

        # Trigger eviction
        mock_s4lru[1].evictCheck.return_value = True
        mock_s4lru[1].evict.return_value = ["file0.dat", "file1.dat"]

        lru.increment("final_key", 1024)

        assert not (tmp_path / "file0.dat").exists()
        assert not (tmp_path / "file1.dat").exists()
        assert (tmp_path / "file2.dat").exists()

        # Shutdown
        lru.shutdown()
        mock_s4lru[1].flushCounters.assert_called()

    def test_path_types_coerced(self, tmp_path, mock_s4lru, mock_disk_usage):
        """Various path types are coerced to strings."""
        from mir.cache import LRU
        from mir.paths import FullSystemPath, RelativeSystemPath

        lru = LRU(levelIdx=0, serverIdx=0, cacheDir=tmp_path)

        # Test with different path types
        lru.increment(Path("/abs/path"), 100)
        lru.increment("/string/path", 200)
        lru.increment(FullSystemPath("/full/system"), 300)
        lru.increment(RelativeSystemPath("relative/path"), 400)

        # All should be passed as strings
        calls = mock_s4lru[1].increment.call_args_list
        assert calls[0][0][0] == "/abs/path"
        assert calls[1][0][0] == "/string/path"
        assert calls[2][0][0] == "/full/system"
        assert calls[3][0][0] == "relative/path"
