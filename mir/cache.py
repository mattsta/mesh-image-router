"""Cache management for MIR.

This module provides:
- CacheManager: Handles path resolution and directory management
- LRU: Process-shared LRU cache with S4LRU backing
- LRUDictSimple: Simple in-memory LRU dictionary
- PathCacheEntry: Cache entry dataclass
"""

from __future__ import annotations

import os
import shutil
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

import aiohttp
from loguru import logger
from mutil.s4lru import S4LRU

from .paths import (
    ContentId,
    LocalFullSystemPath,
    RelativeSystemPath,
    RemoteFullSystemPath,
    WebId,
    full_path_to_relative_prefix_path_and_content_id,
)

if TYPE_CHECKING:
    pass


@dataclass(slots=True)
class PathCacheEntry:
    """Cache entry for resolved path lookups."""

    contentId: str
    contentExt: str
    originalExt: str


@dataclass
class PathLookup:
    """Resolves web IDs to content IDs via external API.

    Handles the mapping from user-facing web IDs to internal content IDs
    by querying an external resolution service.
    """

    pathResolveAPI: str
    session: aiohttp.ClientSession | None = None

    async def resolve(self, webID: WebId) -> tuple[ContentId, str]:
        """Convert web ID to content ID and file extension.

        Args:
            webID: Public-facing asset identifier

        Returns:
            Tuple of (content_id, file_extension)

        Raises:
            FileNotFoundError: If web ID cannot be resolved
            NotImplementedError: If resolution API is unavailable after retries
        """
        if not self.session:
            self.session = aiohttp.ClientSession()

        lookupFor = f"{self.pathResolveAPI}/{webID}"
        logger.debug("Looking up for: {}", lookupFor)

        for _ in range(20):
            try:
                async with self.session.get(lookupFor) as r:
                    if r.status == 200:
                        got = await r.json()
                        if got:
                            logger.debug("Got from lookup endpoint: {}", got)
                            return (ContentId(got[0]), str(got[1]))

                    raise FileNotFoundError(webID)
            except aiohttp.client_exceptions.ClientOSError:
                # Temporary error - retry
                import asyncio

                await asyncio.sleep(0.001)

        raise NotImplementedError("Maybe the lookup web service isn't running?")

    async def close(self) -> None:
        """Close the HTTP session."""
        if self.session:
            await self.session.close()
            self.session = None


@dataclass
class CacheManager:
    """Handle conversion from remote paths to local paths for caching.

    Manages the mapping between content IDs and filesystem locations,
    including directory creation and path sharding.
    """

    cacheDir: str | Path
    pathLookup: PathLookup | None = None
    pathCache: dict[WebId, bool | PathCacheEntry] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # Ensure cacheDir is a Path
        if isinstance(self.cacheDir, str):
            self.cacheDir = Path(self.cacheDir)

    def content_id_resolution_to_full_path(
        self, contentId: ContentId, resolution: str, contentExt: str
    ) -> LocalFullSystemPath:
        """Convert content ID, resolution, and extension to a full filesystem path.

        Uses a sharded directory structure for efficient filesystem performance:
            {cacheDir}/{id[0:2]}/{id[2:4]}/{id[4:6]}/{resolution}/{contentId}.{ext}

        Args:
            contentId: 66-character content identifier
            resolution: Size tier (e.g., 'sm', 'md', 'lg')
            contentExt: File extension (e.g., 'jpg', 'png')

        Returns:
            Full absolute path to the content file
        """
        assert len(contentId) > 6

        # Explicit indexing is 2x faster than comprehension
        contentDir = "/".join((contentId[0:2], contentId[2:4], contentId[4:6]))
        contentPlacement = f"{contentDir}/{resolution}/{contentId}.{contentExt}"
        fullResolvedPath = LocalFullSystemPath(f"{self.cacheDir}/{contentPlacement}")

        return fullResolvedPath

    async def content_id_from_mesh_web_path(
        self, webID: WebId
    ) -> bool | PathCacheEntry:
        """Resolve web path to content ID, using cache when available.

        Args:
            webID: Public-facing web identifier

        Returns:
            PathCacheEntry on success, False on failure (cached negative result)

        Raises:
            FileNotFoundError: If web ID cannot be resolved
        """
        if self.pathLookup is None:
            raise RuntimeError("PathLookup not configured")

        try:
            # Check cache first
            if found := self.pathCache.get(webID):
                return found

            # Not in cache - do full lookup
            contentId, contentExt = await self.pathLookup.resolve(webID)

            originalExt = contentExt
            if contentExt == "heic":
                originalExt = "heic"
                contentExt = "jpg"

            pce = PathCacheEntry(contentId, contentExt, originalExt)
            self.pathCache[webID] = pce

        except FileNotFoundError:
            # Cache negative result to avoid repeated lookups
            pce = False
            self.pathCache[webID] = pce
            raise

        return pce

    def makedirs_for_inbound_file(
        self, inbound: RelativeSystemPath
    ) -> LocalFullSystemPath:
        """Create directory structure for an inbound file.

        Args:
            inbound: Relative path within cache directory

        Returns:
            Full absolute path to the file location
        """
        full = LocalFullSystemPath(str(self.cacheDir / inbound))
        Path(full).parent.mkdir(parents=True, exist_ok=True)
        return full

    def remote_path_to_local_path(
        self,
        remotePath: RemoteFullSystemPath,
    ) -> tuple[LocalFullSystemPath, ContentId]:
        """Convert remote path to local path, creating directories as needed.

        Args:
            remotePath: Path from a remote peer node

        Returns:
            Tuple of (local_path, content_id)
        """
        relpath, contentid = full_path_to_relative_prefix_path_and_content_id(
            remotePath
        )
        self.makedirs_for_inbound_file(relpath)
        return self.relative_path_to_local_full_system_path(relpath), contentid

    def remote_path_to_local_path_read_only(
        self,
        remotePath: RemoteFullSystemPath,
    ) -> tuple[LocalFullSystemPath, ContentId]:
        """Convert remote path to local path without creating directories.

        Args:
            remotePath: Path from a remote peer node

        Returns:
            Tuple of (local_path, content_id)
        """
        relpath, contentid = full_path_to_relative_prefix_path_and_content_id(
            remotePath
        )
        return self.relative_path_to_local_full_system_path(relpath), contentid

    def relative_path_to_local_full_system_path(
        self, relPath: RelativeSystemPath
    ) -> LocalFullSystemPath:
        """Convert a relative path to an absolute local path.

        Args:
            relPath: Relative path within cache

        Returns:
            Absolute path on local filesystem
        """
        localpath = str(self.cacheDir / relPath)
        return LocalFullSystemPath(localpath)


