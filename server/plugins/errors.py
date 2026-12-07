"""Structured error types raised and translated by the plugin host."""

from __future__ import annotations

from collections.abc import Sequence


class PluginError(Exception):
    """What the host turns into a structured response; safe to show."""


class NotConfigured(PluginError):
    """A setting the plugin declared as required has no value."""

    def __init__(self, missing: Sequence[str]) -> None:
        super().__init__("not configured")
        self.missing = tuple(missing)


class ActionError(PluginError):
    """A plugin's own reason for failing: text it chose for the author.

    ``field`` names the argument the reason is about; the response then says
    so, and the form can point at it.
    """

    def __init__(self, message: str, *, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


class SettingsError(PluginError):
    """A plugin rejects settings that were saved: field names and reasons."""

    def __init__(self, fields: Sequence[dict[str, str]]) -> None:
        super().__init__("settings rejected")
        self.fields = [dict(item) for item in fields]


class DeclarationError(ValueError):
    """A declaration the host refused; its text is the host's own, safe to show."""


class CallError(PluginError):
    """A plugin's call to another plugin failed; ``kind`` says which of the ways:

    ``depth`` (a called plugin may not call on), ``unavailable`` (the plugin is
    not there, not loaded or switched off), ``not_exposed`` (the action exists
    but is not offered to other plugins), ``failed`` (it ran and raised),
    ``no_result`` (it returned nothing). The message names the plugin and the
    action.
    """

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


class ActionCancelled(PluginError):
    """The cancel signal ended the action: not a failure of the plugin's."""


class RoundRequired(PluginError):
    """A button that lives on a story round was asked for without one."""

    def __init__(self, missing: Sequence[str]) -> None:
        super().__init__("a round is required")
        self.missing = tuple(missing)


class Busy(PluginError):
    """The same button is already running, or too many are; ``reason`` says which."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class Unavailable(PluginError):
    """The plugin, its action, or the round it was asked about does not exist
    or cannot run; ``reason`` says which."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason
