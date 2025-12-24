"""MIR - Mesh Image Router

Main entry point for the mesh image routing server.
Handles process forking and server initialization.
"""

from __future__ import annotations

import asyncio
import multiprocessing
import multiprocessing.managers
import os
import signal
import sys
from pathlib import Path

from loguru import logger

from . import config
from .cache import LRU, CacheManager
from .mesh import MeshConfig
from .metrics import MetricsManager
from .shutdown import graceful_shutdown

# Type aliases
SiteSpec = list[config.Level]

# Logging configuration
fmt = (
    "<yellow>{process.id:>}:{process.name:<}</yellow> "
    "<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | "
    "<level>{level:<1}</level> | "
    "<cyan>{name}</cyan>:"
    "<cyan>{function}</cyan>:<cyan>{line}</cyan> - <level>{message}</level>"
)

LEVEL = "DEBUG"
logger.remove()
logger.add(sys.stderr, level=LEVEL.upper(), format=fmt)


def cleanup_log_lengths(record: dict) -> None:
    """Make visual logging cleaner with shorter line lengths."""
    record["process"].name = record["process"].name.replace("rocess-", "")
    record["level"].name = record["level"].name[0]
    record["name"] = (record["name"] or "").replace("__mp_main__", "").split(".")[-1]


logger = logger.patch(cleanup_log_lengths)


class LRUManager(multiprocessing.managers.BaseManager):
    """Manager for shared LRU instance across worker processes."""

    pass


LRUManager.register("LRU", LRU)


def start_mesh(
    n: int,
    site: SiteSpec,
    serverName: str,
    level: int,
    server: int,
    lruManager: LRUManager,
    metricsManager: MetricsManager,
    cacheDir: str,
) -> None:
    """Worker process entry point.

    Args:
        n: Process index
        site: Site configuration
        serverName: Name of this server instance
        level: Level in cache hierarchy
        server: Server position within level
        lruManager: Shared LRU manager
        metricsManager: Shared metrics manager
        cacheDir: Cache directory path
    """
    try:
        loop = asyncio.get_event_loop()
        cm = CacheManager(cacheDir)
        mc = MeshConfig(
            n, site, serverName, level, server, lruManager, metricsManager, cm
        )

        # Register signal handlers for graceful shutdown
        def signal_handler(sig: int) -> None:
            """Handle shutdown signals."""
            logger.info("[Worker {}] Received signal {}", n, sig)
            # Create task for async shutdown
            asyncio.create_task(graceful_shutdown(loop, mc))

        # Register handlers for SIGTERM and SIGINT
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, lambda s=sig: signal_handler(s))

        logger.info("[Worker {}] Signal handlers registered", n)

        loop.run_until_complete(mc.start())
        loop.run_forever()

    except KeyboardInterrupt:
        logger.info("[Worker {}] Interrupted, cleaning up", n)
    except Exception:
        logger.exception("Mesh initialization failed")
    finally:
        # Final cleanup on exit
        logger.debug("[Worker {}] Final cleanup", n)
        try:
            mc.lru.shutdown()
        except Exception as e:
            logger.error("Error in final LRU shutdown: {}", e)


@logger.catch
def cmd():
    """CLI entry point for starting a mesh node.

    Usage:
        mir <server-name>
    """
    if len(sys.argv) < 2:
        print(f"Usage: {sys.argv[0]} <server-name>")
        sys.exit(1)

    multiprocessing.set_start_method("forkserver")

    serverName = sys.argv[1]
    site = config.SITE_DEV

    logger.info("[{}] Configuring instance...", serverName)

    # Find server position in config
    level: int | None = None
    server: int | None = None

    for levelIdx, lvl in enumerate(site):
        for serverIdx, srv in enumerate(lvl.targets):
            if srv.name == serverName:
                level = levelIdx
                server = serverIdx

    if level is None:
        logger.error("Server name [{}] not found in config!", serverName)
        sys.exit(2)

    cacheDir = site[level].target[serverName].cacheDir

    launched: set[multiprocessing.Process] = set()

    while True:
        try:
            with LRUManager() as lrum, MetricsManager() as metman:
                logger.info(
                    "[level {}] [server {}] [cache {}]", level, server, cacheDir
                )

                Path(cacheDir).mkdir(parents=True, exist_ok=True)

                # Create shared LRU instance
                lru = lrum.LRU(level, server, cacheDir)

                # Create shared metrics instance
                sharedMetrics = metman.SharedMetrics()
                logger.info("Shared metrics initialized")

                # Fork worker processes
                for n in range(os.cpu_count() or 2):
                    p = multiprocessing.Process(
                        target=start_mesh,
                        args=(
                            n,
                            site,
                            serverName,
                            level,
                            server,
                            lru,
                            metman,
                            cacheDir,
                        ),
                    )
                    p.start()
                    launched.add(p)

                # Wait for all workers with timeout
                logger.info("Waiting for {} workers", len(launched))
                for pp in launched:
                    try:
                        # Give each worker 30 seconds to shutdown gracefully
                        pp.join(timeout=30.0)
                        if pp.is_alive():
                            logger.warning(
                                "Worker {} didn't shutdown gracefully, terminating",
                                pp.pid,
                            )
                            pp.terminate()
                            pp.join(timeout=5.0)
                            if pp.is_alive():
                                logger.error("Worker {} still alive, killing", pp.pid)
                                pp.kill()
                    except KeyboardInterrupt:
                        logger.info("Interrupted, terminating workers")
                        for p in launched:
                            if p.is_alive():
                                p.terminate()
                        break
                    except Exception:
                        logger.exception("Worker join failed")

        except EOFError:
            logger.error("Multiprocessing setup failed, retrying...")
            continue


if __name__ == "__main__":
    cmd()
