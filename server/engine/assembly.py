"""Assembly: the prompt one interaction starts from, and its replay.

The assembled sequence is::

    [system]  rendered static system nodes + fixed tool tail (round snapshot)
    [context] rendered context data message, when non-empty (round snapshot)
    [history] completed interactions of this round projected from the log
    [user]    the current input tail T rebuilt from the user event
    [current interaction replay ...]

The system/context prefixes, the history configuration and the preset
identity are frozen for the whole round: the first interaction of a round
stores them on its user event, later interactions reuse them, and a resume
reads the stored snapshot instead of re-expanding the current preset/world.
History messages themselves are recomputed from the log on every request
using that frozen configuration, and the current interaction's replay only
appends its own messages.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from server.engine import history, messages, sources
from server.engine.interaction import LoopState, Request
from server.llm import prompt_tree
from server.llm.preset import (
    HistoryNode,
    PromptPreset,
    default_preset,
    preset_hash,
    preset_uses_variable,
)
from server.world import events as ev
from server.world import log_state as ls

PresetLoader = Callable[[], "PromptPreset"]


def default_preset_loader() -> PromptPreset:
    """Read the preset from the data root; missing seeds default, damaged raises."""
    from server.runtime.dirs import build_layout
    from server.runtime.presets import load_preset

    return load_preset(build_layout())


@dataclass(frozen=True)
class RoundSnapshot:
    """Everything frozen on the first interaction of a round."""

    system: str
    context: str
    history_enabled: bool
    history_budget: int | None
    preset_id: str
    preset_hash: str
    history_allow_director_log: bool = False


def _snapshot_from_user_event(event: dict) -> RoundSnapshot:
    system = event["system_snapshot"]
    context = event["context_snapshot"]
    history_enabled = event["history_enabled"]
    history_budget = event["history_budget"]
    history_allow_director_log = event.get("history_allow_director_log", False)
    preset_id = event["preset_id"]
    preset_hash_value = event["preset_hash"]
    if not isinstance(system, str) or not isinstance(context, str):
        raise ValueError("user event snapshot text must be a string")
    if not isinstance(history_enabled, bool):
        raise ValueError("user event history_enabled must be a boolean")
    if not isinstance(history_allow_director_log, bool):
        raise ValueError("user event history_allow_director_log must be a boolean")
    if history_budget is not None and (
        not isinstance(history_budget, int)
        or isinstance(history_budget, bool)
        or history_budget <= 0
    ):
        raise ValueError("user event history_budget must be a positive integer or None")
    if not isinstance(preset_id, str) or not isinstance(preset_hash_value, str):
        raise ValueError("user event preset identity must be a string")
    return RoundSnapshot(
        system=system,
        context=context,
        history_enabled=history_enabled,
        history_budget=history_budget,
        history_allow_director_log=history_allow_director_log,
        preset_id=preset_id,
        preset_hash=preset_hash_value,
    )


def round_snapshot(world_dir, round_no: int) -> RoundSnapshot | None:
    """The round's first stored snapshot, or None when the round has no user event."""
    for _index, event in ev.round_events_cached(world_dir, round_no):
        if ev.event_type(event) == ev.USER:
            return _snapshot_from_user_event(event)
    return None


class Assembly:
    """Builds the loop's first messages and replays an open interaction."""

    def __init__(self, preset_loader: PresetLoader) -> None:
        self._preset_loader = preset_loader

    def render_prefix_for(self, ctx, *, round_no: int, narrative_path: str) -> RoundSnapshot:
        """Render the static system/context and freeze the preset's settings."""
        preset = self._preset_loader()
        expansion = prompt_tree.expand(
            preset,
            source=sources.data_source(
                world_name=ctx.world_name,
                world_dir=ctx.world_dir,
                round_no=round_no,
                narrative_path=narrative_path,
                player=ctx.player,
                player_id=ctx.player_id,
                include_concepts=preset_uses_variable(preset, "concepts"),
                include_chat_recent=preset_uses_variable(preset, "chat.recent"),
                include_plot_recent=preset_uses_variable(preset, "plot.recent"),
            ),
        )
        return RoundSnapshot(
            system=expansion.system_content,
            context=expansion.context_content,
            history_enabled=preset.history.enabled,
            history_budget=preset.history.budget,
            history_allow_director_log=preset.history.allow_director_log,
            preset_id=preset.preset_id,
            preset_hash=preset_hash(preset),
        )

    def render_prefix(self, request: Request) -> RoundSnapshot:
        """Render the static system/context for ``request``."""
        return self.render_prefix_for(
            request.ctx, round_no=request.round_no, narrative_path=request.narrative_path
        )

    def prefix_snapshot_for(self, ctx, *, round_no: int, narrative_path: str) -> RoundSnapshot:
        """The snapshot to store on a new interaction's user event.

        The first interaction of a round renders it; later interactions reuse
        the round's first stored snapshot so the prefix, history configuration
        and preset identity stay frozen for the whole round.
        """
        stored = round_snapshot(ctx.world_dir, round_no)
        if stored is not None:
            return stored
        return self.render_prefix_for(ctx, round_no=round_no, narrative_path=narrative_path)

    def prefix_snapshot(self, request: Request) -> RoundSnapshot:
        return self.prefix_snapshot_for(
            request.ctx, round_no=request.round_no, narrative_path=request.narrative_path
        )

    def assemble(self, request: Request) -> LoopState:
        ctx = request.ctx
        events = ls.find_interaction(ctx.world_dir, request.interaction_id)
        user = ev.first_user_of(events)
        if user is None:
            raise ValueError(f"interaction {request.interaction_id} has no user event")

        snapshot = _snapshot_from_user_event(user)
        history_node = HistoryNode(
            enabled=snapshot.history_enabled,
            budget=snapshot.history_budget,
            allow_director_log=snapshot.history_allow_director_log,
        )
        selected = history.select_history(
            history_node,
            ctx.world_dir,
            round_no=request.round_no,
            exclude_interaction_id=request.interaction_id,
        )
        tail = prompt_tree.input_message(
            mode=user["mode"],
            player_id=user["player"],
            player_action=user["player_action"],
            text=user["text"],
        )

        assembled: list[dict] = [{"role": "system", "content": snapshot.system}]
        if snapshot.context:
            assembled.append({"role": "user", "content": snapshot.context})
        assembled.extend(selected.messages)
        assembled.append(tail)

        state = LoopState(messages=assembled)
        state.preset_id = snapshot.preset_id
        state.preset_hash = snapshot.preset_hash
        state.allow_director_log = snapshot.history_allow_director_log
        return state

    def replay(self, request: Request, state: LoopState) -> None:
        """Rebuild the current interaction's messages from the log (no file operations)."""
        events = ls.find_interaction(request.ctx.world_dir, request.interaction_id)
        messages.replay(events, state)


__all__ = [
    "Assembly",
    "PresetLoader",
    "RoundSnapshot",
    "default_preset",
    "default_preset_loader",
    "round_snapshot",
]
