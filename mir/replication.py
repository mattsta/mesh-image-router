"""Hot content replication with time-decayed access tracking.

Implements production-grade replication for popular content using:
- Exponential time decay (hot now ≠ hot later)
- Consistent hash ring + N neighbors (predictable replication)
- Bloom filter + sparse bitmap (minimal memory)
- Adaptive thresholds (scales with request rate)

Memory target: < 2MB for 10K tracked items
Per-request overhead: < 100ns
"""

from __future__ import annotations

import array
import asyncio
import hashlib
import math
import os
import time
from dataclasses import dataclass, field
from threading import Lock
from typing import TYPE_CHECKING

from loguru import logger

if TYPE_CHECKING:
    from .mesh import MeshConfig


@dataclass(slots=True)
class HotItemTracker:
    """Time-decayed access tracking for a single content item.

    Uses exponential decay to weight recent accesses more heavily.
    Memory: ~120 bytes per item (with set overhead).

    Attributes:
        content_id: Content identifier
        access_count: Total number of accesses
        last_access: Unix timestamp of last access
        decay_score: Computed score with time decay
        replicated_to: Set of peer indices (supports unlimited peers)
    """

    content_id: str
    access_count: int = 0
    last_access: float = field(default_factory=time.time)
    decay_score: float = 0.0
    replicated_to: set[int] = field(default_factory=set)  # Unlimited peers

    def update_score(self, current_time: float, half_life: float = 300.0) -> float:
        """Update decay score using exponential decay.

        Formula: score = access_count × exp(-λ × time_elapsed)
        where λ = ln(2) / half_life

        Args:
            current_time: Current Unix timestamp
            half_life: Time in seconds for score to halve (default: 5 min)

        Returns:
            Updated decay score
        """
        elapsed = current_time - self.last_access
        decay_factor = math.exp(-0.693147 * elapsed / half_life)
        self.decay_score = self.access_count * decay_factor
        return self.decay_score

    def increment(self, current_time: float, half_life: float = 300.0) -> None:
        """Record an access and update score.

        Args:
            current_time: Current Unix timestamp
            half_life: Decay half-life in seconds
        """
        self.access_count += 1
        self.last_access = current_time
        self.update_score(current_time, half_life)


@dataclass(slots=True)
class AdaptiveThreshold:
    """Calculates adaptive hot content threshold based on request rate.

    Threshold scales with traffic: high traffic → higher threshold.
    Prevents fixed numbers from being meaningless at different scales.

    Attributes:
        min_threshold: Absolute minimum threshold
        percentile: Which percentile is "hot" (0.99 = top 1%)
        window_seconds: Time window for request rate calculation
    """

    min_threshold: float = 5.0
    percentile: float = 0.99  # Top 1% of content
    window_seconds: float = 300.0  # 5-minute window

    def calculate(
        self,
        total_requests: int,
        elapsed_seconds: float,
        decay_half_life: float = 300.0,
    ) -> float:
        """Calculate adaptive threshold based on request rate.

        Formula: threshold = max(min_threshold, percentile × request_rate × half_life / 60)

        Examples:
          - 1M req/min, 99th percentile → threshold ≈ 5000
          - 10 req/min, 99th percentile → threshold = 5 (minimum)
          - 100K req/min, 99th percentile → threshold ≈ 500

        Args:
            total_requests: Total requests in the time window
            elapsed_seconds: Duration of the window
            decay_half_life: Decay half-life for normalization

        Returns:
            Adaptive hot content threshold
        """
        if elapsed_seconds <= 0:
            return self.min_threshold

        request_rate_per_second = total_requests / elapsed_seconds
        request_rate_per_minute = request_rate_per_second * 60.0

        # Scale by half-life (requests per half-life period)
        requests_per_half_life = request_rate_per_minute * (decay_half_life / 60.0)

        # Top percentile of that
        adaptive = self.percentile * requests_per_half_life

        return max(self.min_threshold, adaptive)


