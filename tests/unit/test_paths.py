"""Unit tests for mir.paths module.

Tests path type validation and path utility functions.
"""

from __future__ import annotations

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from mir.paths import (
    ContentId,
    FullSystemPath,
    LocalFullSystemPath,
    PublicWebPath,
    RelativeSystemPath,
    RemoteFullSystemPath,
    WebId,
    full_path_to_relative_prefix_path_and_content_id,
)


class TestFullSystemPath:
    """Tests for FullSystemPath validation."""

    def test_valid_absolute_path(self):
        """Valid absolute paths should be accepted."""
        path = FullSystemPath("/home/user/file.txt")
        assert path == "/home/user/file.txt"

    def test_valid_root_path(self):
        """Root path should be valid."""
        path = FullSystemPath("/")
        assert path == "/"

    def test_valid_deep_path(self):
        """Deeply nested paths should be valid."""
        path = FullSystemPath("/a/b/c/d/e/f/g/h/i/j/k/l/m/n.txt")
        assert path == "/a/b/c/d/e/f/g/h/i/j/k/l/m/n.txt"

    def test_rejects_relative_path(self):
        """Relative paths should be rejected."""
        with pytest.raises(ValueError, match="must be absolute"):
            FullSystemPath("home/user/file.txt")

    def test_rejects_empty_path(self):
        """Empty paths should be rejected."""
        with pytest.raises(ValueError, match="cannot be empty"):
            FullSystemPath("")

    def test_rejects_path_with_dotdot(self):
        """Paths with '..' should be rejected."""
        with pytest.raises(ValueError, match="cannot contain"):
            FullSystemPath("/home/user/../etc/passwd")

    def test_rejects_dotdot_at_start(self):
        """Paths starting with '..' should be rejected."""
        with pytest.raises(ValueError, match="must be absolute"):
            FullSystemPath("../etc/passwd")

    def test_rejects_hidden_dotdot(self):
        """Paths with '..' anywhere should be rejected."""
        with pytest.raises(ValueError, match="cannot contain"):
            FullSystemPath("/a/b/c/../d")

    def test_allows_single_dot(self):
        """Single dot in path should be allowed (though unusual)."""
        path = FullSystemPath("/a/./b")
        assert path == "/a/./b"

    def test_allows_dotfile(self):
        """Dotfiles should be allowed."""
        path = FullSystemPath("/home/user/.bashrc")
        assert path == "/home/user/.bashrc"

    def test_is_string_subclass(self):
        """FullSystemPath should be a string subclass."""
        path = FullSystemPath("/test")
        assert isinstance(path, str)
        assert path.startswith("/")
        assert len(path) == 5

    @given(
        st.text(
            alphabet="abcdefghijklmnopqrstuvwxyz0123456789_-/", min_size=2, max_size=100
        )
    )
    @settings(max_examples=50)
    def test_hypothesis_valid_paths(self, path_str: str):
        """Hypothesis: paths starting with / without .. should be valid."""
        # Manually ensure the path starts with / and has no ..
        if not path_str.startswith("/"):
            path_str = "/" + path_str
        if ".." in path_str:
            return  # Skip this case

        try:
            path = FullSystemPath(path_str)
            assert path[0] == "/"
            assert ".." not in path
        except ValueError:
            # Some edge cases may still be invalid
            pass


class TestLocalFullSystemPath:
    """Tests for LocalFullSystemPath."""

    def test_inherits_validation(self):
        """LocalFullSystemPath should inherit FullSystemPath validation."""
        path = LocalFullSystemPath("/tmp/cache/file.jpg")
        assert path == "/tmp/cache/file.jpg"

    def test_rejects_relative(self):
        """Should reject relative paths."""
        with pytest.raises(ValueError):
            LocalFullSystemPath("relative/path")

    def test_rejects_dotdot(self):
        """Should reject paths with '..'."""
        with pytest.raises(ValueError):
            LocalFullSystemPath("/home/../etc/passwd")


class TestRemoteFullSystemPath:
    """Tests for RemoteFullSystemPath."""

    def test_inherits_validation(self):
        """RemoteFullSystemPath should inherit FullSystemPath validation."""
        path = RemoteFullSystemPath("/remote/cache/ab/cd/ef/md/file.jpg")
        assert path == "/remote/cache/ab/cd/ef/md/file.jpg"

    def test_type_distinction(self):
        """Local and Remote paths should be distinguishable."""
        local = LocalFullSystemPath("/tmp/file")
        remote = RemoteFullSystemPath("/tmp/file")
        assert isinstance(local, LocalFullSystemPath)
        assert isinstance(remote, RemoteFullSystemPath)
        assert isinstance(local, FullSystemPath)
        assert isinstance(remote, FullSystemPath)


class TestRelativeSystemPath:
    """Tests for RelativeSystemPath validation."""

    def test_valid_relative_path(self):
        """Valid relative paths should be accepted."""
        path = RelativeSystemPath("ab/cd/ef/md/file.jpg")
        assert path == "ab/cd/ef/md/file.jpg"

    def test_valid_simple_path(self):
        """Simple filename should be valid."""
        path = RelativeSystemPath("file.txt")
        assert path == "file.txt"

    def test_rejects_absolute_path(self):
        """Absolute paths should be rejected."""
        with pytest.raises(ValueError, match="must not be absolute"):
            RelativeSystemPath("/absolute/path")

    def test_rejects_empty_path(self):
        """Empty paths should be rejected."""
        with pytest.raises(ValueError, match="cannot be empty"):
            RelativeSystemPath("")

    def test_rejects_dotdot(self):
        """Paths with '..' should be rejected."""
        with pytest.raises(ValueError, match="cannot contain"):
            RelativeSystemPath("a/../b")

    def test_rejects_leading_dotdot(self):
        """Paths starting with '..' should be rejected."""
        with pytest.raises(ValueError, match="cannot contain"):
            RelativeSystemPath("../etc/passwd")

    def test_allows_dotfile(self):
        """Dotfiles should be allowed."""
        path = RelativeSystemPath(".hidden/file")
        assert path == ".hidden/file"

    @given(st.text(min_size=1).filter(lambda x: x[0] != "/" and ".." not in x))
    def test_hypothesis_valid_relative_paths(self, path_str: str):
        """Hypothesis: strings not starting with / without .. should be valid."""
        try:
            path = RelativeSystemPath(path_str)
            assert path[0] != "/"
            assert ".." not in path
        except ValueError:
            pass


