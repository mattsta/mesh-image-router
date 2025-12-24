"""Performance optimization utilities for MIR.

Provides async utilities to avoid blocking the event loop:
- AsyncDiskScanner: Non-blocking cache size calculation
- ControlNodeConnectionPool: Connection pooling for peers
"""

from __future__ import annotations

import asyncio
import contextlib
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from loguru import logger

if TYPE_CHECKING:
    from .fetchers import ControlNode


@dataclass
class AsyncDiskScanner:
    """Non-blocking disk usage calculator.

    Uses asyncio.to_thread to avoid blocking the event loop during
    expensive filesystem traversals.

    Attributes:
        cache_dir: Root directory to scan
    """

    cache_dir: Path

    async def calculate_cache_size(self) -> tuple[int, int]:
        """Calculate total size and item count without blocking event loop.

        Runs os.walk() in a thread pool to avoid blocking async operations.

        Returns:
            Tuple of (total_bytes, total_items)
        """

        def _sync_walk() -> tuple[int, int]:
            """Synchronous walk function (runs in thread)."""
            total_bytes = 0
            total_items = 0

            for root, _dirs, files in os.walk(self.cache_dir):
                for filename in files:
                    with contextlib.suppress(FileNotFoundError, PermissionError):
                        filepath = Path(root) / filename
                        total_bytes += filepath.stat().st_size
                        total_items += 1

            return total_bytes, total_items

        # Run in thread pool to avoid blocking event loop
        return await asyncio.to_thread(_sync_walk)


@dataclass
class ControlNodeConnectionPool:
    """Connection pool for a single peer with load balancing.

    Maintains multiple TCP connections to a peer and distributes
    requests across them using least-loaded strategy.

    Attributes:
        name: Peer name
        host: Peer hostname
        port: Peer control port
        auth_key: Authentication key
        shared_metrics: SharedMetrics instance
        pool_size: Number of connections in pool
    """

    name: str
    host: str
    port: int
    auth_key: bytes | None = field(repr=False)
    shared_metrics: any = None
    pool_size: int = 4

    # Pool state
    connections: list[ControlNode] = field(default_factory=list, repr=False)
    next_connection: int = 0
    _pool_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def setup(self) -> None:
        """Initialize all connections in the pool."""
        from .fetchers import ControlNode

        for i in range(self.pool_size):
            conn = ControlNode(
                name=f"{self.name}-conn{i}",
                host=self.host,
                port=self.port,
                authKey=self.auth_key,
                sharedMetrics=self.shared_metrics,
                heartbeatInterval=1,
                isSelfNode=False,
            )

            # Initialize connection
            await conn.setup()
            self.connections.append(conn)

        logger.info(
            "Connection pool for {} initialized with {} connections",
            self.name,
            self.pool_size,
        )

    async def get_connection(self) -> ControlNode:
        """Get least-loaded connection from pool.

        Uses min(active_requests) to balance load across connections.

        Returns:
            ControlNode connection ready for use
        """
        async with self._pool_lock:
            if not self.connections:
                raise RuntimeError(f"Connection pool for {self.name} is empty")

            # Find connection with fewest active requests
            # Each ControlNode tracks active_requests (added in perf optimization)
            conn = min(
                self.connections,
                key=lambda c: getattr(c, "active_requests", 0),
            )

            # Increment active request counter
            if not hasattr(conn, "active_requests"):
                conn.active_requests = 0
            conn.active_requests += 1

            return conn

    async def release_connection(self, conn: ControlNode) -> None:
        """Mark connection as available after request completes.

        Args:
            conn: Connection to release
        """
        async with self._pool_lock:
            if hasattr(conn, "active_requests"):
                conn.active_requests = max(0, conn.active_requests - 1)

    def is_up(self) -> bool:
        """Check if pool has any healthy connections.

        Returns:
            True if at least one connection is healthy
        """
        return any(conn.is_up() for conn in self.connections)

    async def stream_path(self, request, remote_path):
        """Stream content using least-loaded connection.

        Args:
            request: HTTP request
            remote_path: Remote file path

        Returns:
            StreamResponse from the connection
        """
        conn = await self.get_connection()

        try:
            return await conn.stream_path(request, remote_path)
        finally:
            await self.release_connection(conn)

    async def save_bytes_into_file(self, remote_path, target_path):
        """Fetch and save using least-loaded connection.

        Args:
            remote_path: Remote file path
            target_path: Local target path

        Returns:
            Size of saved file
        """
        conn = await self.get_connection()

        try:
            return await conn.save_bytes_into_file(remote_path, target_path)
        finally:
            await self.release_connection(conn)

    def push_bytes_to_remote(self, path):
        """Push to remote using any available connection.

        Args:
            path: Local file path

        Returns:
            Awaitable for the write operation
        """
        # Use round-robin for writes (simpler than least-loaded)
        conn = self.connections[self.next_connection % len(self.connections)]
        self.next_connection += 1

        return conn.push_bytes_to_remote(path)
