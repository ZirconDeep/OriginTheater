"""The plugin host: owns loaded plugins and runs their actions.

Loading lives in ``loader.py``, declarations in ``declarations.py``, errors in
``errors.py``, temporary media staging in ``media.py``, and the per-call
context in ``context.py``. Public types are re-exported here for callers.

An action runs on two paths and has no time limit on either. As a button it is
an ordinary HTTP request: a second click on the same button is refused while
the first runs, no more than a few run at once, and the author may ask one to
stop. As a tool the engine runs it inside the generation loop and owns
cancellation; the host only builds the ``ctx``.
"""

from __future__ import annotations

import asyncio
import logging
import weakref
from collections.abc import Awaitable, Callable, Iterable
from pathlib import Path
from typing import Any

from server.llm.client import ModelClient
from server.plugins import settings as settings_tools
from server.plugins.context import MODEL_SETTING, Context, round_facts
from server.plugins.declarations import (
    ACTION_NAME,
    FIELD_TYPES,
    PLUGIN_ID,
    SETTING_KEY,
    TOOL_NAME_LIMIT,
    Action,
    ActionResult,
    Button,
    DeclarationHost,
    Field,
    PluginCallable,
    Tool,
)
from server.plugins.errors import (
    ActionCancelled,
    ActionError,
    Busy,
    CallError,
    DeclarationError,
    NotConfigured,
    PluginError,
    RoundRequired,
    SettingsError,
    Unavailable,
)
from server.plugins.loader import LoadedPlugin, load
from server.plugins.media import MediaSocket, MediaStaging
from server.runtime import grants
from server.runtime import plugins as store
from server.runtime.dirs import DataLayout
from server.tool_contract import PluginTool, PluginToolError, ToolScope
from server.world import loader as world_loader
from server.world import revision
from server.world.errors import WorldNotFound
from server.world.events import USER, event_type, round_events_cached

logger = logging.getLogger(__name__)

# Where a settings-page button "stands": a directory under the data root that
# is never created, so such a button can read no world and no data file.
NO_WORLD_DIR = "no-world"
# Cap concurrent button actions to avoid stacking heavy local work (image/TTS/subagent).
MAX_CONCURRENT_BUTTON_ACTIONS = 2

__all__ = [
    "ACTION_NAME",
    "FIELD_TYPES",
    "MAX_CONCURRENT_BUTTON_ACTIONS",
    "MODEL_SETTING",
    "NO_WORLD_DIR",
    "PLUGIN_ID",
    "SETTING_KEY",
    "TOOL_NAME_LIMIT",
    "Action",
    "ActionCancelled",
    "ActionError",
    "ActionResult",
    "Busy",
    "Button",
    "CallError",
    "Context",
    "DeclarationError",
    "DeclarationHost",
    "Field",
    "LoadedPlugin",
    "MediaSocket",
    "MediaStaging",
    "NotConfigured",
    "PluginCallable",
    "PluginError",
    "PluginHost",
    "RoundRequired",
    "SettingsError",
    "Tool",
    "Unavailable",
    "cancel_all",
    "load",
]

# Every host that is alive. The server asks them all to stop when it shuts
# down, and it does not know which app holds which.
_live_hosts: weakref.WeakSet[PluginHost] = weakref.WeakSet()


def _round_allows_director_log(world_dir: Path, round_no: int) -> bool:
    """The value the round froze on its first user event; False when it has none."""
    for _index, event in round_events_cached(world_dir, round_no):
        if event_type(event) == USER:
            return bool(event.get("history_allow_director_log", False))
    return False


