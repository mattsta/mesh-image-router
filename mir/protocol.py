"""Control protocol handler for peer-to-peer communication.

Handles the binary control protocol used for inter-node communication.

Protocol Frame Format:
    [5 bytes: length (little-endian)] [1 byte: command] [payload]

Commands:
    # HEARTBEAT  - Keepalive ping (no response)
    ^ PING       - Request ping, expects PONG response
    * PONG       - Response to PING
    + REQUEST    - Request file stream
    - WARM       - Cache warming request (pre-fetch)
    @ RECORD     - Record access metrics
    = SAVE       - Save uploaded content
    & REBALANCE  - Redistribute cached content
    ! ERROR      - Error response
    ~ ACK        - Acknowledgment
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

import aiofiles
import aiofiles.threadpool
from loguru import logger
from mutil import aioserver

from .constants import (
    ACK_MSG,
    CONTROL_MAX_METADATA_SIZE,
    PONG_MSG,
    ProtocolCommand,
    ProtocolError,
)
from .fetchers import ControlNode, Fetcher, OriginFetcher
from .paths import (
    FullSystemPath,
    LocalFullSystemPath,
    RelativeSystemPath,
    RemoteFullSystemPath,
    full_path_to_relative_prefix_path_and_content_id,
)

if TYPE_CHECKING:
    from .cache import LRU
    from .mesh import MeshConfig


@dataclass
class ProtocolMetrics:
    """Protocol operation metrics for monitoring and debugging.

    Tracks counts of each protocol operation type.
    """

    heartbeats: int = 0
    pings: int = 0
    requests: int = 0
    saves: int = 0
    warms: int = 0
    purges: int = 0
    records: int = 0
    rebalances: int = 0
    errors: int = 0
    unknown_commands: int = 0

    def to_dict(self) -> dict[str, int]:
        """Convert metrics to dictionary for serialization."""
        return {
            "heartbeats": self.heartbeats,
            "pings": self.pings,
            "requests": self.requests,
            "saves": self.saves,
            "warms": self.warms,
            "purges": self.purges,
            "records": self.records,
            "rebalances": self.rebalances,
            "errors": self.errors,
            "unknown_commands": self.unknown_commands,
        }


class ProtocolException(Exception):
    """Exception raised during protocol handling."""

    def __init__(self, error: ProtocolError, message: str = ""):
        self.error = error
        self.message = message
        super().__init__(f"{error.value}: {message}")

    def to_response(self) -> bytes:
        """Convert to protocol error response."""
        return self.error.to_response(self.message)


@dataclass
class ControlProtocol:
    """Handles incoming control protocol messages from peer nodes.

    Each instance handles one peer connection and processes commands
    as they arrive. Uses match/case for command dispatch with exhaustive
    handling of all protocol commands.

    Attributes:
        mesh: Reference to mesh configuration
        lru: LRU cache manager
        metrics: Protocol metrics for monitoring
    """

    mesh: MeshConfig
    lru: LRU
    metrics: ProtocolMetrics = field(default_factory=ProtocolMetrics)

    def __post_init__(self) -> None:
        self.loop = asyncio.get_event_loop()

        # State for multi-chunk message handling
        self.currentFile: aiofiles.threadpool.binary.AsyncBufferedIOBase | None = None
        self.currentCommand: ProtocolCommand | None = None
        self.currentMetadata: dict[str, str] | None = None
        self._message_count: int = 0

    async def handle_chunk(
        self, chunk: bytes, dataSize: int, client: aioserver.PickleCxn
    ) -> None:
        """Process an incoming protocol chunk.

        Uses match/case for clean command dispatch with exhaustive handling.

        Args:
            chunk: Raw bytes from the protocol
            dataSize: Total size of the current message
            client: Connection to the peer
        """
        # Extract command from first byte of first chunk
        if self.currentCommand is None:
            cmd_byte = chunk[0:1]
            self.currentCommand = ProtocolCommand.from_byte(cmd_byte)

            if self.currentCommand is None:
                self.metrics.unknown_commands += 1
                logger.warning("Unknown protocol command: {!r}", cmd_byte)
                await self._send_error(
                    client,
                    ProtocolError.PROTOCOL_ERROR,
                    f"Unknown command: {cmd_byte!r}",
                )
                return

        # Dispatch based on command type using match/case
        match self.currentCommand:
            case ProtocolCommand.HEARTBEAT:
                self.metrics.heartbeats += 1
                # Heartbeat - no response needed
                pass

            case ProtocolCommand.PING:
                self.metrics.pings += 1
                await client.writeBytes(PONG_MSG)

            case ProtocolCommand.PONG:
                # PONG is a response, not a command we receive as server
                logger.debug("Received unexpected PONG")

            case ProtocolCommand.REQUEST:
                self.metrics.requests += 1
                await self._handle_file_request(chunk, client)

            case ProtocolCommand.SAVE:
                self.metrics.saves += 1
                await self._handle_save_content(chunk, dataSize, client)

            case ProtocolCommand.WARM:
                self.metrics.warms += 1
                await self._handle_warm_request(chunk, client)

            case ProtocolCommand.PURGE:
                self.metrics.purges += 1
                await self._handle_purge(chunk, client)

            case ProtocolCommand.RECORD:
                self.metrics.records += 1
                await self._handle_record(chunk, client)

            case ProtocolCommand.REBALANCE:
                self.metrics.rebalances += 1
                await self._handle_rebalance(chunk, dataSize, client)

            case ProtocolCommand.ERROR:
                # Error is a response type, log if received
                logger.warning(
                    "Received error from peer: {}", chunk[1:].decode(errors="replace")
                )

            case ProtocolCommand.ACK:
                # ACK is a response type
                logger.debug("Received ACK from peer")

            case _:
                # Exhaustive match - this should never happen with proper enum
                self.metrics.unknown_commands += 1
                await self._send_error(
                    client, ProtocolError.PROTOCOL_ERROR, "Unhandled command"
                )

    async def _send_error(
        self, client: aioserver.PickleCxn, error: ProtocolError, message: str = ""
    ) -> None:
        """Send an error response to the peer.

        Args:
            client: Connection to respond on
            error: Error type
            message: Optional error message
        """
        self.metrics.errors += 1
        response = error.to_response(message)
        try:
            await client.writeBytes(response)
        except Exception as e:
            logger.debug("Failed to send error response: {}", e)

    async def _handle_file_request(
        self, chunk: bytes, client: aioserver.PickleCxn
    ) -> None:
        """Handle a file request (+path command).

        Attempts to serve the file from local cache, generate it from
        a larger version, or fetch from upstream.

        Args:
            chunk: Request data containing the path
            client: Connection to respond on
        """
        try:
            # Decode path with explicit error handling
            try:
                path_str = chunk[1:].decode("utf-8")
            except UnicodeDecodeError as e:
                raise ProtocolException(
                    ProtocolError.INVALID_REQUEST, f"Invalid UTF-8 in path: {e}"
                )

            path = RemoteFullSystemPath(path_str)
            fsPath, contentId = (
                self.mesh.cacheManager.remote_path_to_local_path_read_only(path)
            )

            # Fast path: file exists locally
            if Path(fsPath).is_file() and Path(fsPath).stat().st_size > 0:
                self.mesh.lru_increment(fsPath)
                await client.writeFromFile(fsPath)
                return

            # Try to generate from larger local version
            if await self.mesh.image_scale_generator(fsPath):
                self.mesh.lru_increment(fsPath)
                await client.writeFromFile(fsPath)
                return

            logger.debug("Failed to scale locally for path: {}", fsPath)

            # Need to fetch from upstream
            upstreamNode: Fetcher = self.mesh.upstream_node(contentId)

            if isinstance(upstreamNode, ControlNode) and upstreamNode.is_up():
                # Fetch from upstream control node
                if not await self.mesh.fetch_from_upstream(contentId, fsPath):
                    logger.error("File not found upstream? {}", fsPath)
                    await self._send_error(
                        client, ProtocolError.FILE_NOT_FOUND, str(fsPath)
                    )
                    return

            elif isinstance(upstreamNode, OriginFetcher):
                # Fetch from S3 origin
                await self._fetch_from_s3_origin(upstreamNode, fsPath, contentId)

            # Serve the file if we now have it
            if Path(fsPath).is_file():
                self.mesh.lru_increment(fsPath)
                await client.writeFromFile(fsPath)
            else:
                # File not available anywhere
                await self._send_error(
                    client, ProtocolError.FILE_NOT_FOUND, str(fsPath)
                )

        except ProtocolException:
            raise
        except ValueError as e:
            # Path validation failed
            await self._send_error(client, ProtocolError.INVALID_REQUEST, str(e))
        except Exception as e:
            logger.exception("Error handling file request")
            await self._send_error(client, ProtocolError.INTERNAL_ERROR, str(e))

    async def _fetch_from_s3_origin(
        self,
        upstreamNode: OriginFetcher,
        fsPath: LocalFullSystemPath,
        contentId: str,
    ) -> None:
        """Fetch original from S3 and generate requested thumbnail.

        Args:
            upstreamNode: S3 fetcher instance
            fsPath: Target local path
            contentId: Content identifier
        """
        relPath, _ = full_path_to_relative_prefix_path_and_content_id(fsPath)
        parts = relPath.split("/")

        # Fetch original size
        parts[-2] = "original"
        origRelative = RelativeSystemPath("/".join(parts))
        fsPathOrig = self.mesh.cacheManager.relative_path_to_local_full_system_path(
            origRelative
        )

        if await self.mesh.save_into(
            upstreamNode, FullSystemPath("/" + origRelative), fsPathOrig
        ):
            # Generate requested thumbnail
            if not await self.mesh.image_scale_generator(fsPath):
                logger.error(
                    "Fetched from upstream, but couldn't create thumbnail of {}?",
                    fsPath,
                )
        else:
            logger.error("File not on origin? Where is it? Asked for {}", fsPathOrig)

    async def _handle_save_content(
        self, chunk: bytes, dataSize: int, client: aioserver.PickleCxn
    ) -> None:
        """Handle save content (=data command).

        First chunk contains JSON metadata + initial content.
        Subsequent chunks are appended to the file.

        Frame format:
            [1 byte: =] [3 bytes: json_len] [json_len bytes: json] [content...]

        Args:
            chunk: Data chunk
            dataSize: Total message size
            client: Connection for ACK response
        """
        try:
            if self.currentMetadata is None:
                # First chunk - parse metadata
                lengthLen = 3
                if len(chunk) < 1 + lengthLen:
                    raise ProtocolException(
                        ProtocolError.INVALID_REQUEST,
                        "Chunk too small for metadata length",
                    )

                blobLen = int.from_bytes(chunk[1 : 1 + lengthLen], byteorder="little")

                # Security: validate metadata size
                if blobLen > CONTROL_MAX_METADATA_SIZE:
                    raise ProtocolException(
                        ProtocolError.INVALID_REQUEST,
                        f"Metadata too large: {blobLen} > {CONTROL_MAX_METADATA_SIZE}",
                    )

                if blobLen > len(chunk) - 1 - lengthLen:
                    raise ProtocolException(
                        ProtocolError.INVALID_REQUEST,
                        f"JSON length ({blobLen}) larger than available data ({len(chunk) - 1 - lengthLen})",
                    )

                try:
                    self.currentMetadata = json.loads(
                        chunk[1 + lengthLen : 1 + lengthLen + blobLen]
                    )
                except json.JSONDecodeError as e:
                    raise ProtocolException(
                        ProtocolError.INVALID_REQUEST, f"Invalid JSON metadata: {e}"
                    )

                logger.debug("Metadata for saving: {}", self.currentMetadata)

                content = chunk[1 + lengthLen + blobLen :]

                # Validate required metadata fields
                if "relname" not in self.currentMetadata:
                    raise ProtocolException(
                        ProtocolError.INVALID_REQUEST, "Missing 'relname' in metadata"
                    )

                # Create file for writing
                name = RelativeSystemPath(self.currentMetadata["relname"])
                fsPath = self.mesh.cacheManager.makedirs_for_inbound_file(name)

                self.mesh.lru_increment(fsPath, dataSize)
                self.currentFile = await aiofiles.open(fsPath, "wb")
            else:
                # Subsequent chunks
                content = chunk

            if self.currentFile:
                await self.currentFile.write(content)

        except ProtocolException:
            raise
        except ValueError as e:
            raise ProtocolException(ProtocolError.INVALID_REQUEST, str(e))
        except Exception as e:
            logger.exception("Error in save content handler")
            raise ProtocolException(ProtocolError.INTERNAL_ERROR, str(e))

    async def _handle_warm_request(
        self, chunk: bytes, client: aioserver.PickleCxn
    ) -> None:
        """Handle cache warming request (-path command).

        Pre-fetches content to warm the cache without returning data.

        Args:
            chunk: Request containing path to warm
            client: Connection for ACK response
        """
        try:
            path_str = chunk[1:].decode("utf-8")
            path = RemoteFullSystemPath(path_str)
            fsPath, contentId = (
                self.mesh.cacheManager.remote_path_to_local_path_read_only(path)
            )

            # Check if already cached
            if Path(fsPath).is_file() and Path(fsPath).stat().st_size > 0:
                logger.debug("Warm request - already cached: {}", fsPath)
                await client.writeBytes(ACK_MSG)
                return

            # Try to generate from larger version
            if await self.mesh.image_scale_generator(fsPath):
                self.mesh.lru_increment(fsPath)
                logger.debug("Warm request - generated: {}", fsPath)
                await client.writeBytes(ACK_MSG)
                return

            # Fetch from upstream (fire and forget style, but we wait for completion)
            upstreamNode: Fetcher = self.mesh.upstream_node(contentId)

            if isinstance(upstreamNode, ControlNode) and upstreamNode.is_up():
                if await self.mesh.fetch_from_upstream(contentId, fsPath):
                    logger.debug("Warm request - fetched from upstream: {}", fsPath)
                    await client.writeBytes(ACK_MSG)
                    return

            elif isinstance(upstreamNode, OriginFetcher):
                await self._fetch_from_s3_origin(upstreamNode, fsPath, contentId)
                if Path(fsPath).is_file():
                    logger.debug("Warm request - fetched from origin: {}", fsPath)
                    await client.writeBytes(ACK_MSG)
                    return

            # Failed to warm
            await self._send_error(client, ProtocolError.FILE_NOT_FOUND, path_str)

        except UnicodeDecodeError as e:
            await self._send_error(
                client, ProtocolError.INVALID_REQUEST, f"Invalid path: {e}"
            )
        except ValueError as e:
            await self._send_error(client, ProtocolError.INVALID_REQUEST, str(e))
        except Exception as e:
            logger.exception("Error in warm request handler")
            await self._send_error(client, ProtocolError.INTERNAL_ERROR, str(e))

    async def _handle_purge(self, chunk: bytes, client: aioserver.PickleCxn) -> None:
        """Handle cache purge command (%contentId).

        Purges all size variations of content ID from local cache.

        Args:
            chunk: Content ID to purge
            client: Connection for ACK response
        """
        try:
            content_id = chunk[1:].decode("utf-8").strip()

            # Import here to avoid circular dependency
            from .purge import purge_content

            result = await purge_content(self.mesh, content_id, propagate=False)

            if result.purged:
                logger.info(
                    "Purged content: {} ({} files)",
                    content_id,
                    len(result.deleted_paths),
                )
                await client.writeBytes(ACK_MSG)
            else:
                await self._send_error(client, ProtocolError.FILE_NOT_FOUND, content_id)

        except UnicodeDecodeError as e:
            await self._send_error(
                client, ProtocolError.INVALID_REQUEST, f"Invalid content ID: {e}"
            )
        except Exception as e:
            logger.exception("Error in purge handler")
            await self._send_error(client, ProtocolError.INTERNAL_ERROR, str(e))

    async def _handle_record(self, chunk: bytes, client: aioserver.PickleCxn) -> None:
        """Handle access record (@json command).

        Records access metrics from peers for analytics.

        Args:
            chunk: JSON-encoded access record
            client: Connection for ACK response
        """
        try:
            record_json = chunk[1:].decode("utf-8")
            record = json.loads(record_json)

            # Log the access record to metrics
            logger.info("Access record from peer: {}", record)

            # Store in shared metrics for aggregation
            # Record format: {"content_id": "...", "path": "...", "hits": N}
            if "content_id" in record and "hits" in record:
                self.mesh.sharedMetrics.inc_counter(
                    f"peer_access_{record['content_id']}", record["hits"]
                )

            await client.writeBytes(ACK_MSG)

        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            await self._send_error(
                client, ProtocolError.INVALID_REQUEST, f"Invalid record: {e}"
            )
        except Exception as e:
            logger.exception("Error in record handler")
            await self._send_error(client, ProtocolError.INTERNAL_ERROR, str(e))

    async def _handle_rebalance(
        self, chunk: bytes, dataSize: int, client: aioserver.PickleCxn
    ) -> None:
        """Handle rebalance content (&data command).

        Receives content being redistributed from another node.
        Uses same format as SAVE command.

        Args:
            chunk: Data chunk with metadata + content
            dataSize: Total message size
            client: Connection for ACK response
        """
        # Rebalance uses same format as save
        try:
            await self._handle_save_content(chunk, dataSize, client)

            # Send ACK when complete (only on last chunk)
            if self.currentFile is None:
                # File was just closed, send ACK
                await client.writeBytes(ACK_MSG)

        except ProtocolException as e:
            await self._send_error(client, e.error, e.message)
        except Exception as e:
            logger.exception("Error in rebalance handler")
            await self._send_error(client, ProtocolError.INTERNAL_ERROR, str(e))

    async def client_handler(self, client: aioserver.PickleCxn) -> None:
        """Main handler for a peer connection.

        Processes messages until the connection is closed.

        Args:
            client: Peer connection
        """
        pside = client.writer.get_extra_info("peername")
        peer = client.writer.get_extra_info("sockname")
        logger.info("New inbound private connection: {} via {}", pside, peer)

        while True:
            # Reset state for each message
            self.currentFile = None
            self.currentCommand = None
            self.currentMetadata = None

            try:
                async for dataSize, chunk in client.readBytesStreaming():
                    await self.handle_chunk(chunk, dataSize, client)

            except aioserver.ConnectionClosedOK:
                logger.info("Connection closed to {} via {}", pside, peer)
                break

            except ProtocolException as e:
                logger.warning("Protocol error: {}", e)
                with contextlib.suppress(Exception):
                    await client.writeBytes(e.to_response())

            except Exception as e:
                logger.exception(
                    "Unhandled error in protocol handler: {} :: {} :: {} :: {}",
                    self.currentFile,
                    self.currentMetadata,
                    self.currentCommand,
                    e,
                )
                with contextlib.suppress(Exception):
                    await self._send_error(client, ProtocolError.INTERNAL_ERROR, str(e))

            finally:
                if self.currentFile:
                    await self.currentFile.close()

                # Sync protocol metrics to SharedMetrics every 100 messages
                self._message_count += 1

                if self._message_count % 100 == 0:
                    pm_dict = self.metrics.to_dict()
                    for key, value in pm_dict.items():
                        self.mesh.sharedMetrics.inc_counter(f"protocol_{key}", value)

                    # Reset local metrics after syncing
                    self.metrics = type(self.metrics)()

    def get_metrics(self) -> ProtocolMetrics:
        """Return protocol metrics for monitoring.

        Returns:
            ProtocolMetrics instance with current counts.
        """
        return self.metrics
