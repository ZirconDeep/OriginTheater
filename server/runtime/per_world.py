"""Shared read/write plumbing for per-world runtime maps.

The interaction mode and the player pointer are both one JSON file under
``data/state`` holding a value per world. One file holds every world, so the
read-modify-write must be serialized process-wide, and a file that exists but
cannot be used must never be overwritten.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from server.runtime.fs import read_json, write_text_atomic

logger = logging.getLogger(__name__)

StateT = TypeVar("StateT", bound=BaseModel)


class StateFileError(RuntimeError):
    """The state file exists but cannot be used, so it must not be overwritten."""


def read_state(
    path: Path, model: type[StateT], schema_version: int
) -> tuple[StateT | None, str | None]:
    """Return (state, problem); a missing file is (None, None)."""
    payload, reason = read_json(path)
    if reason == "missing":
        return None, None
    if reason is not None:
        return None, reason
    try:
        state = model.model_validate(payload)
    except ValidationError:
        return None, "invalid"
    if state.schema_version != schema_version:
        return None, "unsupported"
    return state, None


def load_state(path: Path, model: type[StateT], schema_version: int, *, label: str) -> StateT:
    """Load a state file, warning and reading empty when it is unusable."""
    state, problem = read_state(path, model, schema_version)
    if problem is not None:
        logger.warning("Ignoring %s %s state %s", problem, label, path)
        return model()
    return state if state is not None else model()


def save_state(path: Path, state: StateT, *, state_dir: Path) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(state.model_dump(), ensure_ascii=False, indent=2) + "\n"
    write_text_atomic(path, payload)


def update_state(
    lock: threading.Lock,
    path: Path,
    model: type[StateT],
    schema_version: int,
    *,
    label: str,
    state_dir: Path,
    mutate: Callable[[StateT], None],
    error_type: type[StateFileError],
) -> StateT:
    """Read-modify-write one state file; refuses to overwrite a damaged file."""
    with lock:
        state, problem = read_state(path, model, schema_version)
        if problem is not None:
            logger.warning("Refusing to overwrite %s %s state %s", problem, label, path)
            raise error_type(f"{label} state is {problem}; refusing to overwrite {path}")
        if state is None:
            state = model()
        mutate(state)
        save_state(path, state, state_dir=state_dir)
    return state