@dataclass
class LRU:
    """Manage process-shared LRU cache with disk-backed persistence.

    Uses S4LRU (Segmented LRU) for scan-resistant caching with
    SQLite-backed state persistence.
    """

    levelIdx: int  # Level in cache hierarchy
    serverIdx: int  # Server position within level
    cacheDir: str | Path  # Cache storage directory
    freeGeeBees: int = 1  # Minimum free space buffer in GB

    def __post_init__(self) -> None:
        self.nodeName = f"{self.levelIdx}-{self.serverIdx}"
        self.added = 0
        self.eviction_count = 0

        # Calculate max capacity from disk space
        _total, _used, free = shutil.disk_usage(self.cacheDir)

        # Calculate current cache usage
        currentCacheUsed = 0
        for path, _ds, fs in os.walk(self.cacheDir):
            for f in fs:
                currentCacheUsed += (Path(path) / f).stat().st_size

        # Capacity = free space + current cache - reserved buffer
        maxCapacity = (free + currentCacheUsed) - (self.freeGeeBees * (1 << 30))

        logger.info(f"[{self.cacheDir}] capacity {maxCapacity / (1 << 30):.2f} GB")
        logger.info(
            f"[{self.cacheDir}] currently {currentCacheUsed / (1 << 30):.2f} GB used"
        )

        self.lru = S4LRU(name=self.nodeName, capacity=maxCapacity)

    def increment(self, key: str, size: int) -> None:
        """Increment key in LRU, adding if not present.

        Maintains LRU state and triggers eviction if needed.
        Periodically flushes counters to disk.

        Args:
            key: Cache key (typically file path)
            size: Size of the cached item in bytes
        """
        # Coerce to str to avoid hashability issues with path subclasses
        self.lru.increment(str(key), size)
        self.added += 1

        if self.lru.evictCheck():
            self.expire()

        # Flush every 1024 updates
        if self.added % 1024 == 0:
            logger.info("Flushing LRU Counters...")
            self.flush_counters()

    def evict(self) -> list[str]:
        """Run LRU eviction and return evicted paths."""
        return self.lru.evict()

    def flush_counters(self) -> None:
        """Flush cached counters to disk."""
        # TODO: Consider adding lock for concurrent access
        self.lru.flushCounters()

    def repr(self) -> None:
        """Print LRU contents for debugging."""
        self.lru.repr()

    def expire(self) -> None:
        """Run eviction and delete evicted files from disk."""
        import contextlib

        gone = self.evict()

        # Track eviction count
        self.eviction_count += len(gone)

        for f in gone:
            rm = Path(self.cacheDir) / f
            logger.info(f"Evicting from cache {rm}")
            with contextlib.suppress(FileNotFoundError):
                rm.unlink()

    def shutdown(self) -> None:
        """Sync LRU state to disk before shutdown."""
        self.flush_counters()
        # TODO: Implement proper shutdown coordination


class LRUDictSimple(OrderedDict):
    """Simple LRU dictionary with maximum element count.

    Elements are moved to the end on access (LRU behavior).
    Oldest elements are evicted when size limit is reached.
    """

    def __init__(self, *args, elements: int = 10_000_000, **kwargs):
        if elements <= 0:
            raise ValueError("elements must be positive")
        self.elements = elements
        super().__init__(*args, **kwargs)

    def __setitem__(self, key, value):
        # Move new items to end
        super().__setitem__(key, value)
        super().move_to_end(key)

        # Evict from head if over limit
        while len(self) > self.elements:
            oldkey = next(iter(self))
            super().__delitem__(oldkey)

    def __getitem__(self, key):
        # Mark as recently used
        val = super().__getitem__(key)
        super().move_to_end(key)
        return val
