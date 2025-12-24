"""Admin API handlers for MIR.

Provides administrative endpoints for cache management, debugging, and operations.

All endpoints require admin authentication via @require_admin_auth decorator.
"""

from __future__ import annotations

import glob
import os
import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from aiohttp import web
from loguru import logger

from ..constants import SIZES
from ..fetchers import ControlNode
from ..purge import purge_by_prefix, purge_content
from .auth import require_admin_auth
from .models import (
    BatchWarmResult,
    CacheStats,
    ContentLocation,
    PeerStatus,
    PeerStatusList,
    PurgeResult,
    WarmResult,
)

if TYPE_CHECKING:
    from ..mesh import MeshConfig


class AdminAPIMixin:
    """Mixin providing admin API handlers for KCacheServerPublic.

    Add this to KCacheServerPublic to provide admin endpoints.
    Requires: self.mesh (MeshConfig instance)
    """

    @require_admin_auth
    async def admin_cache_stats(self, req: web.Request) -> web.Response:
        """GET /admin/cache/stats - Return cache statistics.

        Response: CacheStats dataclass with capacity, usage, hit rates.
        """
        try:
            mesh: MeshConfig = self.mesh

            # Get disk usage for cache directory
            cache_dir = str(mesh.cacheManager.cacheDir)
            total, used, free = shutil.disk_usage(cache_dir)

            # Calculate current cache usage by walking directory
            current_usage = 0
            item_count = 0

            for root, _dirs, files in os.walk(cache_dir):
                for filename in files:
                    filepath = Path(root) / filename
                    try:
                        current_usage += filepath.stat().st_size
                        item_count += 1
                    except (FileNotFoundError, PermissionError):
                        pass

            # Get LRU capacity (from initialization logic)
            # maxCapacity = (free + current_usage) - (freeGeeBees * 1GB)
            free_buffer = mesh.lru.freeGeeBees * (1 << 30)
            capacity = (free + current_usage) - free_buffer

            # Calculate usage percentage
            usage_percent = (current_usage / capacity * 100) if capacity > 0 else 0.0

            # Get real metrics from SharedMetrics
            snapshot = mesh.sharedMetrics.get_snapshot()

            # Calculate hit rate from real counters
            lru_hits = snapshot["counters"].get("lru_hits", 0)
            lru_misses = snapshot["counters"].get("lru_misses", 0)

            # Hit rate = hits / (hits + misses)
            total_accesses = lru_hits + lru_misses
            hit_rate = lru_hits / total_accesses if total_accesses > 0 else None

            # Get eviction count
            eviction_count = snapshot["counters"].get("lru_evictions", 0)

            stats = CacheStats(
                capacity_bytes=capacity,
                current_usage_bytes=current_usage,
                usage_percent=round(usage_percent, 2),
                total_items=item_count,
                hit_rate=hit_rate,
                eviction_count=eviction_count,
            )

            return web.json_response(stats.to_dict())

        except Exception as e:
            logger.exception("Error getting cache stats")
            raise web.HTTPInternalServerError(text=f"Error: {e}\n")

    @require_admin_auth
    async def admin_cache_inspect(self, req: web.Request) -> web.Response:
        """GET /admin/cache/inspect/{contentId} - Find content location.

        Response: ContentLocation dataclass with path, size, owner info.
        """
        try:
            mesh: MeshConfig = self.mesh
            content_id = req.match_info.get("contentId", "")

            if not content_id:
                raise web.HTTPBadRequest(text="Missing content ID\n")

            # Determine owner via consistent hashing
            owner_peer = mesh.hash_at_peer_level(content_id)
            is_self = mesh.is_self((mesh.levelIdx, owner_peer))

            # Search for content across all size tiers
            found_path: str | None = None
            size_bytes: int | None = None

            for size_name in SIZES:
                for ext in ["jpg", "jpeg", "png", "webp"]:
                    try:
                        path = mesh.cacheManager.content_id_resolution_to_full_path(
                            content_id, size_name, ext
                        )

                        if Path(path).is_file():
                            found_path = str(path)
                            size_bytes = Path(path).stat().st_size
                            break
                    except Exception:
                        continue

                if found_path:
                    break

            location = ContentLocation(
                content_id=content_id,
                found=found_path is not None,
                local_path=found_path,
                size_bytes=size_bytes,
                cached_at=None,  # TODO: Track timestamps
                owner_peer=owner_peer if not is_self else None,
            )

            return web.json_response(location.to_dict())

        except web.HTTPBadRequest:
            raise
        except Exception as e:
            logger.exception("Error inspecting content")
            raise web.HTTPInternalServerError(text=f"Error: {e}\n")

    @require_admin_auth
    async def admin_cache_purge(self, req: web.Request) -> web.Response:
        """DELETE /admin/cache/purge/{contentId} - Purge content.

        Query params:
            - propagate: bool (default: true) - Propagate to peers

        Response: PurgeResult dataclass with deletion details.
        """
        try:
            mesh: MeshConfig = self.mesh
            content_id = req.match_info.get("contentId", "")

            if not content_id:
                raise web.HTTPBadRequest(text="Missing content ID\n")

            # Check propagate parameter
            propagate = req.query.get("propagate", "true").lower() == "true"

            # Execute purge
            result = await purge_content(mesh, content_id, propagate=propagate)

            return web.json_response(result.to_dict())

        except web.HTTPBadRequest:
            raise
        except Exception as e:
            logger.exception("Error purging content")
            raise web.HTTPInternalServerError(text=f"Error: {e}\n")

    @require_admin_auth
    async def admin_cache_purge_prefix(self, req: web.Request) -> web.Response:
        """POST /admin/cache/purge-prefix - Purge by prefix pattern.

        Body: {"prefix": "abc", "propagate": true}

        Response: Array of PurgeResult dataclasses.
        """
        try:
            mesh: MeshConfig = self.mesh
            data = await req.json()

            prefix = data.get("prefix")
            if not prefix:
                raise web.HTTPBadRequest(text="Missing 'prefix' in request body\n")

            propagate = data.get("propagate", True)

            # Execute prefix-based purge
            results = await purge_by_prefix(mesh, prefix, propagate=propagate)

            return web.json_response([r.to_dict() for r in results])

        except web.HTTPBadRequest:
            raise
        except Exception as e:
            logger.exception("Error purging by prefix")
            raise web.HTTPInternalServerError(text=f"Error: {e}\n")

    @require_admin_auth
    async def admin_cache_warm(self, req: web.Request) -> web.Response:
        """POST /admin/cache/warm - Batch cache warming.

        Body: {"content_ids": ["id1", "id2", ...]}

        Response: BatchWarmResult dataclass with warming details.
        """
        try:
            mesh: MeshConfig = self.mesh
            data = await req.json()

            content_ids = data.get("content_ids", [])
            if not content_ids or not isinstance(content_ids, list):
                raise web.HTTPBadRequest(
                    text="'content_ids' must be a non-empty array\n"
                )

            results: list[WarmResult] = []
            successful = 0
            failed = 0
            already_cached = 0

            for content_id in content_ids:
                # Check if already in cache
                found = False
                cached_path = None

                for size_name in ["md", "lg", "original"]:
                    for ext in ["jpg", "jpeg", "png"]:
                        try:
                            path = mesh.cacheManager.content_id_resolution_to_full_path(
                                content_id, size_name, ext
                            )
                            if Path(path).is_file():
                                found = True
                                cached_path = path
                                break
                        except Exception:
                            continue
                    if found:
                        break

                if found:
                    # Already cached
                    results.append(
                        WarmResult(
                            content_id=content_id,
                            success=True,
                            already_cached=True,
                        )
                    )
                    already_cached += 1
                else:
                    # Not cached - trigger warm via replicator's WARM mechanism
                    try:
                        # Use replicator to warm content
                        # This will fetch from owner/upstream and cache locally
                        owner = mesh.hash_at_peer_level(content_id)

                        if mesh.is_self((mesh.levelIdx, owner)):
                            # We are the owner - fetch from upstream
                            # Build path for common resolution
                            for size_name in ["md", "lg"]:
                                for ext in ["jpg", "jpeg", "png"]:
                                    try:
                                        fsPath = mesh.cacheManager.content_id_resolution_to_full_path(
                                            content_id, size_name, ext
                                        )

                                        # Try to fetch from upstream
                                        upstreamNode = mesh.upstream_node(content_id)
                                        if await mesh.save_into(
                                            upstreamNode, fsPath, fsPath
                                        ):
                                            results.append(
                                                WarmResult(
                                                    content_id=content_id, success=True
                                                )
                                            )
                                            successful += 1
                                            break
                                    except Exception:
                                        continue
                                else:
                                    continue
                                break
                            else:
                                # Failed to fetch from upstream
                                results.append(
                                    WarmResult(
                                        content_id=content_id,
                                        success=False,
                                        error="Failed to fetch from upstream",
                                    )
                                )
                                failed += 1
                        else:
                            # Not owner - send WARM to owner peer
                            from ..constants import ProtocolCommand
                            from ..fetchers import ControlNode

                            owner_fetchers = mesh.fetchersMesh[mesh.levelIdx][owner]
                            control_nodes = owner_fetchers.get("private", [])

                            if control_nodes:
                                control_node = control_nodes[0]
                                if (
                                    isinstance(control_node, ControlNode)
                                    and control_node.is_up()
                                ):
                                    # Send WARM for common resolution
                                    path = f"/{content_id[0:2]}/{content_id[2:4]}/{content_id[4:6]}/md/{content_id}.jpg"
                                    warm_msg = (
                                        ProtocolCommand.WARM.value + path.encode()
                                    )
                                    await control_node.client.writeBytes(warm_msg)

                                    results.append(
                                        WarmResult(content_id=content_id, success=True)
                                    )
                                    successful += 1
                                else:
                                    results.append(
                                        WarmResult(
                                            content_id=content_id,
                                            success=False,
                                            error="Owner peer not available",
                                        )
                                    )
                                    failed += 1
                            else:
                                results.append(
                                    WarmResult(
                                        content_id=content_id,
                                        success=False,
                                        error="No control node for owner",
                                    )
                                )
                                failed += 1

                    except Exception as e:
                        results.append(
                            WarmResult(
                                content_id=content_id, success=False, error=str(e)
                            )
                        )
                        failed += 1

            batch_result = BatchWarmResult(
                total_requested=len(content_ids),
                successful=successful + already_cached,
                failed=failed,
                already_cached=already_cached,
                results=results,
            )

            return web.json_response(batch_result.to_dict())

        except web.HTTPBadRequest:
            raise
        except Exception as e:
            logger.exception("Error warming cache")
            raise web.HTTPInternalServerError(text=f"Error: {e}\n")

    @require_admin_auth
    async def admin_peers_status(self, req: web.Request) -> web.Response:
        """GET /admin/peers/status - Get peer connection health.

        Response: PeerStatusList dataclass with all peer statuses.
        """
        try:
            mesh: MeshConfig = self.mesh
            peers: list[PeerStatus] = []
            healthy = 0

            # Iterate through all levels
            for level_idx, level in enumerate(mesh.mesh):
                for server_idx, server in enumerate(level):
                    # Skip self
                    if mesh.is_self((level_idx, server_idx)):
                        continue

                    # Get control nodes for this server
                    try:
                        fetchers = mesh.fetchersMesh[level_idx][server_idx]
                        private_fetchers = fetchers.get("private", [])

                        if private_fetchers:
                            control_node = private_fetchers[0]

                            if isinstance(control_node, ControlNode):
                                is_up = control_node.is_up()
                                heartbeat_valid = control_node.validHeartbeat

                                peers.append(
                                    PeerStatus(
                                        peer_name=server.name,
                                        level_idx=level_idx,
                                        server_idx=server_idx,
                                        host=control_node.host,
                                        port=control_node.port,
                                        is_up=is_up,
                                        heartbeat_valid=heartbeat_valid,
                                        last_contact=None,  # TODO: Track timestamps
                                    )
                                )

                                if is_up:
                                    healthy += 1

                    except Exception as e:
                        logger.warning(
                            "Error getting status for {}:{}: {}",
                            level_idx,
                            server_idx,
                            e,
                        )

            peer_list = PeerStatusList(
                peers=peers,
                total_peers=len(peers),
                healthy_peers=healthy,
            )

            return web.json_response(peer_list.to_dict())

        except Exception as e:
            logger.exception("Error getting peer status")
            raise web.HTTPInternalServerError(text=f"Error: {e}\n")

    @require_admin_auth
    async def admin_protocol_metrics(self, req: web.Request) -> web.Response:
        """GET /admin/protocol/metrics - Get aggregated protocol metrics.

        Response: Protocol metrics aggregated from SharedMetrics.
        """
        try:
            mesh: MeshConfig = self.mesh
            snapshot = mesh.sharedMetrics.get_snapshot()

            # Extract protocol metrics from shared counters
            protocol_metrics = {
                "heartbeats": snapshot["counters"].get("protocol_heartbeats", 0),
                "pings": snapshot["counters"].get("protocol_pings", 0),
                "requests": snapshot["counters"].get("protocol_requests", 0),
                "saves": snapshot["counters"].get("protocol_saves", 0),
                "warms": snapshot["counters"].get("protocol_warms", 0),
                "purges": snapshot["counters"].get("protocol_purges", 0),
                "records": snapshot["counters"].get("protocol_records", 0),
                "rebalances": snapshot["counters"].get("protocol_rebalances", 0),
                "errors": snapshot["counters"].get("protocol_errors", 0),
                "unknown_commands": snapshot["counters"].get(
                    "protocol_unknown_commands", 0
                ),
            }

            return web.json_response(protocol_metrics)

        except Exception as e:
            logger.exception("Error getting protocol metrics")
            raise web.HTTPInternalServerError(text=f"Error: {e}\n")

    @require_admin_auth
    async def admin_hot_items(self, req: web.Request) -> web.Response:
        """GET /admin/hot-items - Get currently hot content items.

        Query params:
            - limit: int (default: 100) - Max items to return

        Response: List of (content_id, decay_score) tuples
        """
        try:
            mesh: MeshConfig = self.mesh
            limit = int(req.query.get("limit", "100"))

            # Get hot items from replicator
            hot_items = mesh.replicator.get_hot_items(limit=limit)

            # Format response
            response = {
                "total_tracked": len(mesh.replicator.hot_items),
                "current_threshold": mesh.replicator.hot_threshold,
                "hot_items": [
                    {"content_id": cid, "decay_score": round(score, 2)}
                    for cid, score in hot_items
                ],
            }

            return web.json_response(response)

        except Exception as e:
            logger.exception("Error getting hot items")
            raise web.HTTPInternalServerError(text=f"Error: {e}\n")
