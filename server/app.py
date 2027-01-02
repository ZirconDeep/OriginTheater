"""FastAPI application factory: API routes first, then static hosting."""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable, Sequence
from contextlib import asynccontextmanager
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from server.api.appearance import router as appearance_router
from server.api.director import router as director_router
from server.api.grants import router as grants_router
from server.api.guard import SAFE_METHODS, LocalGuardMiddleware
from server.api.health import router as health_router
from server.api.history import router as history_router
from server.api.manual import router as manual_router
from server.api.media import router as media_router
from server.api.modes import router as modes_router
from server.api.narrative import router as narrative_router
from server.api.plugins import router as plugins_router
from server.api.prompts import router as prompts_router
from server.api.runs import router as runs_router
from server.api.settings import router as settings_router
from server.api.updates import router as updates_router
from server.api.world_state import router as world_state_router
from server.api.worlds import router as worlds_router
from server.engine import session
from server.engine.generation import GenerationRunner
from server.engine.locks import WorldLocks
from server.errors import (
    AppError,
    app_error_handler,
    error_payload,
    internal_error_handler,
    validation_error_handler,
)
from server.llm.client import ModelClient
from server.plugins.host import PluginHost
from server.runtime.credentials import ensure_default_credentials
from server.runtime.dirs import DataLayout, build_layout
from server.runtime.presets import load_preset
from server.runtime.updater import UpdateManager
from server.world import loader
from server.world.errors import WorkspaceInconsistent, WorldCorrupt

logger = logging.getLogger(__name__)

API_PREFIX = "/api"
WEB_DIST_ENV = "ORIGINTHEATER_WEB_DIST"
REPO_ROOT = Path(__file__).resolve().parents[1]


def app_version() -> str:
    try:
        return version("origintheater")
    except PackageNotFoundError:
        return "0.0.0"


def resolve_web_dist() -> Path:
    raw = os.environ.get(WEB_DIST_ENV)
    if raw:
        return Path(raw).expanduser().resolve()
    return REPO_ROOT / "web" / "dist"


@asynccontextmanager
async def _lifespan(app: FastAPI):
    yield
    updater: UpdateManager | None = getattr(app.state, "updater", None)
    if updater is not None:
        await updater.shutdown()
    client = app.state.http_client
    if client is not None:
        await client.aclose()


def _ensure_http_client(app: FastAPI) -> httpx.AsyncClient:
    """Lazily create and reuse one pooled HTTP client across generations and plugins."""
    client = app.state.http_client
    if client is None:
        client = httpx.AsyncClient()
        app.state.http_client = client
    return client


def _shared_client_factory(app: FastAPI):
    """Lazily create one pooled HTTP client for all generations of this app."""

    def factory(profile):
        return ModelClient(profile, client=_ensure_http_client(app))

    return factory


_QUIET_ACCESS_PATHS = ("/run", "/director/messages", "/api/updates")
_QUIET_ACCESS_PREFIXES = ("/api/media/",)


def access_log_level(path: str) -> int:
    """Status polling, media reads, and theme asset reads log at DEBUG."""
    if (
        path.endswith(_QUIET_ACCESS_PATHS)
        or path.startswith(_QUIET_ACCESS_PREFIXES)
        or (path.startswith("/api/appearance/themes/") and "/assets/" in path)
    ):
        return logging.DEBUG
    return logging.INFO


def settle_open_interactions(layout: DataLayout) -> None:
    """Close the interactions a restart or a crash left open, in every world.

    The startup pass shares the cancel endpoint's settlement: the log gets a
    ``failed(phase="cancelled")`` terminal, the applied content is committed
    with it when still intact, and the world is usable again. A hand-edited
    applied path or a staged index only skips that one interaction with a
    warning: the service must start even when a world cannot be settled.
    """
    for info in loader.list_worlds(layout):
        if info.corrupt or info.identity is None:
            continue
        try:
            settled = session.settle_open_interactions(
                layout,
                info.identity.id,
                on_inconsistent=lambda item, exc, name=info.dir_name: logger.warning(
                    "Could not settle interaction %s in %s: %s",
                    item.interaction_id[:8],
                    name,
                    exc,
                ),
            )
        except (WorkspaceInconsistent, WorldCorrupt, OSError) as exc:
            logger.warning("Could not settle open interactions in %s: %s", info.dir_name, exc)
            continue
        if settled:
            logger.info("Settled %d open interaction(s) in %s", len(settled), info.identity.name)


