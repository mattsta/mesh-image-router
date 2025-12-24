"""TOML-based configuration loader for MIR.

This module provides:
- ConfigLoader: Central config management with validation
- Type-safe dataclasses for all configuration entities
- Environment variable support with .secrets.toml fallback
- Multi-environment support via file naming conventions

Environment Variables:
    MIR_CONFIG_PATH: Override default config file location
    MIR_ENV: Environment name (dev, staging, prod) for topology.{env}.toml
    MIR_PRIVATE_KEY: Peer authentication key (base64)
    MIR_UPLOAD_KEYS: Comma-separated upload API keys
    MIR_S3_ACCESS_KEY: S3 access key
    MIR_S3_SECRET_KEY: S3 secret key

Usage:
    from mir.config_loader import get_config

    cfg = get_config()
    print(cfg.services.thumbnail_endpoint)
    print(cfg.secrets.private_key)
"""

from __future__ import annotations

import base64
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, NewType, TypeAlias

# Use tomllib (Python 3.11+) or tomli fallback
try:
    import tomllib
except ImportError:
    import tomli as tomllib  # type: ignore


# Type aliases
WorkerSpec: TypeAlias = Literal["cpus"] | int

# Semantic key types - not interchangeable strings
PrivateKey: TypeAlias = bytes  # Peer-to-peer authentication
UploadKey = NewType("UploadKey", str)  # File upload authorization
AdminKey = NewType("AdminKey", str)  # Admin API authorization
S3AccessKey = NewType("S3AccessKey", str)  # S3 access key
S3SecretKey = NewType("S3SecretKey", str)  # S3 secret key


class ConfigError(Exception):
    """Raised when configuration is invalid or missing."""

    pass


class SecretError(ConfigError):
    """Raised when required secrets are missing."""

    pass


# =============================================================================
# Resource Dataclasses
# =============================================================================


@dataclass(frozen=True, slots=True)
class RedirectTarget:
    """Client redirect target for a public server."""

    host: str
    port: int

    def __post_init__(self) -> None:
        if not self.host:
            raise ConfigError("RedirectTarget.host cannot be empty")
        if not (1 <= self.port <= 65535):
            raise ConfigError(f"RedirectTarget.port must be 1-65535, got {self.port}")


@dataclass(frozen=True, slots=True)
class PublicResourceUnix:
    """Unix socket listener configuration."""

    path: str
    workers: WorkerSpec = "cpus"

    def __post_init__(self) -> None:
        if not self.path:
            raise ConfigError("PublicResourceUnix.path cannot be empty")


@dataclass(frozen=True, slots=True)
class PublicResourceNet:
    """Network listener configuration."""

    host: str
    port: int

    def __post_init__(self) -> None:
        if not self.host:
            raise ConfigError("PublicResourceNet.host cannot be empty")
        if not (1 <= self.port <= 65535):
            raise ConfigError(
                f"PublicResourceNet.port must be 1-65535, got {self.port}"
            )


@dataclass(frozen=True, slots=True)
class PrivateResource:
    """Peer-to-peer control channel endpoint."""

    host: str
    port: int

    def __post_init__(self) -> None:
        if not self.host:
            raise ConfigError("PrivateResource.host cannot be empty")
        if not (1 <= self.port <= 65535):
            raise ConfigError(f"PrivateResource.port must be 1-65535, got {self.port}")


# =============================================================================
# Server and Level Dataclasses
# =============================================================================


@dataclass(slots=True)
class ServerTarget:
    """Configuration for a single mesh server node."""

    name: str
    redirect_target: RedirectTarget | None = None
    public: list[PublicResourceUnix | PublicResourceNet] = field(default_factory=list)
    private: list[PrivateResource] = field(default_factory=list)
    s3: str | None = None
    cache_dir: Path | None = None
    is_s3_origin: bool = False

    # Backwards compatibility aliases
    @property
    def redirectTarget(self) -> RedirectTarget | None:
        """Backwards compatibility alias for redirect_target."""
        return self.redirect_target

    @property
    def cacheDir(self) -> Path | None:
        """Backwards compatibility alias for cache_dir."""
        return self.cache_dir

    def __post_init__(self) -> None:
        if not self.name:
            raise ConfigError("ServerTarget.name cannot be empty")
        if self.cache_dir and isinstance(self.cache_dir, str):
            object.__setattr__(self, "cache_dir", Path(self.cache_dir))


