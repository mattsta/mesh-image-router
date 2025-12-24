# MIR Control Protocol Specification

Version 1.0

## Overview

The MIR Control Protocol is a binary TCP protocol for peer-to-peer communication between mesh nodes. It provides file streaming, cache warming, metrics recording, and content redistribution capabilities.

## Connection

### Transport

- **Protocol**: TCP
- **Authentication**: Pre-shared key (PSK)
- **Framing**: Length-prefixed messages
- **Encoding**: Binary with UTF-8 text payloads

### Connection Lifecycle

```
1. TCP Connect
2. Authentication (handled by aioserver)
3. Heartbeat starts (1 second interval)
4. Command/response messages
5. Connection close or reconnect on failure
```

## Frame Format

### Basic Frame

```
┌──────────────────────────────────────────────────────────┐
│  [5 bytes: length] [1 byte: command] [N bytes: payload]  │
└──────────────────────────────────────────────────────────┘
```

- **Length**: Little-endian unsigned integer (supports up to 1TB messages)
- **Command**: Single ASCII byte identifier
- **Payload**: Command-specific data

## Commands

### Keepalive Commands

#### `#` HEARTBEAT

Unidirectional keepalive ping. No response expected.

**Payload**: Literal string `"HEARTBEAT"`

**Example**:

```
[5 bytes: 10] # H E A R T B E A T
```

**Response**: None

---

#### `^` PING

Request/response ping for latency measurement or connection validation.

**Payload**: Literal string `"PING"`

**Example**:

```
[5 bytes: 5] ^ P I N G
```

**Response**: `*PONG`

---

#### `*` PONG

Response to PING command.

**Payload**: Literal string `"PONG"`

**Example**:

```
[5 bytes: 5] * P O N G
```

**Response**: None (this is a response)

---

### Data Transfer Commands

#### `+` REQUEST

Request file content from peer.

**Payload**: Absolute file path (UTF-8 encoded)

**Example**:

```
[5 bytes: 30] + / a b / c d / e f / s m / t e s t . j p g
```

**Response**:

- On success: File content stream
- On error: `!E01:path/to/file` (FILE_NOT_FOUND)

**Notes**:

- If file exists locally: serve immediately
- If can be generated: generate then serve
- If requires upstream: fetch, then serve
- Path validation prevents traversal attacks

---

#### `=` SAVE

Save content to peer's cache.

**Payload Format**:

```
┌──────────────────────────────────────────────────────────────────┐
│ [3 bytes: json_len] [json_len bytes: JSON] [remaining: content]  │
└──────────────────────────────────────────────────────────────────┘
```

**JSON Metadata**:

```json
{
  "relname": "ab/cd/ef/sm/contentid.jpg"
}
```

**Example**:

```
[5 bytes: total_len] = [3 bytes: 45] {"relname":"ab/cd/ef/sm/test.jpg"} [binary content...]
```

**Response**: `~OK` (ACK)

**Limits**:

- JSON metadata: max 16KB (`CONTROL_MAX_METADATA_SIZE`)
- Content: limited by available disk space

**Security**:

- Metadata size validated before parsing
- JSON structure validated
- Path validation prevents traversal
- Atomic write (file created only after successful transfer)

---

#### `&` REBALANCE

Redistribute cached content to peer (same format as SAVE).

Used when content ownership changes (e.g., nodes join/leave mesh).

**Payload**: Same as SAVE command

**Response**: `~OK` (ACK)

---

### Cache Management Commands

#### `-` WARM

Pre-fetch content to warm cache without returning data.

**Payload**: Absolute file path (UTF-8 encoded)

**Example**:

```
[5 bytes: 30] - / a b / c d / e f / s m / t e s t . j p g
```

**Response**:

- On success: `~OK`
- On error: `!E01:path` (FILE_NOT_FOUND)

**Behavior**:

- If already cached: ACK immediately
- If can generate: generate and ACK
- If requires fetch: fetch from upstream and ACK
- Async operation (requestor waits for completion)

---

#### `@` RECORD

Record access metrics for analytics.

**Payload**: JSON-encoded access record

**Example JSON**:

```json
{
  "content_id": "abcdef123456",
  "path": "/ab/cd/ef/md/file.jpg",
  "timestamp": 1703012345,
  "hits": 5,
  "bytes_served": 524288
}
```

**Example**:

```
[5 bytes: len] @ {"content_id":"abcdef123456",...}
```

**Response**: `~OK` (ACK)

**Notes**: Currently logged only, storage TBD

---

### Response Commands

#### `!` ERROR

Error response with code and message.

**Payload Format**: `{error_code}:{message}`

**Error Codes**:

| Code | Name              | Description                           |
| ---- | ----------------- | ------------------------------------- |
| E01  | FILE_NOT_FOUND    | Requested file doesn't exist          |
| E02  | PERMISSION_DENIED | Access forbidden                      |
| E03  | INVALID_REQUEST   | Malformed request                     |
| E04  | INTERNAL_ERROR    | Server-side error                     |
| E05  | RATE_LIMITED      | Too many requests                     |
| E06  | PROTOCOL_ERROR    | Unknown command or protocol violation |
| E07  | NOT_IMPLEMENTED   | Command not supported                 |
| E08  | TIMEOUT           | Operation timed out                   |

**Example**:

```
[5 bytes: 25] ! E 0 1 : / p a t h / n o t / f o u n d
```

