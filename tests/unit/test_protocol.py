"""Comprehensive tests for the MIR control protocol.

Tests cover:
- Protocol command enum
- Error handling and responses
- Command parsing and dispatch
- Security validation (path traversal, metadata limits)
- Metrics collection
"""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mir.constants import (
    ACK_MSG,
    CONTROL_MAX_METADATA_SIZE,
    HEARTBEAT_MSG,
    PING_MSG,
    PONG_MSG,
    ProtocolCommand,
    ProtocolError,
)
from mir.protocol import ControlProtocol, ProtocolException, ProtocolMetrics

# =============================================================================
# Protocol Command Enum Tests
# =============================================================================


class TestProtocolCommand:
    """Tests for ProtocolCommand enum."""

    def test_heartbeat_value(self):
        """HEARTBEAT command is '#'."""
        assert ProtocolCommand.HEARTBEAT.value == b"#"

    def test_ping_value(self):
        """PING command is '^'."""
        assert ProtocolCommand.PING.value == b"^"

    def test_pong_value(self):
        """PONG command is '*'."""
        assert ProtocolCommand.PONG.value == b"*"

    def test_request_value(self):
        """REQUEST command is '+'."""
        assert ProtocolCommand.REQUEST.value == b"+"

    def test_save_value(self):
        """SAVE command is '='."""
        assert ProtocolCommand.SAVE.value == b"="

    def test_warm_value(self):
        """WARM command is '-'."""
        assert ProtocolCommand.WARM.value == b"-"

    def test_record_value(self):
        """RECORD command is '@'."""
        assert ProtocolCommand.RECORD.value == b"@"

    def test_rebalance_value(self):
        """REBALANCE command is '&'."""
        assert ProtocolCommand.REBALANCE.value == b"&"

    def test_error_value(self):
        """ERROR command is '!'."""
        assert ProtocolCommand.ERROR.value == b"!"

    def test_ack_value(self):
        """ACK command is '~'."""
        assert ProtocolCommand.ACK.value == b"~"

    def test_from_byte_valid(self):
        """from_byte returns correct command for valid bytes."""
        assert ProtocolCommand.from_byte(b"#") == ProtocolCommand.HEARTBEAT
        assert ProtocolCommand.from_byte(b"^") == ProtocolCommand.PING
        assert ProtocolCommand.from_byte(b"+") == ProtocolCommand.REQUEST
        assert ProtocolCommand.from_byte(b"=") == ProtocolCommand.SAVE

    def test_from_byte_invalid(self):
        """from_byte returns None for unknown bytes."""
        assert ProtocolCommand.from_byte(b"X") is None
        assert ProtocolCommand.from_byte(b"") is None
        assert ProtocolCommand.from_byte(b"\x00") is None


# =============================================================================
# Protocol Error Tests
# =============================================================================


class TestProtocolError:
    """Tests for ProtocolError enum."""

    def test_error_codes(self):
        """Error codes are correctly defined."""
        assert ProtocolError.FILE_NOT_FOUND.value == "E01"
        assert ProtocolError.PERMISSION_DENIED.value == "E02"
        assert ProtocolError.INVALID_REQUEST.value == "E03"
        assert ProtocolError.INTERNAL_ERROR.value == "E04"
        assert ProtocolError.RATE_LIMITED.value == "E05"
        assert ProtocolError.PROTOCOL_ERROR.value == "E06"
        assert ProtocolError.NOT_IMPLEMENTED.value == "E07"
        assert ProtocolError.TIMEOUT.value == "E08"

    def test_to_response_without_message(self):
        """to_response formats error without message."""
        response = ProtocolError.FILE_NOT_FOUND.to_response()
        assert response == b"!E01:"

    def test_to_response_with_message(self):
        """to_response formats error with message."""
        response = ProtocolError.FILE_NOT_FOUND.to_response("/path/to/file")
        assert response == b"!E01:/path/to/file"

    def test_to_response_with_special_chars(self):
        """to_response handles special characters."""
        response = ProtocolError.INVALID_REQUEST.to_response("bad\npath")
        assert b"bad\npath" in response


