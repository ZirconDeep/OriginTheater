"""Read models built from logs and Git: conversations, round flows and the graph."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from server.world import git, rounds
from server.world.events import (
    APPROVED,
    ASSISTANT,
    CHANGE_SET,
    CHANNEL_DIRECTOR,
    CHANNEL_STORY,
    FAILED,
    REJECTED,
    STORY_KINDS,
    USER,
    change_set_files,
    event_type,
    first_user_of,
    round_events_cached,
    terminal_event,
    undecided_change_set,
)


def read_rounds_events(world_dir: Path, numbers: Sequence[int]) -> list[tuple[int, int, dict]]:
    """Valid events of the given rounds, ordered by round then event index."""
    entries: list[tuple[tuple[int, int], int, int, dict]] = []
    for round_no in sorted(set(numbers)):
        for index, event in round_events_cached(world_dir, round_no):
            entries.append(((round_no, index), round_no, index, event))
    entries.sort(key=lambda entry: entry[0])
    return [(round_no, index, event) for _key, round_no, index, event in entries]


def _event_text(event: dict) -> str:
    text = event.get("text")
    return text if isinstance(text, str) else ""


def director_text_exchanges(world_dir: Path, numbers: Sequence[int]) -> list[tuple[str, str]]:
    """The (director request, assistant reply) pairs of the given rounds.

    Tool turns and change sets stay out of the prompt conversation: only a
    finished text exchange is useful prior context.
    """
    events = [event for _round_no, _index, event in read_rounds_events(world_dir, numbers)]
    by_interaction: dict[str, list[dict]] = {}
    for event in events:
        by_interaction.setdefault(str(event.get("interaction_id")), []).append(event)
    exchanges: list[tuple[str, str]] = []
    for items in by_interaction.values():
        user = first_user_of(items)
        if user is None or user.get("channel") != CHANNEL_DIRECTOR:
            continue
        reply = next((event for event in items if event_type(event) == ASSISTANT), None)
        if reply is None:
            continue
        text = _event_text(reply)
        if text:
            exchanges.append((_event_text(user), text))
    return exchanges


def _interaction_status(events: Sequence[dict]) -> str:
    terminal = terminal_event(events)
    if terminal is not None:
        ev_type = event_type(terminal)
        if ev_type == REJECTED:
            return "rejected"
        if ev_type == FAILED:
            phase = terminal.get("phase")
            return "cancelled" if phase == "cancelled" else "failed"
        return "replied"
    if undecided_change_set(events) is not None:
        return "pending"
    if any(event_type(event) == APPROVED for event in events):
        return "approved"
    return "running"


def round_story_flow(
    world_dir: Path,
    round_no: int,
    *,
    nodes: Mapping[str, str] | None = None,
) -> list[dict]:
    """The story flow of a round as one timeline in node order.

    Story input events are the only inputs in this flow. Director and world
    channels stay in the director thread. The narrative marker belongs where
    the round's content was produced: the first round-scope approval that wrote
    the narrative.
    """
    cached_events = round_events_cached(world_dir, round_no)
    events = [event for _index, event in cached_events]
    grouped: dict[str, list[dict]] = {}
    for event in events:
        interaction = event.get("interaction_id")
        if isinstance(interaction, str):
            grouped.setdefault(interaction, []).append(event)

    narrative_relative = rounds.round_relative_path(round_no, "narrative.md")
    change_sets = {
        str(event.get("event_id")): event for event in events if event_type(event) == CHANGE_SET
    }

    def wrote_narrative(change_set_id: str) -> bool:
        record = change_sets.get(change_set_id)
        if record is None:
            return False
        return any(entry["path"] == narrative_relative for entry in change_set_files(record))

    items: list[tuple[int, dict]] = []
    narrative_slot: tuple[int, dict] | None = None
    for index, event in cached_events:
        ev_type = event_type(event)
        if (
            ev_type == APPROVED
            and narrative_slot is None
            and wrote_narrative(str(event.get("in_reply_to")))
        ):
            entry: dict = {"part": "narrative"}
            # The interaction that wrote the narrative: media belongs to it.
            interaction = event.get("interaction_id")
            if isinstance(interaction, str):
                entry["interaction_id"] = interaction
                if nodes is not None:
                    entry["node"] = nodes.get(interaction)
            narrative_slot = (index, entry)
            continue
        if ev_type != USER:
            continue
        if event.get("channel") != CHANNEL_STORY:
            continue
        kind = event.get("kind")
        if kind not in STORY_KINDS:
            continue
        interaction = str(event.get("interaction_id"))
        text = event.get("text")
        entry = {
            "part": "input",
            "channel": event.get("channel"),
            "kind": kind,
            "text": text if isinstance(text, str) else None,
            "event_id": event.get("event_id"),
            "interaction_id": interaction,
            "status": _interaction_status(grouped.get(interaction, [])),
        }
        if nodes is not None:
            entry["node"] = nodes.get(interaction)
        items.append((index, entry))
    if narrative_slot is not None:
        items.append(narrative_slot)
        items.sort(key=lambda item: item[0])
    return [entry for _, entry in items]


@dataclass(frozen=True)
class GraphNode:
    """One node of the whole-library history graph, ready for display."""

    sha: str
    short: str
    subject: str
    at: int
    parents: tuple[str, ...]
    tips: tuple[str, ...]
    branch_point: bool


@dataclass(frozen=True)
class WorldGraph:
    """Every node of the repository and the lines (branches) it carries."""

    nodes: tuple[GraphNode, ...]
    lines: tuple[tuple[str, str], ...]


def graph(world_dir: Path) -> WorldGraph:
    """Build the whole-library node graph: all lines' commits plus their tips."""
    commits, tips = git.graph(world_dir)
    children: dict[str, set[str]] = {}
    for commit in commits:
        for parent in commit.parents:
            children.setdefault(parent, set()).add(commit.sha)
    tip_names: dict[str, list[str]] = {}
    for name, sha in tips.items():
        tip_names.setdefault(sha, []).append(name)
    nodes: list[GraphNode] = []
    for commit in commits:
        nodes.append(
            GraphNode(
                sha=commit.sha,
                short=commit.sha[:8],
                subject=commit.subject,
                at=commit.at,
                parents=commit.parents,
                tips=tuple(sorted(tip_names.get(commit.sha, []))),
                branch_point=len(children.get(commit.sha, ())) > 1,
            )
        )
    return WorldGraph(nodes=tuple(nodes), lines=tuple(sorted(tips.items())))


def lines(world_dir: Path) -> tuple[tuple[str, str], ...]:
    """The lines of the world and their tips, without the graph."""
    return tuple(sorted(git.line_tips(world_dir).items()))