**Response**: None (errors don't expect responses)

---

#### `~` ACK

Acknowledgment of successful operation.

**Payload**: Literal string `"OK"` or status message

**Example**:

```
[5 bytes: 3] ~ O K
```

**Response**: None (this is a response)

---

## Request/Response Patterns

### Streaming Request

```
Client                          Server
  │                               │
  ├──────── +/path/file ─────────>│
  │                               │ (checks cache)
  │<─────── file content ─────────┤
  │                               │
```

### Save with ACK

```
Client                          Server
  │                               │
  ├──────── =metadata+data ──────>│
  │                               │ (saves file)
  │<────────── ~OK ───────────────┤
  │                               │
```

### Error Response

```
Client                          Server
  │                               │
  ├──────── +/missing/file ──────>│
  │                               │ (file not found)
  │<────── !E01:/missing/file ────┤
  │                               │
```

## Protocol Extensions

### Multi-chunk Transfers

Large files are automatically split into chunks by the framing layer.

```
Client                          Server
  │                               │
  ├─── =/metadata+chunk1 ────────>│
  ├─── chunk2 ───────────────────>│
  ├─── chunk3 ───────────────────>│
  │                               │ (all chunks received)
  │<────────── ~OK ───────────────┤
```

### Concurrent Requests

Multiple requests can be in flight simultaneously:

- Reads are serialized per peer via `readLock`
- Writes can be concurrent (handled by underlying TCP)

## Security

### Authentication

- Pre-shared key (`PRIVATE_KEY`) validated on connect
- Invalid auth closes connection immediately

### Input Validation

All inputs validated:

- **UTF-8 decoding**: Explicit error handling
- **Path validation**: `RemoteFullSystemPath` checks for `..` traversal
- **Metadata size**: Limited to 16KB maximum
- **JSON parsing**: Try/catch with error responses

### DoS Protection

- Metadata size limits prevent memory exhaustion
- Connection-level read locks prevent resource exhaustion
- Failed auth has 3-second delay (upload endpoints)

## Performance

### Throughput

- Direct file streaming (zero-copy when possible)
- Async I/O throughout
- Connection pooling via persistent connections
- Heartbeat keeps connections warm

### Latency

- Persistent connections eliminate handshake overhead
- Binary framing reduces parsing overhead
- Direct TCP (no HTTP overhead)

## Implementation Notes

### ControlProtocol Class (Server Side)

**Located**: `mir/protocol.py`

**Key Methods**:

- `handle_chunk()` - Main dispatch using match/case
- `_handle_file_request()` - Serve files
- `_handle_save_content()` - Accept uploads
- `_handle_warm_request()` - Pre-cache content
- `_handle_record()` - Log metrics
- `_handle_rebalance()` - Accept redistributed content

**Metrics**:

```python
@dataclass
class ProtocolMetrics:
    heartbeats: int
    pings: int
    requests: int
    saves: int
    warms: int
    records: int
    rebalances: int
    errors: int
    unknown_commands: int
```

### ControlNode Class (Client Side)

**Located**: `mir/fetchers.py`

**Key Methods**:

- `setup()` - Connect to peer
- `heartbeat()` - Send periodic heartbeats
- `stream_path()` - Request file and stream to HTTP client
- `save_bytes_into_file()` - Request and save file locally
- `push_bytes_to_remote()` - Upload file to peer

## Example Usage

### Requesting a File

```python
# Client side
control_node = ControlNode(
    name="peer1",
    host="peer1.internal",
    port=5556,
    authKey=PRIVATE_KEY,
)
await control_node.setup()

# Request file
size = await control_node.save_bytes_into_file(
    remotePath=RemoteFullSystemPath("/ab/cd/ef/sm/file.jpg"),
    targetPath=LocalFullSystemPath("/tmp/cache/file.jpg"),
)
```

### Warming Cache

```python
# Send warm request (protocol handles internally)
await client.writeBytes(b"-/ab/cd/ef/lg/content.jpg")

# Wait for ACK
response = await client.readBytes()
assert response == b"~OK"
```

### Pushing Content

```python
# Upload file to upstream
await control_node.push_bytes_to_remote(
    path=LocalFullSystemPath("/tmp/cache/ab/cd/ef/original/file.jpg")
)
```

## Monitoring

### Metrics Access

```python
protocol = ControlProtocol(mesh=mesh, lru=lru)

# Get metrics
metrics = protocol.get_metrics()
print(f"Requests handled: {metrics.requests}")
print(f"Errors: {metrics.errors}")

# Serialize for monitoring systems
metrics_dict = metrics.to_dict()
```

### Health Checking

```python
# Check peer health
if control_node.is_up():
    # validHeartbeat flag indicates recent heartbeat
    await control_node.save_bytes_into_file(...)
else:
    # Connection down, will auto-reconnect
    logger.warning("Peer is down")
```

## Backwards Compatibility

This is version 1.0 of the protocol. Future versions will maintain compatibility by:

1. Adding new commands (not reusing existing bytes)
2. Optional handshake for version negotiation
3. Feature flags for optional capabilities

## References

- `mir/protocol.py` - Server-side protocol handler
- `mir/fetchers.py` - Client-side ControlNode implementation
- `mir/constants.py` - Protocol constants and enums
- `tests/unit/test_protocol.py` - Protocol test suite
