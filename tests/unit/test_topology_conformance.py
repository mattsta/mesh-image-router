"""Comprehensive topology conformance and correctness tests.

These tests verify that:
1. Topology extraction from TOML matches expected structure
2. Round-trip serialization preserves all data
3. All edge cases are handled correctly
4. Topology traversal and lookup operations work correctly
5. Multi-level hierarchies are properly represented
"""

import base64
import copy
from pathlib import Path

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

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
)

# =============================================================================
# Fixtures
# =============================================================================


@pytest.fixture
def minimal_topology_toml():
    """Minimal valid topology TOML."""
    return """
[meta]
name = "minimal"
version = "1.0"

[s3]
host = "s3.example.com"

[[levels]]
  [[levels.servers]]
  name = "origin"
  is_s3_origin = true
"""


@pytest.fixture
def full_topology_toml():
    """Complete topology with all features."""
    return """
[meta]
name = "full-test"
description = "Complete test topology"
version = "2.0"

[s3]
host = "storage.example.com"

[services]
content_resolution_api = "http://api.example.com/resolve"
thumbnail_endpoint = "http://thumbs.example.com/generate"

# Level 0: Edge nodes (2 peers)
[[levels]]

  [[levels.servers]]
  name = "edge-us-east-1"
  cache_dir = "/var/cache/mir/edge1"

    [levels.servers.redirect_target]
    host = "edge1.cdn.example.com"
    port = 443

    [[levels.servers.public]]
    type = "unix"
    path = "/run/mir/edge1.sock"
    workers = "cpus"

    [[levels.servers.public]]
    type = "net"
    host = "0.0.0.0"
    port = 8080

    [[levels.servers.private]]
    host = "edge1.internal.example.com"
    port = 5556

  [[levels.servers]]
  name = "edge-us-west-1"
  cache_dir = "/var/cache/mir/edge2"

    [levels.servers.redirect_target]
    host = "edge2.cdn.example.com"
    port = 443

    [[levels.servers.public]]
    type = "net"
    host = "0.0.0.0"
    port = 8081

    [[levels.servers.private]]
    host = "edge2.internal.example.com"
    port = 5557

# Level 1: Regional cache
[[levels]]

  [[levels.servers]]
  name = "regional-us"
  cache_dir = "/var/cache/mir/regional"

    [[levels.servers.private]]
    host = "regional.internal.example.com"
    port = 6666

# Level 2: Origin
[[levels]]

  [[levels.servers]]
  name = "origin"
  is_s3_origin = true
"""


@pytest.fixture
def secrets_toml():
    """Standard secrets TOML."""
    pk = base64.b64encode(b"test-private-key-bytes").decode()
    return f"""
[auth]
private_key = "{pk}"
upload_keys = ["upload-key-1", "upload-key-2", "upload-key-3"]

[s3]
access_key = "AKIAIOSFODNN7EXAMPLE"
secret_key = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
"""


@pytest.fixture
def config_dir_with_files(tmp_path, full_topology_toml, secrets_toml):
    """Create a config directory with topology and secrets."""
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "topology.test.toml").write_text(full_topology_toml)
    (config_dir / ".secrets.toml").write_text(secrets_toml)
    return config_dir


# =============================================================================
# Topology Structure Conformance Tests
# =============================================================================