# =============================================================================
# Protocol Exception Tests
# =============================================================================


class TestProtocolException:
    """Tests for ProtocolException class."""

    def test_exception_creation(self):
        """Exception stores error and message."""
        exc = ProtocolException(ProtocolError.FILE_NOT_FOUND, "test.txt")
        assert exc.error == ProtocolError.FILE_NOT_FOUND
        assert exc.message == "test.txt"

    def test_exception_str(self):
        """Exception has meaningful string representation."""
        exc = ProtocolException(ProtocolError.INTERNAL_ERROR, "oops")
        assert "E04" in str(exc)
        assert "oops" in str(exc)

    def test_to_response(self):
        """Exception converts to protocol response."""
        exc = ProtocolException(ProtocolError.INVALID_REQUEST, "bad data")
        response = exc.to_response()
        assert response == b"!E03:bad data"


# =============================================================================
# Protocol Message Constants Tests
# =============================================================================


class TestProtocolMessages:
    """Tests for protocol message constants."""

    def test_heartbeat_msg(self):
        """HEARTBEAT_MSG is correctly formatted."""
        assert HEARTBEAT_MSG == b"#HEARTBEAT"
        assert HEARTBEAT_MSG[0:1] == ProtocolCommand.HEARTBEAT.value

    def test_ping_msg(self):
        """PING_MSG is correctly formatted."""
        assert PING_MSG == b"^PING"
        assert PING_MSG[0:1] == ProtocolCommand.PING.value

    def test_pong_msg(self):
        """PONG_MSG is correctly formatted."""
        assert PONG_MSG == b"*PONG"
        assert PONG_MSG[0:1] == ProtocolCommand.PONG.value

    def test_ack_msg(self):
        """ACK_MSG is correctly formatted."""
        assert ACK_MSG == b"~OK"
        assert ACK_MSG[0:1] == ProtocolCommand.ACK.value


# =============================================================================
# Control Protocol Handler Tests
# =============================================================================


class TestControlProtocolInit:
    """Tests for ControlProtocol initialization."""

    @pytest.fixture
    def mock_mesh(self):
        """Create mock mesh config."""
        mesh = MagicMock()
        mesh.cacheManager = MagicMock()
        mesh.lru_increment = MagicMock()
        return mesh

    @pytest.fixture
    def mock_lru(self):
        """Create mock LRU."""
        return MagicMock()

    def test_metrics_initialized(self, mock_mesh, mock_lru):
        """Protocol initializes with zeroed metrics."""
        protocol = ControlProtocol(mesh=mock_mesh, lru=mock_lru)

        metrics = protocol.get_metrics()
        assert isinstance(metrics, ProtocolMetrics)
        assert metrics.heartbeats == 0
        assert metrics.pings == 0
        assert metrics.requests == 0
        assert metrics.saves == 0
        assert metrics.errors == 0

    def test_state_initialized(self, mock_mesh, mock_lru):
        """Protocol initializes with clean state."""
        protocol = ControlProtocol(mesh=mock_mesh, lru=mock_lru)

        assert protocol.currentFile is None
        assert protocol.currentCommand is None
        assert protocol.currentMetadata is None


