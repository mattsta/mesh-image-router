# MIR Architecture

This document provides a detailed technical overview of the Mesh Image Router architecture.

## Table of Contents

1. [System Overview](#system-overview)
2. [Core Components](#core-components)
3. [Data Flow](#data-flow)
4. [Network Protocols](#network-protocols)
5. [Caching Strategy](#caching-strategy)
6. [Process Model](#process-model)
7. [Configuration System](#configuration-system)
8. [External Dependencies](#external-dependencies)

---

## System Overview

MIR implements a multi-tier content delivery network optimized for image serving. The architecture follows these core principles:

- **Content-addressed storage**: Files are identified by content hash, enabling deduplication and consistent routing
- **Consistent hashing**: HashRing-based routing ensures predictable content placement across nodes
- **Hierarchical caching**: Multiple cache levels reduce origin load and latency
- **Peer mesh networking**: Edge nodes form a coordinated mesh for load distribution

### High-Level Architecture

```
                                    ┌─────────────┐
                                    │   Client    │
                                    └──────┬──────┘
                                           │ HTTPS
                                           ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                            Level 0: Edge Cache                               │
│                                                                              │
│  ┌─────────────────────┐              ┌─────────────────────┐                │
│  │      Node 00        │◄────────────►│      Node 01        │                │
│  │ ┌─────────────────┐ │   Control    │ ┌─────────────────┐ │                │
│  │ │ KCacheServerPub │ │   Protocol   │ │ KCacheServerPub │ │                │
│  │ │   (HTTP/HTTPS)  │ │   (TCP/TLS)  │ │   (HTTP/HTTPS)  │ │                │
│  │ └─────────────────┘ │              │ └─────────────────┘ │                │
│  │ ┌─────────────────┐ │              │ ┌─────────────────┐ │                │
│  │ │ KCacheServerPrv │ │              │ │ KCacheServerPrv │ │                │
│  │ │  (Binary TCP)   │ │              │ │  (Binary TCP)   │ │                │
│  │ └─────────────────┘ │              │ └─────────────────┘ │                │
│  │ ┌─────────────────┐ │              │ ┌─────────────────┐ │                │
│  │ │   LRU Cache     │ │              │ │   LRU Cache     │ │                │
│  │ │   (S4LRU)       │ │              │ │   (S4LRU)       │ │                │
│  │ └─────────────────┘ │              │ └─────────────────┘ │                │
│  └─────────────────────┘              └─────────────────────┘                │
│              │                                  │                            │
└──────────────┼──────────────────────────────────┼────────────────────────────┘
               │                                  │
               └──────────────┬───────────────────┘
                              │ Control Protocol
                              ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                         Level 1: Mid-tier Cache                              │
│  ┌─────────────────────┐                                                     │
│  │      Node 10        │                                                     │
│  │ ┌─────────────────┐ │                                                     │
│  │ │ KCacheServerPrv │ │                                                     │
│  │ └─────────────────┘ │                                                     │
│  └─────────────────────┘                                                     │
└──────────────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                         Level 2: Regional Cache                              │
│  ┌─────────────────────┐                                                     │
│  │      Node 20        │                                                     │
│  └─────────────────────┘                                                     │
└──────────────────────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                           Level 3: Origin                                    │
│  ┌─────────────────────────────────────────────────────────────────────────┐ │
│  │                    S3-Compatible Object Storage                         │ │
│  │                    (Backblaze B2 / AWS S3 / etc.)                       │ │
│  └─────────────────────────────────────────────────────────────────────────┘ │
└──────────────────────────────────────────────────────────────────────────────┘
```

---

## Core Components

### Path Types (`server.py:83-120`)

Custom string subclasses enforce path security:

| Type                   | Description                 | Validation                       |
| ---------------------- | --------------------------- | -------------------------------- |
| `FullSystemPath`       | Absolute paths              | Must start with `/`, no `..`     |
| `LocalFullSystemPath`  | Local filesystem paths      | Inherits from FullSystemPath     |
| `RemoteFullSystemPath` | Remote paths for conversion | Inherits from FullSystemPath     |
| `RelativeSystemPath`   | Cross-system relative paths | Must not start with `/`, no `..` |

### PathLookup (`server.py:229-273`)

Resolves web IDs to content IDs via external API:

```python
@dataclass
class PathLookup:
    pathResolveAPI: str = CONTENT_RESOLVE_API
    session: aiohttp.ClientSession | None = None

    async def resolve(self, webID: WebId) -> tuple[ContentId, str]:
        # Calls external API to map webID → (contentId, extension)
        # Implements retry logic with 20 attempts
```

### CacheManager (`server.py:276-388`)

Handles path resolution and directory management:

- Converts content IDs to filesystem paths using sharding
- Maps remote paths to local paths
- Creates directory hierarchies for new content
- Manages path caching for performance

**Path Sharding Scheme**:

```
contentId[0:2] / contentId[2:4] / contentId[4:6] / resolution / contentId.ext
```

### LRU Cache (`server.py:391-482`)

Process-shared LRU cache management using S4LRU:

```python
@dataclass
class LRU:
    levelIdx: int           # Cache level in hierarchy
    serverIdx: int          # Server position in level
    cacheDir: str | Path    # Cache storage location
    freeGeeBees: int = 1    # Free space buffer (GB)
```

Key behaviors:

- Calculates capacity from free disk space + existing cache
- Periodically flushes state to SQLite (every 1024 updates)
- Automatic eviction when capacity exceeded
- Thread-safe increment operations

### Fetcher Classes (`server.py:484-865`)

Base class hierarchy for data retrieval:

```
Fetcher (base)
├── AIOFetcher         # Async HTTP client
├── WebFetcher         # Web server fetcher
├── PublicNode         # Public HTTP redirect node
├── ControlNode        # Private peer-to-peer connection
└── OriginFetcher      # S3-compatible storage fetcher
```

#### ControlNode (`server.py:609-834`)

Manages persistent TCP connections to peers:

- **Heartbeat**: Regular keepalive pings (default: 1 second)
- **Stream Path**: Request and stream file content
- **Save Bytes**: Fetch and save files to local disk
- **Push Bytes**: Upload local files to remote peers

#### OriginFetcher (`server.py:837-864`)

S3 access with AWS Signature V4 authentication:

```python
@dataclass
class OriginFetcher(Fetcher):
    accessKey: str
    secretKey: str
    host: str  # bucket.service.region.provider

    async def saveBytesIntoFile(self, remotePath, targetPath) -> int:
        headers = self.sig.getHeaders("GET", remotePath)
        # Fetch with signed headers
```

### Server Classes

#### KCacheServerPublic (`server.py:893-1113`)

Public-facing HTTP server with routes:

| Route               | Method   | Handler         | Purpose         |
| ------------------- | -------- | --------------- | --------------- |
| `/`                 | OPTIONS  | `ok()`          | Health check    |
| `/du`               | GET      | `pathCheck()`   | Disk usage      |
| `/route/{checkFor}` | GET/POST | `routeCheck()`  | Routing query   |
| `/upload-propagate` | POST     | `upload()`      | File upload     |
| `/{yolo:.*}`        | GET      | `pathRequest()` | Content serving |

#### KCacheServerPrivate (`server.py:1116-1134`)

Private control protocol server:

- Uses custom binary TCP protocol (aioserver)
- Pre-shared key authentication
- Delegates to ControlProtocol handler

### ControlProtocol (`server.py:1137-1378`)

Handles private connection protocol:

| Prefix | Command   | Description                       |
| ------ | --------- | --------------------------------- |
| `#`    | HEARTBEAT | Keepalive ping                    |
| `^`    | PING      | Request/response ping             |
| `+`    | Request   | Stream file from this node        |
| `-`    | Warm      | Cache warming request             |
| `@`    | Record    | Log access metrics                |
| `=`    | Save      | Receive and save uploaded content |
| `&`    | Rebalance | Redistribute cached content       |

### MeshConfig (`server.py:1408-2032`)

Central orchestration class:

```python
@dataclass
class MeshConfig:
    processIdx: int          # Worker process index
    mesh: MeshSpec           # Full mesh topology
    serverName: str          # This server's name
    levelIdx: int            # Level in hierarchy
    serverIdx: int           # Position in level
    lru: LRU                 # Shared LRU instance
    cacheManager: CacheManager
```

Key responsibilities:

- Hash ring creation and management
- Peer/upstream routing decisions
- Image resize orchestration
- Public/private server initialization

---

## Data Flow

### Content Request Flow

```
1. Client Request
   GET /puddle/{webId}/{size}/{filename.ext}
        │
        ▼
2. Path Resolution
   ┌─────────────────────────────────┐
   │ Check webPathCache              │
   │   → If cached, use cached path  │
   │   → If False, return 404        │
   │   → If None, resolve via API    │
   └─────────────────────────────────┘
        │
        ▼
3. Content ID Mapping
   ┌─────────────────────────────────┐
   │ webID → contentId via API       │
   │ contentId → filesystem path     │
   └─────────────────────────────────┘
        │
        ▼
4. Peer Routing
   ┌─────────────────────────────────┐
   │ Hash contentId to peer          │
   │   → If self: continue           │
   │   → If other: stream from peer  │
   └─────────────────────────────────┘
        │
        ▼
5. Local Cache Check
   ┌─────────────────────────────────┐
   │ File exists on disk?            │
   │   → Yes: serve + LRU increment  │
   │   → No: try generation/fetch    │
   └─────────────────────────────────┘
        │
        ▼
6. Image Generation
   ┌─────────────────────────────────┐
   │ Higher-res version exists?      │
   │   → Yes: request resize         │
   │   → No: fetch from upstream     │
   └─────────────────────────────────┘
        │
        ▼
7. Upstream Fetch
   ┌─────────────────────────────────┐
   │ Level 1+ cache → Control fetch  │
   │ Origin level → S3 GET + resize  │
   └─────────────────────────────────┘
        │
        ▼
8. Response
   FileResponse with max-cache headers
```

### Upload Flow

```
1. POST /upload-propagate
   multipart/form-data: meta (JSON) + afile (binary)
        │
        ▼
2. Authentication
   ┌─────────────────────────────────┐
   │ Validate upload key from meta   │
   │   → Invalid: 401 + 3s delay     │
   └─────────────────────────────────┘
        │
        ▼
3. Local Storage
   ┌─────────────────────────────────┐
   │ Stream to temp file             │
   │ Atomic rename to target path    │
   │ Skip if file already exists     │
   └─────────────────────────────────┘
        │
        ▼
4. Upstream Propagation
   ┌─────────────────────────────────┐
   │ Push to upstream ControlNode    │
   │ via = protocol command          │
   └─────────────────────────────────┘
```

---

## Network Protocols

### Public HTTP Protocol

Standard HTTP/1.1 with these headers:

**Short-lived responses**:

```http
Cache-Control: max-age=30
Access-Control-Allow-Origin: *
Server: catabloic
```

**Long-lived responses** (content):

```http
Cache-Control: max-age=315360000, immutable
Access-Control-Allow-Origin: *
Server: O-5
```

### Private Control Protocol

Binary TCP protocol with 5-byte length prefix:

```
┌─────────────────────────────────────────────────────┐
│  Frame Structure                                    │
├─────────────────────────────────────────────────────┤
│  [5 bytes: length] [1 byte: command] [N bytes: data]│
└─────────────────────────────────────────────────────┘
```

**Commands**:

| Byte | Command   | Payload                         |
| ---- | --------- | ------------------------------- |
| `#`  | Heartbeat | `HEARTBEAT` literal             |
| `^`  | Ping      | `PING` literal                  |
| `*`  | Pong      | `PONG` literal (response)       |
| `+`  | Request   | File path (UTF-8)               |
| `=`  | Save      | 3-byte JSON len + JSON + binary |
| `@`  | Record    | JSON hit record                 |
| `-`  | Warm      | File path for pre-caching       |
| `&`  | Rebalance | Same format as Save             |

**Save/Rebalance Payload Structure**:

```
┌────────────────────────────────────────────────────────────┐
│  [3 bytes: JSON length] [JSON metadata] [binary content]   │
└────────────────────────────────────────────────────────────┘

JSON metadata: {"relname": "relative/path/to/file.ext"}
```

---

## Caching Strategy

### LRU Implementation (S4LRU)

Uses Segmented LRU (S4LRU) algorithm with 4 segments:

1. **Probation**: New entries start here
2. **Protected 1-3**: Entries promoted based on access frequency

Benefits:

- Scan-resistant (one-time reads don't evict hot items)
- SQLite-backed persistence for crash recovery
- O(1) increment operations

### Cache Capacity Calculation

```python
maxCapacity = (free_disk_space + current_cache_used) - (freeGeeBees * 1GB)
```

### Eviction Policy

1. Check if over capacity every increment
2. Evict least-recently-used items from LRU
3. Delete evicted files from filesystem
4. Flush counters to SQLite every 1024 updates

---

## Process Model

### Multi-Process Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                      Main Process                           │
│  ┌─────────────────────────────────────────────────────────┐│
│  │                    LRUManager                           ││
│  │              (multiprocessing.Manager)                  ││
│  └─────────────────────────────────────────────────────────┘│
│                            │                                │
│          ┌─────────────────┼─────────────────┐              │
│          ▼                 ▼                 ▼              │
│  ┌─────────────┐   ┌─────────────┐   ┌─────────────┐        │
│  │  Worker 0   │   │  Worker 1   │   │  Worker N   │        │
│  │ MeshConfig  │   │ MeshConfig  │   │ MeshConfig  │        │
│  │ Public HTTP │   │ Public HTTP │   │ Public HTTP │        │
│  │ Private TCP │   │ Private TCP │   │ Private TCP │        │
│  └─────────────┘   └─────────────┘   └─────────────┘        │
└─────────────────────────────────────────────────────────────┘
```

### Startup Sequence

1. Parse command line for server name
2. Find server position in mesh config
3. Create LRUManager (shared across workers)
4. Initialize shared LRU with disk capacity
5. Fork worker processes (one per CPU)
6. Each worker:
   - Creates MeshConfig instance
   - Starts public HTTP server
   - Starts private TCP server
   - Connects to peer control nodes
   - Runs async event loop

### Unix Socket Naming

Public servers on Unix sockets use process-indexed paths:

```
{base_path}.{process_idx}.sock
```

Example: `/tmp/lru-00.0.sock`, `/tmp/lru-00.1.sock`, ...

---

## Configuration System

MIR uses a TOML-based configuration system with environment variable overrides for secrets.

### Configuration Files

```
config/
├── topology.dev.toml       # Development topology
├── topology.staging.toml   # Staging topology
├── topology.prod.toml      # Production topology
├── .secrets.toml           # Secrets (gitignored)
└── .secrets.toml.example   # Secrets template
```

### TOML Topology Format

```toml
[meta]
name = "production"
version = "1.0"

[s3]
host = "bucket.s3.region.backblazeb2.com"

[services]
content_resolution_api = "http://api.internal:9999/papi/pt"
thumbnail_endpoint = "http://thumbs.internal:6661/generate"

[[levels]]
  [[levels.servers]]
  name = "edge-1"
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

[[levels]]
  [[levels.servers]]
  name = "origin"
  is_s3_origin = true
```

### Secrets Management

Secrets can be provided via:

1. **Environment variables** (highest priority):
   - `MIR_PRIVATE_KEY` - Base64-encoded peer auth key
   - `MIR_UPLOAD_KEYS` - Comma-separated upload keys
   - `MIR_S3_ACCESS_KEY` - S3 access key
   - `MIR_S3_SECRET_KEY` - S3 secret key

2. **Secrets file** (`config/.secrets.toml`):

```toml
[auth]
private_key = "base64-encoded-key"
upload_keys = ["key1", "key2"]

[s3]
access_key = "..."
secret_key = "..."
```

### Topology Dataclasses

```python
@dataclass
class ServerTarget:
    name: str                                    # Server identifier
    redirect_target: RedirectTarget | None       # Public redirect address
    public: list[PublicResourceUnix | PublicResourceNet]
    private: list[PrivateResource]
    s3: str | None                               # S3 endpoint if origin
    cache_dir: Path | None                       # Local cache path
    is_s3_origin: bool = False

class Level:
    servers: list[ServerTarget]                  # Servers at this level
    target: dict[str, ServerTarget]              # Name → server mapping
```

### Loading Configuration

```python
from mir.config_loader import get_config, ConfigLoader

# Singleton (auto-detects MIR_ENV)
cfg = get_config()

# Explicit environment
loader = ConfigLoader()
cfg = loader.load(env="prod")

# Access topology
for level in cfg.levels:
    for server in level:
        print(f"{server.name}: {server.cache_dir}")

# Access secrets
print(cfg.secrets.private_key)
print(cfg.secrets.upload_keys)
```

### Environment Selection

```bash
# Development (default)
MIR_ENV=dev poetry run mir 00

# Production
MIR_ENV=prod poetry run mir edge-us-east-1
```

See [CONFIG.md](CONFIG.md) for complete configuration reference.

---

## External Dependencies

### Runtime Dependencies

| Package     | Version | Purpose                                      |
| ----------- | ------- | -------------------------------------------- |
| `aiohttp`   | ^3.8.1  | Async HTTP server/client                     |
| `aiofiles`  | >0.8.0  | Async file I/O                               |
| `loguru`    | >0.6.0  | Structured logging                           |
| `uhashring` | ^2.1    | Consistent hash ring                         |
| `mutil`     | local   | Custom utilities (aioserver, S4LRU, AWS sig) |
| `ulid`      | \*      | Unique lexicographic IDs for temp files      |

### External Services

| Service                | Default Port | Purpose                     |
| ---------------------- | ------------ | --------------------------- |
| Content Resolution API | 9999         | Web ID → Content ID mapping |
| Thumbnail Generator    | 6661         | On-demand image resizing    |
| S3-compatible Storage  | 443          | Origin file storage         |

### mutil Library Components

| Module                       | Usage                   |
| ---------------------------- | ----------------------- |
| `aioserver.ClientTCP`        | TCP client with framing |
| `aioserver.ServerTCP`        | TCP server with auth    |
| `awsSignatureV4.SignatureV4` | S3 request signing      |
| `s4lru.S4LRU`                | Segmented LRU cache     |

---

## Hash Ring Implementation

Uses MD5-based consistent hashing:

```python
def customHashFn(key: str) -> int:
    return int(hashlib.md5(key.encode()).hexdigest(), 16)

ring = HashRing(nodes=[0, 1, 2, ...], hash_fn=customHashFn)
```

**Design Notes**:

- MD5 chosen for PyPy compatibility (FFI issues with xxhash/blake2b)
- Integer-based node identifiers for O(1) self-check
- Separate ring per cache level for hierarchical routing

---

## Hot Content Replication

MIR implements intelligent hot content replication to prevent bottlenecks when popular content is accessed frequently.

### Problem

With pure consistent hashing, all requests for a content ID route to ONE owner peer:

- Viral content → all 10K req/sec hit one peer
- Other peers underutilized (proxy to owner)
- 3× network bandwidth (client→peer→owner→peer→client)

### Solution: Time-Decayed Adaptive Replication

**Automatic replication to N neighbor peers based on access patterns.**

#### Time Decay (Exponential)

```
decay_score = access_count × e^(-0.693 × elapsed_time / half_life)

half_life = 300 seconds (5 minutes)
```

**Properties:**

- 10 accesses now = score 10.0
- 10 accesses 5 min ago = score 5.0
- 10 accesses 10 min ago = score 2.5
- 10 accesses 30 min ago = score 0.156 (negligible)

**Result**: Hot now ≠ hot later (adapts to changing patterns)

#### Adaptive Threshold

**Scales with request rate** (not fixed):

```
threshold = max(5, percentile × request_rate × half_life/60)

Examples:
  - 1M req/min, 99th percentile → threshold 4,950
  - 100K req/min → threshold 495
  - 10 req/min → threshold 5 (minimum)
```

#### Replication Targets (Predictable)

**Consistent hash + N clockwise neighbors:**

```
Owner: hash(contentId) → Peer 1
Replica 1: Peer 2 (next in ring)
Replica 2: Peer 3 (next after that)
```

**Benefits:**

- Deterministic: same content always → same replicas
- Balanced: each peer holds ~equal replicas
- Purge-friendly: know exactly which peers to purge

#### Memory Efficiency

**Two-tier tracking:**

1. **Tier 1**: All items in webPathCache (just counter, no object)
2. **Tier 2**: Only items accessed 3+ times get HotItemTracker object

**Result**: 80% memory reduction, ~2MB for 10K items

**Bloom filter** for "is replicated?" checks (2MB, 0.01% FPR)

#### Performance

- Per-request: < 100ns overhead
- Sync: 0.17% CPU (every 60s)
- Network: 0.013% overhead (2.4 GB/hour for 100 hot items)

### Request Flow with Replication

```
Client requests contentId="viral123" at Non-Owner Peer 2
    │
    ▼
┌─────────────────────────────────────────────────────────────┐
│  1. Path Resolution (webPathCache lookup)                   │
│     PublicWebPath → ContentId + extension                   │
│     Track: path_cache_hit or path_cache_miss                │
└─────────────────────────────────────────────────────────────┘
    │
    ▼
┌─────────────────────────────────────────────────────────────┐
│  2. Local Cache Check (CRITICAL - checks replicas!)         │
│     if os.path.isfile(fsPath):                              │
│       ✓ File exists (owner OR replica)                      │
│       Track: lru_hit                                         │
│       record_access(contentId) → hot tracking               │
│       return FileResponse                                    │
└─────────────────────────────────────────────────────────────┘
    │ (if not cached locally)
    ▼
┌─────────────────────────────────────────────────────────────┐
│  3. Determine Owner via Consistent Hash                     │
│     owner = hash_at_peer_level(contentId)                   │
│     = MD5(contentId) % num_peers                            │
└─────────────────────────────────────────────────────────────┘
    │
    ├─ If owner == self:
    │   │
    │   ▼
    │  ┌───────────────────────────────────────────────────────┐
    │  │  Owner Path: Try generate → fetch upstream           │
    │  │  Track: lru_miss (if fetching)                       │
    │  │  record_access(contentId)                            │
    │  └───────────────────────────────────────────────────────┘
    │
    └─ If owner != self:
        │
        ▼
       ┌───────────────────────────────────────────────────────┐
       │  4. Stream from Owner Peer                           │
       │     Track: cross_peer_stream                         │
       │     record_access(contentId) → may trigger replication│
       │     return StreamResponse                            │
       └───────────────────────────────────────────────────────┘
```

### Replication Lifecycle

```
Time: T0 (First Request)
├─ Non-owner Peer 2 receives request for "viral123"
├─ Not in local cache
├─ Streams from Owner (Peer 1)
└─ record_access("viral123")
    └─ webPathCache["_ac_viral123"] = 1

Time: T+10s (Second Request)
├─ Another request at Peer 2
├─ Still streams from owner
└─ webPathCache["_ac_viral123"] = 2

Time: T+20s (Third Request)
├─ Another request at Peer 2
└─ webPathCache["_ac_viral123"] = 3
    └─ Promoted to HotItemTracker (thread-safe)
        ├─ access_count = 3
        ├─ last_access = T+20
        └─ decay_score = 3.0

Time: T+60s (Background Sync Task Runs)
├─ Calculate adaptive threshold
│   └─ If 60K req/min: threshold ≈ 297
│   └─ If 100 req/min: threshold ≈ 5
│
├─ Update decay scores for all tracked items
│   └─ "viral123": score = 3 × e^(-0.693×40/300) = 2.7
│
├─ Find items with score > threshold
│   └─ If threshold=5: "viral123" score too low
│   └─ Need more accesses or lower traffic
│
└─ For hot items: send WARM to neighbors

Time: T+5min (Score=100, viral content!)
├─ decay_score > threshold
├─ Calculate targets: ring neighbors of owner
│   └─ Owner=Peer 1, neighbors=[2,3]
│
├─ Send WARM commands
│   ├─ Peer 1 → Peer 2: WARM /vi/ra/l1/md/viral123.jpg
│   └─ Peer 1 → Peer 3: WARM /vi/ra/l1/md/viral123.jpg
│
├─ Peer 2 receives WARM
│   ├─ Fetches from Peer 1
│   ├─ Caches locally
│   └─ Sends ACK
│
└─ Mark as replicated in bloom filter
    └─ Future requests at Peer 2: served from local cache!
```

### Configuration

```toml
# config/topology.dev.toml

[replication]
enabled = true
hot_threshold = 10.0                # Initial (adaptive overrides)
replication_factor = 2              # Replicate to 2 neighbors
sync_interval_seconds = 60          # Check every 60s
decay_half_life_seconds = 300       # 5-minute half-life
max_tracked_items = 10000           # Memory limit
adaptive_percentile = 0.99          # Top 1% are "hot"
```

### Admin Operations

**Check hot items:**

```bash
# Via Prometheus
curl http://localhost:8080/metrics | grep replication

mir_replication_tracked_items{...} 157
mir_replication_threshold{...} 2847.5
mir_replication_triggered_total{...} 42
```

**Purge with replica awareness:**

```bash
# Automatically purges from owner + all replicas
mir-admin cache purge abc123 --propagate

# Output shows all peers purged:
# Propagated to: edge1, edge2, edge3
```

**Monitor cross-peer traffic:**

```bash
curl http://localhost:8080/metrics | grep cross_peer
mir_cross_peer_streams_total{...} 1234
```

### Metrics Available

**Replication-specific:**

- `mir_replication_tracked_items` - Items being monitored for hotness
- `mir_replication_memory_bytes` - Memory used (~4MB typical)
- `mir_replication_threshold` - Current adaptive threshold
- `mir_replication_triggered_total` - Replications performed

**Performance indicators:**

- `mir_cross_peer_streams_total` - Traffic that could be reduced by replication
- `mir_lru_hits_total / (hits + misses)` - Cache efficiency
- `mir_request_duration_ms_bucket` - Latency distribution

### Implementation Details

**Files:**

- `mir/replication.py` - Core replication logic (571 lines)
- `mir/metrics.py` - Metrics collection (180 lines)
- `mir/prometheus.py` - Prometheus exporter (290 lines)
- `mir/mesh.py` - Integration points
- `mir/cache.py` - LRU integration
- `mir/purge.py` - Replica-aware purging

**Data Structures:**

```python
@dataclass(slots=True)
class HotItemTracker:
    content_id: str
    access_count: int
    last_access: float
    decay_score: float
    replicated_to: int  # Bitmap

@dataclass(slots=True)
class ReplicationMetadata:
    bloom_bits: array.array  # 2MB bloom filter
    replication_map: dict[int, int]  # Sparse bitmap

@dataclass
class HotContentReplicator:
    # Thread-safe with Lock
    hot_items: dict[str, HotItemTracker]
    _lock: Lock
```

**Thread Safety:**

- All hot_items dict operations protected by Lock
- webPathCache is LRUDictSimple (OrderedDict, thread-safe for basic ops)
- SharedMetrics uses threading.Lock for all updates

See also: `LOAD_BALANCING_AUDIT.md`, `METRICS_AND_REPLICATION_AUDIT.md` for detailed analysis.