class TestTopologyStructureConformance:
    """Verify topology structure matches expected format."""

    def test_level_count_matches(self, config_dir_with_files):
        """Number of levels matches TOML definition."""
        loader = ConfigLoader(config_dir=config_dir_with_files)
        config = loader.load(env="test")

        assert len(config.levels) == 3

    def test_server_count_per_level(self, config_dir_with_files):
        """Server count per level matches TOML."""
        loader = ConfigLoader(config_dir=config_dir_with_files)
        config = loader.load(env="test")

        assert len(config.levels[0]) == 2  # Edge level has 2 peers
        assert len(config.levels[1]) == 1  # Regional has 1
        assert len(config.levels[2]) == 1  # Origin has 1

    def test_server_names_preserved(self, config_dir_with_files):
        """Server names are preserved exactly."""
        loader = ConfigLoader(config_dir=config_dir_with_files)
        config = loader.load(env="test")

        level0_names = [s.name for s in config.levels[0]]
        assert level0_names == ["edge-us-east-1", "edge-us-west-1"]

        assert config.levels[1][0].name == "regional-us"
        assert config.levels[2][0].name == "origin"

    def test_public_resources_preserved(self, config_dir_with_files):
        """Public resources are correctly typed and preserved."""
        loader = ConfigLoader(config_dir=config_dir_with_files)
        config = loader.load(env="test")

        edge1 = config.levels[0][0]
        assert len(edge1.public) == 2

        # First is Unix socket
        assert isinstance(edge1.public[0], PublicResourceUnix)
        assert edge1.public[0].path == "/run/mir/edge1.sock"
        assert edge1.public[0].workers == "cpus"

        # Second is network
        assert isinstance(edge1.public[1], PublicResourceNet)
        assert edge1.public[1].host == "0.0.0.0"
        assert edge1.public[1].port == 8080

    def test_private_resources_preserved(self, config_dir_with_files):
        """Private resources are correctly preserved."""
        loader = ConfigLoader(config_dir=config_dir_with_files)
        config = loader.load(env="test")

        edge1 = config.levels[0][0]
        assert len(edge1.private) == 1
        assert isinstance(edge1.private[0], PrivateResource)
        assert edge1.private[0].host == "edge1.internal.example.com"
        assert edge1.private[0].port == 5556

    def test_redirect_target_preserved(self, config_dir_with_files):
        """Redirect targets are correctly preserved."""
        loader = ConfigLoader(config_dir=config_dir_with_files)
        config = loader.load(env="test")

        edge1 = config.levels[0][0]
        assert edge1.redirect_target is not None
        assert edge1.redirect_target.host == "edge1.cdn.example.com"
        assert edge1.redirect_target.port == 443

    def test_cache_dir_preserved(self, config_dir_with_files):
        """Cache directories are preserved as Path objects."""
        loader = ConfigLoader(config_dir=config_dir_with_files)
        config = loader.load(env="test")

        edge1 = config.levels[0][0]
        assert edge1.cache_dir == Path("/var/cache/mir/edge1")
        assert isinstance(edge1.cache_dir, Path)

    def test_s3_origin_flag(self, config_dir_with_files):
        """S3 origin servers are correctly identified."""
        loader = ConfigLoader(config_dir=config_dir_with_files)
        config = loader.load(env="test")

        # Non-origin servers
        assert not config.levels[0][0].is_s3_origin
        assert config.levels[0][0].s3 is None

        # Origin server
        origin = config.levels[2][0]
        assert origin.is_s3_origin
        assert origin.s3 == "storage.example.com"

    def test_meta_fields_preserved(self, config_dir_with_files):
        """Meta fields are correctly preserved."""
        loader = ConfigLoader(config_dir=config_dir_with_files)
        config = loader.load(env="test")

        assert config.meta_name == "full-test"
        assert config.meta_description == "Complete test topology"
        assert config.meta_version == "2.0"

    def test_services_preserved(self, config_dir_with_files):
        """Service endpoints are correctly preserved."""
        loader = ConfigLoader(config_dir=config_dir_with_files)
        config = loader.load(env="test")

        assert (
            config.services.content_resolution_api == "http://api.example.com/resolve"
        )
        assert (
            config.services.thumbnail_endpoint == "http://thumbs.example.com/generate"
        )

    def test_secrets_preserved(self, config_dir_with_files):
        """Secrets are correctly loaded."""
        loader = ConfigLoader(config_dir=config_dir_with_files)
        config = loader.load(env="test")

        assert config.secrets.private_key == b"test-private-key-bytes"
        assert config.secrets.upload_keys == {
            "upload-key-1",
            "upload-key-2",
            "upload-key-3",
        }
        assert config.secrets.s3_access_key == "AKIAIOSFODNN7EXAMPLE"
        assert (
            config.secrets.s3_secret_key == "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
        )


