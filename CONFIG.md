# MIR Configuration Reference

Complete reference for configuring Mesh Image Router (MIR) using TOML-based configuration files.

## Overview

MIR uses a layered configuration system:

1. **Topology files** (`config/topology.{env}.toml`) - Define mesh structure
2. **Secrets files** (`config/.secrets.toml`) - Store sensitive credentials
3. **Environment variables** - Override any configuration at runtime

## Directory Structure

```
config/
├── topology.dev.toml       # Development environment
├── topology.staging.toml   # Staging environment
├── topology.prod.toml      # Production environment
├── .secrets.toml           # Local secrets (gitignored)
└── .secrets.toml.example   # Template for secrets
```

## Topology File Format

### Complete Example

```toml
# config/topology.prod.toml

[meta]
name = "production"
description = "Production CDN mesh for example.com"
version = "1.0"

[s3]
host = "my-bucket.s3.us-west-000.backblazeb2.com"

[services]
# internal service: web path to content addressed hash resolver endpoint
content_resolution_api = "http://api.internal:9999/papi/pt"

# internal service: pyjobby thumbnail job creator web endpoint
thumbnail_endpoint = "http://thumbs.internal:6661/job.image.thumbnails.Thumbnails"

# =============================================================================
# Level 0: Edge Cache Nodes (closest to users)
# =============================================================================
# These nodes receive client requests and form a peer mesh.
# Content is distributed across peers using consistent hashing.

[[levels]]

  [[levels.servers]]
  name = "edge-us-east-1"
  cache_dir = "/var/cache/mir/edge-us-east-1"

    # Where clients are redirected for this server's content
    [levels.servers.redirect_target]
    host = "edge1.cdn.example.com"
    port = 443

    # Unix socket for local nginx proxy (high performance)
    [[levels.servers.public]]
    type = "unix"
    path = "/run/mir/edge1.sock"
    workers = "cpus"  # One worker per CPU core

    # Direct HTTP access (for health checks, debugging)
    [[levels.servers.public]]
    type = "net"
    host = "0.0.0.0"
    port = 8080

    # Private control channel for peer communication
    [[levels.servers.private]]
    host = "edge1.internal.example.com"
    port = 5556

  [[levels.servers]]
  name = "edge-us-west-1"
  cache_dir = "/var/cache/mir/edge-us-west-1"

    [levels.servers.redirect_target]
    host = "edge2.cdn.example.com"
    port = 443

    [[levels.servers.public]]
    type = "unix"
    path = "/run/mir/edge2.sock"
    workers = "cpus"

    [[levels.servers.public]]
    type = "net"
    host = "0.0.0.0"
    port = 8081

    [[levels.servers.private]]
    host = "edge2.internal.example.com"
    port = 5557

  [[levels.servers]]
  name = "edge-eu-west-1"
  cache_dir = "/var/cache/mir/edge-eu-west-1"

    [levels.servers.redirect_target]
    host = "edge3.cdn.example.com"
    port = 443

    [[levels.servers.public]]
    type = "net"
    host = "0.0.0.0"
    port = 8082

    [[levels.servers.private]]
    host = "edge3.internal.example.com"
    port = 5558

# =============================================================================
# Level 1: Regional Cache
# =============================================================================
# Aggregates cache misses from edge nodes in a region.
# No public interface - only accessed by edge nodes.

[[levels]]

  [[levels.servers]]
  name = "regional-us"
  cache_dir = "/var/cache/mir/regional-us"

    [[levels.servers.private]]
    host = "regional-us.internal.example.com"
    port = 6666

  [[levels.servers]]
  name = "regional-eu"
  cache_dir = "/var/cache/mir/regional-eu"

    [[levels.servers.private]]
    host = "regional-eu.internal.example.com"
    port = 6667

# =============================================================================
# Level 2: Origin (S3-compatible storage)
# =============================================================================
# The ultimate source of truth. Uses the S3 host defined in [s3] section.

[[levels]]

  [[levels.servers]]
  name = "origin"
  is_s3_origin = true
```

