"""HTTP client for MIR admin API.

Provides a Python client for calling admin endpoints.
"""

from __future__ import annotations

from typing import NewType

import httpx

from ..config_loader import AdminKey

# Type for admin API responses
AdminResponse = NewType("AdminResponse", dict)


class AdminClientError(Exception):
    """Raised when admin API request fails."""

    pass


class AdminClient:
    """HTTP client for MIR admin API.

    Handles authentication and communication with admin endpoints.

    Attributes:
        base_url: Base URL for admin API (e.g., "http://localhost:8080")
        api_key: Admin API key for authentication
        client: HTTPX client with auth headers
    """

    def __init__(self, host: str, port: int = 8080, api_key: AdminKey | None = None):
        """Initialize admin client.

        Args:
            host: Hostname or IP address
            port: Port number (default: 8080)
            api_key: Admin API key for authentication
        """
        self.base_url = f"http://{host}:{port}"

        headers = {}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        self.client = httpx.Client(headers=headers, timeout=30.0)

    def _request(self, method: str, path: str, **kwargs) -> AdminResponse:
        """Make authenticated request to admin API.

        Args:
            method: HTTP method (GET, POST, DELETE, etc.)
            path: API path (e.g., "/admin/cache/stats")
            **kwargs: Additional arguments for httpx

        Returns:
            AdminResponse (typed dict) with JSON response

        Raises:
            AdminClientError: If request fails
        """
        url = self.base_url + path

        try:
            response = self.client.request(method, url, **kwargs)
            response.raise_for_status()
            return AdminResponse(response.json())

        except httpx.HTTPError as e:
            raise AdminClientError(f"Request failed: {e}")

    def get_cache_stats(self) -> AdminResponse:
        """GET /admin/cache/stats - Get cache statistics."""
        return self._request("GET", "/admin/cache/stats")

    def inspect_content(self, content_id: str) -> AdminResponse:
        """GET /admin/cache/inspect/{contentId} - Inspect content location."""
        return self._request("GET", f"/admin/cache/inspect/{content_id}")

    def purge_content(self, content_id: str, propagate: bool = True) -> AdminResponse:
        """DELETE /admin/cache/purge/{contentId} - Purge content."""
        return self._request(
            "DELETE",
            f"/admin/cache/purge/{content_id}",
            params={"propagate": str(propagate).lower()},
        )

    def purge_prefix(self, prefix: str, propagate: bool = True) -> AdminResponse:
        """POST /admin/cache/purge-prefix - Purge by prefix."""
        return self._request(
            "POST",
            "/admin/cache/purge-prefix",
            json={"prefix": prefix, "propagate": propagate},
        )

    def warm_content(self, content_ids: list[str]) -> AdminResponse:
        """POST /admin/cache/warm - Batch cache warming."""
        return self._request(
            "POST", "/admin/cache/warm", json={"content_ids": content_ids}
        )

    def get_peer_status(self) -> AdminResponse:
        """GET /admin/peers/status - Get peer connection health."""
        return self._request("GET", "/admin/peers/status")

    def get_protocol_metrics(self) -> AdminResponse:
        """GET /admin/protocol/metrics - Get protocol metrics."""
        return self._request("GET", "/admin/protocol/metrics")

    def get_hot_items(self, limit: int = 100) -> AdminResponse:
        """GET /admin/hot-items - Get currently hot content items."""
        return self._request("GET", "/admin/hot-items", params={"limit": limit})

    def close(self) -> None:
        """Close the HTTP session."""
        self.session.close()