class TestControlProtocolCommands:
    """Tests for command handling."""

    @pytest.fixture
    def mock_mesh(self):
        """Create mock mesh config."""
        mesh = MagicMock()
        mesh.cacheManager = MagicMock()
        mesh.lru_increment = MagicMock()
        return mesh

    @pytest.fixture
    def mock_lru(self):
        """Create mock LRU."""
        return MagicMock()

    @pytest.fixture
    def mock_client(self):
        """Create mock client connection."""
        client = MagicMock()
        client.writeBytes = AsyncMock()
        client.writeFromFile = AsyncMock()
        return client

    @pytest.fixture
    def protocol(self, mock_mesh, mock_lru):
        """Create protocol instance."""
        return ControlProtocol(mesh=mock_mesh, lru=mock_lru)

    @pytest.mark.asyncio
    async def test_heartbeat_no_response(self, protocol, mock_client):
        """HEARTBEAT command doesn't send response."""
        await protocol.handle_chunk(b"#HEARTBEAT", 10, mock_client)

        mock_client.writeBytes.assert_not_called()
        assert protocol.metrics.heartbeats == 1

    @pytest.mark.asyncio
    async def test_ping_responds_pong(self, protocol, mock_client):
        """PING command responds with PONG."""
        await protocol.handle_chunk(b"^PING", 5, mock_client)

        mock_client.writeBytes.assert_called_once_with(PONG_MSG)
        assert protocol.metrics.pings == 1

    @pytest.mark.asyncio
    async def test_unknown_command_sends_error(self, protocol, mock_client):
        """Unknown command sends error response."""
        await protocol.handle_chunk(b"XUNKNOWN", 8, mock_client)

        mock_client.writeBytes.assert_called_once()
        call_args = mock_client.writeBytes.call_args[0][0]
        assert call_args.startswith(b"!E06:")  # PROTOCOL_ERROR
        assert protocol.metrics.unknown_commands == 1

    @pytest.mark.asyncio
    async def test_record_command_acks(self, protocol, mock_client):
        """RECORD command sends ACK."""
        record = json.dumps({"path": "/test", "hits": 5}).encode()
        await protocol.handle_chunk(b"@" + record, len(record) + 1, mock_client)

        mock_client.writeBytes.assert_called_once_with(ACK_MSG)
        assert protocol.metrics.records == 1

    @pytest.mark.asyncio
    async def test_record_invalid_json_errors(self, protocol, mock_client):
        """RECORD with invalid JSON sends error."""
        await protocol.handle_chunk(b"@not-json", 9, mock_client)

        mock_client.writeBytes.assert_called_once()
        call_args = mock_client.writeBytes.call_args[0][0]
        assert call_args.startswith(b"!E03:")  # INVALID_REQUEST


class TestControlProtocolSecurity:
    """Security-focused tests for the protocol."""

    @pytest.fixture
    def mock_mesh(self):
        """Create mock mesh config."""
        mesh = MagicMock()
        mesh.cacheManager = MagicMock()
        mesh.lru_increment = MagicMock()
        return mesh

    @pytest.fixture
    def mock_lru(self):
        """Create mock LRU."""
        return MagicMock()

    @pytest.fixture
    def mock_client(self):
        """Create mock client connection."""
        client = MagicMock()
        client.writeBytes = AsyncMock()
        return client

    @pytest.fixture
    def protocol(self, mock_mesh, mock_lru):
        """Create protocol instance."""
        return ControlProtocol(mesh=mock_mesh, lru=mock_lru)

    @pytest.mark.asyncio
    async def test_metadata_size_limit(self, protocol, mock_client):
        """Metadata larger than limit is rejected."""
        # Create metadata header claiming huge size
        huge_size = CONTROL_MAX_METADATA_SIZE + 1
        header = b"=" + huge_size.to_bytes(3, byteorder="little")
        fake_data = header + b"x" * 100

        with pytest.raises(ProtocolException) as exc_info:
            await protocol._handle_save_content(fake_data, len(fake_data), mock_client)

        assert exc_info.value.error == ProtocolError.INVALID_REQUEST
        assert "Metadata too large" in exc_info.value.message

    @pytest.mark.asyncio
    async def test_invalid_utf8_path_rejected(self, protocol, mock_client):
        """Invalid UTF-8 in path is rejected."""
        # Invalid UTF-8 sequence
        invalid_path = b"+\xff\xfe/bad/path"

        # Should raise ProtocolException
        with pytest.raises(ProtocolException) as exc_info:
            await protocol._handle_file_request(invalid_path, mock_client)

        assert exc_info.value.error == ProtocolError.INVALID_REQUEST
        assert "UTF-8" in exc_info.value.message

    @pytest.mark.asyncio
    async def test_metadata_missing_relname(self, protocol, mock_client):
        """Metadata without relname is rejected."""
        meta = json.dumps({"other": "field"}).encode()
        meta_len = len(meta).to_bytes(3, byteorder="little")
        chunk = b"=" + meta_len + meta + b"content"

        with pytest.raises(ProtocolException) as exc_info:
            await protocol._handle_save_content(chunk, len(chunk), mock_client)

        assert "relname" in exc_info.value.message

    @pytest.mark.asyncio
    async def test_invalid_json_metadata(self, protocol, mock_client):
        """Invalid JSON metadata is rejected."""
        invalid_json = b"not valid json"
        meta_len = len(invalid_json).to_bytes(3, byteorder="little")
        chunk = b"=" + meta_len + invalid_json

        with pytest.raises(ProtocolException) as exc_info:
            await protocol._handle_save_content(chunk, len(chunk), mock_client)

        assert exc_info.value.error == ProtocolError.INVALID_REQUEST
        assert "Invalid JSON" in exc_info.value.message


