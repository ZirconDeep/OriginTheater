"""Process logging: one console handler plus a rotating file in the data root.

The data root is the only writable location the application owns, so logs live
under ``data/logs/`` and travel with a copied data directory. Configuration is
idempotent and seeds uvicorn's loggers so the server and the application share
one format; secrets never reach a handler because callers keep them out of
messages.
"""

from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler

from server.runtime.dirs import DataLayout

LOG_LEVEL_ENV = "ORIGINTHEATER_LOG_LEVEL"
LOG_FILENAME = "origintheater.log"
MAX_BYTES = 5 * 1024 * 1024
BACKUP_COUNT = 3
FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
DATEFMT = "%Y-%m-%d %H:%M:%S"

_OWNED = "_origintheater_handler"
_UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")


def resolve_level(level: str | None = None) -> int:
    """Resolve an explicit level or ``ORIGINTHEATER_LOG_LEVEL``; INFO on nonsense."""
    raw = level if level is not None else os.environ.get(LOG_LEVEL_ENV)
    if not raw:
        return logging.INFO
    resolved = logging.getLevelName(raw.strip().upper())
    return resolved if isinstance(resolved, int) else logging.INFO


def configure_logging(
    layout: DataLayout, *, to_file: bool = True, level: str | None = None
) -> None:
    """Install our handlers on the root logger, replacing our previous ones.

    ``to_file`` is off in tests and one-off tools so no handle is left open on
    a temporary data root; the real entry points pass True.
    """
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, _OWNED, False):
            root.removeHandler(handler)
            handler.close()
    root.setLevel(resolve_level(level))
    formatter = logging.Formatter(FORMAT, datefmt=DATEFMT)
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    setattr(console, _OWNED, True)
    root.addHandler(console)
    if to_file:
        layout.logs_dir.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            layout.logs_dir / LOG_FILENAME,
            maxBytes=MAX_BYTES,
            backupCount=BACKUP_COUNT,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        setattr(file_handler, _OWNED, True)
        root.addHandler(file_handler)
    for name in _UVICORN_LOGGERS:
        server_logger = logging.getLogger(name)
        server_logger.handlers.clear()
        server_logger.propagate = True
