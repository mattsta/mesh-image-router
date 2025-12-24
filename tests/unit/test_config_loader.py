"""Tests for TOML-based config loader."""

import base64
import os
from pathlib import Path

import pytest

from mir.config_loader import (
    ConfigError,
    ConfigLoader,
    Level,
    MeshTopology,
    PrivateResource,
    PublicResourceNet,
    PublicResourceUnix,
    RedirectTarget,
    SecretError,
    ServerTarget,
    get_config,
)


class TestDataclassValidation:
    """Test dataclass validation rules."""

    def test_redirect_target_valid(self):
        """Valid RedirectTarget creates successfully."""
        rt = RedirectTarget(host="localhost", port=8080)
        assert rt.host == "localhost"
        assert rt.port == 8080

    def test_redirect_target_empty_host(self):
        """Empty host raises ConfigError."""
        with pytest.raises(ConfigError, match="host cannot be empty"):
            RedirectTarget(host="", port=8080)

    def test_redirect_target_invalid_port_low(self):
        """Port 0 raises ConfigError."""
        with pytest.raises(ConfigError, match="must be 1-65535"):
            RedirectTarget(host="localhost", port=0)

    def test_redirect_target_invalid_port_high(self):
        """Port > 65535 raises ConfigError."""
        with pytest.raises(ConfigError, match="must be 1-65535"):
            RedirectTarget(host="localhost", port=70000)

    def test_public_resource_unix_valid(self):
        """Valid PublicResourceUnix creates successfully."""
        pub = PublicResourceUnix(path="/tmp/socket")
        assert pub.path == "/tmp/socket"
        assert pub.workers == "cpus"

    def test_public_resource_unix_empty_path(self):
        """Empty path raises ConfigError."""
        with pytest.raises(ConfigError, match="path cannot be empty"):
            PublicResourceUnix(path="")

    def test_public_resource_net_valid(self):
        """Valid PublicResourceNet creates successfully."""
        pub = PublicResourceNet(host="0.0.0.0", port=3333)
        assert pub.host == "0.0.0.0"
        assert pub.port == 3333

    def test_private_resource_valid(self):
        """Valid PrivateResource creates successfully."""
        priv = PrivateResource(host="peer1.local", port=5556)
        assert priv.host == "peer1.local"
        assert priv.port == 5556

    def test_server_target_valid(self):
        """Valid ServerTarget creates successfully."""
        server = ServerTarget(name="test-server")
        assert server.name == "test-server"

    def test_server_target_empty_name(self):
        """Empty name raises ConfigError."""
        with pytest.raises(ConfigError, match="name cannot be empty"):
            ServerTarget(name="")

    def test_level_duplicate_names(self):
        """Duplicate server names in level raises ConfigError."""
        servers = [
            ServerTarget(name="server1"),
            ServerTarget(name="server1"),  # Duplicate
        ]
        with pytest.raises(ConfigError, match="Duplicate server name"):
            Level(servers=servers)

    def test_level_iteration(self):
        """Level supports iteration."""
        servers = [ServerTarget(name="a"), ServerTarget(name="b")]
        level = Level(servers=servers)

        names = [s.name for s in level]
        assert names == ["a", "b"]

    def test_level_indexing(self):
        """Level supports both int and str indexing."""
        servers = [ServerTarget(name="a"), ServerTarget(name="b")]
        level = Level(servers=servers)

        assert level[0].name == "a"
        assert level["b"].name == "b"

    def test_level_target_property(self):
        """Level.target provides dict lookup."""
        servers = [ServerTarget(name="server1")]
        level = Level(servers=servers)

        assert level.target["server1"].name == "server1"


class TestConfigLoader:
    """Test ConfigLoader functionality."""

    @pytest.fixture
    def temp_config_dir(self, tmp_path):
        """Create temporary config directory with valid files."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()

        # Create topology file
        topology = """
[meta]
name = "test"
version = "1.0"

[s3]
host = "test.s3.example.com"

[services]
content_resolution_api = "http://localhost:9999/api"
thumbnail_endpoint = "http://localhost:6661/thumb"

[[levels]]
  [[levels.servers]]
  name = "edge1"
  cache_dir = "/tmp/cache1"

    [levels.servers.redirect_target]
    host = "edge1.example.com"
    port = 443

    [[levels.servers.public]]
    type = "net"
    host = "0.0.0.0"
    port = 8080

    [[levels.servers.private]]
    host = "edge1.internal"
    port = 5556

[[levels]]
  [[levels.servers]]
  name = "origin"
  is_s3_origin = true
"""
        (config_dir / "topology.dev.toml").write_text(topology)

        # Create secrets file
        private_key_b64 = base64.b64encode(b"test-private-key").decode()
        secrets = f"""
[auth]
private_key = "{private_key_b64}"
upload_keys = ["key1", "key2"]