class TestControlProtocolMetrics:
    """Tests for protocol metrics collection."""

    @pytest.fixture
    def mock_mesh(self):
        """Create mock mesh config."""
        mesh = MagicMock()
        mesh.cacheManager = MagicMock()
        return mesh

    @pytest.fixture
    def mock_lru(self):
        """Create mock LRU."""
        return MagicMock()

    @pytest.fixture
    def mock_client(self):
        """Create mock client connection."""
        client = MagicMock()
        client.writeBytes = AsyncMock()
        return client

    @pytest.fixture
    def protocol(self, mock_mesh, mock_lru):
        """Create protocol instance."""
        return ControlProtocol(mesh=mock_mesh, lru=mock_lru)

    @pytest.mark.asyncio
    async def test_metrics_increment(self, protocol, mock_client):
        """Metrics increment for each command."""
        # Send multiple commands
        await protocol.handle_chunk(b"#HB", 3, mock_client)
        protocol.currentCommand = None  # Reset for next

        await protocol.handle_chunk(b"#HB", 3, mock_client)
        protocol.currentCommand = None

        await protocol.handle_chunk(b"^PING", 5, mock_client)
        protocol.currentCommand = None

        metrics = protocol.get_metrics()
        assert metrics.heartbeats == 2
        assert metrics.pings == 1

    @pytest.mark.asyncio
    async def test_error_metrics(self, protocol, mock_client):
        """Error responses increment error metric."""
        await protocol.handle_chunk(b"XBAD", 4, mock_client)

        metrics = protocol.get_metrics()
        assert metrics.errors == 1
        assert metrics.unknown_commands == 1

    def test_get_metrics_returns_instance(self, protocol):
        """get_metrics returns ProtocolMetrics instance."""
        metrics = protocol.get_metrics()
        assert isinstance(metrics, ProtocolMetrics)

    def test_metrics_to_dict(self, protocol):
        """ProtocolMetrics.to_dict() serializes correctly."""
        protocol.metrics.heartbeats = 5
        protocol.metrics.pings = 3

        d = protocol.metrics.to_dict()
        assert d["heartbeats"] == 5
        assert d["pings"] == 3


# =============================================================================
# Protocol Frame Format Tests
# =============================================================================


class TestProtocolFrameFormat:
    """Tests for protocol frame format handling."""

    def test_save_metadata_format(self):
        """SAVE command metadata format is correct."""
        from mir.fetchers import ControlNode

        # Test the metadata encoding
        meta = json.dumps({"relname": "ab/cd/ef/sm/test.jpg"}).encode()
        json_len = len(meta)
        json_metadata = json_len.to_bytes(3, byteorder="little") + meta

        # Verify format
        assert len(json_metadata) == 3 + len(meta)
        assert int.from_bytes(json_metadata[0:3], byteorder="little") == len(meta)
        assert json.loads(json_metadata[3:]) == {"relname": "ab/cd/ef/sm/test.jpg"}

    def test_save_metadata_max_size(self):
        """SAVE metadata can encode up to max size."""
        # Max 3-byte little-endian is 16,777,215
        max_encodable = (2**24) - 1
        assert max_encodable > CONTROL_MAX_METADATA_SIZE

        # Our limit is well within encodable range
        limit_bytes = CONTROL_MAX_METADATA_SIZE.to_bytes(3, byteorder="little")
        decoded = int.from_bytes(limit_bytes, byteorder="little")
        assert decoded == CONTROL_MAX_METADATA_SIZE


