"""Cache purge logic with mesh propagation.

Provides functions for removing content from cache and propagating
purge operations across the mesh.
"""

from __future__ import annotations

import glob
import os
from typing import TYPE_CHECKING

from loguru import logger

from .admin.models import PurgeResult
from .constants import SIZES, ProtocolCommand
from .fetchers import ControlNode
from .paths import ContentId

if TYPE_CHECKING:
    from .mesh import MeshConfig


# Common image extensions to check
IMAGE_EXTENSIONS = ["jpg", "jpeg", "png", "webp", "heic", "avif"]


async def purge_content(
    mesh: MeshConfig,
    content_id: ContentId,
    propagate: bool = True,
) -> PurgeResult:
    """Purge all size variations of a content ID from local cache.

    Iterates over all size tiers and common image extensions to find
    and delete all variations of the content. Optionally propagates
    purge command to peer nodes.

    IMPORTANT: Also purges from replica peers if hot content replication is enabled.

    Args:
        mesh: Mesh configuration with cache access
        content_id: Content ID to purge
        propagate: If True, send PURGE command to owner + replicas

    Returns:
        PurgeResult with deletion details
    """
    deleted_paths: list[str] = []
    errors: list[str] = []
    propagated_peers: list[str] = []

    # Build sharded path prefix
    # Content ID structure: {cache_dir}/{id[0:2]}/{id[2:4]}/{id[4:6]}/{size}/{contentId}.{ext}
    if len(content_id) < 6:
        return PurgeResult(
            content_id=content_id,
            purged=False,
            deleted_paths=[],
            propagated_to_peers=[],
            errors=[f"Content ID too short: {content_id}"],
        )

    shard1 = content_id[0:2]
    shard2 = content_id[2:4]
    shard3 = content_id[4:6]

    # Try all size variations
    for size_name in SIZES:
        for ext in IMAGE_EXTENSIONS:
            # Build path using cache manager's logic
            try:
                path = mesh.cacheManager.content_id_resolution_to_full_path(
                    content_id, size_name, ext
                )

                if Path(path).is_file():
                    try:
                        Path(path).unlink()
                        deleted_paths.append(str(path))
                        logger.debug("Purged: {}", path)
                    except FileNotFoundError:
                        # Race condition - already deleted
                        pass
                    except PermissionError as e:
                        errors.append(f"Permission denied: {path} - {e}")
                    except OSError as e:
                        errors.append(f"OS error deleting {path}: {e}")

            except Exception as e:
                # Path construction might fail for invalid content IDs
                errors.append(f"Path error for {content_id}/{size_name}.{ext}: {e}")

    # Also check for any files matching content ID via glob pattern
    # Pattern: {cache_dir}/{shard1}/{shard2}/{shard3}/*/{contentId}.*
    cache_dir = str(mesh.cacheManager.cacheDir)
    pattern = f"{cache_dir}/{shard1}/{shard2}/{shard3}/*/{content_id}.*"

    try:
        cache_path = Path(cache_dir)
        for filepath in cache_path.glob(pattern.replace(cache_dir + "/", "")):
            if filepath.is_file() and str(filepath) not in deleted_paths:
                try:
                    filepath.unlink()
                    deleted_paths.append(filepath)
                    logger.debug("Purged (glob match): {}", filepath)
                except (FileNotFoundError, PermissionError, OSError) as e:
                    errors.append(f"Error deleting {filepath}: {e}")
    except Exception as e:
        errors.append(f"Glob error: {e}")

    # Propagate to peers if requested
    if propagate and deleted_paths:
        propagated_peers = await _propagate_purge_to_peers(mesh, content_id)

    # Clear replication metadata
    mesh.replicator.metadata.clear_replicated(content_id)

    return PurgeResult(
        content_id=content_id,
        purged=len(deleted_paths) > 0,
        deleted_paths=deleted_paths,
        propagated_to_peers=propagated_peers,
        errors=errors,
    )