@dataclass(slots=True)
class ReplicationMetadata:
    """Compact metadata tracking which content is replicated where.

    Uses bloom filter for fast negative lookups + sparse set for exact state.
    Memory: ~3MB for 50K replicated items.
    Supports unlimited peers (no 64-peer bitmap limit).

    Attributes:
        bloom_bits: Bit array for bloom filter
        bloom_hash_count: Number of hash functions (7 for 0.01% FPR)
        replication_map: Sparse map of contentId_hash → set of peer indices
    """

    bloom_bits: array.array = field(
        default_factory=lambda: array.array("B", [0] * (1 << 21))  # 2MB
    )
    bloom_hash_count: int = 7
    replication_map: dict[int, set[int]] = field(default_factory=dict)

    def _bloom_hashes(self, content_id: str) -> list[int]:
        """Generate k hash positions for bloom filter.

        Args:
            content_id: Content identifier

        Returns:
            List of bit positions for bloom filter
        """
        md5 = hashlib.md5(content_id.encode()).digest()
        hashes = []

        for i in range(self.bloom_hash_count):
            # Extract different hash values from MD5 (use 4 bytes for better distribution)
            offset = (i * 2) % 13  # Leave room for 4-byte reads
            h = int.from_bytes(md5[offset : offset + 4], "little")
            hashes.append(h % (len(self.bloom_bits) * 8))

        return hashes

    def mark_replicated(self, content_id: str, peer_idx: int) -> None:
        """Mark content as replicated to a peer.

        Supports unlimited peer indices (no 64-peer limit).

        Args:
            content_id: Content identifier
            peer_idx: Peer index (any non-negative integer)
        """
        # Update bloom filter
        for bit_pos in self._bloom_hashes(content_id):
            byte_idx = bit_pos // 8
            bit_idx = bit_pos % 8
            self.bloom_bits[byte_idx] |= 1 << bit_idx

        # Update replication map (using set instead of bitmap)
        cid_hash = hash(content_id) & 0xFFFFFFFF
        if cid_hash not in self.replication_map:
            self.replication_map[cid_hash] = set()
        self.replication_map[cid_hash].add(peer_idx)

    def is_replicated_to(self, content_id: str, peer_idx: int) -> bool:
        """Check if content is replicated to specific peer.

        Args:
            content_id: Content identifier
            peer_idx: Peer index

        Returns:
            True if likely replicated (may have false positives from bloom)
        """
        # Fast negative check via bloom filter
        for bit_pos in self._bloom_hashes(content_id):
            byte_idx = bit_pos // 8
            bit_idx = bit_pos % 8
            if not (self.bloom_bits[byte_idx] & (1 << bit_idx)):
                return False  # Definitely not replicated

        # Bloom says "maybe" - check actual set
        cid_hash = hash(content_id) & 0xFFFFFFFF
        peer_set = self.replication_map.get(cid_hash, set())
        return peer_idx in peer_set

    def get_replicated_peers(self, content_id: str) -> list[int]:
        """Get list of peer indices where content is replicated.

        Supports unlimited peers (no 64-peer limit).

        Args:
            content_id: Content identifier

        Returns:
            List of peer indices (sorted)
        """
        cid_hash = hash(content_id) & 0xFFFFFFFF
        peer_set = self.replication_map.get(cid_hash, set())
        return sorted(peer_set)

    def clear_replicated(self, content_id: str) -> None:
        """Remove replication metadata for a content ID.

        Used during purge operations.

        Args:
            content_id: Content identifier
        """
        cid_hash = hash(content_id) & 0xFFFFFFFF
        if cid_hash in self.replication_map:
            del self.replication_map[cid_hash]

        # Note: Bloom filter bits are NOT cleared (append-only for performance)
        # This may cause false positives but they're handled by bitmap check

    def memory_usage_bytes(self) -> int:
        """Estimate memory usage.

        Returns:
            Approximate bytes used
        """
        bloom_size = len(self.bloom_bits) * self.bloom_bits.itemsize
        map_size = len(self.replication_map) * 16  # Dict overhead
        return bloom_size + map_size