@dataclass(slots=True)
class Level:
    """A tier in the mesh hierarchy containing peer servers."""

    servers: list[ServerTarget] = field(default_factory=list)
    _by_name: dict[str, ServerTarget] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        # Build lookup dict for fast access by name
        for server in self.servers:
            if server.name in self._by_name:
                raise ConfigError(f"Duplicate server name '{server.name}' in level")
            self._by_name[server.name] = server

    @property
    def targets(self) -> list[ServerTarget]:
        """Alias for servers (backwards compatibility)."""
        return self.servers

    @property
    def target(self) -> dict[str, ServerTarget]:
        """Lookup dict by server name (backwards compatibility)."""
        return self._by_name

    def __len__(self) -> int:
        return len(self.servers)

    def __iter__(self):
        yield from self.servers

    def __getitem__(self, idx: int | str) -> ServerTarget:
        if isinstance(idx, str):
            return self._by_name[idx]
        return self.servers[idx]


# =============================================================================
# Config Section Dataclasses
# =============================================================================


@dataclass(slots=True)
class S3Config:
    """S3-compatible storage configuration."""

    host: str
    access_key: S3AccessKey = S3AccessKey("")
    secret_key: S3SecretKey = S3SecretKey("")

    # Backwards compatibility aliases
    @property
    def accessKey(self) -> S3AccessKey:
        return self.access_key

    @property
    def secretKey(self) -> S3SecretKey:
        return self.secret_key

    def __post_init__(self) -> None:
        if not self.host:
            raise ConfigError("S3Config.host cannot be empty")


@dataclass(slots=True)
class ServicesConfig:
    """External service endpoint configuration."""

    content_resolution_api: str = ""
    thumbnail_endpoint: str = ""


@dataclass(slots=True)
class ReplicationConfig:
    """Hot content replication configuration."""

    enabled: bool = True
    hot_threshold: float = 10.0
    replication_factor: int = 2
    sync_interval_seconds: float = 60.0
    decay_half_life_seconds: float = 300.0
    max_tracked_items: int = 10_000
    adaptive_percentile: float = 0.99


@dataclass(slots=True)
class SecretsConfig:
    """Sensitive configuration loaded from env or .secrets.toml."""

    private_key: PrivateKey = field(default=b"", repr=False)
    upload_keys: set[UploadKey] = field(default_factory=set, repr=False)
    admin_keys: set[AdminKey] = field(default_factory=set, repr=False)
    s3_access_key: S3AccessKey = field(default=S3AccessKey(""), repr=False)
    s3_secret_key: S3SecretKey = field(default=S3SecretKey(""), repr=False)


@dataclass(slots=True)
class MeshTopology:
    """Complete mesh topology configuration."""

    meta_name: str
    meta_description: str
    meta_version: str
    levels: list[Level]
    s3: S3Config
    services: ServicesConfig
    replication: ReplicationConfig
    secrets: SecretsConfig

    def find_server(self, name: str) -> tuple[int, int, ServerTarget] | None:
        """Find a server by name, returning (level_idx, server_idx, server)."""
        for level_idx, level in enumerate(self.levels):
            for server_idx, server in enumerate(level.servers):
                if server.name == name:
                    return (level_idx, server_idx, server)
        return None

    def get_s3_args(self) -> dict[str, str]:
        """Get S3 args dict for backwards compatibility."""
        return {
            "accessKey": self.secrets.s3_access_key or self.s3.access_key,
            "secretKey": self.secrets.s3_secret_key or self.s3.secret_key,
            "host": self.s3.host,
        }


# =============================================================================
# Config Loader
# =============================================================================


