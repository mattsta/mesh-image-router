"""MIR admin CLI tool.

Provides command-line interface for administrative operations.

Usage:
    mir-admin cache stats
    mir-admin cache inspect abc123
    mir-admin cache purge abc123 --propagate
    mir-admin cache warm abc123 def456
    mir-admin peers list
    mir-admin config validate
"""

from __future__ import annotations

import json
import os
import sys

import click
from loguru import logger

from ..config_loader import AdminKey, ConfigError, ConfigLoader
from .client import AdminClient, AdminClientError
from .formatters import (
    format_batch_warm_result,
    format_cache_stats,
    format_content_location,
    format_peer_status_list,
    format_purge_result,
)

# Global options
pass_config = click.make_pass_decorator(dict, ensure=True)


@click.group()
@click.option(
    "--host",
    default="localhost",
    envvar="MIR_ADMIN_HOST",
    help="MIR server hostname",
)
@click.option(
    "--port",
    default=8080,
    type=int,
    envvar="MIR_ADMIN_PORT",
    help="MIR server port",
)
@click.option(
    "--key",
    envvar="MIR_ADMIN_KEY",
    help="Admin API key for authentication",
)
@click.option("--json", "output_json", is_flag=True, help="Output as JSON")
@click.pass_context
def cli(ctx, host: str, port: int, key: str | None, output_json: bool) -> None:
    """MIR admin CLI tool for cache management and operations."""
    ctx.ensure_object(dict)
    ctx.obj["host"] = host
    ctx.obj["port"] = port
    ctx.obj["api_key"] = AdminKey(key) if key else None
    ctx.obj["output_json"] = output_json


# =============================================================================
# Cache Commands
# =============================================================================


@cli.group()
def cache() -> None:
    """Cache management commands."""
    pass


@cache.command("stats")
@click.pass_context
def cache_stats(ctx) -> None:
    """Show cache statistics."""
    client = AdminClient(ctx.obj["host"], ctx.obj["port"], ctx.obj["api_key"])

    try:
        data = client.get_cache_stats()

        if ctx.obj["output_json"]:
            click.echo(json.dumps(data, indent=2))
        else:
            click.echo(format_cache_stats(data))

    except AdminClientError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)
    finally:
        client.close()


@cache.command("inspect")
@click.argument("content_id")
@click.pass_context
def cache_inspect(ctx, content_id: str) -> None:
    """Inspect content location and status."""
    client = AdminClient(ctx.obj["host"], ctx.obj["port"], ctx.obj["api_key"])

    try:
        data = client.inspect_content(content_id)

        if ctx.obj["output_json"]:
            click.echo(json.dumps(data, indent=2))
        else:
            click.echo(format_content_location(data))

    except AdminClientError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)
    finally:
        client.close()


@cache.command("purge")
@click.argument("content_id")
@click.option("--no-propagate", is_flag=True, help="Don't propagate to peers")
@click.pass_context
def cache_purge(ctx, content_id: str, no_propagate: bool) -> None:
    """Purge content from cache."""
    client = AdminClient(ctx.obj["host"], ctx.obj["port"], ctx.obj["api_key"])

    try:
        propagate = not no_propagate
        data = client.purge_content(content_id, propagate=propagate)

        if ctx.obj["output_json"]:
            click.echo(json.dumps(data, indent=2))
        else:
            click.echo(format_purge_result(data))

    except AdminClientError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)
    finally:
        client.close()


@cache.command("purge-prefix")
@click.argument("prefix")
@click.option("--no-propagate", is_flag=True, help="Don't propagate to peers")
@click.pass_context
def cache_purge_prefix(ctx, prefix: str, no_propagate: bool) -> None:
    """Purge content by prefix pattern."""
    client = AdminClient(ctx.obj["host"], ctx.obj["port"], ctx.obj["api_key"])

    try:
        propagate = not no_propagate
        results = client.purge_prefix(prefix, propagate=propagate)

        if ctx.obj["output_json"]:
            click.echo(json.dumps(results, indent=2))
        else:
            click.echo(f"Purged {len(results)} content IDs matching prefix '{prefix}':")
            for result in results:
                click.echo(format_purge_result(result))
                click.echo("")

    except AdminClientError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)
    finally:
        client.close()


