# MIR Topology Naming Convention

## Overview

MIR uses a **hierarchical naming convention** for servers that encodes their position in the cache hierarchy. This enables deterministic addressing and simplifies operational management.

## Naming Pattern

### Format: `{level}{server}`

Where:

- **level**: Single digit indicating cache tier (0-9)
- **server**: Single digit indicating position within that level (0-9)

### Examples

```
"00" = Level 0, Server 0 (first edge node)
"01" = Level 0, Server 1 (second edge node)
"10" = Level 1, Server 0 (first mid-tier node)
"20" = Level 2, Server 0 (first regional node)
"origin" = Special name for S3 origin (no numbering)
```

## Topology Structure in Config

```toml
# config/topology.dev.toml

# Level 0: Edge Cache (closest to users)
[[levels]]
  [[levels.servers]]
  name = "00"  # Level 0, Position 0

  [[levels.servers]]
  name = "01"  # Level 0, Position 1

# Level 1: Mid-tier Cache
[[levels]]
  [[levels.servers]]
  name = "10"  # Level 1, Position 0

# Level 2: Regional Cache
[[levels]]
  [[levels.servers]]
  name = "20"  # Level 2, Position 0

# Level 3: Origin (S3)
[[levels]]
  [[levels.servers]]
  name = "origin"  # Special case
```

## How Naming Maps to Internal References

### Level and Server Indices

The configuration loader parses topology as:

```python
levels: list[Level]  # Index = level number
  └─ servers: list[ServerTarget]  # Index = server number
```

**Server lookup:**

```python
# Find server "10" in config
for level_idx, level in enumerate(site):  # level_idx = 0, 1, 2, ...
    for server_idx, server in enumerate(level):  # server_idx = 0, 1, 2, ...
        if server.name == "10":  # Found: level_idx=1, server_idx=0
            # This maps to: Level 1, Server 0
```

### Node Name Construction

Internal systems combine level + server into `nodeName`:

```python
# In LRU (cache.py:262)
self.nodeName = f"{self.levelIdx}-{self.serverIdx}"
# Example: level_idx=1, server_idx=0 → nodeName="1-0"

# In MeshConfig (mesh.py:75)
self.nodeName = f"{self.serverName}-{self.levelIdx}-{self.serverIdx}"
# Example: serverName="10", level=1, server=0 → "10-1-0"
```

**Purpose:**

- Unique identifier for logging
- S4LRU database naming
- Metrics labels

## Naming Conventions by Deployment

### Development (Small Mesh)

**Simple two-digit pattern:**

```
Level 0: "00", "01"          # 2 edge nodes
Level 1: "10"                # 1 mid-tier
Level 2: "20"                # 1 regional
Level 3: "origin"            # S3
```

### Production (Large Mesh)

**Descriptive names with location encoding:**

```toml
[[levels]]
  [[levels.servers]]
  name = "edge-us-east-1a"  # Descriptive

  [[levels.servers]]
  name = "edge-us-east-1b"

  [[levels.servers]]
  name = "edge-us-west-2a"
```

**Or maintain two-digit pattern with extensions:**

```
Level 0: "00", "01", "02", "03"  # 4 edge nodes
Level 1: "10", "11"              # 2 mid-tier nodes
Level 2: "20"                    # 1 regional
Level 3: "origin"
```

## Why This Convention?

### 1. Human-Readable Position Encoding

The name immediately tells operators:

- **First digit**: Which cache tier (edge, mid, regional)
- **Second digit**: Which server in that tier

**Example**: "21" = Level 2 (regional), Server 1 (second regional server)

### 2. Deterministic Discovery

Given a server name, you can parse:

```python
name = "10"
level = int(name[0])  # 1
server = int(name[1])  # 0
```

**Note**: This only works for single-digit levels/servers (0-9 each).
For larger deployments, use descriptive names.

### 3. Operational Clarity

**Restart a specific node:**

```bash
mir 10  # Starts Level 1, Server 0
```

**View logs:**

```bash
journalctl -u mir@10  # Systemd service for "10"
```

**Metrics:**

```promql
mir_lru_hits_total{server="10",level="1",server_idx="0"}
```

## Production Naming Strategies

### Strategy 1: Geographic + Tier

```toml
name = "edge-us-east-1"     # Level 0
name = "mid-us-east"        # Level 1
name = "regional-us"        # Level 2
name = "origin"             # Level 3
```

**Pros**: Clear geographic location
**Cons**: Doesn't encode tier in name

### Strategy 2: Hybrid (Tier + Location)

