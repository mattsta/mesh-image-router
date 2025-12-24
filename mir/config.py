"""Configuration module for MIR.

This module now loads from TOML configuration files.
The old Python-based config format is deprecated.

For new code, import directly from config_loader:
    from mir.config_loader import get_config, MeshTopology

For backwards compatibility, this module re-exports:
    PRIVATE_KEY, UPLOAD_KEYS, S3_ARGS, SITE, SITE_DEV
    Level, ServerTarget, PublicResourceUnix, PublicResourceNet,
    PrivateResource, RedirectTarget, CacheDir

Environment Variables:
    MIR_ENV: Environment name (dev, staging, prod)
    MIR_CONFIG_PATH: Override config file path
    MIR_PRIVATE_KEY: Peer auth key (base64)
    MIR_UPLOAD_KEYS: Comma-separated upload API keys
    MIR_S3_ACCESS_KEY: S3 access key
    MIR_S3_SECRET_KEY: S3 secret key
"""

from pathlib import PosixPath
from typing import Any

# Re-export dataclasses from config_loader
from mir.config_loader import (
    ConfigError,
    ConfigLoader,
    Level,
    MeshTopology,
    PrivateResource,
    PublicResourceNet,
    PublicResourceUnix,
    RedirectTarget,
    S3Config,
    SecretError,
    SecretsConfig,
    ServerTarget,
    ServicesConfig,
    get_config,
    get_loader,
)


# Backwards compatibility: CacheDir was a PosixPath subclass
class CacheDir(PosixPath):
    """Cache directory path. Use pathlib.Path directly in new code."""

    pass


def __getattr__(name: str) -> Any:
    """Lazy attribute access for config values (backwards compatibility)."""
    if name == "PRIVATE_KEY":
        return get_config().secrets.private_key

    elif name == "UPLOAD_KEYS":
        return get_config().secrets.upload_keys

    elif name == "ADMIN_KEYS":
        return get_config().secrets.admin_keys

    elif name == "S3_ARGS":
        return get_config().get_s3_args()

    elif name == "CONTENT_RESOLUTION_API":
        return get_config().services.content_resolution_api

    elif name == "THUMBNAIL_ENDPOINT":
        return get_config().services.thumbnail_endpoint

    elif name == "SITE":
        # Production topology
        loader = ConfigLoader()
        return loader.load(env="prod", require_secrets=False).levels

    elif name == "SITE_DEV":
        # Development topology
        loader = ConfigLoader()
        return loader.load(env="dev", require_secrets=False).levels

    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# Type alias for topology (backwards compatibility)
SiteSpec = list[Level]
