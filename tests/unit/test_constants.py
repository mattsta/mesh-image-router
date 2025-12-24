"""Unit tests for mir.constants module.

Tests for constants and size definitions.
"""

from __future__ import annotations

import pytest

from mir.constants import (
    CONTROL_CONTENT_BYTE_LEN,
    MAX_EXPIRES_HEADERS,
    RSIZES,
    SHORT_EXPIRES_HEADERS,
    SIZES,
)


class TestSizes:
    """Tests for SIZES constant."""

    def test_sizes_is_dict(self):
        """SIZES should be a dictionary."""
        assert isinstance(SIZES, dict)

    def test_has_expected_sizes(self):
        """Should have all expected size tiers."""
        expected = ["sm", "md", "lg", "gr", "bg", "2k", "4k", "8k", "orig", "original"]
        for size in expected:
            assert size in SIZES, f"Missing size: {size}"

    def test_sizes_are_tuples(self):
        """Each size should be a (width, height) tuple."""
        for name, dims in SIZES.items():
            assert isinstance(dims, tuple), f"{name} should be tuple"
            assert len(dims) == 2, f"{name} should have 2 elements"

    def test_sizes_are_positive(self):
        """All dimensions should be positive."""
        for name, (width, height) in SIZES.items():
            assert width > 0, f"{name} width should be positive"
            assert height > 0, f"{name} height should be positive"

    def test_sizes_increase(self):
        """Sizes should generally increase (except special ones)."""
        ordered = ["sm", "md", "lg", "gr", "bg", "2k", "4k", "8k"]
        for i in range(len(ordered) - 1):
            curr = SIZES[ordered[i]]
            next_ = SIZES[ordered[i + 1]]
            # At least one dimension should increase
            assert curr[0] <= next_[0] or curr[1] <= next_[1], (
                f"{ordered[i]} should be <= {ordered[i + 1]}"
            )

    def test_orig_and_original_are_special(self):
        """orig and original should have very large dimensions."""
        assert SIZES["orig"][0] > 1_000_000
        assert SIZES["original"][0] > 1_000_000_000

    def test_sm_is_smallest(self):
        """sm should be the smallest regular size."""
        sm_width = SIZES["sm"][0]
        for name in ["md", "lg", "gr", "bg", "2k", "4k", "8k"]:
            assert SIZES[name][0] >= sm_width


class TestRsizes:
    """Tests for RSIZES constant."""

    def test_rsizes_is_list(self):
        """RSIZES should be a list."""
        assert isinstance(RSIZES, list)

    def test_rsizes_has_tuples(self):
        """RSIZES should contain (int, str) tuples."""
        for item in RSIZES:
            assert isinstance(item, tuple)
            assert len(item) == 2
            assert isinstance(item[0], int)
            assert isinstance(item[1], str)

    def test_rsizes_matches_sizes(self):
        """RSIZES should match SIZES entries."""
        for width, name in RSIZES:
            assert name in SIZES
            assert SIZES[name][0] == width

    def test_rsizes_is_sorted(self):
        """RSIZES should be sorted by width for bisect."""
        widths = [w for w, _n in RSIZES]
        assert widths == sorted(widths)


class TestHeaders:
    """Tests for HTTP header constants."""

    def test_short_expires_has_cache_control(self):
        """SHORT_EXPIRES_HEADERS should have Cache-Control."""
        assert "Cache-Control" in SHORT_EXPIRES_HEADERS

    def test_short_expires_is_short(self):
        """Short expires should be <= 60 seconds."""
        cc = SHORT_EXPIRES_HEADERS["Cache-Control"]
        # Parse max-age value
        import re

        match = re.search(r"max-age=(\d+)", cc)
        assert match
        max_age = int(match.group(1))
        assert max_age <= 60

    def test_short_expires_has_cors(self):
        """SHORT_EXPIRES_HEADERS should have CORS header."""
        assert "Access-Control-Allow-Origin" in SHORT_EXPIRES_HEADERS
        assert SHORT_EXPIRES_HEADERS["Access-Control-Allow-Origin"] == "*"

    def test_max_expires_has_cache_control(self):
        """MAX_EXPIRES_HEADERS should have Cache-Control."""
        assert "Cache-Control" in MAX_EXPIRES_HEADERS

    def test_max_expires_is_long(self):
        """Max expires should be very long (immutable content)."""
        cc = MAX_EXPIRES_HEADERS["Cache-Control"]
        import re

        match = re.search(r"max-age=(\d+)", cc)
        assert match
        max_age = int(match.group(1))
        # Should be at least 1 year (31536000 seconds)
        assert max_age >= 31536000

    def test_max_expires_is_immutable(self):
        """MAX_EXPIRES_HEADERS should include immutable."""
        cc = MAX_EXPIRES_HEADERS["Cache-Control"]
        assert "immutable" in cc

    def test_max_expires_has_cors(self):
        """MAX_EXPIRES_HEADERS should have CORS header."""
        assert "Access-Control-Allow-Origin" in MAX_EXPIRES_HEADERS
        assert MAX_EXPIRES_HEADERS["Access-Control-Allow-Origin"] == "*"

    def test_both_have_server_header(self):
        """Both header sets should have Server header."""
        assert "Server" in SHORT_EXPIRES_HEADERS
        assert "Server" in MAX_EXPIRES_HEADERS


class TestControlContentByteLen:
    """Tests for CONTROL_CONTENT_BYTE_LEN constant."""

    def test_is_positive_integer(self):
        """Should be a positive integer."""
        assert isinstance(CONTROL_CONTENT_BYTE_LEN, int)
        assert CONTROL_CONTENT_BYTE_LEN > 0

    def test_is_reasonable_size(self):
        """Should be reasonable for frame length prefix."""
        # Typically 1-8 bytes for length prefix
        assert CONTROL_CONTENT_BYTE_LEN <= 8

    def test_value_is_five(self):
        """Current implementation uses 5 bytes."""
        assert CONTROL_CONTENT_BYTE_LEN == 5

    def test_can_represent_large_messages(self):
        """5 bytes should represent messages up to ~1TB."""
        max_value = (256**CONTROL_CONTENT_BYTE_LEN) - 1
        # 5 bytes = 2^40 - 1 = ~1TB
        assert max_value > 1_000_000_000_000
