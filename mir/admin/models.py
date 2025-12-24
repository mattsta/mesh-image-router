"""Admin API response dataclasses.

All admin endpoints return well-structured dataclass responses
that can be serialized to JSON.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field


@dataclass(slots=True)
class CacheStats:
    """LRU cache statistics response.

    Attributes:
        capacity_bytes: Maximum cache capacity in bytes
        current_usage_bytes: Current cache usage in bytes
        usage_percent: Percentage of capacity used (0-100)
        total_items: Number of items in cache
        hit_rate: Cache hit rate (0-1) if available
        eviction_count: Total evictions since start
    """

    capacity_bytes: int
    current_usage_bytes: int
    usage_percent: float
    total_items: int
    hit_rate: float | None = None
    eviction_count: int = 0

    def to_dict(self) -> dict[str, int | float | None]:
        """Convert to dictionary for JSON serialization."""
        return asdict(self)

    def to_json(self) -> str:
        """Convert to JSON string."""
        return json.dumps(self.to_dict(), indent=2)


@dataclass(slots=True)
class ContentLocation:
    """Content location inspection response.

    Attributes:
        content_id: The content ID that was queried
        found: Whether content was found in cache
        local_path: Path to file if found locally
        size_bytes: File size in bytes if found
        cached_at: ISO timestamp when cached
        owner_peer: Peer index that owns this content (via hash)
    """

    content_id: str
    found: bool
    local_path: str | None = None
    size_bytes: int | None = None
    cached_at: str | None = None
    owner_peer: int | None = None

    def to_dict(self) -> dict[str, str | bool | int | None]:
        """Convert to dictionary for JSON serialization."""
        return asdict(self)

    def to_json(self) -> str:
        """Convert to JSON string."""
        return json.dumps(self.to_dict(), indent=2)


@dataclass(slots=True)
class PurgeResult:
    """Cache purge operation result.

    Attributes:
        content_id: The content ID that was purged
        purged: Whether any files were actually deleted
        deleted_paths: List of file paths that were deleted
        propagated_to_peers: List of peer names purge was propagated to
        errors: List of error messages encountered
    """

    content_id: str
    purged: bool
    deleted_paths: list[str] = field(default_factory=list)
    propagated_to_peers: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, str | bool | list[str]]:
        """Convert to dictionary for JSON serialization."""
        return asdict(self)

    def to_json(self) -> str:
        """Convert to JSON string."""
        return json.dumps(self.to_dict(), indent=2)


@dataclass(slots=True)
class PeerStatus:
    """Peer connection health status.

    Attributes:
        peer_name: Name of the peer server
        level_idx: Level index in hierarchy
        server_idx: Server index within level
        host: Peer hostname/IP
        port: Peer control port
        is_up: Whether peer is currently reachable
        heartbeat_valid: Whether heartbeat is current
        last_contact: ISO timestamp of last successful contact
    """

    peer_name: str
    level_idx: int
    server_idx: int
    host: str
    port: int
    is_up: bool
    heartbeat_valid: bool
    last_contact: str | None = None

    def to_dict(self) -> dict[str, str | int | bool | None]:
        """Convert to dictionary for JSON serialization."""
        return asdict(self)


@dataclass(slots=True)
class PeerStatusList:
    """List of peer statuses with summary.

    Attributes:
        peers: List of individual peer statuses
        total_peers: Total number of peers
        healthy_peers: Number of healthy peers
    """

    peers: list[PeerStatus]
    total_peers: int
    healthy_peers: int

    def to_dict(self) -> dict[str, list[dict[str, str | int | bool | None]] | int]:
        """Convert to dictionary for JSON serialization."""
        return {
            "peers": [p.to_dict() for p in self.peers],
            "total_peers": self.total_peers,
            "healthy_peers": self.healthy_peers,
        }

    def to_json(self) -> str:
        """Convert to JSON string."""
        return json.dumps(self.to_dict(), indent=2)


@dataclass(slots=True)
class WarmResult:
    """Single content warm result.

    Attributes:
        content_id: Content ID that was warmed
        success: Whether warming succeeded
        already_cached: Whether content was already in cache
        error: Error message if warming failed
    """

    content_id: str
    success: bool
    already_cached: bool = False
    error: str | None = None

    def to_dict(self) -> dict[str, str | bool | None]:
        """Convert to dictionary for JSON serialization."""
        return asdict(self)


@dataclass(slots=True)
class BatchWarmResult:
    """Batch warming operation result.

    Attributes:
        total_requested: Total content IDs requested
        successful: Number successfully warmed
        failed: Number that failed
        already_cached: Number that were already cached
        results: Individual warm results
    """

    total_requested: int
    successful: int
    failed: int
    already_cached: int
    results: list[WarmResult]

    def to_dict(self) -> dict[str, int | list[dict[str, str | bool | None]]]:
        """Convert to dictionary for JSON serialization."""
        return {
            "total_requested": self.total_requested,
            "successful": self.successful,
            "failed": self.failed,
            "already_cached": self.already_cached,
            "results": [r.to_dict() for r in self.results],
        }

    def to_json(self) -> str:
        """Convert to JSON string."""
        return json.dumps(self.to_dict(), indent=2)
