"""Serve the isolated test backend and drain on a launcher stop request."""

import asyncio
import os
from pathlib import Path
import sys

import uvicorn


async def serve(stop_file, port):
    root = Path.cwd()
    if os.environ.get("APP_ENV") != "test" or Path(os.environ["VRITAN_MANUAL_SQLITE"]).resolve() != root / "test_vritan.db":
        raise RuntimeError("The test launcher requires its isolated SQLite sandbox")
    sys.path.insert(0, str(root))
    server = uvicorn.Server(uvicorn.Config("main:app", host="127.0.0.1", port=port,
                                           access_log=False, proxy_headers=False, timeout_graceful_shutdown=8))

    async def stop_when_requested():
        while not stop_file.exists():
            await asyncio.sleep(0.2)
        server.should_exit = True

    watcher = asyncio.create_task(stop_when_requested())
    try:
        await server.serve()
    finally:
        watcher.cancel()


if __name__ == "__main__":
    asyncio.run(serve(Path(sys.argv[1]), int(sys.argv[2])))
