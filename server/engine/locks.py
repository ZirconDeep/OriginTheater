"""Per-world asyncio locks, owned by one application instance."""

from __future__ import annotations

import asyncio


class WorldLocks:
    """Serialize write transactions per world inside a single process.

    Locks are created on first use and kept for the lifetime of the app
    instance; local single-user worlds are few, so the registry is not garbage
    collected.
    """

    def __init__(self) -> None:
        self._locks: dict[str, asyncio.Lock] = {}

    def get(self, world_id: str) -> asyncio.Lock:
        lock = self._locks.get(world_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[world_id] = lock
        return lock
