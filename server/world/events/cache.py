"""The per-round parse cache for director logs.

Parsing a round log is the expensive part of every status scan. The cache
key is the log's identity on disk (path, size, mtime), so a rewrite or a
rollback invalidates it automatically; the app's own appends invalidate
explicitly to remove any dependence on timestamp resolution. One entry per
log is kept for the life of the process: a local single-user app has no
reason to bound this (D27).
"""

from __future__ import annotations

import threading
from pathlib import Path

from server.world.errors import WorldCorrupt
from server.world.events import reader
from server.world.events.constructors import event_type, validate_event
from server.world.paths import director_log_path

_ROUND_CACHE: dict[tuple[str, int, int], tuple[tuple[int, dict], ...]] = {}
_ROUND_CACHE_LOCK = threading.Lock()


def round_events_cached(world_dir: Path, round_no: int) -> tuple[tuple[int, dict], ...]:
    """The valid v3 events of one round with their ``read_events`` position.

    Re-parsed only when the file changes. The index is the event's 0-based
    position in ``reader.read_events`` output (before filtering non-v3 rows),
    which keeps the projected event order stable. Invalid v3 events raise
    ``WorldCorrupt``.
    """
    path = director_log_path(world_dir, round_no)
    try:
        stat = path.stat()
    except FileNotFoundError:
        return ()
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    with _ROUND_CACHE_LOCK:
        cached = _ROUND_CACHE.get(key)
    if cached is not None:
        return cached
    events: list[tuple[int, dict]] = []
    for index, event in enumerate(reader.read_events(world_dir, round_no)):
        if event_type(event) is None:
            continue
        if not validate_event(event):
            raise WorldCorrupt(
                f"Invalid v3 event in round {round_no} log",
                details={"round": round_no, "event_index": index},
            )
        events.append((index, event))
    value = tuple(events)
    with _ROUND_CACHE_LOCK:
        for stale in [existing for existing in _ROUND_CACHE if existing[0] == key[0]]:
            del _ROUND_CACHE[stale]
        _ROUND_CACHE[key] = value
    return value


def invalidate_round_cache(world_dir: Path, round_no: int) -> None:
    """Drop the cached parse of one round's log.

    The stat-based key already catches a rewrite, but invalidating explicitly
    after the app's own append removes any dependence on filesystem timestamp
    resolution (a same-size, same-timestamp rewrite would otherwise be cacheable
    as stale).
    """
    path = str(director_log_path(world_dir, round_no))
    with _ROUND_CACHE_LOCK:
        for key in [key for key in _ROUND_CACHE if key[0] == path]:
            del _ROUND_CACHE[key]
