"""Mesh configuration and orchestration.

MeshConfig is the central orchestration class that coordinates all
mesh nodes, manages routing decisions, and handles content serving.
"""

from __future__ import annotations

import asyncio
import bisect
import concurrent.futures
import os
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import aiohttp
from aiohttp import web
from loguru import logger

from . import config
from .cache import LRU, CacheManager, LRUDictSimple, PathCacheEntry
from .constants import (
    MAX_EXPIRES_HEADERS,
    RSIZES,
    SHORT_EXPIRES_HEADERS,
    SIZES,
)
from .fetchers import ControlNode, Fetcher, OriginFetcher, PublicNode
from .paths import ContentId, FullSystemPath, LocalFullSystemPath, PublicWebPath, WebId
from .protocol import ControlProtocol
from .servers import KCacheServerPrivate, KCacheServerPublic, create_ring


@dataclass
class MeshConfig:
    """Central orchestration for the mesh CDN.

    Coordinates:
    - Public and private server instances
    - Peer routing via consistent hash ring
    - Content fetching from upstream
    - Image generation/resizing
    - LRU cache management
    - Metrics collection
    """

    processIdx: int
    mesh: list  # MeshSpec - list of Levels
    serverName: str
    levelIdx: int  # Level in cache hierarchy
    serverIdx: int  # Server position within level
    lru: LRU
    metricsManager: Any  # MetricsManager (avoiding import cycle)
    cacheManager: CacheManager
    generator: Callable[[LocalFullSystemPath], Awaitable[bool]] | None = None

    # Path lookup cache - allows up to 10M entries
    webPathCache: dict[PublicWebPath, bool | LocalFullSystemPath] = field(
        default_factory=LRUDictSimple
    )

    def __post_init__(self) -> None:
        # Verify server name matches config
        assert (
            self.serverName == self.mesh[self.levelIdx].target[self.serverName].name
        ), f"Server name mismatch: {self.serverName}"

        # Thread executor for blocking operations
        self.exe = concurrent.futures.ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="MeshConfigExe"
        )

        self.nodeName = f"{self.serverName}-{self.levelIdx}-{self.serverIdx}"
        self.generate = self.image_scale_generator

        # Get shared metrics instance
        self.sharedMetrics = self.metricsManager.SharedMetrics()

        # Initialize hot content replication from config
        from .config_loader import get_config
        from .replication import HotContentReplicator

        cfg = get_config()
        repl_cfg = cfg.replication

        self.replicator = HotContentReplicator(
            mesh=self,
            hot_threshold=repl_cfg.hot_threshold,
            replication_factor=repl_cfg.replication_factor,
            sync_interval=repl_cfg.sync_interval_seconds,
            decay_half_life=repl_cfg.decay_half_life_seconds,
            max_tracked_items=repl_cfg.max_tracked_items,
        )
        self.replicator.adaptive.percentile = repl_cfg.adaptive_percentile

        # Build fetcher mesh from config
        self._build_fetchers_mesh()

        # Create public server
        self.mePublic = KCacheServerPublic(
            processIdx=self.processIdx,
            name="kombucha",
            mesh=self,
            listen=self.public,
        )

        # Create private server
        self.controlProtocol = ControlProtocol(mesh=self, lru=self.lru)
        assert len(self.private) == 1
        phost = self.private[0].host
        pport = self.private[0].port

        self.mePrivate = KCacheServerPrivate(
            host=phost,
            port=pport,
            authKey=config.PRIVATE_KEY,
            cb=self.controlProtocol.client_handler,
        )

    async def start(self) -> None:
        """Start all servers and peer connections."""
        self.loop = asyncio.get_event_loop()

        # Start servers
        for coro in [self.mePublic.start(), self.mePrivate.start()]:
            asyncio.create_task(coro)

        # Connect to peers
        for level in self.fetchersMesh:
            for peer in level:
                for fetcher in peer.get("private", []) + peer.get("s3", []):
                    asyncio.create_task(fetcher.setup())

        # Start background metric collectors
        asyncio.create_task(self._collect_disk_metrics())
        asyncio.create_task(self._collect_lru_metrics())
        asyncio.create_task(self._collect_path_cache_metrics())

        # Start replication background tasks
        asyncio.create_task(self.replicator._periodic_sync())
        asyncio.create_task(self.replicator._periodic_cleanup())
        asyncio.create_task(self._collect_replication_metrics())

    def hash_at_peer_level(self, key: ContentId) -> Any:
        """Hash content ID to determine owning peer at current level."""
        ring = self.ringMesh[self.levelIdx]
        return ring.get_node(key)

    def hash_at_upstream_level(self, key: ContentId, levelJump: int = 0) -> Any:
        """Hash content ID to determine owning node at upstream level."""
        ring = self.ringMesh[self.levelIdx + 1 + levelJump]
        return ring.get_node(key)

    def is_self(self, server: int, levelOffset: int = 0) -> bool:
        """Check if the given server ID is this instance."""
        return levelOffset == 0 and server == self.serverIdx

    async def route_check(
        self, request: web.Request, contentId: ContentId | None
    ) -> web.Response:
        """Return routing information for content ID(s)."""

        def response_row(peerTarget: int) -> dict[str, list[Any]]:
            pt = self.fetchersMesh[self.levelIdx][peerTarget]

            ownerHost = []
            for publicNode in pt["public"]:
                assert isinstance(publicNode, PublicNode)
                if "/" not in publicNode.host:
                    ownerHost.append(
                        [publicNode.name, publicNode.host, publicNode.port]
                    )

            ownerHostControl = []
            for privateNode in pt["private"]:
                assert isinstance(privateNode, ControlNode)
                ownerHostControl.append(
                    [privateNode.name, privateNode.host, privateNode.port]
                )

            return dict(public=ownerHost, private=ownerHostControl)

        if contentId:
            lookups = [contentId]
        else:
            try:
                lookups = await request.json()
            except Exception:
                return web.json_response(dict(error="no content check received?"))

        completeResponse = [
            response_row(self.hash_at_peer_level(lookupId)) for lookupId in lookups
        ]

        return web.json_response(completeResponse)

    async def image_scale_generator(self, path: LocalFullSystemPath) -> bool:
        """Generate a smaller image from a larger cached version.

        Searches for higher-resolution versions of the requested image
        and asks the thumbnail service to generate the requested size.

        Args:
            path: Target path for the generated image

        Returns:
            True if generation succeeded, False otherwise
        """
        pathParts = path.split("/")
        requestedSize = pathParts[-2].lower()
        filename = pathParts[-1]
        reqext = Path(filename).suffix
        filebase = Path(filename).stem

        # Default to medium for unknown sizes
        if requestedSize not in SIZES:
            requestedSize = "md"

        logger.info("[{} :: {}] Image resize request...", requestedSize, path)

        def path_for_size_check(size: str) -> LocalFullSystemPath | None:
            """Check if a file exists at the given size tier."""
            pp = pathParts.copy()
            pp[-2] = size
            fullpathagain = "/".join(pp[:-1])

            assert reqext[0] == "."

            # Check both requested extension and HEIC
            for potentialSource in (reqext, ".heic"):
                checkpath = fullpathagain + "/" + filebase + potentialSource
                if Path(checkpath).is_file() and Path(checkpath).stat().st_size > 0:
                    return LocalFullSystemPath(checkpath)

            return None

        # Find the smallest usable size tier
        smallestUsable: int = bisect.bisect_left(
            RSIZES, (SIZES[requestedSize][0], "any")
        )

        # Check from largest to smallest
        higherSizes: list[str] = [
            sizeName for _size, sizeName in reversed(RSIZES[smallestUsable:])
        ]

        logger.debug("[{}] Checking file using sizes {}", path, higherSizes)

        for hs in higherSizes:
            at = path_for_size_check(hs)
            logger.debug("[{} :: {}] Size found: {}", path, hs, at)

            if at:
                async with aiohttp.ClientSession() as session:
                    req = dict(sourcefiles=[at], sizes=[requestedSize])

                    logger.debug(
                        "[{}] Sending resize request: {} :: {}",
                        path,
                        config.THUMBNAIL_ENDPOINT,
                        req,
                    )

                    async with session.post(
                        config.THUMBNAIL_ENDPOINT,
                        json=req,
                    ) as r:
                        return r.status == 200

        logger.debug("[{}] Failed to resize for all: {}", path, higherSizes)
        return False

    def lru_increment(self, path: LocalFullSystemPath, size: int | None = None) -> None:
        """Increment LRU counter for a path.

        Runs in thread pool to avoid blocking on disk I/O.
        Also tracks access for hot content replication.

        Args:
            path: Cache file path
            size: Optional size (reads from disk if not provided)
        """
        # Extract content ID from path for hot content tracking (encapsulated in path type)
        content_id = path.extract_content_id()
        if content_id:
            self.replicator.record_access(content_id)

        # Track LRU add (conservative - counts all increments as adds)
        self.sharedMetrics.inc_counter("lru_adds")

        incr = lambda: self.lru.increment(path, size or Path(path).stat().st_size)
        self.loop.run_in_executor(self.exe, incr)

    async def fetch(
        self, request: web.Request, path: PublicWebPath
    ) -> web.FileResponse | None:
        """Fetch content for a public request.

        Routes through the cache hierarchy:
        1. Check local cache
        2. Route to owning peer if not self
        3. Generate from larger version if available
        4. Fetch from upstream

        Args:
            request: HTTP request
            path: Public web path

        Returns:
            FileResponse with content

        Raises:
            HTTPNotFound: If content cannot be found
        """
        logger.info("Looking up from pathCache: {}", path)
        fsPath = self.webPathCache.get(path)

        # Track path cache hit/miss
        if (
            fsPath is not None
        ):  # None = cache miss, False = cached negative, str = cached path
            self.sharedMetrics.inc_counter("path_cache_hits")
        else:
            self.sharedMetrics.inc_counter("path_cache_misses")

        logger.debug("Web Path to FS Path mapping: {} -> {}", path, fsPath)

        # False = cached negative lookup
        if fsPath is False:
            raise web.HTTPNotFound(
                text="highly illogical", headers=SHORT_EXPIRES_HEADERS
            )

        if fsPath:
            assert isinstance(fsPath, LocalFullSystemPath)
            contentId = ContentId(Path(fsPath).stem)
        else:
            # Need to resolve path
            try:
                parts = list(filter(None, path.strip("/").split("/")))
                webID = WebId(parts[1])
                resolution = parts[2]

                # Block access to original files
                if resolution == "original":
                    self.webPathCache[path] = False
                    raise FileNotFoundError()
            except Exception:
                raise web.HTTPNotFound(
                    text="woah willy don't go all gloober here",
                    headers=SHORT_EXPIRES_HEADERS,
                )

            got = self.cacheManager.pathCache.get(webID)

            if got is False:
                raise web.HTTPNotFound(
                    text="sorry bruv it not here stop trying plz",
                    headers=SHORT_EXPIRES_HEADERS,
                )

            if got:
                assert isinstance(got, PathCacheEntry)
                contentId = ContentId(got.contentId)
                contentExt = got.contentExt
            else:
                # Full lookup needed
                try:
                    pce = await self.cacheManager.content_id_from_mesh_web_path(webID)
                    if isinstance(pce, PathCacheEntry):
                        contentId = ContentId(pce.contentId)
                        contentExt = pce.contentExt
                    else:
                        raise web.HTTPNotFound(
                            text="sorry bruv it not here",
                            headers=SHORT_EXPIRES_HEADERS,
                        )
                except FileNotFoundError:
                    raise web.HTTPNotFound(
                        text="sorry bruv it not here",
                        headers=SHORT_EXPIRES_HEADERS,
                    )

            fsPath = self.cacheManager.content_id_resolution_to_full_path(
                contentId, resolution, contentExt
            )
            self.webPathCache[path] = fsPath

        # CRITICAL: Check if we have content locally BEFORE routing check
        # Content may be replicated here via hot content system even if we're not owner
        if Path(fsPath).is_file() and Path(fsPath).stat().st_size > 0:
            self.sharedMetrics.inc_counter("lru_hits")  # File exists = hit
            self.lru_increment(fsPath)
            logger.debug(
                "[{}] Returning file from local cache (owner or replica)", fsPath
            )
            return web.FileResponse(path=fsPath, headers=MAX_EXPIRES_HEADERS)

        peerTarget = self.hash_at_peer_level(contentId)

        if self.is_self(peerTarget):
            # We own this content but don't have it cached
            # Try to generate or fetch from upstream
            if Path(fsPath).is_file() and Path(fsPath).stat().st_size > 0:
                # Should have been caught above, but safety check
                self.lru_increment(fsPath)
                logger.debug("[{}] Returning file from local self...", fsPath)
                return web.FileResponse(path=fsPath, headers=MAX_EXPIRES_HEADERS)

            # Try to generate
            try:
                if self.generate and await self.generate(fsPath):
                    self.lru_increment(fsPath)
                    return web.FileResponse(path=fsPath, headers=MAX_EXPIRES_HEADERS)
            except Exception:
                raise web.HTTPNotFound(text="whoopsie?", headers=SHORT_EXPIRES_HEADERS)

            # Fetch from upstream (cache miss)
            self.sharedMetrics.inc_counter("lru_misses")
            if await self.fetch_from_upstream(contentId, fsPath):
                logger.debug("[{}] Fetched from upstream...", fsPath)
                return web.FileResponse(path=fsPath, headers=MAX_EXPIRES_HEADERS)

            logger.info("FAILED EVERYTHING")
            raise web.HTTPNotFound(text="no go!", headers=SHORT_EXPIRES_HEADERS)

        # Route to peer - we're not owner and don't have it locally
        self.sharedMetrics.inc_counter("cross_peer_streams")
        ownerHostControl = self.fetchersMesh[self.levelIdx][peerTarget]["private"][0]
        if ownerHostControl.is_up():
            return await ownerHostControl.stream_path(request, fsPath)

        raise Exception("No files and no upstream?")

    def upstream_node(self, contentId: ContentId, levelJump: int = 0) -> Fetcher:
        """Get the upstream node responsible for a content ID."""
        ownerHost = self.hash_at_upstream_level(contentId, levelJump)
        useLevel = self.levelIdx + 1 + levelJump
        upstreamNode = self.fetchersMesh[useLevel][ownerHost]["private"][0]
        return upstreamNode

    async def save_into(
        self,
        upstreamNode: Fetcher,
        remotePath: FullSystemPath,
        localPath: LocalFullSystemPath,
    ) -> bool:
        """Fetch from upstream node and save locally."""
        if upstreamNode.is_up():
            gotLen = await upstreamNode.save_bytes_into_file(remotePath, localPath)
            logger.info(f"Fetched from upstream: {upstreamNode} with bytes: {gotLen}")
            if gotLen > 0:
                self.lru_increment(localPath)
                return True
            return False

        logger.warning("[{}] Node not up, so failing request!", upstreamNode)
        return False

    def fetch_from_upstream(
        self, contentId: ContentId, fsPath: LocalFullSystemPath, levelJump: int = 0
    ) -> Awaitable[bool]:
        """Fetch content from upstream level."""
        upstreamNode = self.upstream_node(contentId, levelJump)
        logger.debug(f"Fetching from upstream: {upstreamNode} for {fsPath}")
        return self.save_into(upstreamNode, fsPath, fsPath)

    async def send_to_upstream(
        self, contentId: ContentId, path: FullSystemPath
    ) -> None:
        """Push content to upstream node."""
        upstreamNode = self.upstream_node(contentId)

        if not isinstance(upstreamNode, ControlNode):
            return

        await upstreamNode.push_bytes_to_remote(path)

    def _build_fetchers_mesh(self) -> None:
        """Build fetcher instances from mesh configuration."""
        self.fetchersMesh: list[list[dict[str, list[Fetcher | PublicNode]]]] = []
        self.ringMesh: list = []

        for lidx, level in enumerate(self.mesh):
            serversInLevel = []
            ringAtLevel = create_ring(nodes=list(range(len(level))))
            self.ringMesh.append(ringAtLevel)

            for sidx, server in enumerate(level):
                serverFetchers: dict[str, list[Fetcher]] = defaultdict(list)
                serverName = str(server.name) or "unnamed!"

                # Create public interfaces
                for srv in server.public:
                    redirectTarget = server.redirectTarget or None
                    rtgt = redirectTarget or srv

                    if isinstance(srv, config.PublicResourceNet):
                        serverFetchers["public"].append(
                            PublicNode(
                                name=serverName,
                                host=srv.host,
                                port=srv.port,
                                redirectTarget=rtgt,
                            )
                        )

                # Create private interfaces
                for srv in server.private:
                    host = srv.host
                    port = srv.port

                    if lidx == self.levelIdx and sidx == self.serverIdx:
                        # Self node
                        serverFetchers["private"].append(
                            ControlNode(
                                name=serverName,
                                host=host,
                                port=int(port),
                                authKey=None,
                                sharedMetrics=self.sharedMetrics,
                                isSelfNode=True,
                            )
                        )
                        continue

                    serverFetchers["private"].append(
                        ControlNode(
                            name=serverName,
                            host=host,
                            port=int(port),
                            authKey=config.PRIVATE_KEY,
                            sharedMetrics=self.sharedMetrics,
                        )
                    )

                # Create S3 interface
                if server.s3:
                    serverFetchers["private"].append(OriginFetcher(**config.S3_ARGS))

                # Set cache dir for this server
                if server.cacheDir:
                    self.cacheManager = CacheManager(server.cacheDir)

                serversInLevel.append(serverFetchers)
            self.fetchersMesh.append(serversInLevel)

    async def _collect_disk_metrics(self) -> None:
        """Background task to update disk usage metrics every 60 seconds."""
        import shutil

        while True:
            try:
                cache_dir = str(self.cacheManager.cacheDir)
                total, used, free = shutil.disk_usage(cache_dir)

                self.sharedMetrics.set_gauge("disk_bytes_total", float(total))
                self.sharedMetrics.set_gauge("disk_bytes_used", float(used))
                self.sharedMetrics.set_gauge("disk_bytes_free", float(free))

            except Exception as e:
                logger.debug("Error collecting disk metrics: {}", e)

            await asyncio.sleep(60)

    async def _collect_lru_metrics(self) -> None:
        """Background task to update LRU size metrics every 5 minutes (non-blocking)."""
        from .performance import AsyncDiskScanner

        scanner = AsyncDiskScanner(cache_dir=self.cacheManager.cacheDir)

        while True:
            try:
                # Non-blocking disk scan using thread pool
                total_bytes, total_items = await scanner.calculate_cache_size()

                self.sharedMetrics.set_gauge("lru_size_bytes", float(total_bytes))
                self.sharedMetrics.set_gauge("lru_items", float(total_items))

                # Sync eviction count from LRU
                if self.lru.eviction_count > 0:
                    self.sharedMetrics.inc_counter(
                        "lru_evictions", self.lru.eviction_count
                    )
                    self.lru.eviction_count = 0  # Reset after syncing

            except Exception as e:
                logger.debug("Error collecting LRU metrics: {}", e)

            await asyncio.sleep(300)  # Every 5 minutes

    async def _collect_path_cache_metrics(self) -> None:
        """Background task to update path cache size gauge every 60 seconds."""
        while True:
            try:
                size = len(self.webPathCache)
                self.sharedMetrics.set_gauge("path_cache_size", float(size))
            except Exception as e:
                logger.debug("Error collecting path cache metrics: {}", e)

            await asyncio.sleep(60)

    async def _collect_replication_metrics(self) -> None:
        """Background task to update replication metrics every 60 seconds."""
        while True:
            try:
                self.sharedMetrics.set_gauge(
                    "replication_tracked_items",
                    float(len(self.replicator.hot_items)),
                )
                self.sharedMetrics.set_gauge(
                    "replication_memory_bytes",
                    float(self.replicator.metadata.memory_usage_bytes()),
                )

                # Sync and reset replication triggers counter
                self.sharedMetrics.inc_counter(
                    "replication_triggered_total",
                    self.replicator.replications_triggered,
                )
                self.replicator.replications_triggered = 0

                # Adaptive threshold gauge
                self.sharedMetrics.set_gauge(
                    "replication_threshold",
                    self.replicator.hot_threshold,
                )

            except Exception as e:
                logger.debug("Error collecting replication metrics: {}", e)

            await asyncio.sleep(60)

    @property
    def level(self):
        return self.mesh[self.levelIdx]

    @property
    def server(self):
        return self.level[self.serverIdx]

    @property
    def public(self):
        return self.server.public

    @property
    def private(self):
        return self.server.private

    @property
    def peers(self):
        return self.level
