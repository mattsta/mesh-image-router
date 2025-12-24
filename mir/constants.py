"""Constants and configuration values for the MIR system."""

from enum import Enum
from typing import Final

# =============================================================================
# Control Protocol Constants
# =============================================================================

# Frame length prefix size (bytes) - supports up to 1TB messages
CONTROL_CONTENT_BYTE_LEN: Final = 5

# Maximum metadata size (16KB) - prevents memory exhaustion attacks
CONTROL_MAX_METADATA_SIZE: Final = 16 * 1024


class ProtocolCommand(bytes, Enum):
    """Control protocol command bytes.

    Each command is a single byte prefix in the protocol frame.
    Using bytes enum for direct comparison with incoming data.
    """

    # Keepalive commands
    HEARTBEAT = b"#"  # Unidirectional keepalive
    PING = b"^"  # Request/response ping
    PONG = b"*"  # Response to PING

    # Data transfer commands
    REQUEST = b"+"  # Request file stream
    SAVE = b"="  # Save content from peer
    REBALANCE = b"&"  # Redistribute cached content

    # Cache management
    WARM = b"-"  # Pre-cache file request
    PURGE = b"%"  # Purge content from cache
    RECORD = b"@"  # Record access metrics

    # Error handling
    ERROR = b"!"  # Error response
    ACK = b"~"  # Acknowledgment

    @classmethod
    def from_byte(cls, b: bytes) -> "ProtocolCommand | None":
        """Convert a byte to a ProtocolCommand, or None if unknown."""
        for cmd in cls:
            if cmd.value == b:
                return cmd
        return None


class ProtocolError(Enum):
    """Standard protocol error codes."""

    FILE_NOT_FOUND = "E01"
    PERMISSION_DENIED = "E02"
    INVALID_REQUEST = "E03"
    INTERNAL_ERROR = "E04"
    RATE_LIMITED = "E05"
    PROTOCOL_ERROR = "E06"
    NOT_IMPLEMENTED = "E07"
    TIMEOUT = "E08"

    def to_response(self, message: str = "") -> bytes:
        """Format error as protocol response."""
        return f"!{self.value}:{message}".encode()


# Protocol message templates
HEARTBEAT_MSG: Final = b"#HEARTBEAT"
PING_MSG: Final = b"^PING"
PONG_MSG: Final = b"*PONG"
ACK_MSG: Final = b"~OK"

# Image size definitions - must be sorted for bisect operations
# Format: name -> (max_width, max_height)
SIZES: Final = {
    "sm": (121, 121),  # 0.014 MP max
    "md": (612, 612),  # 0.374 MP max
    "lg": (1480, 1480),  # 2.19 MP max
    "gr": (1920, 1920),  # 2.07 MP 1.77 aspect, 3.68 MP square
    "bg": (2300, 2300),  # 2.97 MP 1.77 aspect, 5.29 MP square
    "2k": (2560, 2560),  # 3.68 MP at 2k, 6.55 MP square
    "4k": (3840, 3480),  # 8.29 MP at 4k, 12.11 MP square
    "8k": (7680, 7680),  # 33.17 MP at 8k, 58.98 MP square
    "orig": (99999999, 99999999),  # catch all for stripped image size
    "original": (99999999999, 99999999999),  # catch all for original image sizes
}

# Flatten size tuples to just width, then map to size class name
# Used for bisect lookups to find appropriate size tier
RSIZES: list[tuple[int, str]] = list(zip([x for x, _y in SIZES.values()], SIZES.keys()))

# HTTP headers for short-lived responses (health checks, errors, etc.)
SHORT_EXPIRES_HEADERS = {
    "Cache-Control": "max-age=30",  # 30 seconds
    "Access-Control-Allow-Origin": "*",
    "Server": "catabloic",
}

# HTTP headers for long-lived content responses (immutable content)
MAX_EXPIRES_HEADERS = {
    "Cache-Control": "max-age=315360000, immutable",  # 10 years
    "Access-Control-Allow-Origin": "*",
    "Server": "O-5",
}
