"""The wire format that ties one finished interaction to its commit.

A commit's final paragraph is exactly one trailer line, ``Interaction-Id: <id>``.
The interaction already owns the id while it is open, so the commit does not
need to know its own hash; readers go from an event's ``interaction_id`` to the
commit that carries the same id. Anything else is not a link.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

TRAILER_KEY = "Interaction-Id"
_TRAILER_PREFIX = f"{TRAILER_KEY}: "
_ID_RE = re.compile(r"[0-9a-f]{32}")
_SUBJECT_INPUT_LIMIT = 24


def is_interaction_id(value: object) -> bool:
    """Whether ``value`` is the id shape every interaction event uses."""
    return isinstance(value, str) and _ID_RE.fullmatch(value) is not None


def id_of_records(records: Sequence[Mapping]) -> str:
    """The one interaction id carried by a finalize call's records."""
    if not records:
        raise ValueError("a finalized interaction needs at least one record")
    values = set()
    for record in records:
        value = record.get("interaction_id") if isinstance(record, Mapping) else None
        if not is_interaction_id(value):
            raise ValueError("every finalized record needs a valid interaction_id")
        values.add(value)
    if len(values) != 1:
        raise ValueError("records of one finalized interaction must share its interaction_id")
    return values.pop()


def _input_excerpt(text: object) -> str:
    """One line of user input, clipped for a commit subject."""
    if not isinstance(text, str):
        return ""
    printable = "".join(character if character.isprintable() else " " for character in text)
    cleaned = " ".join(printable.split())
    if len(cleaned) <= _SUBJECT_INPUT_LIMIT:
        return cleaned
    return cleaned[:_SUBJECT_INPUT_LIMIT].rstrip() + "…"


def subject(round_no: int, interaction_no: int, text: object = None) -> str:
    """The human commit subject: round, in-round interaction number, input excerpt."""
    if (
        not isinstance(interaction_no, int)
        or isinstance(interaction_no, bool)
        or interaction_no < 1
    ):
        raise ValueError("the interaction_no must be a positive integer")
    excerpt = _input_excerpt(text)
    prefix = f"round-{round_no:02d} #{interaction_no}"
    return f"{prefix} · {excerpt}" if excerpt else prefix


def manual_subject(
    paths: Sequence[str], note: object = None, *, round_no: int | None = None
) -> str:
    """The commit subject for a manual creative edit (in-round or out-of-round)."""
    excerpt = _input_excerpt(note)
    if excerpt:
        summary = excerpt
    elif len(paths) == 1:
        summary = paths[0]
    else:
        summary = f"{paths[0]} (+{len(paths) - 1})"
    if round_no is not None:
        return f"round-{round_no:02d} · 手动修改 · {summary}"
    return f"manual: {summary}"


def message(subject: str, interaction_id: str) -> str:
    """The complete commit message: the human subject plus its one link line."""
    if not is_interaction_id(interaction_id):
        raise ValueError("the interaction_id must be 32 lowercase hex characters")
    if not subject.strip():
        raise ValueError("a commit subject must not be empty")
    return f"{subject.strip()}\n\n{_TRAILER_PREFIX}{interaction_id}"


def interaction_id_of(message_text: str) -> str | None:
    """The id from the final trailer paragraph, or None for any other message."""
    body = message_text.rstrip("\n")
    paragraphs = body.split("\n\n")
    if len(paragraphs) < 2:
        return None
    trailer = paragraphs[-1]
    if "\n" in trailer or not trailer.startswith(_TRAILER_PREFIX):
        return None
    value = trailer[len(_TRAILER_PREFIX) :]
    return value if is_interaction_id(value) else None
