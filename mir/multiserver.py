#!/usr/bin/env python3

import asyncio
from typing import Any

from aiohttp import web


async def createAiohttpServers(
    hostsPorts: list[tuple[str, int] | str], routes: Any
) -> list[Any]:
    """Create aiohttp servers with reusable network binding under Linux.

    'hostsPorts' is a list of (ip, port) or "/tmp/unix.sock"
    'routes' is an aiohttp routes collection.

    Returns a list of coroutines to start serving the 'routes' input.
    (the default asyncio.web.run_app() embeds starting the event loop,
     so we can't use it for running alongside our own async coroutines)

    The type system is too specific to allow list[asyncio.base_events.Server]
    to have its elements passed to asyncio.create_task(x), so we leave them as
    Any for now.
    """
    # TODO: also create a launcher for Low Level server without any routes:
    # https://docs.aiohttp.org/en/stable/web_lowlevel.html#aiohttp-web-lowlevel
    app = web.Application()
    app.add_routes(routes)

    # we must await .setup() because it is what populates
    # the 'runner.server' field we use below.
    # also, all severs can share the same runner.server instance
    runner = web.AppRunner(app)
    await runner.setup()

    loop = asyncio.get_event_loop()
    servers: list[asyncio.base_events.Server] = []
    for hp in hostsPorts:
        # check for (ip, port) pairs
        # create_server() accepts ipv4, ipv6, and hostnames to resolve as hosts
        # (or, if path with number, launch sockets incremented by integer)
        if isinstance(hp, tuple):
            host, port = hp
            servers.append(
                loop.create_server(
                    protocol_factory=runner.server,  # type: ignore
                    host=host,
                    port=port,
                    backlog=768,
                    reuse_port=True,
                )
            )
        elif isinstance(hp, str):
            # unix socket paths
            path = hp
            servers.append(
                loop.create_unix_server(
                    protocol_factory=runner.server,  # type: ignore
                    path=path,
                    backlog=768,
                )
            )
        else:
            raise Exception(f"Unknown listen request? Asked for: {hp}")

    return servers


if __name__ == "__main__":
    import os
    import time
    from pathlib import Path

    shortExpires = {"Cache-Control": "max-age=30", "Server": "srv/4"}

    maxExpires = {
        "Cache-Control": "max-age=315360000",
        "Expires": "Thu, 31 Dec 2037 23:55:55 GMT",
        "Server": "srv/4",
    }

    routes = web.RouteTableDef()

    @routes.get("/")
    @routes.get("/{name}")
    async def handle(request: web.Request) -> web.Response:
        name = request.match_info.get("name", "Anonymous")
        pid = os.getpid()
        text = f"{time.time():.2f}: Hello {name}! Process {pid} is treating you {request.path}\n"
        return web.Response(text=text, headers=maxExpires)

    @routes.get("/file/{fpath}")
    async def fromFile(r: web.Request) -> web.FileResponse:
        # usePath = r.path
        usePath = r.match_info.get("fpath") or ""
        # print(f"requesting file: {usePath}")

        # this works, but Path(x).exists() is 3.5x slower than os.path.exists()
        p = Path(usePath)
        if not p.exists():
            raise web.HTTPNotFound(headers=shortExpires)

        return web.FileResponse(path=p, headers=maxExpires)

    async def startServer() -> None:
        servers = await createAiohttpServers(
            [("127.0.0.1", 8882)],
            routes,
        )

        for s in servers:
            asyncio.create_task(s)

    loop = asyncio.get_event_loop()
    loop.run_until_complete(startServer())
    loop.run_forever()
