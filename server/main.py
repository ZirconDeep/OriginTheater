"""Single-process local server entry point."""

from __future__ import annotations

import contextlib
import logging
import os
import socket
from collections.abc import Callable

import uvicorn
from fastapi import FastAPI

from server.app import create_app
from server.logging_setup import configure_logging
from server.plugins import host as plugin_host
from server.runtime.dirs import build_layout
from server.runtime.updater import RESTART_FOR_UPDATE_EXIT_CODE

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

    def __init__(self, config: uvicorn.Config) -> None:
        super().__init__(config)
        self.restart_requested = False

    def request_restart(self) -> None:
        """Ask uvicorn to exit cleanly with ``RESTART_FOR_UPDATE_EXIT_CODE``."""
        self.restart_requested = True
        self.should_exit = True

    async def shutdown(self, sockets: list[socket.socket] | None = None) -> None:
        asked = plugin_host.cancel_all()
        if asked:
            logger.info("Stopping %d running plugin action(s)", asked)
        await super().shutdown(sockets)


def create(request_restart: Callable[[], None] | None = None) -> FastAPI:
    """Uvicorn factory used by the dev server, reload mode and ``build_server``."""
    layout = build_layout()
    configure_logging(layout, to_file=True)
    return create_app(layout=layout, request_restart=request_restart)


def build_server() -> Server:
    """The server as the entry point runs it."""
    server_ref: list[Server] = []

    def _app_factory() -> FastAPI:
        return create(request_restart=lambda: server_ref[0].request_restart())

    server = Server(
        uvicorn.Config(
            _app_factory,
            factory=True,
            host=HOST,
            port=resolve_port(),
            timeout_graceful_shutdown=SHUTDOWN_GRACE_SECONDS,
        )
    )
    server_ref.append(server)
    return server


def main() -> None:
    server = build_server()
    # uvicorn sends a Ctrl+C once more after the graceful stop it already made.
    with contextlib.suppress(KeyboardInterrupt):
        server.run()
    if server.restart_requested:
        raise SystemExit(RESTART_FOR_UPDATE_EXIT_CODE)


if __name__ == "__main__":
    main()