### Section Reference

#### `[meta]` - Topology Metadata

| Field         | Type   | Required | Description                         |
| ------------- | ------ | -------- | ----------------------------------- |
| `name`        | string | Yes      | Unique name for this topology       |
| `description` | string | No       | Human-readable description          |
| `version`     | string | No       | Version identifier (default: "1.0") |

#### `[s3]` - Origin Storage

| Field  | Type   | Required | Description                     |
| ------ | ------ | -------- | ------------------------------- |
| `host` | string | Yes      | S3-compatible endpoint hostname |

Note: S3 credentials are stored in secrets, not here.

#### `[services]` - External Services

| Field                    | Type   | Required | Description                            |
| ------------------------ | ------ | -------- | -------------------------------------- |
| `content_resolution_api` | string | No       | API for web ID → content ID resolution |
| `thumbnail_endpoint`     | string | No       | Service for on-demand image resizing   |

#### `[[levels]]` - Cache Hierarchy Tiers

Levels are defined as an array. Level 0 is closest to users, higher levels are closer to origin.

#### `[[levels.servers]]` - Server Definitions

| Field          | Type    | Required | Description                             |
| -------------- | ------- | -------- | --------------------------------------- |
| `name`         | string  | Yes      | Unique server identifier                |
| `cache_dir`    | string  | No       | Local filesystem path for cache storage |
| `is_s3_origin` | boolean | No       | True if this is an S3 origin server     |

#### `[levels.servers.redirect_target]` - Client Redirect

| Field  | Type    | Required | Description                    |
| ------ | ------- | -------- | ------------------------------ |
| `host` | string  | Yes      | Public hostname for redirects  |
| `port` | integer | Yes      | Port (typically 443 for HTTPS) |

#### `[[levels.servers.public]]` - Public Interfaces

Unix socket interface:

| Field     | Type       | Required | Description                                    |
| --------- | ---------- | -------- | ---------------------------------------------- |
| `type`    | string     | Yes      | Must be `"unix"`                               |
| `path`    | string     | Yes      | Socket file path                               |
| `workers` | string/int | No       | `"cpus"` or specific count (default: `"cpus"`) |

Network interface:

| Field  | Type    | Required | Description                      |
| ------ | ------- | -------- | -------------------------------- |
| `type` | string  | Yes      | Must be `"net"`                  |
| `host` | string  | Yes      | Bind address (e.g., `"0.0.0.0"`) |
| `port` | integer | Yes      | Listen port (1-65535)            |

#### `[[levels.servers.private]]` - Peer Control Channel

| Field  | Type    | Required | Description            |
| ------ | ------- | -------- | ---------------------- |
| `host` | string  | Yes      | Internal hostname/IP   |
| `port` | integer | Yes      | Control port (1-65535) |

## Secrets File Format

### Example

```toml
# config/.secrets.toml
# DO NOT COMMIT THIS FILE

[auth]
# Base64-encoded bytes for peer-to-peer authentication
private_key = "..."

# Upload API keys (array supports key rotation)
upload_keys = [
    "production-upload-key-2024",
    "production-upload-key-2023",  # Old key, remove after rotation
]

[s3]
access_key = "00..."
secret_key = "K0..."
```

### Generating Keys

