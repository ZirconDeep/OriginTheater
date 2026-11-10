"""Interaction-to-node attribution on the current Git line.

A commit links to its interaction by the final ``Interaction-Id`` trailer;
this module owns that lookup, its cache, and the edge from a node back to the
one editable user input it contains.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path

from server.world import git, node_link
from server.world.errors import WorldCorrupt
from server.world.events import CHANNELS, USER, event_type, iter_round_events
from server.world.paths import DEFAULT_LINE


@dataclass
class _InteractionNodesCache:
    """The current line's last id-to-commit mapping."""

    line: str
    tip: str
    nodes: dict[str, str]


_NODE_CACHE: dict[str, _InteractionNodesCache] = {}
_NODE_CACHE_LOCK = threading.Lock()


def interaction_nodes(world_dir: Path) -> dict[str, str]:
    """Map interaction ids on the current line to the commits that carry them.

    A commit links itself to its interaction with the final ``Interaction-Id``
    trailer; all events of an interaction use that id to find their node.
    Commits without a valid trailer are ordinary Git nodes, not interaction
    nodes. If one id appears in more than one commit it is ambiguous and maps
    to nothing.
    """
    key = str(world_dir)
    with git.repo_at(world_dir) as repo:
        line = git.active_line(repo) or DEFAULT_LINE
        tip_raw = repo.refs.read_ref(f"refs/heads/{line}".encode())
        tip = tip_raw.decode() if tip_raw else ""
        with _NODE_CACHE_LOCK:
            cached = _NODE_CACHE.get(key)
            if cached is not None and cached.line == line and cached.tip == tip:
                return dict(cached.nodes)
        nodes: dict[str, str] = {}
        ambiguous: set[str] = set()
        seen: set[bytes] = set()
        current = tip_raw
        while current is not None and current not in seen:
            seen.add(current)
            commit = git.commit_at(repo, current)
            if commit is None:
                break
            interaction_id = node_link.interaction_id_of(commit.message.decode("utf-8", "replace"))
            if interaction_id is not None and interaction_id not in ambiguous:
                if interaction_id in nodes:
                    nodes.pop(interaction_id)
                    ambiguous.add(interaction_id)
                else:
                    nodes[interaction_id] = commit.id.decode()
            current = commit.parents[0] if commit.parents else None
    with _NODE_CACHE_LOCK:
        _NODE_CACHE[key] = _InteractionNodesCache(line=line, tip=tip, nodes=nodes)
    return dict(nodes)


def input_nodes(world_dir: Path) -> dict[str, dict]:
    """The current line's editable inputs mapped by their node.

    Each user input ends its own node. The ``world`` channel of the removed
    structured entry is not replayable as text and stays excluded.
    """
    nodes = interaction_nodes(world_dir)
    result: dict[str, dict] = {}
    for _round_no, event in iter_round_events(world_dir):
        if event_type(event) != USER:
            continue
        if event.get("channel") not in CHANNELS:
            continue
        node = nodes.get(str(event.get("interaction_id")))
        if node is None:
            continue
        if node in result:
            raise WorldCorrupt(
                "A node contains more than one editable user event",
                details={"node": node},
            )
        result[node] = event
    return result