# =============================================================================
# Topology Lookup and Traversal Tests
# =============================================================================


class TestTopologyLookup:
    """Test topology lookup and traversal operations."""

    def test_find_server_by_name(self, config_dir_with_files):
        """find_server returns correct indices and server."""
        loader = ConfigLoader(config_dir=config_dir_with_files)
        config = loader.load(env="test")

        result = config.find_server("edge-us-west-1")
        assert result is not None
        level_idx, server_idx, server = result
        assert level_idx == 0
        assert server_idx == 1
        assert server.name == "edge-us-west-1"

    def test_find_server_in_different_levels(self, config_dir_with_files):
        """find_server works across all levels."""
        loader = ConfigLoader(config_dir=config_dir_with_files)
        config = loader.load(env="test")

        # Level 0
        result = config.find_server("edge-us-east-1")
        assert result[0] == 0

        # Level 1
        result = config.find_server("regional-us")
        assert result[0] == 1

        # Level 2
        result = config.find_server("origin")
        assert result[0] == 2

    def test_find_server_not_found(self, config_dir_with_files):
        """find_server returns None for non-existent server."""
        loader = ConfigLoader(config_dir=config_dir_with_files)
        config = loader.load(env="test")

        assert config.find_server("nonexistent") is None

    def test_level_indexing_by_int(self, config_dir_with_files):
        """Level supports integer indexing."""
        loader = ConfigLoader(config_dir=config_dir_with_files)
        config = loader.load(env="test")

        level = config.levels[0]
        assert level[0].name == "edge-us-east-1"
        assert level[1].name == "edge-us-west-1"

    def test_level_indexing_by_name(self, config_dir_with_files):
        """Level supports string indexing via target dict."""
        loader = ConfigLoader(config_dir=config_dir_with_files)
        config = loader.load(env="test")

        level = config.levels[0]
        assert level["edge-us-east-1"].name == "edge-us-east-1"
        assert level.target["edge-us-west-1"].name == "edge-us-west-1"

    def test_level_iteration(self, config_dir_with_files):
        """Level supports iteration."""
        loader = ConfigLoader(config_dir=config_dir_with_files)
        config = loader.load(env="test")

        level = config.levels[0]
        names = [server.name for server in level]
        assert names == ["edge-us-east-1", "edge-us-west-1"]

    def test_level_len(self, config_dir_with_files):
        """Level supports len()."""
        loader = ConfigLoader(config_dir=config_dir_with_files)
        config = loader.load(env="test")

        assert len(config.levels[0]) == 2
        assert len(config.levels[1]) == 1


# =============================================================================
# Edge Cases and Boundary Tests
# =============================================================================


class TestTopologyEdgeCases:
    """Test edge cases in topology handling."""

    def test_single_level_topology(self, tmp_path):
        """Topology with single level (origin only)."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()

        toml = """
[meta]
name = "single-level"

[s3]
host = "s3.example.com"

[[levels]]
  [[levels.servers]]
  name = "origin"
  is_s3_origin = true
"""
        (config_dir / "topology.dev.toml").write_text(toml)

        loader = ConfigLoader(config_dir=config_dir)
        config = loader.load(env="dev", require_secrets=False)

        assert len(config.levels) == 1
        assert config.levels[0][0].name == "origin"

    def test_many_servers_per_level(self, tmp_path):
        """Level with many peer servers."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()

        servers = "\n".join(
            [
                f"""
  [[levels.servers]]
  name = "server-{i}"
    [[levels.servers.private]]
    host = "server{i}.internal"
    port = {5000 + i}
"""
                for i in range(20)
            ]
        )

        toml = f"""
[meta]
name = "many-servers"

[s3]
host = "s3.example.com"

[[levels]]
{servers}

[[levels]]
  [[levels.servers]]
  name = "origin"
  is_s3_origin = true
"""
        (config_dir / "topology.dev.toml").write_text(toml)

        loader = ConfigLoader(config_dir=config_dir)
        config = loader.load(env="dev", require_secrets=False)

        assert len(config.levels[0]) == 20
        assert all(s.name == f"server-{i}" for i, s in enumerate(config.levels[0]))

    def test_deep_hierarchy(self, tmp_path):
        """Topology with many levels (deep hierarchy)."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()

        levels = "\n".join(
            [
                f"""