class PluginHost:
    """Owns the loaded plugins and runs their actions on the button path."""

    def __init__(
        self,
        layout: DataLayout,
        *,
        sources: Iterable[Any] | None = None,
        http_client: Callable[[], Any] | None = None,
    ) -> None:
        self.layout = layout
        # The app's pooled HTTP client, fetched lazily (it opens on first use).
        self.http_client = http_client or (lambda: None)
        self.plugins: dict[str, LoadedPlugin] = load(sources, layout)
        # The button actions that run now, each with the signal that stops it.
        self._button_cancels: dict[tuple[str, str, str, int], asyncio.Event] = {}
        # Cancel signals for active tool-path invocations (e.g. subagent__run).
        self._tool_cancels: set[asyncio.Event] = set()
        _live_hosts.add(self)

    def tool_registry(self) -> dict[str, PluginTool]:
        """What the engine gets: the tool-exposed actions of running plugins."""
        return {
            f"{plugin.id}__{action.name}": PluginTool(
                name=f"{plugin.id}__{action.name}",
                description=action.tool.description,
                parameters=action.tool.parameters,
                run=self._tool_run(plugin.id, action.name),
            )
            for plugin in self.plugins.values()
            if plugin.running
            for action in plugin.host.actions.values()
            if action.tool is not None
        }

    def describe(self, plugin: LoadedPlugin) -> dict[str, Any]:
        """One plugin as the list endpoint shows it (secrets masked).

        A ``model`` field offers the configured model profiles as its options,
        so a plugin never needs to know how profiles are stored.
        """
        decl = plugin.host
        if plugin.error is not None:
            # A failed plugin may hold half-registered or invalid declarations.
            return {
                "id": plugin.id,
                "name": plugin.name,
                "description": plugin.description,
                "enabled": plugin.enabled,
                "active": False,
                "has_settings_component": False,
                "error": plugin.error,
                "fields": [],
                "secret_keys": [],
                "required_settings": [],
                "settings": {},
                "buttons": [],
                "tool_actions": [],
                "exposed": [],
            }
        profiles = _model_profiles(self.layout)
        return {
            "id": plugin.id,
            "name": plugin.name,
            "description": plugin.description,
            "enabled": plugin.enabled,
            "active": plugin.running,
            "has_settings_component": decl.has_settings_component,
            "error": plugin.error,
            "fields": [
                {
                    "key": item.key,
                    "label": item.label,
                    "type": item.type,
                    "default": item.default,
                    "options": profiles if item.type == "model" else list(item.options),
                    "description": item.description,
                }
                for item in decl.fields
            ],
            "secret_keys": sorted(_secrets(decl)),
            "required_settings": list(decl.required_settings),
            "settings": settings_tools.mask_secrets(self._settings_of(plugin), _secrets(decl)),
            "buttons": [
                {
                    "action": action.name,
                    "label": action.button.label,
                    "placement": action.button.placement,
                    "parameters": action.button.parameters,
                }
                for action in decl.actions.values()
                if action.button is not None
            ],
            "tool_actions": [
                action.name for action in decl.actions.values() if action.tool is not None
            ],
            "exposed": [
                {"action": action.name, "parameters": action.exposed.parameters}
                for action in decl.actions.values()
                if action.exposed is not None
            ],
        }

    def _settings_of(self, plugin: LoadedPlugin) -> dict[str, Any]:
        """Declared defaults under whatever the author saved."""
        defaults = {
            item.key: item.default for item in plugin.host.fields if item.default is not None
        }
        saved = store.load_plugins(self.layout).plugins.get(plugin.id)
        return settings_tools.merge_settings(
            defaults, saved.settings if saved else {}, _secrets(plugin.host)
        )

    def save(self, plugin_id: str, *, enabled: bool | None, settings: dict | None) -> LoadedPlugin:
        """Switch a plugin on or off and merge settings into its stored ones.

        The plugin's validator sees the merged settings first and may reject
        them; then the file is written under the process-wide lock.
        """
        plugin = self.plugins[plugin_id]
        decl = plugin.host

        def mutate(state: store.PluginsFile) -> None:
            current = state.plugins.get(plugin_id) or store.PluginState(
                enabled=decl.default_enabled, settings={}
            )
            merged = (
                settings_tools.merge_settings(current.settings, settings, _secrets(decl))
                if settings is not None
                else current.settings
            )
            if settings is not None and decl.validate_settings is not None and plugin.error is None:
                effective = settings_tools.merge_settings(
                    {item.key: item.default for item in decl.fields if item.default is not None},
                    merged,
                    _secrets(decl),
                )
                try:
                    decl.validate_settings(effective)
                except SettingsError:
                    raise
                except Exception as exc:  # noqa: BLE001 - a validator sees secrets; its text never passes on
                    # Whatever else a validator raises is a rejection. Its reason
                    # stays in the class name, not in a traceback with settings in it.
                    logger.warning(
                        "Plugin %s settings validator raised %s", plugin_id, type(exc).__name__
                    )
                    raise SettingsError(
                        [
                            {
                                "field": "",
                                "message": f"the plugin's validator raised {type(exc).__name__}",
                            }
                        ]
                    ) from None
            state.plugins[plugin_id] = store.PluginState(
                enabled=enabled if enabled is not None else current.enabled, settings=merged
            )

        store.update_plugins(self.layout, mutate)
        plugin.enabled = enabled if enabled is not None else plugin.enabled
        return plugin

    def model_client(self, settings: dict) -> ModelClient:
        """The model a plugin may call, not retried.

        The profile named in the plugin's ``model`` setting; left empty, the
        one the author has active at that moment, as read from the credentials
        file. A plugin that must choose declares the setting required through
        ``host.settings(required_settings=...)``; the check before its action then stops
        an empty choice, and there is no fallback. With nothing active either,
        this raises ``NotConfigured``.
        Retrying would hold the queue the director's generation waits in.
        The author's own timeout stands: a slow model is for the author to stop.
        """
        from server.runtime import credentials

        inspection = credentials.inspect_credentials(self.layout)
        creds = inspection.credentials
        name = settings.get(MODEL_SETTING)
        if not name:
            if creds is None or not creds.active:
                raise NotConfigured((MODEL_SETTING,))
            profile = creds.profiles[creds.active]
        else:
            profile = creds.profiles.get(str(name)) if creds is not None else None
            if profile is None:
                raise ActionError(f"model profile '{name}' is not configured")
        unretrying = profile.model_copy(update={"max_retries": 0})
        return ModelClient(unretrying, client=self.http_client())

    def _require_configured(self, plugin: LoadedPlugin) -> None:
        settings = self._settings_of(plugin)
        missing = [
            key
            for key in plugin.host.required_settings
            if (val := settings_tools.value_at(settings, key)) is None
            or (isinstance(val, str) and not val.strip())
        ]
        if missing:
            raise NotConfigured(missing)

    def _context(
        self,
        plugin: LoadedPlugin,
        *,
        world_id: str,
        world_dir: Path,
        round_number: int,
        arguments: dict,
        cancel_event: asyncio.Event,
        interaction_id: str | None,
        commit_hash: str | None,
        narrative: str | None,
        staging: MediaStaging | None = None,
        allow_director_log: bool = False,
    ) -> Context:
        return Context(
            plugin_id=plugin.id,
            world_id=world_id,
            world_dir=world_dir,
            round_number=round_number,
            arguments=dict(arguments),
            settings=self._settings_of(plugin),
            cancel_event=cancel_event,
            interaction_id=interaction_id,
            commit_hash=commit_hash,
            narrative=narrative,
            roots=() if round_number == 0 else grants.roots_for(self.layout, world_id),
            allow_director_log=allow_director_log,
            _host=self,
            _staging=staging,
        )

    def _tool_run(
        self, plugin_id: str, action_name: str
    ) -> Callable[[dict, ToolScope], Awaitable[Any]]:
        async def run(args: dict, scope: ToolScope) -> Any:
            plugin = self.plugins[plugin_id]
            action = plugin.host.actions[action_name]
            staging = MediaStaging(self.layout, cancel_event=scope.cancel)

            def prepare() -> Context:
                if not plugin.running:
                    raise Unavailable("plugin_not_running")
                self._require_configured(plugin)
                narrative = round_facts(scope.world_dir, scope.round)["narrative"]
                return self._context(
                    plugin,
                    world_id=scope.world_id,
                    world_dir=scope.world_dir,
                    round_number=scope.round,
                    arguments=args,
                    cancel_event=scope.cancel,
                    interaction_id=scope.interaction_id,
                    commit_hash=None,
                    narrative=narrative,
                    staging=staging,
                    allow_director_log=scope.allow_director_log,
                )

            self._tool_cancels.add(scope.cancel)
            try:
                try:
                    ctx = await asyncio.to_thread(prepare)
                except (Unavailable, NotConfigured) as exc:
                    raise PluginToolError(self._reason_text(exc)) from None
                try:
                    # Run the real handler directly so the engine's race_cancel/settle
                    # controls cleanup grace, double cancellation, and swallowed answers.
                    raw_result = await action.handler(ctx)
                    if isinstance(raw_result, ActionResult):
                        result = raw_result
                        if result.text is not None and not isinstance(result.text, str):
                            return result.text
                    elif isinstance(raw_result, str):
                        result = ActionResult(text=raw_result)
                    else:
                        return raw_result
                    if scope.cancel.is_set() and (staging._staged or staging._metas):
                        raise PluginToolError("cancelled")
                    commit_task = asyncio.ensure_future(
                        asyncio.to_thread(staging.commit, scope.world_id)
                    )
                    try:
                        await asyncio.shield(commit_task)
                    except asyncio.CancelledError:
                        # Finish the in-flight commit before finally discards staging;
                        # if it committed cleanly, keep the handler's answer.
                        await commit_task
                except (ActionError, CallError) as exc:
                    # Text the plugin chose, or the host's own "which plugin, which action".
                    raise PluginToolError(str(exc)) from None
                except asyncio.CancelledError:
                    if not scope.cancel.is_set():
                        raise
                    raise PluginToolError("cancelled") from None
            finally:
                self._tool_cancels.discard(scope.cancel)
                staging.discard()
            return result.text or ""

        return run

    async def run_button_action(
        self,
        plugin_id: str,
        action_name: str,
        *,
        world_id: str,
        round_number: int,
        arguments: dict | None = None,
    ) -> ActionResult:
        """Run a button action; see the module docstring.

        A button on a story round names its world and round (``round_number`` > 0);
        one on the plugin's settings page belongs to no round and runs with
        neither, so it has no narrative to read and cannot attach media.
        """
        plugin = self.plugins.get(plugin_id)
        if plugin is None:
            raise Unavailable("plugin_not_found")
        if plugin.error is not None:
            raise Unavailable("plugin_not_loaded")
        # The switch takes effect after a restart: what runs is what was active at startup.
        if not plugin.running:
            raise Unavailable("plugin_not_running")
        action = plugin.host.actions.get(action_name)
        if action is None or action.button is None:
            raise Unavailable("action_not_found")
        key = self._button_key(plugin_id, action_name, world_id, round_number)
        world_id, round_number = key[2], key[3]
        if action.button.placement == "round" and (not world_id or round_number == 0):
            raise RoundRequired(
                name
                for name, missing in (("world_id", not world_id), ("round", round_number == 0))
                if missing
            )
        if (
            key in self._button_cancels
            or len(self._button_cancels) >= MAX_CONCURRENT_BUTTON_ACTIONS
        ):
            raise Busy("in_progress" if key in self._button_cancels else "busy")
        cancel_event = asyncio.Event()
        self._button_cancels[key] = cancel_event
        try:
            if round_number == 0:
                # No world, whatever the request named: a directory that is never
                # created, so the plugin can read neither the data root nor a world.
                opened_path = self.layout.root / NO_WORLD_DIR
                facts: dict[str, Any] = {
                    "interaction_id": None,
                    "commit_hash": None,
                    "narrative": None,
                    "allow_director_log": False,
                }
            else:

                def load_target() -> tuple[Path, dict[str, Any]]:
                    try:
                        path = world_loader.load_world(self.layout, world_id).path
                    except WorldNotFound as exc:
                        raise Unavailable("world_not_found") from exc
                    loaded_facts = round_facts(path, round_number)
                    if loaded_facts["narrative"] is None:
                        raise Unavailable("round_not_found")
                    loaded_facts["allow_director_log"] = _round_allows_director_log(
                        path, round_number
                    )
                    return path, loaded_facts

                opened_path, facts = await asyncio.to_thread(load_target)
            staging = MediaStaging(self.layout, cancel_event=cancel_event)
            try:

                def build_context() -> Context:
                    self._require_configured(plugin)
                    return self._context(
                        plugin,
                        world_id=world_id,
                        world_dir=opened_path,
                        round_number=round_number,
                        arguments=arguments or {},
                        cancel_event=cancel_event,
                        interaction_id=facts["interaction_id"],
                        commit_hash=facts["commit_hash"],
                        narrative=facts["narrative"],
                        staging=staging,
                        allow_director_log=facts["allow_director_log"],
                    )

                ctx = await asyncio.to_thread(build_context)
                result = await _await_or_cancel(action.handler(ctx), ctx)
                if result.text is not None and not isinstance(result.text, str):
                    raise ActionError("plugin action returned non-text result")
                if cancel_event.is_set():
                    raise ActionCancelled()
                commit_task = asyncio.ensure_future(asyncio.to_thread(staging.commit, world_id))
                try:
                    await asyncio.shield(commit_task)
                except asyncio.CancelledError:
                    await commit_task
                    raise
            finally:
                staging.discard()
            result.media = result.media + [
                ref for ref in staging.referenced if ref not in result.media
            ]
            if round_number != 0:
                revision.bump(opened_path)
            return result
        finally:
            del self._button_cancels[key]

    def _button_key(
        self, plugin_id: str, action_name: str, world_id: str, round_number: int
    ) -> tuple[str, str, str, int]:
        plugin = self.plugins.get(plugin_id)
        action = plugin.host.actions.get(action_name) if plugin is not None else None
        if (
            action is not None
            and action.button is not None
            and action.button.placement == "settings"
        ):
            # A settings button never touches a world, whatever the request sent.
            return (plugin_id, action_name, "", 0)
        return (plugin_id, action_name, world_id, round_number)

    def cancel_button_action(
        self, plugin_id: str, action_name: str, *, world_id: str, round_number: int
    ) -> bool:
        """Ask the button action known by these four to stop.

        True when it was running: its cancel signal is set, the handler is
        cancelled at its next await, and the request it belongs to ends as
        cancelled — unless the handler finishes in that same moment, in which
        case the request keeps its result and the ask still counts as taken.
        A plugin it called on stops with it: both watch one signal.
        """
        cancel_event = self._button_cancels.get(
            self._button_key(plugin_id, action_name, world_id, round_number)
        )
        if cancel_event is None:
            return False
        cancel_event.set()
        return True

    def has_active_actions(self) -> bool:
        """Whether any plugin button or tool action is currently running."""
        return bool(self._button_cancels or self._tool_cancels)

    def cancel_all(self) -> int:
        """Ask every active button or tool action on this host to stop."""
        events = list(
            {id(ev): ev for ev in (*self._button_cancels.values(), *self._tool_cancels)}.values()
        )
        for cancel_event in events:
            cancel_event.set()
        return len(events)

    async def call(
        self, caller: Context, plugin_id: str, action_name: str, *, arguments: dict
    ) -> ActionResult:
        """Run an action another plugin offers, for the plugin that asked.

        The called plugin gets a context of its own: the caller's world, round,
        interaction and cancel signal, but its own settings and the arguments
        the caller passed, and no right to call on. The call runs inside the
        caller's request: it takes no button slot and keeps no in-progress key.
        """
        plugin = self.plugins.get(plugin_id)
        if plugin is None or not plugin.running:
            raise CallError("unavailable", f"plugin '{plugin_id}' is not available")
        target = plugin.host.actions.get(action_name)
        if target is None or target.exposed is None:
            raise CallError(
                "not_exposed", f"plugin '{plugin_id}' does not expose an action '{action_name}'"
            )
        try:
            self._require_configured(plugin)
        except NotConfigured as exc:
            raise CallError(
                "unavailable", f"plugin '{plugin_id}' is not configured: {', '.join(exc.missing)}"
            ) from None
        ctx = Context(
            plugin_id=plugin.id,
            world_id=caller.world_id,
            world_dir=caller.world_dir,
            round_number=caller.round_number,
            arguments=dict(arguments),
            settings=self._settings_of(plugin),
            cancel_event=caller.cancel_event,
            interaction_id=caller.interaction_id,
            commit_hash=caller.commit_hash,
            narrative=caller.narrative,
            roots=caller.roots,
            allow_director_log=caller.allow_director_log,
            _host=self,
            _depth=caller._depth + 1,
            _staging=caller._staging,
        )
        named = f"plugin '{plugin_id}' action '{action_name}'"
        checkpoint = caller._staging.checkpoint() if caller._staging is not None else None

        def rollback_staged() -> None:
            if caller._staging is not None and checkpoint is not None:
                caller._staging.rollback(checkpoint)

        try:
            result = await _await_or_cancel(target.handler(ctx), ctx)
        except asyncio.CancelledError:
            rollback_staged()
            raise
        except ActionCancelled:
            rollback_staged()
            raise  # the caller is being cancelled as well; not a failure of the callee
        except ActionError as exc:
            rollback_staged()
            raise CallError("failed", f"{named} failed: {exc}") from None
        except CallError:
            rollback_staged()
            raise
        except Exception as exc:  # noqa: BLE001 - the class only; its message may carry a secret
            rollback_staged()
            raise CallError("failed", f"{named} failed: {type(exc).__name__}") from exc
        if not (result.text or result.media or result.data is not None):
            rollback_staged()
            raise CallError("no_result", f"{named} returned nothing")
        return result

    def _reason_text(self, exc: Exception) -> str:
        if isinstance(exc, NotConfigured):
            return "not configured: " + ", ".join(exc.missing)
        return str(exc)