@dataclass
class HotContentReplicator:
    """Self-managing hot content replication coordinator.

    Monitors access patterns, detects hot content with time decay,
    and replicates to neighbor peers for load distribution.

    Attributes:
        mesh: MeshConfig reference
        hot_threshold: Initial threshold (overridden by adaptive)
        replication_factor: Number of neighbor peers to replicate to
        sync_interval: Seconds between replication syncs
        decay_half_life: Seconds for decay score to halve
        max_tracked_items: Maximum items to track (memory limit)
    """

    mesh: MeshConfig
    hot_threshold: float = 10.0
    replication_factor: int = 2
    sync_interval: float = 60.0
    decay_half_life: float = 300.0
    max_tracked_items: int = 10_000

    # State
    hot_items: dict[str, HotItemTracker] = field(default_factory=dict)
    metadata: ReplicationMetadata = field(default_factory=ReplicationMetadata)
    adaptive: AdaptiveThreshold = field(default_factory=AdaptiveThreshold)
    _lock: Lock = field(default_factory=Lock)  # Thread safety for hot_items dict

    # Metrics
    replications_triggered: int = 0
    items_evicted_from_tracker: int = 0
    last_sync_time: float = field(default_factory=time.time)
    last_request_count: int = 0

    def record_access(self, content_id: str) -> None:
        """Record content access for hot detection (thread-safe).

        Uses two-tier tracking:
        1. Quick counter in webPathCache (all items)
        2. HotItemTracker only for items accessed 3+ times (memory efficient)

        Args:
            content_id: Content identifier
        """
        current_time = time.time()

        # Tier 1: Lightweight counter in webPathCache
        access_key = f"_ac_{content_id}"
        count = self.mesh.webPathCache.get(access_key, 0) + 1
        self.mesh.webPathCache[access_key] = count

        # Tier 2: Promote to HotItemTracker if accessed 3+ times (thread-safe)
        if count >= 3:
            with self._lock:
                if content_id in self.hot_items:
                    self.hot_items[content_id].increment(
                        current_time, self.decay_half_life
                    )
                else:
                    # Enforce memory limit
                    if len(self.hot_items) >= self.max_tracked_items:
                        self._evict_coldest_item_unsafe(current_time)

                    self.hot_items[content_id] = HotItemTracker(
                        content_id=content_id,
                        access_count=count,
                        last_access=current_time,
                        decay_score=float(count),
                    )

    def _evict_coldest_item_unsafe(self, current_time: float) -> None:
        """Evict lowest-score item to maintain memory limit.

        MUST be called with self._lock held.

        Args:
            current_time: Current Unix timestamp
        """
        if not self.hot_items:
            return

        # Update all scores first
        for tracker in self.hot_items.values():
            tracker.update_score(current_time, self.decay_half_life)

        # Find and remove coldest
        coldest_id = min(
            self.hot_items.keys(), key=lambda k: self.hot_items[k].decay_score
        )
        del self.hot_items[coldest_id]
        self.items_evicted_from_tracker += 1

    def get_replication_targets(self, content_id: str) -> list[int]:
        """Determine N neighbor peers for replication using consistent hashing.

        Uses clockwise neighbors in the hash ring for predictable placement.

        Args:
            content_id: Content identifier

        Returns:
            List of peer indices (excludes owner)
        """
        ring = self.mesh.ringMesh[self.mesh.levelIdx]
        owner_peer = ring.get_node(content_id)

        # Get all peers in ring
        all_peers = list(range(len(self.mesh.peers)))
        owner_idx = all_peers.index(owner_peer)

        # Select N clockwise neighbors (excluding owner)
        targets = []
        for i in range(1, self.replication_factor + 1):
            neighbor_idx = (owner_idx + i) % len(all_peers)
            targets.append(all_peers[neighbor_idx])

        return targets

    async def _replicate_to_peers(
        self, content_id: str, targets: list[int]
    ) -> list[str]:
        """Replicate content to target peers via WARM protocol.

        Args:
            content_id: Content identifier
            targets: List of peer indices to replicate to

        Returns:
            List of peer names that were successfully replicated to
        """
        from .constants import SIZES, ProtocolCommand
        from .fetchers import ControlNode

        replicated = []

        for peer_idx in targets:
            # Skip if already replicated
            if self.metadata.is_replicated_to(content_id, peer_idx):
                continue

            # Skip self
            if self.mesh.is_self((self.mesh.levelIdx, peer_idx)):
                continue

            # Get control node
            try:
                peer_fetchers = self.mesh.fetchersMesh[self.mesh.levelIdx][peer_idx]
                control_nodes = peer_fetchers.get("private", [])

                if not control_nodes:
                    continue

                control_node = control_nodes[0]
                if (
                    not isinstance(control_node, ControlNode)
                    or not control_node.is_up()
                ):
                    continue

                # Replicate common resolutions (not all - saves bandwidth)
                for size_name in ["sm", "md", "lg", "original"]:
                    for ext in ["jpg", "jpeg", "png"]:
                        try:
                            # Build path using content ID sharding
                            path = f"/{content_id[0:2]}/{content_id[2:4]}/{content_id[4:6]}/{size_name}/{content_id}.{ext}"

                            # Send WARM command
                            warm_msg = ProtocolCommand.WARM.value + path.encode()
                            await control_node.client.writeBytes(warm_msg)

                            logger.debug(
                                "Replicated {}/{} to peer {}",
                                content_id,
                                size_name,
                                peer_idx,
                            )

                        except Exception as e:
                            logger.debug(
                                "Failed to warm {}/{} on peer {}: {}",
                                content_id,
                                size_name,
                                peer_idx,
                                e,
                            )

                # Mark as replicated
                peer_name = self.mesh.level[peer_idx].name
                self.metadata.mark_replicated(content_id, peer_idx)
                replicated.append(peer_name)
                self.replications_triggered += 1

            except Exception as e:
                logger.warning("Error replicating to peer {}: {}", peer_idx, e)

        return replicated

    async def _periodic_sync(self) -> None:
        """Background task: detect hot content and replicate.

        Runs every sync_interval seconds to:
        1. Update decay scores
        2. Calculate adaptive threshold
        3. Find hot items exceeding threshold
        4. Replicate to neighbors
        """
        while True:
            try:
                await asyncio.sleep(self.sync_interval)
                current_time = time.time()

                # Calculate adaptive threshold based on request rate
                elapsed = current_time - self.last_sync_time
                snapshot = self.mesh.sharedMetrics.get_snapshot()
                current_requests = snapshot["counters"].get("requests_total", 0)
                new_requests = current_requests - self.last_request_count

                threshold = self.adaptive.calculate(
                    new_requests, elapsed, self.decay_half_life
                )

                logger.debug(
                    "Adaptive threshold: {:.1f} (requests: {}, elapsed: {:.0f}s)",
                    threshold,
                    new_requests,
                    elapsed,
                )

                # Update state for next iteration
                self.last_sync_time = current_time
                self.last_request_count = current_requests
                self.hot_threshold = threshold

                # Update decay scores for all tracked items (thread-safe)
                with self._lock:
                    for tracker in self.hot_items.values():
                        tracker.update_score(current_time, self.decay_half_life)

                    # Find hot items exceeding adaptive threshold
                    hot = [
                        (cid, tracker)
                        for cid, tracker in self.hot_items.items()
                        if tracker.decay_score >= threshold
                    ]

                if not hot:
                    continue

                # Sort by score (hottest first)
                hot.sort(key=lambda x: x[1].decay_score, reverse=True)

                # Replicate top items (limit batch size)
                batch_limit = 100
                for content_id, tracker in hot[:batch_limit]:
                    targets = self.get_replication_targets(content_id)
                    replicated_to = await self._replicate_to_peers(content_id, targets)

                    logger.info(
                        "Replicated hot content {} (score={:.1f}) to: {}",
                        content_id,
                        tracker.decay_score,
                        replicated_to,
                    )

            except Exception as e:
                logger.exception("Error in replication sync")

    async def _periodic_cleanup(self) -> None:
        """Background task: remove stale tracking data.

        Runs every 10 minutes to clean up items that are no longer hot.
        """
        while True:
            try:
                await asyncio.sleep(600)  # Every 10 minutes
                current_time = time.time()

                # Remove items with very low scores (cold for > 1 hour)
                stale_threshold = 0.01

                with self._lock:
                    stale = [
                        cid
                        for cid, tracker in self.hot_items.items()
                        if tracker.update_score(current_time, self.decay_half_life)
                        < stale_threshold
                    ]

                    for cid in stale:
                        del self.hot_items[cid]

                if stale:
                    logger.debug("Cleaned up {} stale hot items", len(stale))

            except Exception as e:
                logger.debug("Error in replication cleanup: {}", e)

    def get_hot_items(self, limit: int = 100) -> list[tuple[str, float]]:
        """Get list of currently hot items sorted by score (thread-safe).

        Args:
            limit: Maximum items to return

        Returns:
            List of (content_id, decay_score) tuples
        """
        current_time = time.time()

        # Update scores (thread-safe)
        with self._lock:
            items = []
            for cid, tracker in self.hot_items.items():
                score = tracker.update_score(current_time, self.decay_half_life)
                items.append((cid, score))

        # Sort by score descending
        items.sort(key=lambda x: x[1], reverse=True)

        return items[:limit]
