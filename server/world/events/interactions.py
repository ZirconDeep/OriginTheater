"""Pure sequence helpers over valid v3 events; no filesystem access."""

from __future__ import annotations

from collections.abc import Sequence

from server.world.events.constructors import (
    CHANGE_SET,
    DECISIONS,
    TERMINALS,
    USER,
    event_type,
)


def group_interactions(
    entries: Sequence[tuple[tuple[int, int], int, dict]],
) -> dict[str, list[tuple[int, dict]]]:
    """Valid events grouped by interaction id, in log order."""
    grouped: dict[str, list[tuple[int, dict]]] = {}
    for _key, round_no, event in entries:
        interaction = str(event.get("interaction_id"))
        grouped.setdefault(interaction, []).append((round_no, event))
    return grouped


def first_user_of(events: Sequence[dict]) -> dict | None:
    """The interaction's request event."""
    for event in events:
        if event_type(event) == USER:
            return event
    return None


def terminal_event(events: Sequence[dict]) -> dict | None:
    for event in events:
        if event_type(event) in TERMINALS:
            return event
    return None


def undecided_change_set(events: Sequence[dict]) -> dict | None:
    """The last change set of the given events that has no decision."""
    decided = {str(event.get("in_reply_to")) for event in events if event_type(event) in DECISIONS}
    for event in reversed(events):
        if event_type(event) == CHANGE_SET and str(event.get("event_id")) not in decided:
            return event
    return None
