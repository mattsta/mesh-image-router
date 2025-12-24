"""HTTP and control servers for MIR.

This module provides:
- KCacheServerPublic: Public HTTP server handling client requests
- KCacheServerPrivate: Private TCP server for peer control protocol
"""

from __future__ import annotations

import asyncio
import os
import shutil
import urllib.parse
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import aiofiles
import aiohttp
import ulid
from aiohttp import web
from loguru import logger
from mutil import aioserver
from uhashring import HashRing

from . import config
from .admin.api import AdminAPIMixin
from .constants import (
    CONTROL_CONTENT_BYTE_LEN,
    MAX_EXPIRES_HEADERS,
    SHORT_EXPIRES_HEADERS,
)
from .instrumentation import track_request_latency
from .multiserver import createAiohttpServers
from .paths import (
    ContentId,
    PublicWebPath,
    RemoteFullSystemPath,
)

if TYPE_CHECKING:
    from .mesh import MeshConfig


def create_ring(**kwargs) -> HashRing:
    """Create a HashRing with MD5-based hashing.

    MD5 is used for PyPy compatibility - xxhash/blake2b have
    performance issues under PyPy due to FFI overhead.
    """
    import hashlib

    def custom_hash_fn(key: str) -> int:
        return int(hashlib.md5(key.encode()).hexdigest(), 16)

    return HashRing(**kwargs, hash_fn=custom_hash_fn)


def redirect_temp(target: str) -> None:
    """Raise a temporary redirect exception."""
    raise web.HTTPTemporaryRedirect(location=target, headers=SHORT_EXPIRES_HEADERS)


def redirect_perm(target: str) -> None:
    """Raise a permanent redirect exception."""
    raise web.HTTPPermanentRedirect(location=target, headers=MAX_EXPIRES_HEADERS)


