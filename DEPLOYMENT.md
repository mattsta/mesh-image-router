# MIR Deployment Guide

Complete guide for deploying MIR in production environments.

## Quick Start (Single Node)

```bash
# 1. Configure
cp config/.secrets.toml.example config/.secrets.toml
# Edit secrets

# 2. Run
MIR_ENV=dev poetry run mir 00
```

## Production Deployment

### Prerequisites

- Python 3.11+
- Poetry
- Systemd
- Prometheus (optional, for monitoring)

### Configuration Checklist

- [ ] Create `config/topology.prod.toml` with your mesh topology
- [ ] Generate secure keys (see below)
- [ ] Set environment variables or `.secrets.toml`
- [ ] Configure external services (content API, thumbnail service)
- [ ] Set up S3-compatible storage
- [ ] Plan cache directories (SSD recommended, 100GB+ per edge node)

### Generating Secrets

```bash
# Private key (128 bytes, base64)
python3 -c "import secrets, base64; print(base64.b64encode(secrets.token_bytes(128)).decode())"

# Upload keys
python3 -c "import secrets; print(secrets.token_urlsafe(48))"

# Admin keys
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

## Systemd Deployment

### Service File

Create `/etc/systemd/system/mir@.service`:

```ini
[Unit]
Description=MIR CDN Node (%i)
After=network.target

[Service]
Type=simple
User=mir
Group=mir
WorkingDirectory=/opt/mir
Environment="MIR_ENV=prod"
EnvironmentFile=/etc/mir/secrets.env
ExecStart=/opt/mir/.venv/bin/mir %i
Restart=always
RestartSec=10
StandardOutput=journal
StandardError=journal

# Resource limits
LimitNOFILE=65536
MemoryMax=8G

# Graceful shutdown
TimeoutStopSec=45
KillMode=mixed
KillSignal=SIGTERM

[Install]
WantedBy=multi-user.target
```

### Start Services

```bash
# Enable and start
sudo systemctl enable mir@edge-us-east-1
sudo systemctl start mir@edge-us-east-1

# Check status
sudo systemctl status mir@edge-us-east-1

# View logs
sudo journalctl -u mir@edge-us-east-1 -f
```

## Monitoring Setup

### Prometheus Scrape Config

```yaml
scrape_configs:
  - job_name: "mir"
    scrape_interval: 15s
    static_configs:
      - targets:
          - "edge-1:8080"
          - "edge-2:8080"
          - "edge-3:8080"
    relabel_configs:
      - source_labels: [__address__]
        target_label: instance
```

### Key Metrics to Monitor

**Cache Efficiency:**

```promql
# LRU hit rate (should be > 70%)
mir_lru_hits_total / (mir_lru_hits_total + mir_lru_misses_total)

# Path cache hit rate (should be > 90%)
mir_path_cache_hits_total / (mir_path_cache_hits_total + mir_path_cache_misses_total)
```

**Replication Effectiveness:**

```promql
# Cross-peer traffic (should decrease after replication)
rate(mir_cross_peer_streams_total[5m])

# Hot items being tracked
mir_replication_tracked_items

# Adaptive threshold
mir_replication_threshold
```

**Performance:**

```promql
# P99 request latency
histogram_quantile(0.99, rate(mir_request_duration_ms_bucket[5m]))

# Request rate
rate(mir_requests_total[1m])
```

**Health:**

```promql
# Peer connectivity
mir_peer_up == 1