async def purge_by_prefix(
    mesh: MeshConfig,
    prefix: str,
    propagate: bool = True,
) -> list[PurgeResult]:
    """Purge all content IDs matching a prefix.

    Uses glob pattern matching to find all content matching the prefix,
    then purges each one.

    Args:
        mesh: Mesh configuration
        prefix: Content ID prefix (e.g., "abc" matches "abc123", "abcdef", etc.)
        propagate: If True, propagate purges to peers

    Returns:
        List of PurgeResult for each matched content ID
    """
    results: list[PurgeResult] = []
    cache_dir = str(mesh.cacheManager.cacheDir)

    # Build glob pattern for sharded structure
    # If prefix is "ab", pattern is: {cache_dir}/ab/*/*/*/*
    # If prefix is "abcd", pattern is: {cache_dir}/ab/cd/*/*/{abcd}*
    if len(prefix) >= 2:
        shard1 = prefix[0:2]
        if len(prefix) >= 4:
            shard2 = prefix[2:4]
            if len(prefix) >= 6:
                shard3 = prefix[4:6]
                pattern = f"{cache_dir}/{shard1}/{shard2}/{shard3}/*/{prefix}*"
            else:
                pattern = f"{cache_dir}/{shard1}/{shard2}/*/{prefix}*"
        else:
            pattern = f"{cache_dir}/{shard1}/*/*/{prefix}*"
    else:
        # Very short prefix - could match many files
        pattern = f"{cache_dir}/*/*/*/{prefix}*"

    # Find unique content IDs
    content_ids: set[str] = set()

    try:
        base_path = Path(cache_dir)
        search_pattern = pattern.replace(f"{cache_dir}/", "")
        for filepath in base_path.glob(search_pattern):
            # Extract content ID from filename
            content_id = filepath.stem
            if content_id.startswith(prefix):
                content_ids.add(content_id)

    except Exception as e:
        logger.exception("Error finding files for prefix {}: {}", prefix, e)
        return [
            PurgeResult(
                content_id=prefix,
                purged=False,
                errors=[f"Glob error: {e}"],
            )
        ]

    # Purge each content ID
    for content_id in content_ids:
        result = await purge_content(mesh, content_id, propagate=propagate)
        results.append(result)

    return results


async def _propagate_purge_to_peers(
    mesh: MeshConfig,
    content_id: ContentId,
) -> list[str]:
    """Send PURGE command to owner + replica peers.

    Determines which peers should have the content based on:
    1. Owner peer (via consistent hash)
    2. Replica peers (if hot content replication enabled)

    Args:
        mesh: Mesh configuration
        content_id: Content ID to purge

    Returns:
        List of peer names that received the purge command
    """
    propagated: list[str] = []

    # Determine which peers should have this content
    target_peers: set[int] = set()

    # 1. Owner peer (always has it)
    owner = mesh.hash_at_peer_level(content_id)
    target_peers.add(owner)

    # 2. Replica peers
    replicas = mesh.replicator.get_replication_targets(content_id)
    target_peers.update(replicas)

    # Also check replication metadata for actual replicated peers
    replicated_peers = mesh.replicator.metadata.get_replicated_peers(content_id)
    target_peers.update(replicated_peers)

    # Send PURGE to all target peers
    level = mesh.level
    for server_idx in target_peers:
        # Skip self
        if mesh.is_self((mesh.levelIdx, server_idx)):
            continue

        if server_idx >= len(level):
            continue

        server = level[server_idx]

        # Get control node for this peer
        try:
            fetchers = mesh.fetchersMesh[mesh.levelIdx][server_idx]
            if "private" in fetchers and fetchers["private"]:
                control_node = fetchers["private"][0]

                if isinstance(control_node, ControlNode) and control_node.is_up():
                    # Send PURGE command
                    purge_msg = ProtocolCommand.PURGE.value + content_id.encode()
                    await control_node.client.writeBytes(purge_msg)
                    propagated.append(server.name)
                    logger.debug("Propagated purge to peer: {}", server.name)

        except Exception as e:
            logger.warning("Failed to propagate purge to {}: {}", server.name, e)

    return propagated
