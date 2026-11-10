"""Mode rules and gates.

The mode is a per-world preference stored outside the world. Switching never
creates a node; only switching back to immersive is gated, because it would
auto-approve a change set the author has not decided yet.
"""

from __future__ import annotations

from server.errors import Conflict


def require_switch_allowed(
    current: str, target_mode: str, *, generating: bool, has_pending: bool
) -> None:
    if generating:
        raise Conflict("a generation is running for this world", reason="generating")
    if current == target_mode:
        return
    if target_mode == "immersive" and has_pending:
        raise Conflict(
            "a change set is waiting; decide it before switching to immersive",
            reason="mode_blocked",
        )
