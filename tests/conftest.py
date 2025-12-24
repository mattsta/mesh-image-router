"""Pytest fixtures for MIR tests.

This module provides shared fixtures for unit and integration tests.
"""

from __future__ import annotations

import asyncio
import os
import tempfile
from collections.abc import AsyncGenerator, Generator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio

# Import MIR components
from mir.cache import LRU, CacheManager, LRUDictSimple, PathCacheEntry, PathLookup
from mir.constants import SIZES
from mir.fetchers import AIOFetcher, ControlNode, OriginFetcher, PublicNode
from mir.paths import (
    ContentId,
    FullSystemPath,
    LocalFullSystemPath,
    RelativeSystemPath,
    RemoteFullSystemPath,
    WebId,
)

# ============================================================================
# Path Fixtures
# ============================================================================


@pytest.fixture
def sample_content_id() -> ContentId:
    """A valid 66-character content ID."""
    return ContentId(
        "abcdef1234567890abcdef1234567890abcdef1234567890abcdef1234567890ab"
    )


@pytest.fixture
def sample_web_id() -> WebId:
    """A sample web ID."""
    return WebId("j8afe8of3UFJfz")


@pytest.fixture
def sample_full_path() -> FullSystemPath:
    """A valid absolute path."""
    return FullSystemPath("/mnt/cache/ab/cd/ef/md/abcdef1234567890.jpg")


@pytest.fixture
def sample_local_path() -> LocalFullSystemPath:
    """A valid local filesystem path."""
    return LocalFullSystemPath("/tmp/cache/ab/cd/ef/md/abcdef1234567890.jpg")


@pytest.fixture
def sample_relative_path() -> RelativeSystemPath:
    """A valid relative path."""
    return RelativeSystemPath("ab/cd/ef/md/abcdef1234567890.jpg")


# ============================================================================
# Temporary Directory Fixtures
# ============================================================================


@pytest.fixture
def temp_cache_dir() -> Generator[Path, None, None]:
    """Create a temporary cache directory."""
    with tempfile.TemporaryDirectory(prefix="mir_test_cache_") as tmpdir:
        yield Path(tmpdir)


@pytest.fixture
def temp_file(temp_cache_dir: Path) -> Generator[Path, None, None]:
    """Create a temporary file with some content."""
    filepath = temp_cache_dir / "test_file.txt"
    filepath.write_text("test content")
    yield filepath


@pytest.fixture
def nested_cache_structure(temp_cache_dir: Path) -> Path:
    """Create a nested cache directory structure with sample files."""
    # Create sharded structure
    content_id = "abcdef1234567890abcdef1234567890abcdef1234567890abcdef1234567890ab"
    for size in ["sm", "md", "lg"]:
        size_dir = (
            temp_cache_dir / content_id[0:2] / content_id[2:4] / content_id[4:6] / size
        )
        size_dir.mkdir(parents=True, exist_ok=True)
        (size_dir / f"{content_id}.jpg").write_bytes(b"fake image content " * 100)

    return temp_cache_dir


# ============================================================================
# Cache Fixtures
# ============================================================================


@pytest.fixture
def path_cache_entry() -> PathCacheEntry:
    """A sample path cache entry."""
    return PathCacheEntry(
        contentId="abcdef1234567890",
        contentExt="jpg",
        originalExt="jpg",
    )


@pytest.fixture
def mock_path_lookup() -> PathLookup:
    """A mocked PathLookup that returns predictable results."""
    lookup = PathLookup(pathResolveAPI="http://localhost:9999/papi/pt")
    lookup.session = MagicMock()
    return lookup


@pytest.fixture
def cache_manager(temp_cache_dir: Path) -> CacheManager:
    """A CacheManager with a temporary cache directory."""
    return CacheManager(cacheDir=temp_cache_dir)


@pytest.fixture
def lru_dict() -> LRUDictSimple:
    """An LRUDictSimple with small capacity for testing."""
    return LRUDictSimple(elements=100)


# ============================================================================
# Async Fixtures
# ============================================================================