```bash
# Generate a new private key (base64)
python3 -c "import secrets, base64; print(base64.b64encode(secrets.token_bytes(128)).decode())"

# Generate an upload key
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

## Environment Variables

Environment variables override secrets file values:

| Variable            | Description                   | Example                  |
| ------------------- | ----------------------------- | ------------------------ |
| `MIR_ENV`           | Select topology file          | `dev`, `staging`, `prod` |
| `MIR_CONFIG_PATH`   | Override config directory     | `/etc/mir/config`        |
| `MIR_PRIVATE_KEY`   | Peer auth key (base64)        | `V3lhYnRl...`            |
| `MIR_UPLOAD_KEYS`   | Upload keys (comma-separated) | `key1,key2,key3`         |
| `MIR_S3_ACCESS_KEY` | S3 access key                 | `AKIA...`                |
| `MIR_S3_SECRET_KEY` | S3 secret key                 | `wJalr...`               |

### Production Deployment Example

```bash
# Using environment variables (recommended for containers)
export MIR_ENV=prod
export MIR_PRIVATE_KEY="$(cat /run/secrets/mir-private-key)"
export MIR_UPLOAD_KEYS="$(cat /run/secrets/mir-upload-keys)"
export MIR_S3_ACCESS_KEY="$(cat /run/secrets/s3-access-key)"
export MIR_S3_SECRET_KEY="$(cat /run/secrets/s3-secret-key)"

poetry run mir edge-us-east-1
```

## Common Topologies

### Single Node Development

```toml
[meta]
name = "single-node-dev"

[s3]
host = "localhost:9000"  # MinIO

[[levels]]
  [[levels.servers]]
  name = "dev"
  cache_dir = "/tmp/mir-cache"
    [[levels.servers.public]]
    type = "net"
    host = "127.0.0.1"
    port = 8080

[[levels]]
  [[levels.servers]]
  name = "origin"
  is_s3_origin = true
```

### Two-Tier (Edge + Origin)

```toml
[meta]
name = "two-tier"

[s3]
host = "bucket.s3.amazonaws.com"

[[levels]]
  [[levels.servers]]
  name = "edge-1"
  cache_dir = "/var/cache/edge1"
    [[levels.servers.public]]
    type = "net"
    host = "0.0.0.0"
    port = 8080
    [[levels.servers.private]]
    host = "edge1.internal"
    port = 5556

  [[levels.servers]]
  name = "edge-2"
  cache_dir = "/var/cache/edge2"
    [[levels.servers.public]]
    type = "net"
    host = "0.0.0.0"
    port = 8081
    [[levels.servers.private]]
    host = "edge2.internal"
    port = 5557

[[levels]]
  [[levels.servers]]
  name = "origin"
  is_s3_origin = true
```

### Full Production (3-Tier)

See the complete example at the top of this document.

## Validation Rules

The configuration loader enforces:

1. **Required fields**: `meta.name`, `s3.host`, at least one level
2. **Port range**: All ports must be 1-65535
3. **Unique names**: Server names must be unique within each level
4. **Non-empty**: Host and path fields cannot be empty
5. **Secrets**: All required secrets must be provided (env or file)

### Error Messages

```
ConfigError: s3.host is required in topology config
ConfigError: Server 'edge-1' in level 0: port 70000 must be 1-65535
ConfigError: Duplicate server name 'edge-1' in level
SecretError: MIR_PRIVATE_KEY env var or config/.secrets.toml auth.private_key required
```

## Programmatic Access

```python
from mir.config_loader import get_config, ConfigLoader

# Using singleton (caches config)
cfg = get_config()
print(cfg.meta_name)
print(cfg.s3.host)
print(cfg.levels[0][0].name)

# Load specific environment
loader = ConfigLoader()
prod_cfg = loader.load(env="prod")

# Custom config directory
loader = ConfigLoader(config_dir="/etc/mir/config")
cfg = loader.load()

# Access secrets
print(cfg.secrets.private_key)  # bytes
print(cfg.secrets.upload_keys)  # set[str]

# Find a server
result = cfg.find_server("edge-us-east-1")
if result:
    level_idx, server_idx, server = result
    print(f"Found at level {level_idx}, position {server_idx}")

# Backwards compatibility
from mir import config
print(config.PRIVATE_KEY)      # bytes
print(config.UPLOAD_KEYS)      # set[str]
print(config.S3_ARGS)          # dict
print(config.SITE_DEV)         # list[Level]
```