```toml
name = "0-us-east-1a"       # Level 0, US East, instance a
name = "0-us-east-1b"       # Level 0, US East, instance b
name = "1-us-east"          # Level 1, US East
name = "2-global"           # Level 2, Global
```

**Pros**: Tier visible in name, location included
**Cons**: Slightly verbose

### Strategy 3: Two-Digit with Extensions

```toml
name = "00"                 # Development
name = "00a", "00b"         # Production (multiple instances)
```

**Pros**: Simple, compact
**Cons**: Limited to 10 servers per level without extensions

## Internal Reference System

### How MeshConfig Uses Names

```python
# mesh.py initialization
mc = MeshConfig(
    processIdx=0,
    mesh=site,                    # Full topology
    serverName="10",              # CLI argument
    levelIdx=1,                   # Found by search
    serverIdx=0,                  # Found by search
    lru=lru,
    ...
)
```

**Lookup process (server.py:112-120):**

```python
serverName = sys.argv[1]  # e.g., "10"

# Find position in topology
for level_idx, level in enumerate(site):
    for server_idx, server in enumerate(level.targets):
        if server.name == serverName:
            # Found: level_idx=1, server_idx=0
            break
```

### Consistent Hashing References

**Content routing uses indices, not names:**

```python
# mesh.py:141-143
def hash_at_peer_level(self, content_id):
    ring = self.ringMesh[self.levelIdx]
    return ring.get_node(content_id)  # Returns peer INDEX (0, 1, 2, ...)
```

**Hash ring creation (mesh.py:431-437):**

```python
# Ring uses sequential indices
levelRing = create_ring(nodes=list(range(len(level))))
# For 3 peers at level 0: nodes=[0, 1, 2]
# Maps content → peer index (not name)
```

## Configuration Best Practices

### Development

Use simple two-digit names for clarity:

```toml
[[levels]]
  [[levels.servers]]
  name = "00"  # Easy to remember, type, understand
```

### Staging

Add environment prefix:

```toml
name = "staging-00"
name = "staging-01"
```

### Production

Use descriptive names with location:

```toml
name = "edge-us-east-1"     # Clear, unambiguous
name = "edge-eu-west-1"     # Geographic routing evident
```

## Name Resolution Flow

```
User runs: mir 10
    │
    ▼
Parse argument: serverName = "10"
    │
    ▼
Load topology: site = config.SITE_DEV
    │
    ▼
Search topology:
  for level_idx in [0, 1, 2, ...]:
    for server_idx in [0, 1, 2, ...]:
      if site[level_idx][server_idx].name == "10":
        Found! level=1, server=0
    │
    ▼
Initialize MeshConfig(
    serverName="10",
    levelIdx=1,        # From search
    serverIdx=0,       # From search
)
    │
    ▼
Create nodeName: "10-1-0"
    │
    ▼
S4LRU database: "sn4lru-1-0.sqlite"
    │
    ▼
Prometheus labels: server="10", level="1", server_idx="0"
```

## Common Patterns

### Find Server by Name

```python
from mir.config_loader import get_config

cfg = get_config()
result = cfg.find_server("edge-us-east-1")

if result:
    level_idx, server_idx, server = result
    print(f"Found at level {level_idx}, position {server_idx}")
    print(f"Cache dir: {server.cache_dir}")
```

### List All Servers

```python
for level_idx, level in enumerate(cfg.levels):
    print(f"Level {level_idx}:")
    for server_idx, server in enumerate(level):
        print(f"  [{server_idx}] {server.name}")
        print(f"      Cache: {server.cache_dir}")
        print(f"      Public: {len(server.public)} interfaces")
        print(f"      Private: {len(server.private)} interfaces")
```

## Metrics Label Mapping

**Example metric:**

```
mir_lru_hits_total{server="10",level="1",server_idx="0"} 12543
```

**Interpretation:**

- `server="10"`: Server name from config
- `level="1"`: First index in levels array (mid-tier)
- `server_idx="0"`: First server in that level

**Query by server name:**

```promql
mir_lru_hits_total{server="10"}
```

**Query by level:**

```promql
mir_lru_hits_total{level="0"}  # All edge nodes
```

## Summary

**The naming system:**

- Names are arbitrary strings (can be "00" or "edge-us-east-1")
- Position in topology determines level_idx and server_idx
- Internal systems use indices for routing (consistent hashing)
- Names are for human operators and configuration
- Recommendation: Use descriptive names in production, simple in dev

See also: `CONFIG.md` for topology configuration reference, `ARCHITECTURE.md` for system architecture.