@pytest_asyncio.fixture
async def mock_aiohttp_session():
    """A mocked aiohttp ClientSession."""
    session = MagicMock()
    response = AsyncMock()
    response.status = 200
    response.json = AsyncMock(return_value=["content_id_123", "jpg"])

    # Create a proper async context manager
    context_manager = MagicMock()
    context_manager.__aenter__ = AsyncMock(return_value=response)
    context_manager.__aexit__ = AsyncMock(return_value=None)

    session.get = MagicMock(return_value=context_manager)
    return session


@pytest_asyncio.fixture
async def path_lookup_with_mock(mock_aiohttp_session) -> PathLookup:
    """A PathLookup with a mocked session."""
    lookup = PathLookup(pathResolveAPI="http://localhost:9999/papi/pt")
    lookup.session = mock_aiohttp_session
    return lookup


# ============================================================================
# Fetcher Fixtures
# ============================================================================


@pytest.fixture
def mock_control_node() -> ControlNode:
    """A mocked ControlNode for testing."""
    node = ControlNode(
        name="test-node",
        host="127.0.0.1",
        port=5556,
        authKey=b"test-key",
        isSelfNode=False,
    )
    node.validHeartbeat = True
    node.client = MagicMock()
    return node


@pytest.fixture
def mock_origin_fetcher() -> OriginFetcher:
    """A mocked OriginFetcher for testing."""
    return OriginFetcher(
        accessKey="test-access-key",
        secretKey="test-secret-key",
        host="test-bucket.s3.us-west-2.amazonaws.com",
    )


@pytest.fixture
def mock_public_node() -> PublicNode:
    """A mocked PublicNode for testing."""

    class MockRedirectTarget:
        host = "cdn.example.com"
        port = 443

    return PublicNode(
        name="test-public",
        host="127.0.0.1",
        redirectTarget=MockRedirectTarget(),
        port=8080,
    )


# ============================================================================
# Hash Ring Fixtures
# ============================================================================


@pytest.fixture
def sample_hash_ring():
    """A sample hash ring with test nodes."""
    from mir.servers import create_ring

    return create_ring(nodes=[0, 1, 2, 3])


# ============================================================================
# Image Size Fixtures
# ============================================================================


@pytest.fixture
def all_sizes() -> dict:
    """All defined image sizes."""
    return SIZES.copy()


@pytest.fixture
def size_tiers() -> list[str]:
    """List of size tier names in order."""
    return ["sm", "md", "lg", "gr", "bg", "2k", "4k", "8k", "orig", "original"]


# ============================================================================
# Hypothesis Strategies
# ============================================================================


def valid_content_ids():
    """Hypothesis strategy for valid content IDs."""
    from hypothesis import strategies as st

    # Content IDs are 66 hex characters
    return st.text(
        alphabet="0123456789abcdef",
        min_size=66,
        max_size=66,
    )


def valid_path_components():
    """Hypothesis strategy for valid path components (no slashes or ..)."""
    from hypothesis import strategies as st

    return st.text(
        alphabet="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-",
        min_size=1,
        max_size=50,
    ).filter(lambda x: x not in (".", ".."))


def valid_file_extensions():
    """Hypothesis strategy for common file extensions."""
    from hypothesis import strategies as st

    return st.sampled_from(["jpg", "jpeg", "png", "gif", "webp", "heic"])


def valid_size_tiers():
    """Hypothesis strategy for valid size tiers."""
    from hypothesis import strategies as st

    return st.sampled_from(list(SIZES.keys()))


# ============================================================================
# Test Helpers
# ============================================================================


def create_test_file(directory: Path, filename: str, content: bytes = b"test") -> Path:
    """Create a test file in the specified directory."""
    filepath = directory / filename
    filepath.parent.mkdir(parents=True, exist_ok=True)
    filepath.write_bytes(content)
    return filepath


async def async_create_test_file(
    directory: Path, filename: str, content: bytes = b"test"
) -> Path:
    """Async version of create_test_file."""
    import aiofiles
    import aiofiles.os

    filepath = directory / filename
    await aiofiles.os.makedirs(filepath.parent, exist_ok=True)
    async with aiofiles.open(filepath, "wb") as f:
        await f.write(content)
    return filepath