[[levels]]
  [[levels.servers]]
  name = "tier-{i}"
  cache_dir = "/tmp/tier{i}"
    [[levels.servers.private]]
    host = "tier{i}.internal"
    port = {6000 + i}
"""
                for i in range(10)
            ]
        )

        toml = f"""
[meta]
name = "deep-hierarchy"

[s3]
host = "s3.example.com"

{levels}

[[levels]]
  [[levels.servers]]
  name = "origin"
  is_s3_origin = true
"""
        (config_dir / "topology.dev.toml").write_text(toml)

        loader = ConfigLoader(config_dir=config_dir)
        config = loader.load(env="dev", require_secrets=False)

        assert len(config.levels) == 11
        for i in range(10):
            assert config.levels[i][0].name == f"tier-{i}"

    def test_server_with_no_public_resources(self, tmp_path):
        """Server with only private resources (mid-tier cache)."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()

        toml = """
[meta]
name = "no-public"

[s3]
host = "s3.example.com"

[[levels]]
  [[levels.servers]]
  name = "internal-cache"
  cache_dir = "/tmp/cache"
    [[levels.servers.private]]
    host = "internal.local"
    port = 5556

[[levels]]
  [[levels.servers]]
  name = "origin"
  is_s3_origin = true
"""
        (config_dir / "topology.dev.toml").write_text(toml)

        loader = ConfigLoader(config_dir=config_dir)
        config = loader.load(env="dev", require_secrets=False)

        server = config.levels[0][0]
        assert server.public == []
        assert len(server.private) == 1

    def test_server_with_no_private_resources(self, tmp_path):
        """Server with only public resources."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()

        toml = """
[meta]
name = "no-private"

[s3]
host = "s3.example.com"

[[levels]]
  [[levels.servers]]
  name = "public-only"
    [[levels.servers.public]]
    type = "net"
    host = "0.0.0.0"
    port = 8080

[[levels]]
  [[levels.servers]]
  name = "origin"
  is_s3_origin = true
"""
        (config_dir / "topology.dev.toml").write_text(toml)

        loader = ConfigLoader(config_dir=config_dir)
        config = loader.load(env="dev", require_secrets=False)

        server = config.levels[0][0]
        assert len(server.public) == 1
        assert server.private == []

    def test_multiple_public_resources_same_type(self, tmp_path):
        """Server with multiple public resources of same type."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()

        toml = """
[meta]
name = "multi-public"

[s3]
host = "s3.example.com"

[[levels]]
  [[levels.servers]]
  name = "multi-port"
    [[levels.servers.public]]
    type = "net"
    host = "0.0.0.0"
    port = 8080
    [[levels.servers.public]]
    type = "net"
    host = "0.0.0.0"
    port = 8081
    [[levels.servers.public]]
    type = "net"
    host = "0.0.0.0"
    port = 8082

[[levels]]
  [[levels.servers]]
  name = "origin"
  is_s3_origin = true
"""
        (config_dir / "topology.dev.toml").write_text(toml)

        loader = ConfigLoader(config_dir=config_dir)
        config = loader.load(env="dev", require_secrets=False)

        server = config.levels[0][0]
        assert len(server.public) == 3
        ports = [p.port for p in server.public]
        assert ports == [8080, 8081, 8082]

    def test_special_characters_in_names(self, tmp_path):
        """Server names with special characters."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()

        toml = """
[meta]
name = "special-chars"

[s3]
host = "s3.example.com"

[[levels]]
  [[levels.servers]]
  name = "server_with-dashes.and"
    [[levels.servers.private]]
    host = "localhost"
    port = 5556

[[levels]]
  [[levels.servers]]
  name = "origin"
  is_s3_origin = true
