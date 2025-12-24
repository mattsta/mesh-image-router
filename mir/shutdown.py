"""Graceful shutdown logic for MIR.

Handles clean shutdown of servers, connections, and resources.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from loguru import logger

if TYPE_CHECKING:
    from .mesh import MeshConfig


async def graceful_shutdown(
    loop: asyncio.AbstractEventLoop,
    mesh: MeshConfig,
    shutdown_timeout: float = 30.0,
) -> None:
    """Gracefully shutdown mesh and clean up resources.

    Shutdown sequence:
    1. Log shutdown initiation
    2. Close all peer connections
    3. Cancel all pending async tasks
    4. Flush LRU counters to disk
    5. Shutdown thread pool executor
    6. Stop event loop

    Args:
        loop: Event loop to stop
        mesh: MeshConfig instance with all resources
        shutdown_timeout: Maximum seconds to wait for cleanup (default: 30)
    """
    logger.info("[{}] Starting graceful shutdown", mesh.nodeName)

    try:
        # Step 1: Close peer connections
        logger.debug("[{}] Closing peer connections", mesh.nodeName)
        await _close_peer_connections(mesh)

        # Step 2: Cancel all pending tasks (except current task)
        logger.debug("[{}] Cancelling pending tasks", mesh.nodeName)
        await _cancel_pending_tasks(shutdown_timeout)

        # Step 3: Flush LRU state to disk
        logger.debug("[{}] Flushing LRU state", mesh.nodeName)
        try:
            mesh.lru.shutdown()
            logger.info("[{}] LRU flushed successfully", mesh.nodeName)
        except Exception as e:
            logger.error("[{}] Error flushing LRU: {}", mesh.nodeName, e)

        # Step 4: Shutdown thread pool executor
        logger.debug("[{}] Shutting down thread pool", mesh.nodeName)
        try:
            mesh.exe.shutdown(wait=True, cancel_futures=False)
            logger.info("[{}] Thread pool shutdown complete", mesh.nodeName)
        except Exception as e:
            logger.error("[{}] Error shutting down thread pool: {}", mesh.nodeName, e)

    except Exception as e:
        logger.exception("[{}] Error during graceful shutdown: {}", mesh.nodeName, e)

    finally:
        # Step 5: Stop event loop
        logger.info("[{}] Stopping event loop", mesh.nodeName)
        loop.stop()


async def _close_peer_connections(mesh: MeshConfig) -> None:
    """Close all peer control connections.

    Args:
        mesh: MeshConfig with peer connections
    """
    from .fetchers import ControlNode

    closed_count = 0

    # Iterate through fetcher mesh
    for level_fetchers in mesh.fetchersMesh:
        for peer_fetchers in level_fetchers:
            # Close private (control) connections
            for fetcher in peer_fetchers.get("private", []):
                if isinstance(fetcher, ControlNode) and fetcher.client:
                    try:
                        await fetcher.client.close()
                        closed_count += 1
                    except Exception as e:
                        logger.debug("Error closing peer connection: {}", e)

    logger.debug("Closed {} peer connections", closed_count)


async def _cancel_pending_tasks(timeout: float) -> None:
    """Cancel all pending async tasks except current task.

    Args:
        timeout: Maximum seconds to wait for cancellation
    """
    current_task = asyncio.current_task()
    tasks = [t for t in asyncio.all_tasks() if t is not current_task]

    if not tasks:
        logger.debug("No pending tasks to cancel")
        return

    logger.debug("Cancelling {} pending tasks", len(tasks))

    # Cancel all tasks
    for task in tasks:
        task.cancel()

    # Wait for cancellation with timeout
    try:
        await asyncio.wait_for(
            asyncio.gather(*tasks, return_exceptions=True),
            timeout=timeout,
        )
        logger.debug("All tasks cancelled successfully")
    except asyncio.TimeoutError:
        logger.warning("Task cancellation timed out after {}s", timeout)
    except Exception as e:
        logger.warning("Error during task cancellation: {}", e)