# Disk usage
mir_disk_bytes_used / mir_disk_bytes_total > 0.9
```

## Alerting Rules

### Grafana Alerts

```yaml
groups:
  - name: mir
    interval: 1m
    rules:
      - alert: MIRHighCrossPeerTraffic
        expr: rate(mir_cross_peer_streams_total[5m]) > 1000
        for: 5m
        annotations:
          summary: "High cross-peer traffic detected"
          description: "Consider checking hot content replication"

      - alert: MIRLowCacheHitRate
        expr: mir_lru_hits_total / (mir_lru_hits_total + mir_lru_misses_total) < 0.7
        for: 10m
        annotations:
          summary: "Low LRU cache hit rate"

      - alert: MIRDiskSpaceLow
        expr: mir_disk_bytes_free / mir_disk_bytes_total < 0.1
        for: 5m
        annotations:
          summary: "Disk space below 10%"

      - alert: MIRPeerDown
        expr: mir_peer_up == 0
        for: 2m
        annotations:
          summary: "Peer {{ $labels.peer }} is down"

      - alert: MIRHighReplicationMemory
        expr: mir_replication_memory_bytes > 10000000 # 10MB
        for: 5m
        annotations:
          summary: "Replication memory usage high"
```

## Performance Tuning

### Cache Sizing

```toml
# config/topology.prod.toml

[[levels.servers]]
name = "edge-1"
cache_dir = "/var/cache/mir"  # Use SSD, 100GB+ recommended
```

### Replication Tuning

```toml
[replication]
enabled = true
replication_factor = 2          # 2-3 for most deployments
hot_threshold = 10.0            # Adaptive overrides this
decay_half_life_seconds = 300   # 5 minutes (adjust for workload)
max_tracked_items = 10000       # Increase for high-traffic sites
adaptive_percentile = 0.99      # Top 1% (adjust for more/less replication)
```

**Tuning guidelines:**

- High traffic (1M+ req/min): increase `max_tracked_items` to 50K
- Bursty traffic: decrease `decay_half_life` to 180s (3 min)
- More replicas: increase `replication_factor` to 3
- Conservative: increase `adaptive_percentile` to 0.995 (top 0.5%)

## Health Checks

### Liveness Probe

```bash
curl -f http://localhost:8080/ || exit 1
# Returns "YUP!" if alive
```

### Readiness Probe

```bash
curl -f http://localhost:8080/metrics || exit 1
# Returns metrics if ready to serve
```

### Startup Verification

```bash
# Check all background tasks started
curl http://localhost:8080/metrics | grep -c "mir_"
# Should return 25+ (all metrics present)

# Check peers connected
mir-admin --key $ADMIN_KEY peers list
# Should show all peers as ✓
```

## Graceful Shutdown

```bash
# Send SIGTERM for graceful shutdown (30s timeout)
kill -TERM <pid>

# Or via systemd
sudo systemctl stop mir@edge-1

# Or via kubectl
kubectl delete pod mir-edge-0 --grace-period=45
```

**Shutdown sequence:**

1. Stop accepting new requests
2. Finish in-flight requests (max 30s)
3. Close peer connections
4. Flush LRU counters to disk
5. Shutdown thread pool
6. Exit

## Troubleshooting

### High Cross-Peer Traffic

```bash
# Check hot items
mir-admin cache hot --limit 20

# Verify replication is working
curl http://localhost:8080/metrics | grep replication_triggered
# Should be > 0 if hot content exists
```

### Low Hit Rate

```bash
# Check cache stats
mir-admin cache stats

# Check if disk is full
mir-admin cache stats | grep "Usage:"
# If > 95%, cache is thrashing
```

### Peer Connection Issues

```bash
# Check peer status
mir-admin peers list

# Check specific peer metrics
curl http://localhost:8080/metrics | grep "peer_up"
```

## Capacity Planning

**Per edge node:**

- CPU: 2-4 cores (spikes to 100% during replication sync)
- Memory: 2-4 GB (base) + cache metadata
- Disk: 100-500 GB SSD (cache storage)
- Network: 1-10 Gbps (depends on traffic)

**Scaling:**

- Add more edge nodes for geographic distribution
- Add mid-tier nodes for aggregation
- Monitor `cross_peer_streams` to identify hot-spots

**Replication memory**:

- 10K hot items: ~4 MB
- 50K hot items: ~20 MB
- 100K hot items: ~40 MB

Increase `max_tracked_items` if memory allows.