"""
        (config_dir / "topology.dev.toml").write_text(toml)

        loader = ConfigLoader(config_dir=config_dir)
        config = loader.load(env="dev", require_secrets=False)

        assert config.levels[0][0].name == "server_with-dashes.and"

    def test_unicode_in_description(self, tmp_path):
        """Unicode characters in meta description."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()

        toml = """
[meta]
name = "unicode-test"
description = "Test with émojis 🚀 and ünïcödé"

[s3]
host = "s3.example.com"

[[levels]]
  [[levels.servers]]
  name = "origin"
  is_s3_origin = true
"""
        (config_dir / "topology.dev.toml").write_text(toml)

        loader = ConfigLoader(config_dir=config_dir)
        config = loader.load(env="dev", require_secrets=False)

        assert "émojis" in config.meta_description
        assert "🚀" in config.meta_description

    def test_port_boundary_values(self, tmp_path):
        """Test port boundary values (1, 65535)."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()

        toml = """
[meta]
name = "port-boundaries"

[s3]
host = "s3.example.com"

[[levels]]
  [[levels.servers]]
  name = "boundary-ports"
    [[levels.servers.public]]
    type = "net"
    host = "0.0.0.0"
    port = 1
    [[levels.servers.private]]
    host = "localhost"
    port = 65535

[[levels]]
  [[levels.servers]]
  name = "origin"
  is_s3_origin = true
"""
        (config_dir / "topology.dev.toml").write_text(toml)

        loader = ConfigLoader(config_dir=config_dir)
        config = loader.load(env="dev", require_secrets=False)

        server = config.levels[0][0]
        assert server.public[0].port == 1
        assert server.private[0].port == 65535


# =============================================================================
# Error Handling Tests
# =============================================================================


class TestTopologyErrors:
    """Test error handling in topology parsing."""

    def test_missing_server_name(self, tmp_path):
        """Missing server name raises ConfigError."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()

        toml = """
[meta]
name = "invalid"

[s3]
host = "s3.example.com"

[[levels]]
  [[levels.servers]]
  # name is missing
  cache_dir = "/tmp/cache"
"""
        (config_dir / "topology.dev.toml").write_text(toml)

        loader = ConfigLoader(config_dir=config_dir)
        with pytest.raises(ConfigError, match="name is required"):
            loader.load(env="dev", require_secrets=False)

    def test_duplicate_server_names_in_level(self, tmp_path):
        """Duplicate server names in same level raises ConfigError."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()

        toml = """
[meta]
name = "duplicate"

[s3]
host = "s3.example.com"

[[levels]]
  [[levels.servers]]
  name = "same-name"
  [[levels.servers]]
  name = "same-name"
"""
        (config_dir / "topology.dev.toml").write_text(toml)

        loader = ConfigLoader(config_dir=config_dir)
        with pytest.raises(ConfigError, match="Duplicate server name"):
            loader.load(env="dev", require_secrets=False)

    def test_invalid_port_zero(self, tmp_path):
        """Port 0 raises ConfigError."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()

        toml = """
[meta]
name = "invalid-port"

[s3]
host = "s3.example.com"

[[levels]]
  [[levels.servers]]
  name = "server"
    [[levels.servers.public]]
    type = "net"
    host = "0.0.0.0"
    port = 0
"""
        (config_dir / "topology.dev.toml").write_text(toml)

        loader = ConfigLoader(config_dir=config_dir)
        with pytest.raises(ConfigError, match="must be 1-65535"):
            loader.load(env="dev", require_secrets=False)

    def test_invalid_port_too_high(self, tmp_path):
        """Port > 65535 raises ConfigError."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()

        toml = """
[meta]
name = "invalid-port"

[s3]
host = "s3.example.com"

[[levels]]
  [[levels.servers]]
  name = "server"
    [[levels.servers.private]]
    host = "localhost"
    port = 70000
