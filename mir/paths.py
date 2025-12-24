"""Path types and utilities for secure path handling.

This module provides custom string subclasses that enforce path security
constraints at construction time, preventing path injection attacks.
"""

from __future__ import annotations

from typing import NewType

# Type aliases for semantic clarity
PublicWebPath = NewType("PublicWebPath", str)
ContentId = NewType("ContentId", str)
WebId = NewType("WebId", str)


class FullSystemPath(str):
    """A string class guaranteeing an absolute path with no parent directory escapes.

    Validates at construction time that:
    - Path starts with '/' (absolute path)
    - Path contains no '..' components (no directory traversal)

    Raises:
        AssertionError: If path is not absolute or contains '..'
    """

    def __new__(cls, content: str) -> FullSystemPath:
        if not content:
            raise ValueError("Path cannot be empty")
        if content[0] != "/":
            raise ValueError(f"Full paths must be absolute! Got: {content}")
        if ".." in content:
            raise ValueError(f"Path cannot contain '..': {content}")
        return super().__new__(cls, content)


class LocalFullSystemPath(FullSystemPath):
    """Represents a file path directly usable on the local machine.

    Inherits all validation from FullSystemPath. Used to distinguish
    between paths that reference the local filesystem vs remote paths.
    """

    def extract_content_id(self) -> ContentId | None:
        """Extract content ID from sharded cache path.

        Path format: .../ab/cd/ef/size/contentId.ext

        Returns:
            ContentId if extraction succeeds, None otherwise
        """
        try:
            path = Path(self)
            content_id_str = path.stem

            # Valid content IDs are at least 6 chars (for sharding: ab/cd/ef)
            if len(content_id_str) >= 6:
                return ContentId(content_id_str)

        except Exception:
            pass

        return None


class RemoteFullSystemPath(FullSystemPath):
    """An inbound off-system path that will be converted to a local path.

    Inherits all validation from FullSystemPath. Used for paths received
    from peer nodes that need to be mapped to local filesystem locations.
    """

    pass


class RelativeSystemPath(str):
    """A string class representing a relative path with security validation.

    Validates at construction time that:
    - Path does not start with '/' (relative path)
    - Path contains no '..' components (no directory traversal)

    Used for cross-system path references where only the final path
    components are relevant (e.g., content sharding paths).

    Raises:
        AssertionError: If path is absolute or contains '..'
    """

    def __new__(cls, content: str) -> RelativeSystemPath:
        if not content:
            raise ValueError("Path cannot be empty")
        if content[0] == "/":
            raise ValueError(f"Relative paths must not be absolute! Got: {content}")
        if ".." in content:
            raise ValueError(f"Path cannot contain '..': {content}")
        return super().__new__(cls, content)


def full_path_to_relative_prefix_path_and_content_id(
    full_path: FullSystemPath,
) -> tuple[RelativeSystemPath, ContentId]:
    """Extract the last 5 path components and content ID from a full path.

    The MIR storage layout uses the pattern:
        {prefix}/{shard1}/{shard2}/{shard3}/{size}/{contentId}.{ext}

    This function extracts:
    - The relative path (last 5 components): shard1/shard2/shard3/size/filename
    - The content ID: filename without extension

    Args:
        full_path: Absolute path to a content file

    Returns:
        Tuple of (relative_path, content_id)

    Example:
        >>> full_path_to_relative_prefix_path_and_content_id(
        ...     FullSystemPath("/mnt/cache/df/fg/hj/md/dfghjkjjifadjlkfdas.jpg")
        ... )
        (RelativeSystemPath("df/fg/hj/md/dfghjkjjifadjlkfdas.jpg"), ContentId("dfghjkjjifadjlkfdas"))
    """
    parts = full_path.split("/")
    combined = "/".join(parts[-5:])

    # Note: not using os.path.splitext() here because we know our
    # content-addressed filenames don't have any dots, and
    # str.split() is 670% faster than os.path.splitext()
    return RelativeSystemPath(combined), ContentId(parts[-1].split(".")[0])