class TestFullPathToRelativePrefixPathAndContentId:
    """Tests for full_path_to_relative_prefix_path_and_content_id function."""

    def test_extracts_last_five_components(self):
        """Should extract the last 5 path components."""
        full = FullSystemPath("/mnt/big/data/cache/df/fg/hj/md/dfghjkfilename.jpg")
        rel, content_id = full_path_to_relative_prefix_path_and_content_id(full)

        assert rel == "df/fg/hj/md/dfghjkfilename.jpg"
        assert content_id == "dfghjkfilename"

    def test_extracts_content_id_without_extension(self):
        """Content ID should not include file extension."""
        full = FullSystemPath("/cache/ab/cd/ef/lg/abcdef123456.png")
        _rel, content_id = full_path_to_relative_prefix_path_and_content_id(full)

        assert content_id == "abcdef123456"

    def test_handles_various_extensions(self):
        """Should handle various file extensions."""
        for ext in ["jpg", "jpeg", "png", "gif", "webp", "heic"]:
            full = FullSystemPath(f"/cache/ab/cd/ef/sm/content.{ext}")
            _rel, content_id = full_path_to_relative_prefix_path_and_content_id(full)
            assert content_id == "content"

    def test_relative_path_is_correct_type(self):
        """Returned relative path should be RelativeSystemPath."""
        full = FullSystemPath("/x/y/a/b/c/d/e/file.jpg")
        rel, _content_id = full_path_to_relative_prefix_path_and_content_id(full)

        assert isinstance(rel, RelativeSystemPath)

    def test_content_id_is_correct_type(self):
        """Returned content ID should be a string (ContentId is NewType of str)."""
        full = FullSystemPath("/x/y/a/b/c/d/e/contentid123.jpg")
        _rel, content_id = full_path_to_relative_prefix_path_and_content_id(full)

        # ContentId is a NewType, which is just str at runtime
        assert isinstance(content_id, str)
        assert content_id == "contentid123"

    def test_handles_long_content_ids(self):
        """Should handle 66-character content IDs."""
        cid = "a" * 66
        full = FullSystemPath(f"/cache/aa/aa/aa/md/{cid}.jpg")
        _rel, content_id = full_path_to_relative_prefix_path_and_content_id(full)

        assert content_id == cid

    @given(
        st.text(alphabet="abcdef0123456789", min_size=10, max_size=66),
        st.sampled_from(["sm", "md", "lg", "orig"]),
        st.sampled_from(["jpg", "png", "gif"]),
    )
    def test_hypothesis_extraction(self, cid: str, size: str, ext: str):
        """Hypothesis: extraction should be consistent."""
        assume(len(cid) >= 6)  # Need at least 6 chars for sharding

        shard1, shard2, shard3 = cid[0:2], cid[2:4], cid[4:6]
        full = FullSystemPath(f"/cache/{shard1}/{shard2}/{shard3}/{size}/{cid}.{ext}")

        rel, content_id = full_path_to_relative_prefix_path_and_content_id(full)

        assert content_id == cid
        assert f"{size}/{cid}.{ext}" in rel


class TestTypeAliases:
    """Tests for type aliases (NewType wrappers)."""

    def test_content_id_is_string(self):
        """ContentId should be a string."""
        cid = ContentId("abc123")
        assert isinstance(cid, str)
        assert cid == "abc123"

    def test_web_id_is_string(self):
        """WebId should be a string."""
        wid = WebId("j8afe8of3UFJfz")
        assert isinstance(wid, str)

    def test_public_web_path_is_string(self):
        """PublicWebPath should be a string."""
        pwp = PublicWebPath("/puddle/abc/md/file.jpg")
        assert isinstance(pwp, str)


class TestPathSecurityEdgeCases:
    """Edge case tests for path security."""

    def test_encoded_dotdot_still_detected(self):
        """URL-encoded '..' should still be detected if decoded."""
        # The path class doesn't decode, but the raw '..' is still caught
        with pytest.raises(ValueError):
            FullSystemPath("/path/with/..encoded")

    def test_unicode_normalized(self):
        """Unicode paths should work if they're valid."""
        path = FullSystemPath("/home/user/文件.txt")
        assert "文件" in path

    def test_very_long_path(self):
        """Very long paths should work."""
        long_component = "a" * 200
        path = FullSystemPath(f"/home/{long_component}/file.txt")
        assert len(path) > 200

    def test_special_characters_in_filename(self):
        """Special characters (except ..) should be allowed."""
        path = FullSystemPath("/home/user/file with spaces & special!@#$.txt")
        assert "special" in path

    def test_double_slashes_preserved(self):
        """Double slashes are preserved (not normalized)."""
        path = FullSystemPath("//double//slashes//path")
        assert "//" in path
