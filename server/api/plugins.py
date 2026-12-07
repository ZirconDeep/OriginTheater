"""Plugin endpoints: the list, settings, running a button action, and asking one to stop.

These routes never take a world lock and never write a world repository: a
plugin's switch and settings are local runtime state, and an action only
receives read-only access to a world. Validation details name fields and
reasons; a secret never appears in a response, an error payload or a log line.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Request

from server.api.narrative import media_url
from server.api.schemas import (
    PluginActionRequest,
    PluginActionResponse,
    PluginCancelRequest,
    PluginCancelResponse,
    PluginListItem,
    PluginsListResponse,
    PluginUpdateRequest,
    error_responses,
)
from server.api.settings import SettingsRoute
from server.errors import AppError, Conflict, InvalidRequest, NotFound
from server.plugins import host as plugin_host
from server.runtime import plugins as store

router = APIRouter(route_class=SettingsRoute)

logger = logging.getLogger(__name__)

_PLUGIN_REASONS = {
    "plugin_not_found": "No plugin with this id",
    "plugin_not_loaded": "The plugin failed to load; see the plugins page",
    "plugin_not_running": "The plugin is not active; its switch takes effect after a restart",
    "action_not_found": "The plugin has no clickable action with this name",
    "world_not_found": "World not found",
    "round_not_found": "The round has no narrative",
}


def host_of(request: Request) -> plugin_host.PluginHost:
    return request.app.state.plugin_host


@router.get("/plugins", response_model=PluginsListResponse)
async def list_plugins(request: Request) -> PluginsListResponse:
    host = host_of(request)
    return PluginsListResponse(
        plugins=[PluginListItem(**host.describe(plugin)) for plugin in host.plugins.values()]
    )


@router.put(
    "/plugins/{plugin_id}",
    response_model=PluginListItem,
    responses=error_responses(404, 409, 422),
)
async def put_plugin(
    request: Request, plugin_id: str, payload: PluginUpdateRequest
) -> PluginListItem:
    host = host_of(request)
    if plugin_id not in host.plugins:
        raise NotFound("No plugin with this id", reason="plugin_not_found")
    try:
        plugin = host.save(plugin_id, enabled=payload.enabled, settings=payload.settings)
    except plugin_host.SettingsError as exc:
        raise InvalidRequest(
            "The plugin rejected these settings", details={"fields": exc.fields}
        ) from None
    except store.PluginsStateError as exc:
        raise Conflict("Plugin settings cannot be saved", reason="plugins_state") from exc
    return PluginListItem(**host.describe(plugin))


@router.post(
    "/plugins/{plugin_id}/actions/{action}",
    response_model=PluginActionResponse,
    responses=error_responses(404, 409, 422, 500),
)
async def run_plugin_action(
    request: Request, plugin_id: str, action: str, payload: PluginActionRequest
) -> PluginActionResponse:
    host = host_of(request)
    world_id, round_number = _target(payload)
    try:
        result = await host.run_button_action(
            plugin_id,
            action,
            world_id=world_id,
            round_number=round_number,
            arguments=payload.arguments,
        )
    except plugin_host.RoundRequired as exc:
        raise InvalidRequest(
            "A button on a story round needs the world and the round",
            details={
                "fields": [{"field": name, "message": "Field required"} for name in exc.missing]
            },
        ) from None
    except plugin_host.Busy as exc:
        raise Conflict("The action is already running", reason=exc.reason) from None
    except plugin_host.ActionCancelled as exc:
        raise Conflict("The action was cancelled", reason="cancelled") from exc
    except plugin_host.NotConfigured as exc:
        raise Conflict(
            "The plugin needs settings before it can run",
            reason="not_configured",
            details={"missing": list(exc.missing)},
        ) from None
    except plugin_host.Unavailable as exc:
        _raise_unavailable(exc)
    except plugin_host.ActionError as exc:
        _raise_action_error(plugin_id, action, exc)
    except plugin_host.CallError as exc:
        # The host's own "which plugin, which action, why"; text the author may see.
        _raise_action_failure(plugin_id, action, str(exc), exc)
    except Exception as exc:  # noqa: BLE001 - a plugin's failure is reported, never a traceback
        logger.warning("Plugin %s action %s failed: %s", plugin_id, action, type(exc).__name__)
        raise AppError(
            "The plugin action failed",
            details={"plugin": plugin_id, "action": action, "message": type(exc).__name__},
            code="plugin_action_failed",
            status_code=500,
        ) from exc
    return PluginActionResponse(
        text=result.text,
        media=[_media(payload.world_id, item) for item in result.media],
        data=result.data,
    )


@router.post(
    "/plugins/{plugin_id}/actions/{action}/cancel",
    response_model=PluginCancelResponse,
    status_code=202,
    responses=error_responses(404, 422),
)
async def cancel_plugin_action(
    request: Request, plugin_id: str, action: str, payload: PluginCancelRequest
) -> PluginCancelResponse:
    """Ask a running button action to stop.

    The request that started it then ends as cancelled, unless the handler
    finished in the very same moment. The ask names the same plugin, action,
    world and round the button did, so it reaches a run that another tab or
    an earlier page started.
    """
    host = host_of(request)
    world_id, round_number = _target(payload)
    running = host.cancel_button_action(
        plugin_id, action, world_id=world_id, round_number=round_number
    )
    if not running:
        raise NotFound("The action is not running", reason="not_running")
    return PluginCancelResponse()


def _target(payload: PluginActionRequest | PluginCancelRequest) -> tuple[str, int]:
    """How a request names its button: a world and a round, or neither on the settings page."""
    return payload.world_id or "", payload.round or 0


def _raise_unavailable(exc: plugin_host.Unavailable) -> None:
    status = 404 if exc.reason.endswith("not_found") else 409
    raise AppError(
        _PLUGIN_REASONS.get(exc.reason, "The action cannot run"),
        code="not_found" if status == 404 else "conflict",
        details={"reason": exc.reason},
        status_code=status,
    ) from exc


def _raise_action_error(plugin_id: str, action: str, exc: plugin_host.ActionError) -> None:
    if exc.field is not None:
        raise InvalidRequest(
            "The plugin rejected an argument",
            details={"fields": [{"field": exc.field, "message": str(exc)}]},
        ) from None
    _raise_action_failure(plugin_id, action, str(exc), exc)


def _raise_action_failure(plugin_id: str, action: str, message: str, exc: Exception) -> None:
    """A failure whose message is safe to show: the plugin's own words or the host's."""
    raise AppError(
        "The plugin action failed",
        details={"plugin": plugin_id, "action": action, "message": message},
        code="plugin_action_failed",
        status_code=500,
    ) from exc


def _media(world_id: str, item: Any) -> dict[str, str]:
    """One produced media file as the browser gets it."""
    return {
        "url": media_url(world_id, item.interaction_id, item.filename),
        "type": item.content_type or "",
        "plugin": item.plugin,
    }
