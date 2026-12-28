"""The values one interaction passes between the engine's parts.

Nothing in this module runs: the classes only name the shapes. Each field is
written by one part of the engine, named here so a reader knows where to look.

``GenerationContext`` is built once by ``server.interface.flow`` before the
task starts and is read-only everywhere else. ``Request`` is built by
``GenerationRunner.start_story_turn`` / ``start_director_turn`` and rebuilt
by ``_resume_request``; it is read-only everywhere else. There is no
entry-specific prompt: the channel and kind only label events for the UI.

``LoopState`` is mutable, rebuilt from the log and never persisted:

- ``messages``: written by ``Assembly`` (the initial prompt and the replay),
  ``GenerationRunner._loop`` and ``ToolExecutor`` (one message per result).
- ``preset_id`` / ``preset_hash``: written by ``Assembly.assemble`` and read
  by ``GenerationRunner._prompt``.
- ``step``: incremented by ``GenerationRunner._loop``; rebuilt by
  ``Assembly``.
- ``seq``: advanced by ``LoopState.take_seq`` from ``Staging.stage_events``,
  ``Staging.apply_pending`` and ``Terminal._commit_terminal``; rebuilt by
  ``Assembly``.
- ``approved_change_sets``: written by ``Staging.apply_pending``; rebuilt by
  ``Assembly``.
- ``applied``: written by ``Staging.apply_pending`` and rebuilt by
  ``Assembly``.
- ``phase``: written by ``GenerationRunner._loop``, ``ToolExecutor.run_writes``
  and ``Terminal``.
- ``last_event_id``: written by ``Staging.stage_events``; rebuilt by ``Assembly``.
- ``partial_text`` / ``partial_reasoning`` / ``preparing``: written by
  ``ModelCaller`` as deltas arrive, and by ``GenerationRunner._loop`` for a
  complete reply that arrived just before a cancel; cleared by
  ``GenerationRunner._loop``.
- ``terminal``: written by ``Terminal``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from server.llm import prompts
from server.runtime.credentials import ModelProfile
from server.world import events as ev
from server.world.world_file import utc_now_iso

if TYPE_CHECKING:
    from server.engine.assembly import RoundSnapshot


@dataclass(frozen=True)
class GenerationContext:
    """Everything a generation task needs, resolved before the model call."""

    world_id: str
    world_dir: Path
    world_name: str
    line: str
    profile_name: str
    profile: ModelProfile
    player: prompts.ConceptEntry | None = None
    # The runtime player pointer (which entity the player plays), frozen for
    # this interaction; None when unset.
    player_id: str | None = None
    # Author-granted external read roots, frozen for this interaction.
    grants: tuple[Path, ...] = ()


@dataclass(frozen=True)
class Request:
    """The immutable facts of one interaction."""

    ctx: GenerationContext
    interaction_id: str
    round_no: int
    mode: str
    channel: str
    # Input kind (player_action / continue / message), distinct from StreamDelta.kind.
    kind: str
    text: str | None
    narrative_path: str
    user_event_id: str
    player_id: str | None = None
    player_action: str | None = None
    snapshot: RoundSnapshot | None = None
    resume: bool = False
    started_at: str = field(default_factory=utc_now_iso)


@dataclass
class LoopState:
    """Mutable loop state; rebuilt from the log, never persisted."""

    messages: list[dict]
    # The preset identity behind the assembled prefix; recorded on every model_reply.
    preset_id: str | None = None
    preset_hash: str | None = None
    allow_director_log: bool = False
    step: int = 0
    seq: int = 1
    # The number of change sets approved so far. Both the live loop and the
    # replay derive every ``change-set-N`` id from this one counter, so the
    # message sequence the model sees never depends on which path built it.
    approved_change_sets: int = 0
    applied: dict[str, ev.FileOp] = field(default_factory=dict)
    phase: str = "thinking"
    last_event_id: str | None = None
    # Incremental model output the browser has already seen; owned here so a
    # cancelled task cannot take it away. Cleared once a reply is staged.
    partial_text: list[str] = field(default_factory=list)
    partial_reasoning: list[str] = field(default_factory=list)
    preparing: set[int] = field(default_factory=set)
    # "finished" / "failed" / "cancelled", set once the interaction has ended.
    terminal: str | None = None

    @property
    def applied_list(self) -> tuple[ev.FileOp, ...]:
        return tuple(self.applied.values())

    def take_seq(self) -> int:
        value = self.seq
        self.seq += 1
        return value


class LoopFailure(Exception):
    """A protocol/state failure that ends the interaction with ``failed``."""

    def __init__(self, cause: str, message: str, phase: str = "protocol") -> None:
        super().__init__(message)
        self.cause = cause
        self.message = message
        self.phase = phase