"""
        (config_dir / "topology.dev.toml").write_text(toml)

        loader = ConfigLoader(config_dir=config_dir)
        with pytest.raises(ConfigError, match="must be 1-65535"):
            loader.load(env="dev", require_secrets=False)

    def test_empty_host(self, tmp_path):
        """Empty host raises ConfigError."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()

        toml = """
[meta]
name = "empty-host"

[s3]
host = "s3.example.com"

[[levels]]
  [[levels.servers]]
  name = "server"
    [[levels.servers.private]]
    host = ""
    port = 5556
"""
        (config_dir / "topology.dev.toml").write_text(toml)

        loader = ConfigLoader(config_dir=config_dir)
        with pytest.raises(ConfigError, match="host cannot be empty"):
            loader.load(env="dev", require_secrets=False)

    def test_empty_unix_path(self, tmp_path):
        """Empty Unix socket path raises ConfigError."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()

        toml = """
[meta]
name = "empty-path"

[s3]
host = "s3.example.com"

[[levels]]
  [[levels.servers]]
  name = "server"
    [[levels.servers.public]]
    type = "unix"
    path = ""
"""
        (config_dir / "topology.dev.toml").write_text(toml)

        loader = ConfigLoader(config_dir=config_dir)
        with pytest.raises(ConfigError, match="path cannot be empty"):
            loader.load(env="dev", require_secrets=False)

    def test_missing_s3_host(self, tmp_path):
        """Missing s3.host raises ConfigError."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()

        toml = """
[meta]
name = "no-s3"

[[levels]]
  [[levels.servers]]
  name = "server"
"""
        (config_dir / "topology.dev.toml").write_text(toml)

        loader = ConfigLoader(config_dir=config_dir)
        with pytest.raises(ConfigError, match="s3.host is required"):
            loader.load(env="dev", require_secrets=False)

    def test_no_levels(self, tmp_path):
        """No levels raises ConfigError."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()

        toml = """
[meta]
name = "no-levels"

[s3]
host = "s3.example.com"
"""
        (config_dir / "topology.dev.toml").write_text(toml)

        loader = ConfigLoader(config_dir=config_dir)
        with pytest.raises(ConfigError, match="At least one level"):
            loader.load(env="dev", require_secrets=False)

    def test_empty_level(self, tmp_path):
        """Level with no servers raises ConfigError."""
        config_dir = tmp_path / "config"
        config_dir.mkdir()

        toml = """
[meta]
name = "empty-level"

[s3]
host = "s3.example.com"

[[levels]]
# No servers defined
"""
        (config_dir / "topology.dev.toml").write_text(toml)

        loader = ConfigLoader(config_dir=config_dir)
        with pytest.raises(ConfigError, match="Level 0 has no servers"):
            loader.load(env="dev", require_secrets=False)


# =============================================================================
# Hypothesis Property-Based Tests
# =============================================================================


class TestTopologyHypothesis:
    """Property-based tests for topology handling."""

    @given(
        name=st.text(
            min_size=1, max_size=50, alphabet="abcdefghijklmnopqrstuvwxyz0123456789-_"
        )
    )
    @settings(max_examples=50)
    def test_server_name_roundtrip(self, name):
        """Any valid server name is preserved through parsing."""
        assume(name and not name.startswith("-"))

        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            config_dir = Path(tmp) / "config"
            config_dir.mkdir(exist_ok=True)

            toml = f"""
[meta]
name = "test"

[s3]
host = "s3.example.com"

[[levels]]
  [[levels.servers]]
  name = "{name}"
"""
            (config_dir / "topology.dev.toml").write_text(toml)

            loader = ConfigLoader(config_dir=config_dir)
            config = loader.load(env="dev", require_secrets=False)

            assert config.levels[0][0].name == name

    @given(port=st.integers(min_value=1, max_value=65535))
    @settings(max_examples=50)
    def test_valid_port_accepted(self, port):
        """All valid port numbers are accepted."""
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            config_dir = Path(tmp) / "config"
            config_dir.mkdir(exist_ok=True)

            toml = f"""
[meta]
name = "test"

[s3]
host = "s3.example.com"

[[levels]]
  [[levels.servers]]
  name = "server"
    [[levels.servers.private]]
    host = "localhost"
    port = {port}
