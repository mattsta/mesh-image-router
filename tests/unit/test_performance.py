"""Tests for performance optimization utilities."""

import asyncio
from pathlib import Path

import pytest

from mir.performance import AsyncDiskScanner, ControlNodeConnectionPool


class TestAsyncDiskScanner:
    """Tests for AsyncDiskScanner."""

    @pytest.mark.asyncio
    async def test_calculate_cache_size_empty(self, tmp_path):
        """Empty directory returns zero."""
        scanner = AsyncDiskScanner(cache_dir=tmp_path)
        total_bytes, total_items = await scanner.calculate_cache_size()

        assert total_bytes == 0
        assert total_items == 0

    @pytest.mark.asyncio
    async def test_calculate_cache_size_with_files(self, tmp_path):
        """Correctly calculates size and count."""
        # Create test files
        (tmp_path / "file1.txt").write_bytes(b"x" * 1000)
        (tmp_path / "file2.txt").write_bytes(b"y" * 2000)

        subdir = tmp_path / "subdir"
        subdir.mkdir()
        (subdir / "file3.txt").write_bytes(b"z" * 500)

        scanner = AsyncDiskScanner(cache_dir=tmp_path)
        total_bytes, total_items = await scanner.calculate_cache_size()

        assert total_bytes == 3500
        assert total_items == 3

    @pytest.mark.asyncio
    async def test_non_blocking(self, tmp_path):
        """Scan doesn't block event loop."""
        # Create many files
        for i in range(100):
            (tmp_path / f"file{i}.txt").write_bytes(b"x" * 100)

        scanner = AsyncDiskScanner(cache_dir=tmp_path)

        # Run scan alongside other async work
        async def other_work():
            await asyncio.sleep(0.001)
            return "completed"

        # Both should complete concurrently
        results = await asyncio.gather(
            scanner.calculate_cache_size(),
            other_work(),
        )

        assert results[1] == "completed"
        assert results[0][1] == 100  # 100 files


class TestControlNodeConnectionPool:
    """Tests for ControlNodeConnectionPool."""

    @pytest.fixture
    def mock_control_node_class(self):
        """Mock ControlNode class for testing."""
        from unittest.mock import MagicMock, AsyncMock

        def create_mock_node(*args, **kwargs):
            node = MagicMock()
            node.name = kwargs.get("name", "test")
            node.setup = AsyncMock()
            node.is_up = MagicMock(return_value=True)
            node.active_requests = 0
            node.stream_path = AsyncMock()
            node.save_bytes_into_file = AsyncMock(return_value=1024)
            return node

        return create_mock_node

    @pytest.mark.asyncio
    async def test_pool_initialization(self, mock_control_node_class):
        """Pool initializes with correct number of connections."""
        from unittest.mock import patch

        with patch("mir.fetchers.ControlNode", side_effect=mock_control_node_class):
            pool = ControlNodeConnectionPool(
                name="test-peer",
                host="localhost",
                port=5556,
                auth_key=b"test-key",
                pool_size=4,
            )

            await pool.setup()

            assert len(pool.connections) == 4
            assert all(conn.setup.called for conn in pool.connections)

    @pytest.mark.asyncio
    async def test_get_connection_least_loaded(self, mock_control_node_class):
        """get_connection returns least-loaded connection."""
        from unittest.mock import patch

        with patch("mir.fetchers.ControlNode", side_effect=mock_control_node_class):
            pool = ControlNodeConnectionPool(
                name="test",
                host="localhost",
                port=5556,
                auth_key=b"test-key",
                pool_size=3,
            )
            await pool.setup()

            # Set different load levels
            for conn in pool.connections:
                if not hasattr(conn, "active_requests"):
                    conn.active_requests = 0

            pool.connections[0].active_requests = 5
            pool.connections[1].active_requests = 2
            pool.connections[2].active_requests = 8

            # Should return connection with lowest load (index 1)
            conn = await pool.get_connection()
            assert conn == pool.connections[1]
            assert conn.active_requests == 3  # Incremented

    @pytest.mark.asyncio
    async def test_release_connection_decrements(self, mock_control_node_class):
        """release_connection decrements active_requests."""
        from unittest.mock import patch

        with patch("mir.fetchers.ControlNode", side_effect=mock_control_node_class):
            pool = ControlNodeConnectionPool(
                name="test",
                host="localhost",
                port=5556,
                auth_key=b"test-key",
                pool_size=2,
            )
            await pool.setup()

            conn = await pool.get_connection()
            assert conn.active_requests == 1

            await pool.release_connection(conn)
            assert conn.active_requests == 0

    @pytest.mark.asyncio
    async def test_is_up_any_connection_healthy(self, mock_control_node_class):
        """is_up returns True if any connection is healthy."""
        from unittest.mock import patch, MagicMock

        with patch("mir.fetchers.ControlNode", side_effect=mock_control_node_class):
            pool = ControlNodeConnectionPool(
                name="test",
                host="localhost",
                port=5556,
                auth_key=b"test-key",
                pool_size=3,
            )
            await pool.setup()

            # Mark some as down (is_up is a method that returns bool)
            pool.connections[0].is_up = MagicMock(return_value=False)
            pool.connections[1].is_up = MagicMock(return_value=True)
            pool.connections[2].is_up = MagicMock(return_value=False)

            # Pool is up if any connection is up
            assert pool.is_up()

    @pytest.mark.asyncio
    async def test_is_up_all_down(self, mock_control_node_class):
        """is_up returns False if all connections are down."""
        from unittest.mock import patch, MagicMock

        with patch("mir.fetchers.ControlNode", side_effect=mock_control_node_class):
            pool = ControlNodeConnectionPool(
                name="test",
                host="localhost",
                port=5556,
                auth_key=b"test-key",
                pool_size=2,
            )
            await pool.setup()

            # Mark all as down
            for conn in pool.connections:
                conn.is_up = MagicMock(return_value=False)

            assert not pool.is_up()
