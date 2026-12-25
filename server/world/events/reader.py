"""Reading events off the round logs, and the dataclasses built from them."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path

from server.world import rounds
from server.world.paths import director_log_path

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FileOp:
    """One resolved file operation: its path, effect label and final content."""

    path: str
    op: str
    content: str


@dataclass(frozen=True)
class AppOwned:
    """Dirty paths an open interaction is allowed to have written.

    ``log`` is the round log, which grows with every reply and therefore cannot
    be verified by hash. ``expected_hashes`` maps each applied path to the
    sha256 of the bytes the last applied change set left on disk (``None`` =
    absent). ``draft`` is the current target round's player-action file: an
    app-owned, editable draft exempt from cleanliness gates until a narrative
    change set folds it into its applied operations. It is never swept by a
    commit that does not claim it.
    """

    log: str | None = None
    expected_hashes: dict[str, str | None] = field(default_factory=dict)
    draft: str | None = None


def text_sha256(content: str | None) -> str | None:
    """The sha256 of applied text, or None when the path should be absent."""
    if content is None:
        return None
    return sha256(content.encode("utf-8")).hexdigest()


def parse_event_lines(data: bytes) -> Iterator[tuple[int, dict | None]]:
    """Parse the bytes of a director log line by line.

    Yields ``(line number, event)`` for every non-blank line in file order.
    ``event`` is the JSON object the line holds, or None when the line is
    damaged: not UTF-8, not JSON, or JSON that is not an object. Both readers
    of a log go through this one parse, so they always agree on which lines
    are events and on their order.
    """
    for line_no, raw in enumerate(data.split(b"\n"), start=1):
        if not raw.strip():
            continue
        try:
            event = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            event = None
        yield line_no, event if isinstance(event, dict) else None


def read_events(world_dir: Path, round_no: int) -> list[dict]:
    """Every parseable event of a round in file order; damaged lines are skipped."""
    path = director_log_path(world_dir, round_no)
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return []
    events: list[dict] = []
    for _line, event in parse_event_lines(data):
        if event is None:
            logger.warning("Skipping damaged event line in %s", path)
            continue
        events.append(event)
    return events


def iter_round_events(world_dir: Path) -> Iterator[tuple[int, dict]]:
    """All valid v3 events of all rounds, ordered by round then by line.

    Goes through the per-round parse cache: the hot paths that scan every
    round (find_interaction) then re-parse one changed log instead of all
    of them, the same way ``ordered_events`` already does.
    """
    from server.world.events.cache import round_events_cached

    for round_no in rounds.round_numbers(world_dir):
        for _index, event in round_events_cached(world_dir, round_no):
            yield round_no, event


def ordered_events(world_dir: Path) -> list[tuple[tuple[int, int], int, dict]]:
    """Valid v3 events keyed by (round, line), the deterministic log order."""
    from server.world.events.cache import round_events_cached

    entries: list[tuple[tuple[int, int], int, dict]] = []
    for round_no in rounds.round_numbers(world_dir):
        for index, event in round_events_cached(world_dir, round_no):
            entries.append(((round_no, index), round_no, event))
    entries.sort(key=lambda entry: entry[0])
    return entries


def applied_hashes(applied: Sequence[FileOp]) -> dict[str, str | None]:
    """The expected working-tree bytes of each applied path (None = absent)."""
    return {
        file.path: text_sha256(None if file.op == "delete" else file.content) for file in applied
    }
