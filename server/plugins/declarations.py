"""Plugin declaration types and the ``DeclarationHost`` object passed to ``register``."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from server.plugins.errors import ActionError, SettingsError

if TYPE_CHECKING:
    from server.plugins.context import Context

PLUGIN_ID = re.compile(r"[A-Za-z0-9_-]{1,40}")
# A setting key names one value; a dotted path would be read two ways.
SETTING_KEY = re.compile(r"[A-Za-z0-9_-]{1,64}")
ACTION_NAME = re.compile(r"[A-Za-z0-9_-]{1,40}")
# Together with the plugin id and the separator a tool name may reach 64
# characters, the limit the engine checks.
TOOL_NAME_LIMIT = 64
FIELD_TYPES = ("text", "secret", "number", "switch", "select", "model")


@dataclass(frozen=True)
class Button:
    """An action the author can click: a label, where it shows, and the
    arguments it takes (a JSON schema the host renders as a form)."""

    label: str
    placement: Literal["round", "settings"] = "round"
    parameters: dict | None = None


@dataclass(frozen=True)
class Tool:
    """An action the director model may call inside a generation."""

    description: str
    parameters: dict = field(default_factory=dict)


@dataclass(frozen=True)
class PluginCallable:
    """An action other plugins may ask the host to run (the ``call`` socket)."""

    parameters: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Field:
    """One setting the host renders on the plugin's settings page."""

    key: str
    label: str
    type: Literal["text", "secret", "number", "switch", "select", "model"] = "text"
    default: Any = None
    options: tuple[str, ...] = ()
    description: str = ""


@dataclass(frozen=True)
class Action:
    name: str
    handler: Callable[[Context], Awaitable[Any]]
    button: Button | None = None
    tool: Tool | None = None
    exposed: PluginCallable | None = None


@dataclass
class ActionResult:
    """What an action produced: optional text, media files, and untyped JSON data."""

    text: str | None = None
    media: list = field(default_factory=list)
    data: dict[str, Any] | None = None


class DeclarationHost:
    """What a plugin's ``register`` receives: it only takes declarations.

    The declaration types hang off it, so a plugin writes ``host.Button(...)``
    and ``host.ActionError(...)`` without importing the host module.
    """

    Button = Button
    Tool = Tool
    PluginCallable = PluginCallable
    Field = Field
    ActionResult = ActionResult
    ActionError = ActionError
    SettingsError = SettingsError

    def __init__(self, plugin_id: str) -> None:
        self.id = plugin_id
        self.fields: list[Field] = []
        self.secret_keys: tuple[str, ...] = ()
        self.required_settings: tuple[str, ...] = ()
        self.default_enabled = True
        self.validate_settings: Callable[[dict], None] | None = None
        self.actions: dict[str, Action] = {}
        self.has_settings_component = False

    def settings(
        self,
        *,
        fields: Sequence[Field] = (),
        secret_keys: Sequence[str] = (),
        required_settings: Sequence[str] = (),
        default_enabled: bool = True,
        validate: Callable[[dict], None] | None = None,
    ) -> None:
        """Declare the settings page and the keys an action cannot run without.

        ``validate`` receives the merged settings before a save and raises
        ``SettingsError`` to reject them; it is also a plugin's own contract
        with itself, so it sees secrets in clear.
        """
        # A field may be given as a ``Field`` or as a plain dict of its attributes.
        self.fields = [item if isinstance(item, Field) else Field(**item) for item in fields]
        self.secret_keys = tuple(secret_keys)
        self.required_settings = tuple(required_settings)
        self.default_enabled = default_enabled
        self.validate_settings = validate

    def action(
        self,
        name: str,
        handler: Callable[[Context], Awaitable[Any]],
        *,
        button: Button | None = None,
        tool: Tool | None = None,
        exposed: PluginCallable | None = None,
    ) -> None:
        """Register one action and how it is exposed; one handler serves all."""
        self.actions[name] = Action(
            name=name, handler=handler, button=button, tool=tool, exposed=exposed
        )

    def settings_component(self) -> None:
        """Say the plugin brings a front-end component for its settings page."""

        self.has_settings_component = True
