"""Small filesystem helpers shared by runtime state and world writes."""

from __future__ import annotations

import contextlib
import json
import os
import uuid
from pathlib import Path
from typing import Any

_ATOMIC_CREATE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
_MAX_TMP_ATTEMPTS = 8


def write_bytes_atomic(path: Path, data: bytes) -> None:
    """Write bytes through a unique sibling temp file, then replace the target.

    Readers never observe a partial file. A failed write removes its own temp
    file and leaves an existing target untouched.

    Creates the temp file directly with ``O_EXCL`` instead of
    ``tempfile.NamedTemporaryFile`` so Windows ``PermissionError`` fails fast
    instead of retrying ``TMP_MAX`` times when ``os.access(dir, W_OK)`` is true.
    """
    tmp_path: Path | None = None
    fd: int | None = None
    try:
        for _ in range(_MAX_TMP_ATTEMPTS):
            candidate = path.parent / f".{path.name}.{uuid.uuid4().hex}.tmp"
            try:
                fd = os.open(candidate, _ATOMIC_CREATE_FLAGS, 0o600)
                tmp_path = candidate
                break
            except FileExistsError:
                continue
        if fd is None or tmp_path is None:
            raise FileExistsError(f"Could not create a unique temp file for {path}")
        with os.fdopen(fd, "wb") as handle:
            fd = None
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    finally:
        if fd is not None:
            with contextlib.suppress(OSError):
                os.close(fd)
        if tmp_path is not None:
            with contextlib.suppress(OSError):
                tmp_path.unlink(missing_ok=True)


def write_text_atomic(path: Path, text: str) -> None:
    """Write UTF-8 text atomically; see :func:`write_bytes_atomic`."""
    write_bytes_atomic(path, text.encode("utf-8"))


def read_json(path: Path) -> tuple[Any, str | None]:
    """Read a JSON file without raising; the caller decides what the payload means.

    Returns ``(payload, None)``, or ``(None, reason)`` when there is no payload
    to use: ``missing`` (there is no such file), ``unreadable`` (it cannot be
    read, or is not UTF-8: a file saved in another encoding is as repairable
    as one that cannot be read) or ``invalid_json`` (its text is not JSON).
    The payload is whatever ``json.loads`` made of the text, ``None`` for a
    file holding ``null``, so callers branch on the reason and not on it.
    """
    if not path.is_file():
        return None, "missing"
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None, "unreadable"
    try:
        return json.loads(text), None
    except ValueError:
        return None, "invalid_json"
