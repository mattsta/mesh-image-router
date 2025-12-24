"""Integration tests for fetcher classes.

Tests fetcher behavior with mocked network operations.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio

from mir.fetchers import (
    AIOFetcher,
    ControlNode,
    OriginFetcher,
    PublicNode,
    WebFetcher,
)
from mir.paths import FullSystemPath, LocalFullSystemPath


@pytest.mark.integration
class TestAIOFetcherIntegration:
    """Integration tests for AIOFetcher."""

    @pytest.mark.asyncio
    async def test_write_file_from_web_creates_file(self, temp_cache_dir):
        """Should write fetched content to file."""
        fetcher = AIOFetcher()

        # Create async iterator for content
        async def async_iter():
            for chunk in [b"chunk1", b"chunk2", b"chunk3"]:
                yield chunk

        # Mock the response with async iterator
        mock_response = MagicMock()
        mock_response.status = 200
        mock_response.content.iter_any = async_iter

        # Create proper async context manager
        mock_context = MagicMock()
        mock_context.__aenter__ = AsyncMock(return_value=mock_response)
        mock_context.__aexit__ = AsyncMock(return_value=None)

        mock_session = MagicMock()
        mock_session.get = MagicMock(return_value=mock_context)
        fetcher.session = mock_session

        target = LocalFullSystemPath(str(temp_cache_dir / "output.txt"))

        await fetcher.write_file_from_web("http://example.com/file", target)

        assert os.path.isfile(target)
        content = Path(target).read_bytes()
        assert content == b"chunk1chunk2chunk3"

    @pytest.mark.asyncio
    async def test_write_file_atomic_on_failure(self, temp_cache_dir):
        """Should not leave partial files on failure."""
        fetcher = AIOFetcher()

        # Create failing async iterator
        async def failing_iter():
            yield b"partial"
            raise ConnectionError("Network failure")

        mock_response = MagicMock()
        mock_response.status = 200
        mock_response.content.iter_any = failing_iter

        mock_context = MagicMock()
        mock_context.__aenter__ = AsyncMock(return_value=mock_response)
        mock_context.__aexit__ = AsyncMock(return_value=None)

        mock_session = MagicMock()
        mock_session.get = MagicMock(return_value=mock_context)
        fetcher.session = mock_session

        target = LocalFullSystemPath(str(temp_cache_dir / "output.txt"))

        with pytest.raises(ConnectionError):
            await fetcher.write_file_from_web("http://example.com/file", target)

        # Target file should not exist (atomic write failed)
        assert not os.path.isfile(target)

    @pytest.mark.asyncio
    async def test_write_file_raises_on_404(self, temp_cache_dir):
        """Should raise FileNotFoundError on 404."""
        fetcher = AIOFetcher()

        mock_response = MagicMock()
        mock_response.status = 404

        mock_context = MagicMock()
        mock_context.__aenter__ = AsyncMock(return_value=mock_response)
        mock_context.__aexit__ = AsyncMock(return_value=None)

        mock_session = MagicMock()
        mock_session.get = MagicMock(return_value=mock_context)
        fetcher.session = mock_session

        target = LocalFullSystemPath(str(temp_cache_dir / "output.txt"))

        with pytest.raises(FileNotFoundError):
            await fetcher.write_file_from_web("http://example.com/notfound", target)


@pytest.mark.integration
class TestControlNodeIntegration:
    """Integration tests for ControlNode."""

    def test_public_node_url_generation(self):
        """Should generate correct redirect URLs."""

        class MockTarget:
            host = "cdn.example.com"
            port = 443

        node = PublicNode(
            name="test",
            host="127.0.0.1",
            redirectTarget=MockTarget(),
            port=8080,
        )

        assert node.url() == "https://cdn.example.com"

    def test_public_node_http_port(self):
        """Should use http for port 80."""

        class MockTarget:
            host = "cdn.example.com"
            port = 80

        node = PublicNode(
            name="test",
            host="127.0.0.1",
            redirectTarget=MockTarget(),
        )

        assert node.url() == "http://cdn.example.com"

    def test_public_node_custom_port(self):
        """Should include port for non-standard ports."""

        class MockTarget:
            host = "cdn.example.com"
            port = 8888

        node = PublicNode(
            name="test",
            host="127.0.0.1",
            redirectTarget=MockTarget(),
        )

        assert node.url() == "http://cdn.example.com:8888"

    def test_control_node_is_up_after_heartbeat(self):
        """Control node should report up after heartbeat validation."""
        node = ControlNode(
            name="test",
            host="127.0.0.1",
            port=5556,
            authKey=b"key",
        )

        assert not node.is_up()

        node.validHeartbeat = True
        assert node.is_up()

    def test_control_node_self_node_detection(self):
        """Self nodes should be marked appropriately."""
        node = ControlNode(
            name="self",
            host="127.0.0.1",
            port=5556,
            authKey=None,
            isSelfNode=True,
        )

        assert node.isSelfNode
        # Self nodes don't need to be "up" in the same way
        assert not node.is_up()  # validHeartbeat is False


@pytest.mark.integration
class TestOriginFetcherIntegration:
    """Integration tests for OriginFetcher."""

    @pytest.mark.asyncio
    async def test_origin_fetcher_setup(self):
        """Should initialize signature generator on setup."""
        fetcher = OriginFetcher(
            accessKey="test-access",
            secretKey="test-secret",
            host="bucket.s3.region.amazonaws.com",
        )

        await fetcher.setup()

        assert fetcher.af is not None
        assert fetcher.sig is not None

    @pytest.mark.asyncio
    async def test_origin_fetcher_is_up(self):
        """Origin fetcher should always report up (stateless)."""
        fetcher = OriginFetcher(
            accessKey="test",
            secretKey="test",
            host="bucket.s3.region.amazonaws.com",
        )

        # Default Fetcher.is_up returns True
        assert fetcher.is_up()


@pytest.mark.integration
class TestWebFetcherIntegration:
    """Integration tests for WebFetcher."""

    @pytest.mark.asyncio
    async def test_web_fetcher_constructs_url(self, temp_cache_dir):
        """Should construct correct URL from host and path."""
        fetcher = WebFetcher(host="http://cdn.example.com")

        # Create target file so os.path.getsize works
        target = temp_cache_dir / "file.jpg"
        target.write_bytes(b"test content")
        target_path = LocalFullSystemPath(str(target))

        # Mock the internal AIOFetcher's write method
        fetcher.af = MagicMock()
        fetcher.af.write_file_from_web = AsyncMock()

        await fetcher.save_bytes_into_file(
            FullSystemPath("/path/to/file.jpg"), target_path
        )

        # Check the URL was constructed correctly
        fetcher.af.write_file_from_web.assert_called_once()
        call_args = fetcher.af.write_file_from_web.call_args
        assert call_args[0][0] == "http://cdn.example.com/path/to/file.jpg"


@pytest.mark.integration
class TestFetcherTypeHierarchy:
    """Tests for fetcher class hierarchy."""

    def test_all_fetchers_have_is_up(self):
        """All fetcher types should have is_up method."""
        from mir.fetchers import Fetcher

        # Check that subclasses have the method
        assert hasattr(WebFetcher, "is_up")
        assert hasattr(ControlNode, "is_up")
        assert hasattr(OriginFetcher, "is_up")
        assert hasattr(PublicNode, "is_up")

    def test_control_node_overrides_is_up(self):
        """ControlNode should override is_up based on heartbeat."""
        node = ControlNode(
            name="test",
            host="127.0.0.1",
            port=5556,
            authKey=b"key",
        )

        # Not up initially
        assert not node.is_up()

        # Up after heartbeat
        node.validHeartbeat = True
        assert node.is_up()

        # Down again
        node.validHeartbeat = False
        assert not node.is_up()
