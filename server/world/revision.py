"""The world revision a poller compares to notice a change.

A revision is one random process epoch plus a per-world counter. The epoch
makes a restart always look like a change to a client; the counter advances on
every successful write that changes what a page shows. These functions run in
worker threads, so the counter map is guarded by a lock.
"""

from __future__ import annotations

import threading
from pathlib import Path
from uuid import uuid4

# One epoch per process: a restarted server never reuses a client's last value.
_EPOCH = uuid4().hex
_LOCK = threading.Lock()
_COUNTS: dict[str, int] = {}


def _key(world_dir: Path) -> str:
    """The counter key: one resolved directory path per world."""
    return str(world_dir.resolve())


def bump(world_dir: Path) -> None:
    """Record that ``world_dir`` changed."""
    key = _key(world_dir)
    with _LOCK:
        _COUNTS[key] = _COUNTS.get(key, 0) + 1


def current(world_dir: Path) -> str:
    """The revision of ``world_dir``: ``<epoch>:<count>``."""
    key = _key(world_dir)
    with _LOCK:
        count = _COUNTS.get(key, 0)
    return f"{_EPOCH}:{count}"