@cache.command("warm")
@click.argument("content_ids", nargs=-1, required=True)
@click.pass_context
def cache_warm(ctx, content_ids: tuple[str, ...]) -> None:
    """Warm cache by pre-fetching content."""
    client = AdminClient(ctx.obj["host"], ctx.obj["port"], ctx.obj["api_key"])

    try:
        data = client.warm_content(list(content_ids))

        if ctx.obj["output_json"]:
            click.echo(json.dumps(data, indent=2))
        else:
            click.echo(format_batch_warm_result(data))

    except AdminClientError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)
    finally:
        client.close()


@cache.command("hot")
@click.option("--limit", default=100, type=int, help="Max items to show")
@click.pass_context
def cache_hot(ctx, limit: int) -> None:
    """Show currently hot content items."""
    client = AdminClient(ctx.obj["host"], ctx.obj["port"], ctx.obj["api_key"])

    try:
        data = client.get_hot_items(limit=limit)

        if ctx.obj["output_json"]:
            click.echo(json.dumps(data, indent=2))
        else:
            click.echo(
                f"Hot Content Items (threshold: {data.get('current_threshold', 0):.1f})"
            )
            click.echo(f"Total tracked: {data.get('total_tracked', 0)}\n")

            if data.get("hot_items"):
                click.echo(f"{'Content ID':<20} {'Score':<10}")
                click.echo("-" * 35)
                for item in data["hot_items"]:
                    click.echo(f"{item['content_id']:<20} {item['decay_score']:<10.2f}")
            else:
                click.echo("No hot items currently tracked")

    except AdminClientError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)
    finally:
        client.close()


# =============================================================================
# Peers Commands
# =============================================================================


@cli.group()
def peers() -> None:
    """Peer management commands."""
    pass


@peers.command("list")
@click.pass_context
def peers_list(ctx) -> None:
    """List peer connection status."""
    client = AdminClient(ctx.obj["host"], ctx.obj["port"], ctx.obj["api_key"])

    try:
        data = client.get_peer_status()

        if ctx.obj["output_json"]:
            click.echo(json.dumps(data, indent=2))
        else:
            click.echo(format_peer_status_list(data))

    except AdminClientError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)
    finally:
        client.close()


# =============================================================================
# Config Commands
# =============================================================================


@cli.group()
def config_cmd() -> None:
    """Configuration management commands."""
    pass


@config_cmd.command("validate")
@click.option(
    "--env",
    default="dev",
    envvar="MIR_ENV",
    help="Environment to validate (dev, staging, prod)",
)
@click.pass_context
def config_validate(ctx, env: str) -> None:
    """Validate topology configuration file."""
    try:
        loader = ConfigLoader()
        config = loader.load(env=env, require_secrets=False)

        if ctx.obj["output_json"]:
            summary = {
                "valid": True,
                "name": config.meta_name,
                "version": config.meta_version,
                "levels": len(config.levels),
                "servers_per_level": [len(level) for level in config.levels],
            }
            click.echo(json.dumps(summary, indent=2))
        else:
            click.echo(f"✓ Configuration valid: {config.meta_name}")
            click.echo(f"  Version:     {config.meta_version}")
            click.echo(f"  Levels:      {len(config.levels)}")
            for idx, level in enumerate(config.levels):
                click.echo(f"  Level {idx}:     {len(level)} servers")

    except ConfigError as e:
        click.echo(f"✗ Configuration invalid: {e}", err=True)
        sys.exit(1)
    except FileNotFoundError as e:
        click.echo(f"✗ Configuration file not found: {e}", err=True)
        sys.exit(1)


# Rename group to avoid 'config' conflict with module name
cli.add_command(config_cmd, name="config")


if __name__ == "__main__":
    cli()