[s3]
access_key = "test-access"
secret_key = "test-secret"
"""
        (config_dir / ".secrets.toml").write_text(secrets)

        return config_dir

    def test_load_valid_config(self, temp_config_dir):
        """Load a valid configuration successfully."""
        loader = ConfigLoader(config_dir=temp_config_dir)
        config = loader.load(env="dev")

        assert config.meta_name == "test"
        assert config.s3.host == "test.s3.example.com"
        assert len(config.levels) == 2
        assert config.levels[0].servers[0].name == "edge1"

    def test_load_secrets(self, temp_config_dir):
        """Secrets are loaded correctly."""
        loader = ConfigLoader(config_dir=temp_config_dir)
        config = loader.load(env="dev")

        assert config.secrets.private_key == b"test-private-key"
        assert config.secrets.upload_keys == {"key1", "key2"}
        assert config.secrets.s3_access_key == "test-access"

    def test_missing_topology_file(self, tmp_path):
        """Missing topology file raises FileNotFoundError."""
        loader = ConfigLoader(config_dir=tmp_path)
        with pytest.raises(FileNotFoundError):
            loader.load(env="nonexistent")

    def test_missing_secrets_file(self, temp_config_dir):
        """Missing secrets with require_secrets=True raises SecretError."""
        # Remove secrets file
        (temp_config_dir / ".secrets.toml").unlink()

        loader = ConfigLoader(config_dir=temp_config_dir)
        with pytest.raises(SecretError, match="private_key required"):
            loader.load(env="dev", require_secrets=True)

    def test_missing_secrets_optional(self, temp_config_dir):
        """Missing secrets with require_secrets=False works."""
        # Remove secrets file
        (temp_config_dir / ".secrets.toml").unlink()

        loader = ConfigLoader(config_dir=temp_config_dir)
        config = loader.load(env="dev", require_secrets=False)

        assert config.secrets.private_key == b""
        assert config.secrets.upload_keys == set()

    def test_env_var_override(self, temp_config_dir, monkeypatch):
        """Environment variables override .secrets.toml."""
        # Set env vars
        override_key = base64.b64encode(b"env-override-key").decode()
        monkeypatch.setenv("MIR_PRIVATE_KEY", override_key)
        monkeypatch.setenv("MIR_UPLOAD_KEYS", "envkey1,envkey2,envkey3")
        monkeypatch.setenv("MIR_S3_ACCESS_KEY", "env-access")

        loader = ConfigLoader(config_dir=temp_config_dir)
        config = loader.load(env="dev")

        assert config.secrets.private_key == b"env-override-key"
        assert config.secrets.upload_keys == {"envkey1", "envkey2", "envkey3"}
        assert config.secrets.s3_access_key == "env-access"
        # Secret key should still come from file
        assert config.secrets.s3_secret_key == "test-secret"

    def test_mir_env_variable(self, temp_config_dir, monkeypatch):
        """MIR_ENV environment variable selects topology file."""
        monkeypatch.setenv("MIR_ENV", "dev")

        loader = ConfigLoader(config_dir=temp_config_dir)
        config = loader.load()  # No explicit env

        assert config.meta_name == "test"

    def test_missing_s3_host(self, tmp_path):
        """Missing s3.host raises ConfigError."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()

        topology = """
[meta]
name = "invalid"

[s3]
# missing host

[[levels]]
  [[levels.servers]]
  name = "server1"
"""
        (config_dir / "topology.dev.toml").write_text(topology)

        loader = ConfigLoader(config_dir=config_dir)
        with pytest.raises(ConfigError, match="s3.host is required"):
            loader.load(env="dev", require_secrets=False)

    def test_empty_levels(self, tmp_path):
        """Empty levels raises ConfigError."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()

        topology = """
[meta]
name = "invalid"

