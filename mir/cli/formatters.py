"""Output formatting utilities for CLI.

Provides functions to format admin API responses for terminal display.
"""

from __future__ import annotations


def format_cache_stats(data: dict) -> str:
    """Format cache statistics for terminal display.

    Args:
        data: CacheStats dictionary

    Returns:
        Formatted string for terminal output
    """
    capacity_gb = data["capacity_bytes"] / (1 << 30)
    usage_gb = data["current_usage_bytes"] / (1 << 30)

    lines = [
        "Cache Statistics:",
        f"  Capacity:    {capacity_gb:.2f} GB",
        f"  Usage:       {usage_gb:.2f} GB ({data['usage_percent']:.1f}%)",
        f"  Items:       {data['total_items']:,}",
    ]

    if data.get("hit_rate") is not None:
        lines.append(f"  Hit Rate:    {data['hit_rate'] * 100:.1f}%")

    if data.get("eviction_count"):
        lines.append(f"  Evictions:   {data['eviction_count']:,}")

    return "\n".join(lines)


def format_content_location(data: dict) -> str:
    """Format content location for terminal display.

    Args:
        data: ContentLocation dictionary

    Returns:
        Formatted string for terminal output
    """
    lines = [f"Content ID: {data['content_id']}"]

    if data["found"]:
        lines.append(f"  Found:       ✓")
        lines.append(f"  Path:        {data['local_path']}")
        if data.get("size_bytes"):
            size_mb = data["size_bytes"] / (1 << 20)
            lines.append(f"  Size:        {size_mb:.2f} MB")
        if data.get("owner_peer") is not None:
            lines.append(f"  Owner:       Peer {data['owner_peer']}")
    else:
        lines.append(f"  Found:       ✗")

    return "\n".join(lines)


def format_purge_result(data: dict) -> str:
    """Format purge result for terminal display.

    Args:
        data: PurgeResult dictionary

    Returns:
        Formatted string for terminal output
    """
    lines = [f"Purge: {data['content_id']}"]

    if data["purged"]:
        lines.append(f"  Status:      ✓ Purged")
        lines.append(f"  Files:       {len(data.get('deleted_paths', []))} deleted")

        if data.get("propagated_to_peers"):
            peers = ", ".join(data["propagated_to_peers"])
            lines.append(f"  Propagated:  {peers}")
    else:
        lines.append(f"  Status:      ✗ Not found")

    if data.get("errors"):
        lines.append(f"  Errors:")
        for error in data["errors"]:
            lines.append(f"    - {error}")

    return "\n".join(lines)


def format_peer_status_list(data: dict) -> str:
    """Format peer status list for terminal display.

    Args:
        data: PeerStatusList dictionary

    Returns:
        Formatted string for terminal output
    """
    healthy = data["healthy_peers"]
    total = data["total_peers"]

    lines = [
        f"Peers: {healthy}/{total} healthy",
        "",
        f"{'Name':<15} {'Level:Server':<12} {'Address':<25} {'Status':<8}",
        "-" * 70,
    ]

    for peer in data["peers"]:
        name = peer["peer_name"][:14]
        level_server = f"{peer['level_idx']}:{peer['server_idx']}"
        address = f"{peer['host']}:{peer['port']}"
        status = "✓" if peer["is_up"] else "✗"

        lines.append(f"{name:<15} {level_server:<12} {address:<25} {status:<8}")

    return "\n".join(lines)


def format_batch_warm_result(data: dict) -> str:
    """Format batch warm result for terminal display.

    Args:
        data: BatchWarmResult dictionary

    Returns:
        Formatted string for terminal output
    """
    lines = [
        f"Batch Warming Results:",
        f"  Total:       {data['total_requested']}",
        f"  Successful:  {data['successful']}",
        f"  Failed:      {data['failed']}",
        f"  Cached:      {data['already_cached']}",
    ]

    if data.get("results"):
        lines.append("")
        lines.append("Details:")
        for result in data["results"]:
            status = "✓" if result["success"] else "✗"
            cached = " (cached)" if result["already_cached"] else ""
            error = f" - {result['error']}" if result.get("error") else ""
            lines.append(f"  {status} {result['content_id']}{cached}{error}")

    return "\n".join(lines)