def cancel_all() -> int:
    """Ask every running button action of every live host to stop; how many were asked.

    For the server's shutdown, on the event loop's own thread. The actions
    then end as cancelled, each releasing its slot and its staged media.
    """
    return sum(host.cancel_all() for host in list(_live_hosts))


def _secrets(decl: DeclarationHost) -> frozenset[str]:
    """Every key that holds a secret: the declared ones and every ``secret`` field.

    A field of type ``secret`` is a secret by declaration; listing a key again
    under ``secret_keys`` is for secrets that live inside nested settings.
    """
    return frozenset(decl.secret_keys) | {item.key for item in decl.fields if item.type == "secret"}


def _model_profiles(layout: DataLayout) -> list[str]:
    """Names of the model profiles the author configured; empty when unreadable."""
    from server.runtime import credentials

    inspection = credentials.inspect_credentials(layout)
    return list(inspection.credentials.profiles) if inspection.credentials is not None else []


def _as_result(value: Any) -> ActionResult:
    if isinstance(value, ActionResult):
        return value
    if isinstance(value, str):
        return ActionResult(text=value)
    return ActionResult()


async def _await_or_cancel(awaitable: Awaitable[Any], ctx: Context) -> ActionResult:
    """Run a handler until it ends, the cancel signal is set, or the caller is cancelled.

    There is no time limit: an action ends when its handler returns or when
    someone asks it to stop. On the button path that is the author's cancel
    request; on the tool path it is the engine stopping the interaction. A
    cancelled handler's task is cancelled and abandoned, not awaited: a
    handler that swallowed the cancellation would otherwise never let go, and
    the button must be free for the next click. Whatever it raises after that
    is on record by class name only (``_log_abandoned``), never as asyncio's
    own "never retrieved" line with the exception text in it. When the
    caller's own task is cancelled (the engine stopping the tool), the handler
    stops with it: no orphan keeps the ctx after the interaction has ended.
    """
    task = asyncio.ensure_future(awaitable)
    task.add_done_callback(_log_abandoned)
    waiter = asyncio.ensure_future(ctx.cancel_event.wait())
    try:
        done, _pending = await asyncio.wait({task, waiter}, return_when=asyncio.FIRST_COMPLETED)
    except asyncio.CancelledError:
        task.cancel()
        raise
    finally:
        waiter.cancel()
    if task in done:
        return _as_result(task.result())
    # Only the cancel signal can end the wait without the handler.
    task.cancel()
    raise ActionCancelled()


def _log_abandoned(task: asyncio.Future) -> None:
    """Take note of how a handler task ended, so asyncio never logs its text.

    A task nobody awaits would otherwise be reported by asyncio with the full
    exception, message included; a plugin's message may carry a key.
    """
    if task.cancelled():
        return
    error = task.exception()
    if error is not None and not isinstance(error, ActionCancelled):
        logger.warning("A plugin action ended with %s", type(error).__name__)
