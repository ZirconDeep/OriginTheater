"""Global appearance settings and external theme sub-resources.

Global appearance (active theme and color mode) lives in
``data/state/appearance.json``, and external themes live under
``data/themes/<theme-id>/``. None of these routes take a world lock or touch
a world repository.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse

from server.api.schemas import (
    AppearancePayload,
    AppearanceUpdateRequest,
    ExternalThemePayload,
    ThemeLayoutPayload,
    ThemesResponse,
    error_responses,
)
from server.api.worlds import layout_of
from server.errors import Conflict, NotFound
from server.runtime import themes as store

router = APIRouter()


def _theme_payload(item: store.DiscoveredTheme) -> ExternalThemePayload:
    return ExternalThemePayload(
        id=item.id,
        dir_name=item.dir_name,
        name=item.name,
        description=item.description,
        author=item.author,
        version=item.version,
        color_scheme=item.color_scheme,
        layout=ThemeLayoutPayload(**item.layout.model_dump()),
        css_url=item.css_url,
        valid=item.valid,
        error=item.error,
    )


@router.get("/appearance", response_model=AppearancePayload)
async def get_appearance(request: Request) -> AppearancePayload:
    current = store.load_appearance(layout_of(request))
    return AppearancePayload(theme_id=current.theme_id, color_mode=current.color_mode)


@router.put(
    "/appearance",
    response_model=AppearancePayload,
    responses=error_responses(404, 409, 422),
)
async def update_appearance(
    request: Request, payload: AppearanceUpdateRequest
) -> AppearancePayload:
    layout = layout_of(request)
    if not store.is_available_theme(layout, payload.theme_id):
        raise NotFound("Theme not found or invalid", reason="theme_not_found")
    try:
        saved = store.save_appearance(
            layout, theme_id=payload.theme_id, color_mode=payload.color_mode
        )
    except store.AppearanceStateError as exc:
        raise Conflict("Appearance state cannot be saved", reason="appearance_state") from exc
    return AppearancePayload(theme_id=saved.theme_id, color_mode=saved.color_mode)


@router.get("/appearance/themes", response_model=ThemesResponse)
async def list_themes(request: Request) -> ThemesResponse:
    layout = layout_of(request)
    external = store.list_external_themes(layout)
    return ThemesResponse(
        themes=[_theme_payload(item) for item in external],
        themes_dir=str(layout.themes),
    )


@router.get(
    "/appearance/themes/{theme_id}/assets/{asset_path:path}",
    response_class=FileResponse,
    responses=error_responses(404, 422),
)
async def read_theme_asset(
    request: Request, theme_id: str, asset_path: str
) -> FileResponse:
    resolved = store.resolve_asset(layout_of(request), theme_id, asset_path)
    if resolved is None:
        raise NotFound("Theme asset not found", reason="theme_asset")
    return FileResponse(
        resolved,
        media_type=store.asset_content_type(asset_path),
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-cache"},
    )