"""
            (config_dir / "topology.dev.toml").write_text(toml)

            loader = ConfigLoader(config_dir=config_dir)
            config = loader.load(env="dev", require_secrets=False)

            assert config.levels[0][0].private[0].port == port

    @given(
        num_levels=st.integers(min_value=1, max_value=10),
        servers_per_level=st.integers(min_value=1, max_value=10),
    )
    @settings(max_examples=20)
    def test_topology_dimensions(self, num_levels, servers_per_level):
        """Topology with arbitrary dimensions is parsed correctly."""
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            config_dir = Path(tmp) / "config"
            config_dir.mkdir(exist_ok=True)

            levels_toml = ""
            for lvl in range(num_levels):
                levels_toml += "\n[[levels]]\n"
                for srv in range(servers_per_level):
                    levels_toml += f"""
  [[levels.servers]]
  name = "l{lvl}-s{srv}"
    [[levels.servers.private]]
    host = "localhost"
    port = {5000 + lvl * 100 + srv}
"""

            # Add origin
            levels_toml += """
[[levels]]
  [[levels.servers]]
  name = "origin"
  is_s3_origin = true
"""

            toml = f"""
[meta]
name = "test"

[s3]
host = "s3.example.com"

{levels_toml}
"""
            (config_dir / "topology.dev.toml").write_text(toml)

            loader = ConfigLoader(config_dir=config_dir)
            config = loader.load(env="dev", require_secrets=False)

            # +1 for origin level
            assert len(config.levels) == num_levels + 1
            for lvl in range(num_levels):
                assert len(config.levels[lvl]) == servers_per_level


# =============================================================================
# Backwards Compatibility Tests
# =============================================================================


class TestBackwardsCompatibility:
    """Test backwards compatibility with old config.py interface."""

    def test_level_targets_property(self, config_dir_with_files):
        """Level.targets property returns servers list."""
        loader = ConfigLoader(config_dir=config_dir_with_files)
        config = loader.load(env="test")

        level = config.levels[0]
        assert level.targets is level.servers
        assert len(level.targets) == 2

    def test_level_target_dict_property(self, config_dir_with_files):
        """Level.target property returns name lookup dict."""
        loader = ConfigLoader(config_dir=config_dir_with_files)
        config = loader.load(env="test")

        level = config.levels[0]
        assert "edge-us-east-1" in level.target
        assert level.target["edge-us-east-1"].name == "edge-us-east-1"

    def test_server_redirect_target_alias(self, config_dir_with_files):
        """ServerTarget.redirectTarget is alias for redirect_target."""
        loader = ConfigLoader(config_dir=config_dir_with_files)
        config = loader.load(env="test")

        server = config.levels[0][0]
        assert server.redirectTarget is server.redirect_target
        assert server.redirectTarget.host == "edge1.cdn.example.com"

    def test_server_cache_dir_alias(self, config_dir_with_files):
        """ServerTarget.cacheDir is alias for cache_dir."""
        loader = ConfigLoader(config_dir=config_dir_with_files)
        config = loader.load(env="test")

        server = config.levels[0][0]
        assert server.cacheDir is server.cache_dir
        assert server.cacheDir == Path("/var/cache/mir/edge1")

    def test_get_s3_args_method(self, config_dir_with_files):
        """MeshTopology.get_s3_args() returns dict with old key names."""
        loader = ConfigLoader(config_dir=config_dir_with_files)
        config = loader.load(env="test")

        args = config.get_s3_args()
        assert args["accessKey"] == "AKIAIOSFODNN7EXAMPLE"
        assert args["secretKey"] == "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
        assert args["host"] == "storage.example.com"

    def test_s3_config_accesskey_alias(self, config_dir_with_files):
        """S3Config has accessKey/secretKey aliases."""
        loader = ConfigLoader(config_dir=config_dir_with_files)
        config = loader.load(env="test")

        assert config.s3.accessKey == config.s3.access_key
        assert config.s3.secretKey == config.s3.secret_key