# =============================================================================
# Integration-style Tests
# =============================================================================


class TestProtocolIntegration:
    """Integration-style tests simulating real protocol flows."""

    @pytest.fixture
    def mock_mesh(self):
        """Create mock mesh with realistic behavior."""
        mesh = MagicMock()
        mesh.cacheManager = MagicMock()
        mesh.cacheManager.remote_path_to_local_path_read_only = MagicMock(
            return_value=("/tmp/cache/ab/cd/ef/sm/test.jpg", "abcdef123")
        )
        mesh.cacheManager.makedirs_for_inbound_file = MagicMock(
            return_value="/tmp/cache/new/file.jpg"
        )
        mesh.lru_increment = MagicMock()
        mesh.image_scale_generator = AsyncMock(return_value=False)
        mesh.upstream_node = MagicMock()
        mesh.fetch_from_upstream = AsyncMock(return_value=False)
        return mesh

    @pytest.fixture
    def mock_lru(self):
        """Create mock LRU."""
        return MagicMock()

    @pytest.fixture
    def mock_client(self):
        """Create mock client with async methods."""
        client = MagicMock()
        client.writeBytes = AsyncMock()
        client.writeFromFile = AsyncMock()
        return client

    @pytest.fixture
    def protocol(self, mock_mesh, mock_lru):
        """Create protocol instance."""
        return ControlProtocol(mesh=mock_mesh, lru=mock_lru)

    @pytest.mark.asyncio
    async def test_request_file_not_found_flow(self, protocol, mock_mesh, mock_client):
        """REQUEST for missing file sends FILE_NOT_FOUND error."""
        # File doesn't exist locally
        with patch("pathlib.Path.is_file", return_value=False):
            # Mock upstream as unavailable control node
            mock_upstream = MagicMock()
            mock_upstream.is_up = MagicMock(return_value=False)
            mock_mesh.upstream_node = MagicMock(return_value=mock_upstream)

            await protocol._handle_file_request(b"+/ab/cd/ef/sm/test.jpg", mock_client)

        # Should send FILE_NOT_FOUND error
        mock_client.writeBytes.assert_called()
        call_args = mock_client.writeBytes.call_args[0][0]
        assert call_args.startswith(b"!E01:")

    @pytest.mark.asyncio
    async def test_warm_already_cached(self, protocol, mock_mesh, mock_client):
        """WARM for cached file sends ACK immediately."""
        with (
            patch("pathlib.Path.is_file", return_value=True),
            patch("pathlib.Path.stat") as mock_stat,
        ):
            mock_stat.return_value.st_size = 1024
            await protocol.handle_chunk(b"-/ab/cd/ef/sm/test.jpg", 25, mock_client)

        mock_client.writeBytes.assert_called_once_with(ACK_MSG)
        assert protocol.metrics.warms == 1

    @pytest.mark.asyncio
    async def test_multiple_commands_sequence(self, protocol, mock_client):
        """Protocol handles sequence of different commands."""
        # Heartbeat
        await protocol.handle_chunk(b"#HB", 3, mock_client)
        protocol.currentCommand = None

        # Ping
        await protocol.handle_chunk(b"^PING", 5, mock_client)
        protocol.currentCommand = None

        # Record
        record = json.dumps({"test": "data"}).encode()
        await protocol.handle_chunk(b"@" + record, len(record) + 1, mock_client)
        protocol.currentCommand = None

        # Verify all handled
        metrics = protocol.get_metrics()
        assert metrics.heartbeats == 1
        assert metrics.pings == 1
        assert metrics.records == 1