[s3]
host = "test.example.com"
"""
        (config_dir / "topology.dev.toml").write_text(topology)

        loader = ConfigLoader(config_dir=config_dir)
        with pytest.raises(ConfigError, match="At least one level"):
            loader.load(env="dev", require_secrets=False)


class TestServerTargetBackwardsCompat:
    """Test backwards compatibility aliases on ServerTarget."""

    def test_redirect_target_alias(self):
        """redirectTarget is alias for redirect_target."""
        rt = RedirectTarget(host="test", port=443)
        server = ServerTarget(name="test", redirect_target=rt)

        assert server.redirectTarget is server.redirect_target
        assert server.redirectTarget.host == "test"

    def test_cache_dir_alias(self):
        """cacheDir is alias for cache_dir."""
        server = ServerTarget(name="test", cache_dir=Path("/tmp/cache"))

        assert server.cacheDir is server.cache_dir
        assert server.cacheDir == Path("/tmp/cache")


class TestMeshTopology:
    """Test MeshTopology methods."""

    def test_find_server_exists(self):
        """find_server returns correct indices for existing server."""
        from mir.config_loader import ReplicationConfig

        servers_l0 = [ServerTarget(name="a"), ServerTarget(name="b")]
        servers_l1 = [ServerTarget(name="c")]
        topology = MeshTopology(
            meta_name="test",
            meta_description="",
            meta_version="1.0",
            levels=[Level(servers=servers_l0), Level(servers=servers_l1)],
            s3=None,
            services=None,
            replication=ReplicationConfig(),
            secrets=None,
        )

        result = topology.find_server("b")
        assert result == (0, 1, servers_l0[1])

        result = topology.find_server("c")
        assert result == (1, 0, servers_l1[0])

    def test_find_server_not_found(self):
        """find_server returns None for non-existent server."""
        from mir.config_loader import ReplicationConfig

        topology = MeshTopology(
            meta_name="test",
            meta_description="",
            meta_version="1.0",
            levels=[Level(servers=[ServerTarget(name="a")])],
            s3=None,
            services=None,
            replication=ReplicationConfig(),
            secrets=None,
        )

        assert topology.find_server("nonexistent") is None


class TestBackwardsCompatModule:
    """Test backwards compatibility via mir.config module."""

    @pytest.fixture
    def setup_config_env(self, monkeypatch):
        """Set up environment for config loading."""
        # Point to the actual config directory
        config_path = Path(__file__).parent.parent.parent / "config"
        monkeypatch.setenv("MIR_CONFIG_PATH", str(config_path))

    def test_import_level_class(self):
        """Can import Level from mir.config."""
        from mir import config

        assert config.Level is Level

    def test_import_server_target(self):
        """Can import ServerTarget from mir.config."""
        from mir import config

        assert config.ServerTarget is ServerTarget

    def test_site_dev_loads(self, setup_config_env):
        """config.SITE_DEV loads development topology."""
        # Clear any cached config
        import mir.config_loader
        from mir import config

        mir.config_loader._config = None

        site = config.SITE_DEV
        assert isinstance(site, list)
        assert len(site) > 0
        assert isinstance(site[0], Level)

    def test_private_key_loads(self, setup_config_env):
        """config.PRIVATE_KEY loads from secrets."""
        # Clear any cached config
        import mir.config_loader
        from mir import config

        mir.config_loader._config = None

        pk = config.PRIVATE_KEY
        assert isinstance(pk, bytes)
        assert len(pk) > 0

    def test_upload_keys_loads(self, setup_config_env):
        """config.UPLOAD_KEYS loads from secrets."""
        import mir.config_loader
        from mir import config

        mir.config_loader._config = None

        keys = config.UPLOAD_KEYS
        assert isinstance(keys, set)
        assert len(keys) > 0

    def test_s3_args_loads(self, setup_config_env):
        """config.S3_ARGS loads with correct keys."""
        import mir.config_loader
        from mir import config

        mir.config_loader._config = None

        args = config.S3_ARGS
        assert isinstance(args, dict)
        assert "accessKey" in args
        assert "secretKey" in args
        assert "host" in args


class TestPublicResourceTypes:
    """Test parsing of different public resource types."""

    def test_parse_unix_resource(self, tmp_path):
        """Unix socket resources are parsed correctly."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()

        topology = """
[meta]
name = "test"

[s3]
host = "test.example.com"

[[levels]]
  [[levels.servers]]
  name = "server1"

    [[levels.servers.public]]
    type = "unix"
    path = "/tmp/socket.sock"
    workers = "cpus"
"""
        (config_dir / "topology.dev.toml").write_text(topology)

        loader = ConfigLoader(config_dir=config_dir)
        config = loader.load(env="dev", require_secrets=False)

        pub = config.levels[0].servers[0].public[0]
        assert isinstance(pub, PublicResourceUnix)
        assert pub.path == "/tmp/socket.sock"
        assert pub.workers == "cpus"

    def test_parse_net_resource(self, tmp_path):
        """Network resources are parsed correctly."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()

        topology = """
[meta]
name = "test"

[s3]
host = "test.example.com"

[[levels]]
  [[levels.servers]]
  name = "server1"

    [[levels.servers.public]]
    type = "net"
    host = "0.0.0.0"
    port = 8080
"""
        (config_dir / "topology.dev.toml").write_text(topology)

        loader = ConfigLoader(config_dir=config_dir)
        config = loader.load(env="dev", require_secrets=False)

        pub = config.levels[0].servers[0].public[0]
        assert isinstance(pub, PublicResourceNet)
        assert pub.host == "0.0.0.0"
        assert pub.port == 8080

    def test_unknown_public_type(self, tmp_path):
        """Unknown public resource type raises ConfigError."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()

        topology = """
[meta]
name = "test"

[s3]
host = "test.example.com"

[[levels]]
  [[levels.servers]]
  name = "server1"

    [[levels.servers.public]]
    type = "unknown"
"""
        (config_dir / "topology.dev.toml").write_text(topology)

        loader = ConfigLoader(config_dir=config_dir)
        with pytest.raises(ConfigError, match="unknown public resource type"):
            loader.load(env="dev", require_secrets=False)
