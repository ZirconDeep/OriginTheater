"""Locate and prepare the runtime data directory."""

from __future__ import annotations

import logging
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

DATA_DIR_ENV = "ORIGINTHEATER_DATA_DIR"

REPO_ROOT = Path(__file__).resolve().parents[2]


def default_data_root() -> Path:
    return REPO_ROOT / "data"


def resolve_data_root() -> Path:
    raw = os.environ.get(DATA_DIR_ENV)
    if raw:
        return Path(raw).expanduser().resolve()
    return default_data_root()


@dataclass(frozen=True)
class DataLayout:
    """Paths of the runtime data root. Only the pointers below are M0 state."""

    root: Path

    def __post_init__(self) -> None:
        object.__setattr__(self, "root", self.root.expanduser().resolve())

    @property
    def worlds(self) -> Path:
        return self.root / "worlds"

    @property
    def state(self) -> Path:
        return self.root / "state"

    @property
    def tmp(self) -> Path:
        return self.root / "tmp"

    @property
    def media(self) -> Path:
        """Plugin-made media; created on first write, never part of a world."""
        return self.root / "media"

    @property
    def themes(self) -> Path:
        """User-installed external UI themes; survives in-app updates."""
        return self.root / "themes"

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"

    @property
    def workspace_state_file(self) -> Path:
        return self.state / "workspace.json"

    @property
    def modes_state_file(self) -> Path:
        return self.state / "modes.json"

    @property
    def players_state_file(self) -> Path:
        return self.state / "players.json"

    @property
    def grants_state_file(self) -> Path:
        return self.state / "grants.json"

    @property
    def plugins_state_file(self) -> Path:
        return self.state / "plugins.json"

    @property
    def appearance_state_file(self) -> Path:
        return self.state / "appearance.json"

    @property
    def credentials_file(self) -> Path:
        return self.root / "credentials.json"

    @property
    def prompts_dir(self) -> Path:
        return self.root / "prompts"

    @property
    def preset_file(self) -> Path:
        return self.prompts_dir / "preset.json"

    def ensure(self) -> None:
        for path in (self.root, self.worlds, self.state, self.tmp, self.themes, self.logs_dir):
            path.mkdir(parents=True, exist_ok=True)

    def clear_tmp(self) -> list[Path]:
        """Remove stale staging entries and return the ones that could not be removed."""
        failed: list[Path] = []
        if not self.tmp.is_dir():
            return failed
        for child in self.tmp.iterdir():
            try:
                if child.is_dir():
                    shutil.rmtree(child)
                else:
                    child.unlink()
            except OSError as exc:
                logger.warning("Failed to clear stale tmp entry %s: %s", child, exc)
                failed.append(child)
        return failed


def build_layout() -> DataLayout:
    return DataLayout(root=resolve_data_root())