@dataclass
class KCacheServerPublic(AdminAPIMixin):
    """Public-facing HTTP server.

    Handles:
    - Content requests (/{path})
    - Health checks (OPTIONS /)
    - Disk usage checks (GET /du)
    - Routing queries (GET/POST /route/{contentId})
    - File uploads (POST /upload-propagate)
    - Admin API endpoints (/admin/*)
    """

    processIdx: int
    name: str
    mesh: MeshConfig
    listen: list[tuple[str, int] | str]

    def __post_init__(self) -> None:
        self.listen = self.mesh.public

        # Ring for peer routing
        self.ring = create_ring(nodes=list(range(len(self.mesh.peers))))

        # HTTP routes
        self.routes = [
            web.options("/", self.ok),
            web.get("/du", self.path_check),
            web.get("/route/{checkFor:.*}", self.route_check),
            web.post("/route/{checkFor:.*}", self.route_check),
            web.post("/upload-propagate", self.upload),
            # Admin API routes
            web.get("/admin/cache/stats", self.admin_cache_stats),
            web.get("/admin/cache/inspect/{contentId}", self.admin_cache_inspect),
            web.delete("/admin/cache/purge/{contentId}", self.admin_cache_purge),
            web.post("/admin/cache/purge-prefix", self.admin_cache_purge_prefix),
            web.post("/admin/cache/warm", self.admin_cache_warm),
            web.get("/admin/hot-items", self.admin_hot_items),
            web.get("/admin/peers/status", self.admin_peers_status),
            web.get("/admin/protocol/metrics", self.admin_protocol_metrics),
            # Catch-all (must be last)
            web.get("/{yolo:.*}", self.path_request),
        ]

    async def start(self) -> None:
        """Start the HTTP server(s)."""
        if not self.listen:
            return

        for idx, listen_spec in enumerate(self.listen):
            logger.info("[{} :: {}] Processing listen request...", idx, listen_spec)

            if isinstance(listen_spec, config.PublicResourceUnix):
                self.listen[idx] = f"{listen_spec.path}.{self.processIdx}.sock"
                logger.info("Starting public server at unix://{}", self.listen[idx])
            elif isinstance(listen_spec, config.PublicResourceNet):
                self.listen[idx] = (listen_spec.host, listen_spec.port)
                logger.info(
                    "Starting public server at http://{}:{}/",
                    listen_spec.host,
                    listen_spec.port,
                )
            else:
                raise ValueError(f"Unknown listen spec: {listen_spec}")

        servers = await createAiohttpServers(self.listen, self.routes)

        for s in servers:
            asyncio.create_task(s)

    async def path_check(self, req: web.Request) -> web.Response:
        """GET /du - Return disk usage stats."""
        statout = shutil.disk_usage("/")
        checkGot = f"OK\n{statout}\n"
        return web.Response(text=checkGot, headers=SHORT_EXPIRES_HEADERS)

    def route_check(self, req: web.Request) -> Awaitable[web.StreamResponse]:
        """GET/POST /route/{contentId} - Query routing for content."""
        try:
            return self.mesh.route_check(req, req.match_info.get("checkFor"))
        except Exception:
            logger.exception("Route check failed")
            raise

    @track_request_latency
    def path_request(self, req: web.Request) -> Awaitable[web.FileResponse | None]:
        """GET /{path} - Serve content with latency tracking."""
        path = PublicWebPath(req.path)
        return self.mesh.fetch(req, path)

    async def ok(self, req: web.Request) -> web.Response:
        """OPTIONS / - Health check."""
        return web.Response(text="YUP!", headers=SHORT_EXPIRES_HEADERS)

    async def prometheus_metrics(self, req: web.Request) -> web.Response:
        """GET /metrics - Prometheus metrics endpoint.

        Returns metrics in Prometheus exposition format (text).
        No authentication required (standard for Prometheus scraping).
        """
        from .prometheus import PrometheusExporter

        try:
            exporter = PrometheusExporter(
                self.mesh.sharedMetrics,
                self.mesh.serverName,
                self.mesh.levelIdx,
                self.mesh.serverIdx,
            )
            metrics_text = exporter.generate()
            return web.Response(
                text=metrics_text,
                content_type="text/plain; version=0.0.4; charset=utf-8",
            )
        except Exception as e:
            logger.exception("Error generating metrics")
            return web.Response(text=f"Error: {e}\n", status=500)

    async def upload(self, req: web.Request) -> web.Response:
        """POST /upload-propagate - Receive and propagate uploaded files.

        Expects multipart form with:
        - meta: JSON with 'key' for authentication
        - afile: Binary file content with filename
        """
        currentName = None
        keyOk: bool = False
        contentId: ContentId | None = None
        received = 0
        allSize = 0

        reader = await req.multipart()

        while field := await reader.next():
            assert isinstance(field, aiohttp.BodyPartReader)
            currentName = field.name

            logger.debug("Name, filename: {}; {}", field.name, field.filename)

            if currentName == "meta":
                # Parse metadata and validate key
                meta = await field.json()
                assert isinstance(meta, dict)

                key = meta["key"]
                assert isinstance(key, str)

                if key not in config.UPLOAD_KEYS:
                    await asyncio.sleep(3)  # Throttle failed attempts
                    raise web.HTTPUnauthorized(text="Upload key failed to validate!\n")

                keyOk = True

            elif currentName == "afile":
                if not keyOk:
                    raise web.HTTPBadRequest(
                        text="Key wasn't validated before files started?"
                    )

                assert field.filename is not None

                # Handle URL-encoded filenames
                uqfn = urllib.parse.unquote(field.filename)
                filename = RemoteFullSystemPath("/" + uqfn if uqfn[0] != "/" else uqfn)
                outfile, contentId = self.mesh.cacheManager.remote_path_to_local_path(
                    filename
                )

                # Skip if already exists
                if Path(outfile).is_file() and Path(outfile).stat().st_size > 0:
                    while await field.read_chunk(1 << 18):
                        pass
                else:
                    size = 0
                    writeIntoTempLocation = outfile + "." + str(ulid.new())

                    async with aiofiles.open(writeIntoTempLocation, "wb") as f:
                        chunk = await field.read_chunk(1 << 18)
                        while chunk:
                            await f.write(chunk)
                            size += len(chunk)
                            chunk = await field.read_chunk(1 << 18)

                    Path(writeIntoTempLocation).rename(outfile)
                    received += 1
                    allSize += size

                # Propagate to upstream
                await self.mesh.send_to_upstream(contentId, outfile)

        return web.json_response(
            dict(thanks=received, total=allSize, claimed=contentId)
        )


@dataclass
class KCacheServerPrivate:
    """Private TCP server for control protocol.

    Handles peer-to-peer communication using the binary control protocol.
    """

    host: str
    port: int
    authKey: bytes = field(repr=False)
    cb: Callable[[aioserver.PickleCxn], None]

    def __post_init__(self) -> None:
        self.server = aioserver.ServerTCP(
            host=self.host,
            port=self.port,
            authKey=self.authKey,
            cb=self.cb,
            headerBytes=CONTROL_CONTENT_BYTE_LEN,
        )

    async def start(self) -> None:
        """Start the control protocol server."""
        logger.info(f"Starting private server at control://{self.host}:{self.port}")
        await self.server.server
