# Mesh Image Router (MIR)

A content-addressed, hierarchical CDN for distributed image serving with consistent hash routing, multi-level caching, and on-demand image resizing.

## Overview

MIR is designed to serve image libraries at scale with the following features:

- **Content-addressed routing**: Files are routed based on content ID using consistent hashing
- **Hierarchical caching**: Multi-level cache topology (edge → mid-tier → origin)
- **Peer mesh networking**: Edge nodes communicate via a custom binary protocol
- **On-demand image resizing**: Automatic thumbnail generation from higher-quality sources
- **S3-compatible origin**: Backblaze B2 (or any S3-compatible) backend storage
- **TOML-based configuration**: Human-readable topology definitions with environment variable support
- **Hot content replication**: Automatic load balancing for viral content with adaptive thresholds
- **Production observability**: Prometheus metrics, graceful shutdown, admin API

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                        Clients                              │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────┐
│  Level 0: Edge Cache (Peer Mesh)                            │
│  ┌──────────────┐    ◄─────────────►    ┌──────────────┐    │
│  │   Node 00    │   Control Protocol    │   Node 01    │    │
│  │  (HTTP+TCP)  │                       │  (HTTP+TCP)  │    │
│  └──────────────┘                       └──────────────┘    │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────┐
│  Level 1-2: Mid-tier Cache                                  │
│  ┌──────────────┐         ┌──────────────┐                  │
│  │   Node 10    │         │   Node 20    │                  │
│  └──────────────┘         └──────────────┘                  │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────┐
│  Level 3: Origin (S3-compatible storage)                    │
│  ┌──────────────────────────────────────────────────────┐   │
│  │              Backblaze B2 / S3 Bucket                │   │
│  └──────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────┘
```

## Requirements

- Python 3.11+
- Poetry for dependency management
- External services:
  - Content resolution API (default: port 9999)
  - Thumbnail generation service (default: port 6661)
  - S3-compatible object storage

## Installation

```bash
# Clone the repository
git clone <repository-url>
cd mesh-image-router

# Install dependencies
poetry install

# Set up configuration (see Configuration section below)
```

## Quick Start

```bash
# 1. Copy secrets template
cp config/.secrets.toml.example config/.secrets.toml

# 2. Edit secrets with your credentials
# vim config/.secrets.toml

# 3. Start a mesh node (development)
MIR_ENV=dev poetry run mir 00

# Or with environment variables (production)
MIR_ENV=prod \
MIR_PRIVATE_KEY="your-base64-key" \
MIR_UPLOAD_KEYS="key1,key2" \
MIR_S3_ACCESS_KEY="access-key" \
MIR_S3_SECRET_KEY="secret-key" \
poetry run mir edge-us-east-1
```

## Configuration

MIR uses TOML-based configuration files stored in `config/`:

```
config/
├── topology.dev.toml      # Development topology
├── topology.prod.toml     # Production topology
├── .secrets.toml          # Secrets (gitignored)
└── .secrets.toml.example  # Secrets template
```

### Topology Configuration

Define your mesh hierarchy in `config/topology.{env}.toml`:

```toml
[meta]
name = "production"
description = "Production CDN mesh"
version = "1.0"

[s3]
host = "your-bucket.s3.region.backblazeb2.com"

[services]
content_resolution_api = "http://api.internal:9999/papi/pt"
thumbnail_endpoint = "http://thumbs.internal:6661/job.image.thumbnails.Thumbnails"

# Level 0: Edge cache nodes (peers)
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
    host = "edge1.internal"
    port = 5556

# Level 1: Origin (S3)
[[levels]]

  [[levels.servers]]
  name = "origin"
  is_s3_origin = true
```

### Secrets Configuration

Create `config/.secrets.toml` (never commit this file):

```toml
[auth]
# Peer authentication key (base64-encoded)
private_key = "your-base64-encoded-key"

# Upload API keys (supports multiple for rotation)
upload_keys = [
    "upload-key-1",
    "upload-key-2",
]