class ConfigLoader:
    """Load and validate mesh configuration from TOML files.

    Usage:
        loader = ConfigLoader()
        config = loader.load()  # Auto-detects environment

        # Or explicitly:
        config = loader.load(env="prod")
        config = loader.load(path="/custom/path.toml")
    """

    DEFAULT_CONFIG_DIR = Path(__file__).parent.parent / "config"
    SECRETS_FILENAME = ".secrets.toml"

    def __init__(self, config_dir: Path | str | None = None):
        """Initialize loader with optional custom config directory."""
        if config_dir:
            self.config_dir = Path(config_dir)
        elif env_path := os.environ.get("MIR_CONFIG_PATH"):
            p = Path(env_path)
            self.config_dir = p.parent if p.suffix == ".toml" else p
        else:
            self.config_dir = self.DEFAULT_CONFIG_DIR

    def load(
        self,
        env: str | None = None,
        path: Path | str | None = None,
        require_secrets: bool = True,
    ) -> MeshTopology:
        """Load complete configuration including secrets.

        Args:
            env: Environment name (dev, staging, prod). Auto-detected from
                 MIR_ENV if not provided.
            path: Explicit path to topology file. Overrides env-based detection.
            require_secrets: If True, raise SecretError when secrets missing.

        Returns:
            Fully validated MeshTopology instance.

        Raises:
            ConfigError: If configuration is invalid.
            SecretError: If required secrets are missing.
            FileNotFoundError: If config file doesn't exist.
        """
        # Determine topology file path
        if path:
            topo_path = Path(path)
        else:
            env = env or os.environ.get("MIR_ENV", "dev")
            topo_path = self.config_dir / f"topology.{env}.toml"
            if not topo_path.exists():
                topo_path = self.config_dir / "topology.toml"

        if not topo_path.exists():
            raise FileNotFoundError(f"Config file not found: {topo_path}")

        # Load topology TOML
        topo_data = tomllib.loads(Path(topo_path).read_text())

        # Load secrets
        secrets = self._load_secrets(require_secrets)

        # Parse and validate
        return self._parse_topology(topo_data, secrets)

    def _load_secrets(self, require: bool = True) -> SecretsConfig:
        """Load secrets from environment variables or .secrets.toml fallback."""
        # Try environment variables first
        private_key_str = os.environ.get("MIR_PRIVATE_KEY")
        upload_keys_str = os.environ.get("MIR_UPLOAD_KEYS")
        admin_keys_str = os.environ.get("MIR_ADMIN_KEYS")
        s3_access = os.environ.get("MIR_S3_ACCESS_KEY")
        s3_secret = os.environ.get("MIR_S3_SECRET_KEY")

        # Fall back to .secrets.toml
        secrets_data: dict[str, Any] = {}
        secrets_path = self.config_dir / self.SECRETS_FILENAME
        if secrets_path.exists():
            secrets_data = tomllib.loads(secrets_path.read_text())

        # Resolve private_key
        private_key = b""
        if private_key_str:
            private_key = base64.b64decode(private_key_str)
        elif auth := secrets_data.get("auth", {}):
            pk = auth.get("private_key")
            if pk:
                private_key = pk if isinstance(pk, bytes) else base64.b64decode(pk)
        if require and not private_key:
            raise SecretError(
                "MIR_PRIVATE_KEY env var or config/.secrets.toml auth.private_key required"
            )

        # Resolve upload_keys
        upload_keys_raw: set[str] = set()
        if upload_keys_str:
            upload_keys_raw = set(
                k.strip() for k in upload_keys_str.split(",") if k.strip()
            )
        elif auth := secrets_data.get("auth", {}):
            upload_keys_raw = set(auth.get("upload_keys", []))
        if require and not upload_keys_raw:
            raise SecretError(
                "MIR_UPLOAD_KEYS env var or config/.secrets.toml auth.upload_keys required"
            )
        upload_keys = {UploadKey(k) for k in upload_keys_raw}

        # Resolve admin_keys
        admin_keys_raw: set[str] = set()
        if admin_keys_str:
            admin_keys_raw = set(
                k.strip() for k in admin_keys_str.split(",") if k.strip()
            )
        elif auth := secrets_data.get("auth", {}):
            admin_keys_raw = set(auth.get("admin_keys", []))
        # Admin keys are optional (not required even with require=True)
        admin_keys = {AdminKey(k) for k in admin_keys_raw}

        # Resolve S3 credentials
        if not s3_access:
            s3_access = secrets_data.get("s3", {}).get("access_key", "")
        if not s3_secret:
            s3_secret = secrets_data.get("s3", {}).get("secret_key", "")

        return SecretsConfig(
            private_key=private_key,
            upload_keys=upload_keys,
            admin_keys=admin_keys,
            s3_access_key=S3AccessKey(s3_access or ""),
            s3_secret_key=S3SecretKey(s3_secret or ""),
        )

    def _parse_topology(
        self,
        data: dict[str, Any],
        secrets: SecretsConfig,
    ) -> MeshTopology:
        """Parse and validate topology data."""
        # Meta section
        meta = data.get("meta", {})
        meta_name = meta.get("name", "unnamed")
        meta_desc = meta.get("description", "")
        meta_version = meta.get("version", "1.0")

        # S3 section
        s3_data = data.get("s3", {})
        if not s3_data.get("host"):
            raise ConfigError("s3.host is required in topology config")
        s3_config = S3Config(
            host=s3_data["host"],
            access_key=secrets.s3_access_key,
            secret_key=secrets.s3_secret_key,
        )

        # Services section
        services_data = data.get("services", {})
        services = ServicesConfig(
            content_resolution_api=services_data.get("content_resolution_api", ""),
            thumbnail_endpoint=services_data.get("thumbnail_endpoint", ""),
        )

        # Replication section
        repl_data = data.get("replication", {})
        replication = ReplicationConfig(
            enabled=repl_data.get("enabled", True),
            hot_threshold=repl_data.get("hot_threshold", 10.0),
            replication_factor=repl_data.get("replication_factor", 2),
            sync_interval_seconds=repl_data.get("sync_interval_seconds", 60.0),
            decay_half_life_seconds=repl_data.get("decay_half_life_seconds", 300.0),
            max_tracked_items=repl_data.get("max_tracked_items", 10_000),
            adaptive_percentile=repl_data.get("adaptive_percentile", 0.99),
        )

        # Levels
        levels_data = data.get("levels", [])
        if not levels_data:
            raise ConfigError("At least one level is required in topology")

        levels = []
        for level_idx, level_data in enumerate(levels_data):
            servers = []
            for server_data in level_data.get("servers", []):
                server = self._parse_server(server_data, s3_config.host, level_idx)
                servers.append(server)

            if not servers:
                raise ConfigError(f"Level {level_idx} has no servers")

            levels.append(Level(servers=servers))

        return MeshTopology(
            meta_name=meta_name,
            meta_description=meta_desc,
            meta_version=meta_version,
            levels=levels,
            s3=s3_config,
            services=services,
            replication=replication,
            secrets=secrets,
        )

    def _parse_server(
        self,
        data: dict[str, Any],
        s3_host: str,
        level_idx: int,
    ) -> ServerTarget:
        """Parse a single server definition."""
        name = data.get("name")
        if not name:
            raise ConfigError(f"Server name is required (level {level_idx})")

        # Redirect target
        redirect_target = None
        if rt := data.get("redirect_target"):
            redirect_target = RedirectTarget(host=rt["host"], port=rt["port"])

        # Public resources
        public: list[PublicResourceUnix | PublicResourceNet] = []
        for pub in data.get("public", []):
            pub_type = pub.get("type")
            if pub_type == "unix":
                public.append(
                    PublicResourceUnix(
                        path=pub["path"],
                        workers=pub.get("workers", "cpus"),
                    )
                )
            elif pub_type == "net":
                public.append(
                    PublicResourceNet(
                        host=pub["host"],
                        port=pub["port"],
                    )
                )
            else:
                raise ConfigError(
                    f"Server '{name}': unknown public resource type: {pub_type}"
                )

        # Private resources
        private: list[PrivateResource] = []
        for priv in data.get("private", []):
            private.append(PrivateResource(host=priv["host"], port=priv["port"]))

        # S3 origin
        is_s3_origin = data.get("is_s3_origin", False)
        s3 = s3_host if is_s3_origin else None

        # Cache directory
        cache_dir = Path(data["cache_dir"]) if data.get("cache_dir") else None

        return ServerTarget(
            name=name,
            redirect_target=redirect_target,
            public=public,
            private=private,
            s3=s3,
            cache_dir=cache_dir,
            is_s3_origin=is_s3_origin,
        )


# =============================================================================
# Module-level Singleton
# =============================================================================

_config: MeshTopology | None = None
_config_loader: ConfigLoader | None = None


def get_config(reload: bool = False, require_secrets: bool = True) -> MeshTopology:
    """Get the loaded configuration singleton.

    Args:
        reload: Force reload from disk if True.
        require_secrets: If True, raise SecretError when secrets missing.

    Returns:
        Current MeshTopology instance.
    """
    global _config, _config_loader
    if _config is None or reload:
        _config_loader = ConfigLoader()
        _config = _config_loader.load(require_secrets=require_secrets)
    return _config


def get_loader() -> ConfigLoader:
    """Get the config loader instance."""
    global _config_loader
    if _config_loader is None:
        _config_loader = ConfigLoader()
    return _config_loader
