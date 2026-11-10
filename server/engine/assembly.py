"""Assembly: the prompt one interaction starts from, and its replay.

The messages come from the preset expander; the replay only rebuilds what the
live loop already showed the model, from the log, without touching a file.
"""

from __future__ import annotations

from collections.abc import Callable

from server.engine import messages, sources
from server.engine.interaction import LoopState, Request
from server.llm import prompt_tree
from server.llm.preset import PromptPreset, preset_hash
from server.world import log_state as ls

PresetLoader = Callable[[], "PromptPreset"]


def default_preset_loader() -> PromptPreset:
    """Read the preset from the data root; missing seeds default, damaged raises."""
    from server.runtime.dirs import build_layout
    from server.runtime.presets import load_preset

    return load_preset(build_layout())


class Assembly:
    """Builds the loop's first messages and replays an open interaction."""

    def __init__(self, preset_loader: PresetLoader) -> None:
        self._preset_loader = preset_loader

    def assemble(self, request: Request) -> LoopState:
        ctx = request.ctx
        preset = self._preset_loader()
        expansion = prompt_tree.expand(
            preset,
            entry=request.entry,
            source=sources.data_source(
                world_name=ctx.world_name,
                world_dir=ctx.world_dir,
                round_no=request.round_no,
                narrative_path=request.narrative_path,
                player=ctx.player,
                conversation=request.conversation,
            ),
            trigger={"type": request.kind, "text": request.text},
            user_text=request.text or "",
        )
        state = LoopState(messages=expansion.messages)
        state.preset_id = preset.preset_id
        state.preset_hash = preset_hash(preset)
        return state

    def replay(self, request: Request, state: LoopState) -> None:
        """Rebuild the loop's message history from the log (no file operations)."""
        events = ls.find_interaction(request.ctx.world_dir, request.interaction_id)
        messages.replay(events, state)
