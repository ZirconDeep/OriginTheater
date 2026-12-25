"""The prompt preset file lifecycle.

The document model, built-in default and content hash live in
:mod:`server.llm.preset`; this module owns the JSON file under ``data/prompts``.
Missing files seed the built-in default; damaged files raise :class:`PresetInvalid`.
"""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass
from typing import Literal

from pydantic import ValidationError

from server.llm.preset import (
    PRESET_SCHEMA_VERSION,
    PromptPreset,
    default_preset,
    preset_hash,
)
from server.runtime.dirs import DataLayout
from server.runtime.fs import read_json, write_text_atomic

logger = logging.getLogger(__name__)


class PresetInvalid(RuntimeError):
    """The preset was rejected before writing, or could not be read back."""

    def __init__(self, message: str, *, fields: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.fields = fields


InspectionReason = Literal[
    "missing",
    "unreadable",
    "invalid_json",
    "unsupported_version",
    "invalid_fields",
]


@dataclass(frozen=True)
class PresetInspection:
    """A lenient read of the preset file."""

    preset: PromptPreset | None
    reason: InspectionReason | None = None
    fields: tuple[str, ...] = ()

    @property
    def usable(self) -> bool:
        """Missing is the usable default view; only a damaged file is unusable."""
        return self.preset is not None or self.reason == "missing"


def _validation_fields(exc: ValidationError) -> tuple[str, ...]:
    return tuple(".".join(str(part) for part in error["loc"]) or "preset" for error in exc.errors())


def inspect_preset(layout: DataLayout) -> PresetInspection:
    """Read the file without raising: missing or damaged is a repairable state."""
    payload, reason = read_json(layout.preset_file)
    if reason is not None:
        return PresetInspection(None, reason)
    if (
        isinstance(payload, dict)
        and "schema_version" in payload
        and payload.get("schema_version") != PRESET_SCHEMA_VERSION
    ):
        return PresetInspection(None, "unsupported_version")
    try:
        state = PromptPreset.model_validate(payload)
    except ValidationError as exc:
        return PresetInspection(None, "invalid_fields", _validation_fields(exc))
    return PresetInspection(state)


_PRESET_LOCK = threading.Lock()


def load_preset(layout: DataLayout) -> PromptPreset:
    """Strict read for generation; seeds the built-in default when missing."""
    with _PRESET_LOCK:
        inspection = inspect_preset(layout)
        if inspection.preset is not None:
            return inspection.preset
        if inspection.reason == "missing":
            return _save_preset_locked(layout, default_preset())
        raise PresetInvalid(
            f"prompt preset file {layout.preset_file} is unusable ({inspection.reason})",
            fields=inspection.fields,
        )


def _serialize(preset: PromptPreset) -> str:
    """File bytes keep every id; only the fingerprint strips them."""
    payload = preset.model_dump(mode="json", exclude_none=True)
    payload["total_budget"] = preset.total_budget
    payload.setdefault("history", {})["budget"] = preset.history.budget
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def save_preset(layout: DataLayout, preset: PromptPreset) -> PromptPreset:
    """Validate and atomically replace the preset file."""
    with _PRESET_LOCK:
        return _save_preset_locked(layout, preset)


def _save_preset_locked(layout: DataLayout, preset: PromptPreset) -> PromptPreset:
    try:
        preset = PromptPreset.model_validate(preset.model_dump())
    except ValidationError as exc:
        raise PresetInvalid("preset is invalid", fields=_validation_fields(exc)) from None

    existing = inspect_preset(layout)
    if existing.preset is not None:
        preset = preset.model_copy(update={"preset_id": existing.preset.preset_id})

    path = layout.preset_file
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, _serialize(preset))
    logger.info("Saved prompt preset %s (hash %s)", preset.preset_id, preset_hash(preset)[:12])
    return preset
