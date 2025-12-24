"""Admin API authentication decorator.

Provides authentication for admin endpoints using admin API keys.
"""

import asyncio
from collections.abc import Callable
from functools import wraps

from aiohttp import web
from loguru import logger

from .. import config
from ..config_loader import AdminKey


def require_admin_auth(handler: Callable) -> Callable:
    """Decorator for admin endpoint authentication.

    Validates admin API key from Authorization header.
    Supports "Bearer <key>" format or raw key.

    Throttles failed attempts with 3-second delay (like upload auth).

    Args:
        handler: Async handler function

    Returns:
        Wrapped handler with auth check

    Raises:
        web.HTTPUnauthorized: If authentication fails
    """

    @wraps(handler)
    async def wrapped(self, req: web.Request) -> web.Response:
        """Wrapped handler with authentication."""
        auth_header = req.headers.get("Authorization", "")

        # Extract key from header
        if auth_header.startswith("Bearer "):
            key_str = auth_header[7:].strip()
        elif auth_header:
            key_str = auth_header.strip()
        else:
            key_str = ""

        # Create typed key for comparison
        key = AdminKey(key_str) if key_str else None

        # Validate key
        if not key or key not in config.ADMIN_KEYS:
            logger.warning(
                "Admin auth failed from {}",
                req.remote or "unknown",
            )
            # Throttle failed attempts
            await asyncio.sleep(3)
            raise web.HTTPUnauthorized(text="Admin authentication failed\n")

        # Call original handler
        return await handler(self, req)

    return wrapped