def create_app(
    layout: DataLayout | None = None,
    web_dist: Path | None = None,
    *,
    mount_web: bool = True,
    client_factory=None,
    plugins: Sequence[Any] | None = None,
    app_root: Path | None = None,
    request_restart: Callable[[], None] | None = None,
    update_http_client: Callable[[], httpx.AsyncClient] | None = None,
    supervised: bool | None = None,
    update_platform: str | None = None,
) -> FastAPI:
    resolved_layout = layout or build_layout()
    resolved_layout.ensure()
    ensure_default_credentials(resolved_layout)
    settle_open_interactions(resolved_layout)
    failed_tmp = resolved_layout.clear_tmp()
    if failed_tmp:
        logger.warning(
            "Could not clear %d stale tmp entries at startup: %s",
            len(failed_tmp),
            ", ".join(str(entry) for entry in failed_tmp),
        )

    app = FastAPI(title="OriginTheater", version=app_version(), lifespan=_lifespan)
    app.state.layout = resolved_layout
    app.state.web_dist = (web_dist or resolve_web_dist()).expanduser().resolve()
    app.state.world_locks = WorldLocks()
    app.state.http_client = None
    # Built-in plugins unless told otherwise (tests pass stand-ins). Loading
    # never raises: a plugin that fails is reported by the plugins endpoint.
    app.state.plugin_host = PluginHost(
        resolved_layout, sources=plugins, http_client=lambda: _ensure_http_client(app)
    )
    if client_factory is None:
        client_factory = _shared_client_factory(app)
    app.state.generation = GenerationRunner(
        app.state.world_locks,
        client_factory=client_factory,
        preset_loader=lambda: load_preset(resolved_layout),
        plugin_tools=app.state.plugin_host.tool_registry(),
    )
    app.state.updater = UpdateManager(
        app_root=app_root or REPO_ROOT,
        current_version=app.version,
        http_client=update_http_client or (lambda: _ensure_http_client(app)),
        is_busy=lambda: (
            app.state.generation.has_active_runs() or app.state.plugin_host.has_active_actions()
        ),
        request_restart=request_restart,
        supervised=supervised,
        platform=update_platform,
    )

    current = session.current_world(resolved_layout)
    if current is not None:
        logger.info(
            "Current world: %s on line %s",
            current.identity.name,
            current.line,
        )

    app.add_exception_handler(AppError, app_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_exception_handler(Exception, internal_error_handler)

    # Registered before LocalGuardMiddleware because Starlette wraps middleware
    # LIFO: incoming requests run access_log -> LocalGuardMiddleware ->
    # reject_writes_while_restarting -> route, so cross-site/foreign-host writes
    # still get 403 without leaking restart state.
    @app.middleware("http")
    async def reject_writes_while_restarting(request: Request, call_next):
        if (
            request.app.state.updater.is_restarting
            and request.url.path.startswith(API_PREFIX + "/")
            and request.method not in SAFE_METHODS
        ):
            return JSONResponse(
                status_code=409,
                content=error_payload(
                    "conflict",
                    "服务正在重启应用更新，请稍候",
                    {"reason": "update_restarting"},
                ),
            )
        return await call_next(request)

    # Cross-site writes to localhost and DNS-rebinding hosts never reach a
    # route: the guard rejects them before routing (see server/api/guard.py).
    app.add_middleware(LocalGuardMiddleware)

    @app.middleware("http")
    async def access_log(request: Request, call_next):
        started = time.perf_counter()
        level = access_log_level(request.url.path)
        try:
            response = await call_next(request)
        except Exception:
            logger.log(
                level,
                "%s %s -> 500 %.1fms (unhandled)",
                request.method,
                request.url.path,
                (time.perf_counter() - started) * 1000,
            )
            raise
        logger.log(
            level,
            "%s %s -> %s %.1fms",
            request.method,
            request.url.path,
            response.status_code,
            (time.perf_counter() - started) * 1000,
        )
        return response

    api = APIRouter(prefix=API_PREFIX)
    api.include_router(health_router)
    api.include_router(worlds_router)
    api.include_router(narrative_router)
    api.include_router(runs_router)
    api.include_router(director_router)
    api.include_router(modes_router)
    api.include_router(world_state_router)
    api.include_router(manual_router)
    api.include_router(grants_router)
    api.include_router(history_router)
    api.include_router(settings_router)
    api.include_router(appearance_router)
    api.include_router(updates_router)
    api.include_router(prompts_router)
    api.include_router(plugins_router)
    api.include_router(media_router)
    app.include_router(api)

    if mount_web:
        _mount_web(app)
    return app


def _mount_web(app: FastAPI) -> None:
    dist: Path = app.state.web_dist
    if dist.is_dir():
        assets = dist / "assets"
        if assets.is_dir():
            app.mount("/assets", StaticFiles(directory=assets), name="assets")
        logger.info("Serving SPA from %s", dist)
    else:
        logger.warning("web/dist not found at %s; run the frontend build to serve the UI", dist)

    @app.api_route("/{full_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def spa_fallback(full_path: str, request: Request) -> Response:
        if full_path == "api" or full_path.startswith("api/"):
            return JSONResponse(
                status_code=404,
                content=error_payload("not_found", "Unknown API route"),
            )
        dist = request.app.state.web_dist
        if not dist.is_dir():
            return JSONResponse(
                status_code=503,
                content=error_payload(
                    "web_dist_missing",
                    "Frontend build not found; run `npm --prefix web run build`",
                    str(dist),
                ),
            )
        candidate = (dist / full_path).resolve()
        if full_path and candidate.is_relative_to(dist) and candidate.is_file():
            return FileResponse(candidate)
        index = (dist / "index.html").resolve()
        if index.is_relative_to(dist) and index.is_file():
            return FileResponse(index)
        return JSONResponse(
            status_code=503,
            content=error_payload(
                "web_dist_missing",
                "Frontend build is incomplete; run `npm --prefix web run build`",
                str(dist),
            ),
        )
