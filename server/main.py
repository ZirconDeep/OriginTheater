"""Single-process local server entry point."""

from __future__ import annotations

import contextlib
import logging
import os
import socket

import uvicorn
from fastapi import FastAPI

from server.app import create_app
from server.logging_setup import configure_logging
from server.plugins import host as plugin_host
from server.runtime.dirs import build_layout

logger = logging.getLogger(__name__)

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
PORT_ENV = "ORIGINTHEATER_PORT"
# Bounded grace for in-flight HTTP requests when shutting down. Plugin actions
# are not waited for; they are asked to stop first.
SHUTDOWN_GRACE_SECONDS = 5


def resolve_port() -> int:
    raw = os.environ.get(PORT_ENV)
    if not raw:
        return DEFAULT_PORT
    try:
        port = int(raw)
    except ValueError as exc:
        raise SystemExit(f"{PORT_ENV} must be an integer, got {raw!r}") from exc
    if not 1 <= port <= 65535:
        raise SystemExit(f"{PORT_ENV} must be between 1 and 65535, got {port}")
    return port


class Server(uvicorn.Server):
    """Uvicorn's server, with one step in front of its shutdown.

    Uvicorn waits for running requests before it tells the app to shut down,
    and a plugin action has no time limit, so one still running would hold the
    process open. Asking the actions to stop first ends them at once; the short
    grace bounds any remaining in-flight HTTP request.
    """

    async def shutdown(self, sockets: list[socket.socket] | None = None) -> None:
        asked = plugin_host.cancel_all()
        if asked:
            logger.info("Stopping %d running plugin action(s)", asked)
        await super().shutdown(sockets)


def build_server() -> Server:
    """The server as the entry point runs it."""
    return Server(
        uvicorn.Config(
            "server.main:create",
            factory=True,
            host=HOST,
            port=resolve_port(),
            timeout_graceful_shutdown=SHUTDOWN_GRACE_SECONDS,
        )
    )


def create() -> FastAPI:
    """Uvicorn factory used by the dev server and reload mode."""
    layout = build_layout()
    configure_logging(layout, to_file=True)
    return create_app(layout=layout)


def main() -> None:
    # uvicorn sends a Ctrl+C once more after the graceful stop it already made.
    with contextlib.suppress(KeyboardInterrupt):
        build_server().run()


if __name__ == "__main__":
    main()