[s3]
access_key = "your-s3-access-key"
secret_key = "your-s3-secret-key"
```

### Environment Variables

For production deployments, use environment variables (they override `.secrets.toml`):

| Variable            | Description                                |
| ------------------- | ------------------------------------------ |
| `MIR_ENV`           | Environment name: `dev`, `staging`, `prod` |
| `MIR_CONFIG_PATH`   | Override config directory path             |
| `MIR_PRIVATE_KEY`   | Peer auth key (base64-encoded)             |
| `MIR_UPLOAD_KEYS`   | Upload keys (comma-separated)              |
| `MIR_S3_ACCESS_KEY` | S3 access key                              |
| `MIR_S3_SECRET_KEY` | S3 secret key                              |

## API Endpoints

### Public HTTP Interface

| Method     | Path                 | Description                                               |
| ---------- | -------------------- | --------------------------------------------------------- |
| `GET`      | `/{path}`            | Fetch content (e.g., `/puddle/{webId}/{size}/{filename}`) |
| `GET`      | `/du`                | Disk usage stats                                          |
| `GET/POST` | `/route/{contentId}` | Query routing for content ID                              |
| `POST`     | `/upload-propagate`  | Upload files with upstream propagation                    |
| `OPTIONS`  | `/`                  | Health check endpoint                                     |

### Image Sizes

| Size Code | Max Dimensions | Description            |
| --------- | -------------- | ---------------------- |
| `sm`      | 121x121        | Small thumbnails       |
| `md`      | 612x612        | Medium                 |
| `lg`      | 1480x1480      | Large                  |
| `gr`      | 1920x1920      | Grid size              |
| `bg`      | 2300x2300      | Background             |
| `2k`      | 2560x2560      | 2K resolution          |
| `4k`      | 3840x3480      | 4K resolution          |
| `8k`      | 7680x7680      | 8K resolution          |
| `orig`    | Original       | EXIF-stripped original |

## Cache Strategy

1. **Content Routing**: Content IDs are hashed to determine the owning peer
2. **Local Serving**: If content exists locally on the owner, serve directly
3. **Peer Streaming**: If content is on a peer, stream via control protocol
4. **Upstream Fetch**: If not cached, fetch from upstream level
5. **Origin Fetch**: If not in any cache, fetch from S3 origin
6. **On-demand Resize**: Generate smaller sizes from larger cached versions

## File Storage Layout

```
{cacheDir}/
  {id[0:2]}/
    {id[2:4]}/
      {id[4:6]}/
        {size}/
          {contentId}.{ext}
```

Example: `/var/cache/mir/edge1/df/fg/hj/md/dfghjkjjifadjlkfdas.jpg`

## Development

```bash
# Install dev dependencies
poetry install

# Run tests
poetry run pytest

# Run tests with coverage
poetry run pytest --cov=mir

# Type checking
poetry run mypy mir/

# Run LRU benchmarks
poetry run python -m benchmark.lru_benchmark --size medium --pattern zipf
```

## Testing

```bash
# Run all tests
poetry run pytest

# Run specific test categories
poetry run pytest tests/unit/           # Unit tests only
poetry run pytest tests/integration/    # Integration tests
poetry run pytest -m benchmark          # Benchmark tests

# Run with verbose output
poetry run pytest -v --tb=short
```

## Server Naming Convention

MIR uses a hierarchical naming system where server names encode their position:

**Format**: `{level}{server}` (e.g., "00", "10", "20")

- First digit: Cache tier (0=edge, 1=mid-tier, 2=regional)
- Second digit: Position within tier (0, 1, 2, ...)

**Examples:**

- `"00"` = Level 0 (edge), Server 0
- `"01"` = Level 0 (edge), Server 1
- `"10"` = Level 1 (mid-tier), Server 0
- `"origin"` = S3 origin (special case)

**Start a server:**

```bash
mir 00  # Starts edge node 0
mir 10  # Starts mid-tier node 0
```

See [TOPOLOGY_NAMING.md](TOPOLOGY_NAMING.md) for complete naming conventions and production strategies.

## Documentation

- [ARCHITECTURE.md](ARCHITECTURE.md) - Detailed system architecture
- [CONFIG.md](CONFIG.md) - Complete configuration reference
- [TOPOLOGY_NAMING.md](TOPOLOGY_NAMING.md) - Server naming conventions
- [DEPLOYMENT.md](DEPLOYMENT.md) - Production deployment guide
- [PROTOCOL_SPEC.md](PROTOCOL_SPEC.md) - Binary protocol specification

## Author

Matt Stancliff <matt@genges.com>
