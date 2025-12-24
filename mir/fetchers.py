"""Fetcher classes for retrieving content from various sources.

This module provides:
- Fetcher: Base class for all fetchers
- AIOFetcher: Async HTTP client for fetching files
- WebFetcher: Fetches from web servers
- PublicNode: Public HTTP redirect node
- ControlNode: Private peer-to-peer connection
- OriginFetcher: S3-compatible storage fetcher
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import mimetypes
import os
from collections.abc import Awaitable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

import aiofiles
import aiofiles.os
import ulid
from aiohttp import web
from loguru import logger
from mutil import aioserver
from mutil.awsSignatureV4 import SignatureV4

from .constants import (
    CONTROL_CONTENT_BYTE_LEN,
    HEARTBEAT_MSG,
    MAX_EXPIRES_HEADERS,
    ProtocolCommand,
)
from .paths import (
    FullSystemPath,
    LocalFullSystemPath,
    RemoteFullSystemPath,
    full_path_to_relative_prefix_path_and_content_id,
)

if TYPE_CHECKING:
    pass


class Fetcher:
    """Base class for content fetchers.

    Defines the interface for fetching content from various sources.
    Subclasses must implement setup() and saveBytesIntoFile().
    """

    async def setup(self) -> None:
        """Initialize the fetcher. Must be called before use."""
        raise NotImplementedError("Subclass must implement setup()")

    def is_up(self) -> bool:
        """Check if this fetch method is available.

        Returns:
            True if the fetcher can serve requests, False otherwise.
        """
        return True

    async def save_bytes_into_file(
        self, remotePath: FullSystemPath, targetPath: LocalFullSystemPath
    ) -> int:
        """Fetch content and save to local file.

        Args:
            remotePath: Path on the remote system
            targetPath: Local path to save the file

        Returns:
            Size of the saved file in bytes
        """
        raise NotImplementedError("Subclass must implement save_bytes_into_file()")


class AIOFetcher:
    """Async HTTP client for fetching files."""

    @classmethod
    async def create(cls) -> AIOFetcher:
        """Async factory method for creating an AIOFetcher."""
        self = cls()
        await self.setup()
        return self

    async def setup(self) -> None:
        """Initialize the HTTP session."""
        import aiohttp

        self.session = aiohttp.ClientSession()

    async def write_file_from_web(
        self,
        url: str,
        targetPath: LocalFullSystemPath,
        headers: dict[str, str] | None = None,
    ) -> None:
        """Download a URL and write to local file.

        Uses atomic write (temp file + rename) for safety.

        Args:
            url: URL to fetch
            targetPath: Local path to save
            headers: Optional HTTP headers

        Raises:
            FileNotFoundError: If HTTP response is not 200
        """
        async with self.session.get(url, headers=headers) as r:
            if r.status == 200:
                tempFile = targetPath + "." + str(ulid.new())
                try:
                    # Create directories if needed
                    Path(tempFile).parent.mkdir(parents=True, exist_ok=True)

                    async with aiofiles.open(tempFile, mode="wb") as f:
                        async for data in r.content.iter_any():
                            await f.write(data)

                    await aiofiles.os.rename(tempFile, targetPath)
                except KeyboardInterrupt:
                    pass
                except Exception:
                    with contextlib.suppress(FileNotFoundError):
                        await aiofiles.os.remove(tempFile)
                    raise
            else:
                logger.warning("[{}] {}", url, r)
                raise FileNotFoundError(url)

    async def close(self) -> None:
        """Close the HTTP session."""
        if hasattr(self, "session") and self.session:
            await self.session.close()


@dataclass
class WebFetcher(Fetcher):
    """Fetches content from web servers."""

    host: str

    def __post_init__(self) -> None:
        self.af: AIOFetcher | None = None

    async def setup(self) -> None:
        """Initialize the underlying HTTP fetcher."""
        self.af = await AIOFetcher.create()

    async def save_bytes_into_file(
        self, remotePath: FullSystemPath, targetPath: LocalFullSystemPath
    ) -> int:
        """Fetch URL and save to disk.

        Args:
            remotePath: Path on the remote host
            targetPath: Local path to save

        Returns:
            Size of saved file in bytes
        """
        if not self.af:
            await self.setup()

        url = f"{self.host}{remotePath}"
        await self.af.write_file_from_web(url, targetPath)
        return Path(targetPath).stat().st_size


@dataclass
class PublicNode(Fetcher):
    """Public-facing HTTP node for client redirects."""

    name: str
    host: str
    redirectTarget: object  # RedirectTarget or similar
    port: str | int | None = None

    def __post_init__(self) -> None:
        host = self.redirectTarget.host
        port = self.redirectTarget.port
        if port == 443:
            self.redirectUsing = f"https://{host}"
        elif port == 80:
            self.redirectUsing = f"http://{host}"
        else:
            self.redirectUsing = f"http://{host}:{port}"

    def url(self) -> str:
        """Get the redirect URL for this node."""
        return self.redirectUsing


@dataclass
class ControlNode(Fetcher):
    """Private peer-to-peer connection using control protocol.

    Maintains a persistent TCP connection to a peer node with
    heartbeat monitoring and file streaming capabilities.
    """

    name: str
    host: str
    port: int
    authKey: bytes | None = field(repr=False)
    sharedMetrics: any = None  # SharedMetrics instance for peer health tracking
    heartbeatInterval: int = 1  # Interval in seconds
    validHeartbeat: bool = False
    isSelfNode: bool = False

    # Lock to serialize reads from this peer
    readLock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def __post_init__(self) -> None:
        import random

        # Unique ID for log disambiguation
        self.me = random.randint(1, 72000)
        self.client: aioserver.ClientTCP | None = None

    def is_up(self) -> bool:
        """Check if connection is healthy."""
        return self.validHeartbeat

    async def heartbeat(self) -> None:
        """Send periodic heartbeats to maintain connection."""
        try:
            self.validHeartbeat = True
            while True:
                await self.client.tryWriteBytes(HEARTBEAT_MSG)

                # Update peer health metric
                if self.sharedMetrics:
                    self.sharedMetrics.set_gauge(f"peer_up_{self.name}", 1.0)

                await asyncio.sleep(self.heartbeatInterval)

                if self.client.closed():
                    raise ConnectionResetError()
        except ConnectionResetError:
            logger.debug("Connection gone for {}, reconnecting...", self.client)
            self.validHeartbeat = False

            # Update peer health metric (down)
            if self.sharedMetrics:
                self.sharedMetrics.set_gauge(f"peer_up_{self.name}", 0.0)

            await self.setup()

    async def setup(self) -> None:
        """Establish connection to peer node."""
        if self.isSelfNode:
            return

        logger.info("Connecting to control://{}:{}", self.host, self.port)
        logThrottle = 0

        while True:
            try:
                self.client = aioserver.ClientTCP(
                    host=self.host,
                    port=self.port,
                    authKey=self.authKey,
                    headerBytes=CONTROL_CONTENT_BYTE_LEN,
                )
                await self.client.connect()
                logger.info(f"[{self.host}:{self.port}] Connected!")
                asyncio.create_task(self.heartbeat())
                return
            except (ConnectionRefusedError, OSError):
                if logThrottle % 50 == 0:
                    logger.trace(
                        f"[{self.host}:{self.port}] Connection fail counter: {logThrottle}"
                    )
                logThrottle += 1
                await asyncio.sleep(1)

    async def stream_path(
        self, request: web.Request, remotePath: RemoteFullSystemPath
    ) -> web.StreamResponse:
        """Stream content from peer directly to client.

        Args:
            request: The incoming HTTP request
            remotePath: Path to request from peer

        Returns:
            StreamResponse with content
        """
        # Use ProtocolCommand.REQUEST prefix
        await self.client.writeBytes(
            ProtocolCommand.REQUEST.value + str(remotePath).encode()
        )

        # Determine content type from path
        mtype = mimetypes.guess_type(remotePath, strict=False)
        ctype = mtype[0] or "application/octet-stream"
        headers = {"content-type": ctype, **MAX_EXPIRES_HEADERS}

        resp = web.StreamResponse()
        resp.headers.update(headers)
        await resp.prepare(request)

        async with self.readLock:
            try:
                async for _dataSize, chunk in self.client.readBytesStreaming():
                    await resp.write(chunk)

                await resp.write_eof()
                return resp

            except ConnectionResetError:
                pass
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.exception("Failed streaming")

        return resp

    async def save_bytes_into_file(
        self, remotePath: FullSystemPath, targetPath: FullSystemPath
    ) -> int:
        """Fetch file from peer and save locally.

        Args:
            remotePath: Path on the peer node
            targetPath: Local path to save

        Returns:
            Size of saved file in bytes
        """
        # Use ProtocolCommand.REQUEST prefix
        await self.client.writeBytes(
            ProtocolCommand.REQUEST.value + str(remotePath).encode()
        )

        async with self.readLock:
            logger.info("[{}] Save READING {} -> {}", self.me, remotePath, targetPath)
            result = await self.client.readIntoFile(targetPath)
            logger.info("[{}] Save COMPLETE {} -> {}", self.me, remotePath, targetPath)
            return result

    def push_bytes_to_remote(self, path: FullSystemPath) -> Awaitable[None]:
        """Push local file to remote peer.

        Args:
            path: Local file path to push

        Returns:
            Awaitable for the write operation
        """
        fsPath, _contentId = full_path_to_relative_prefix_path_and_content_id(path)

        meta: bytes = json.dumps(dict(relname=fsPath)).encode()
        jsonLen: int = len(meta)
        jsonMetadata: bytes = jsonLen.to_bytes(3, byteorder="little") + meta

        # Use ProtocolCommand.SAVE prefix
        prefix = ProtocolCommand.SAVE.value + jsonMetadata
        return self.client.writeFromFile(path, prefix=prefix)


@dataclass
class OriginFetcher(Fetcher):
    """Fetches content from S3-compatible object storage.

    Uses AWS Signature V4 for authentication.
    """

    accessKey: str
    secretKey: str
    host: str  # Full domain: {bucket}.{service}.{region}.{provider}

    def __post_init__(self) -> None:
        self.af: AIOFetcher | None = None
        self.sig: SignatureV4 | None = None

    async def setup(self) -> None:
        """Initialize HTTP client and S3 signature generator."""
        self.af = await AIOFetcher.create()

        assert self.accessKey
        assert self.secretKey
        assert self.host

        self.sig = SignatureV4(
            self.accessKey,
            self.secretKey,
            self.host,
        )

    async def save_bytes_into_file(
        self, remotePath: FullSystemPath, targetPath: LocalFullSystemPath
    ) -> int:
        """Fetch from S3 and save locally.

        Args:
            remotePath: Object key in S3
            targetPath: Local path to save

        Returns:
            Size of saved file in bytes
        """
        if not self.sig or not self.af:
            await self.setup()

        headers = self.sig.getHeaders("GET", remotePath)
        url = f"https://{self.host}{remotePath}"

        await self.af.write_file_from_web(url, targetPath, headers)
        return Path(targetPath).stat().st_size
