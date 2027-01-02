"""External UI theme discovery, asset containment, and global appearance state.

External themes live under ``data/themes/<theme-id>/`` with a ``theme.json``
manifest, a CSS stylesheet (default ``theme.css``), and optional whitelisted
static assets (images and fonts). They are global runtime customization, never
world state, and survive in-app updates because ``data/`` is protected.

Every served asset path passes through the world layer's containment check with
``data/themes/`` as its root, an exact top-level folder case match, and a strict
extension whitelist (never HTML, JS, SVG, or JSON). Broken external themes are
reported in the listing rather than blocking startup or other themes.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from server.runtime import per_world
from server.runtime.dirs import DataLayout
from server.world import files as world_files

logger = logging.getLogger(__name__)

APPEARANCE_SCHEMA_VERSION = 1
THEME_MANIFEST_SCHEMA_VERSION = 1

DEFAULT_THEME_ID = "atelier"
DEFAULT_COLOR_MODE: Literal["system", "light", "dark"] = "system"
BUILTIN_THEME_IDS: frozenset[str] = frozenset({"atelier", "chronicle", "minimal"})

# Use \A...\Z so a trailing newline never matches.
THEME_ID_RE = re.compile(r"\A[a-z0-9][a-z0-9_-]{0,63}\Z")
MANIFEST_FILENAME = "theme.json"

# Strict extension whitelist: never HTML, JS, SVG, or JSON.
THEME_ASSET_TYPES: dict[str, str] = {
    ".css": "text/css; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".gif": "image/gif",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
}

_write_lock = threading.Lock()

ColorMode = Literal["system", "light", "dark"]
ThemeColorScheme = Literal["auto", "light", "dark"]
NavLayout = Literal["left", "top", "bottom"]
StoryLayout = Literal["split-right", "split-left", "drawer-right", "stacked"]
WorldListLayout = Literal["list", "cards"]
Density = Literal["compact", "comfortable", "spacious"]


class ThemeLayout(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    nav: NavLayout = "left"
    story: StoryLayout = "split-right"
    world_list: WorldListLayout = "cards"
    density: Density = "comfortable"


class ThemeManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: int = THEME_MANIFEST_SCHEMA_VERSION
    id: str | None = None
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=240)
    author: str = Field(default="", max_length=80)
    version: str = Field(default="", max_length=32)
    color_scheme: ThemeColorScheme = "auto"
    layout: ThemeLayout = Field(default_factory=ThemeLayout)
    css: str = Field(default="theme.css", min_length=1, max_length=256)

    @field_validator("schema_version")
    @classmethod
    def _supported_schema_version(cls, value: int) -> int:
        if value != THEME_MANIFEST_SCHEMA_VERSION:
            raise ValueError(f"unsupported schema_version: {value}")
        return value

    @field_validator("name")
    @classmethod
    def _non_blank_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("name must not be blank")
        return value


class AppearanceState(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, validate_assignment=True)

    schema_version: int = APPEARANCE_SCHEMA_VERSION
    theme_id: str = DEFAULT_THEME_ID
    color_mode: ColorMode = DEFAULT_COLOR_MODE

    @field_validator("theme_id")
    @classmethod
    def _valid_theme_id(cls, value: str) -> str:
        if not THEME_ID_RE.fullmatch(value):
            raise ValueError("invalid theme_id")
        return value


class AppearanceStateError(per_world.StateFileError):
    """The appearance state file exists but cannot be used."""


@dataclass(frozen=True)
class DiscoveredTheme:
    id: str
    dir_name: str
    name: str
    description: str
    author: str
    version: str
    color_scheme: ThemeColorScheme
    layout: ThemeLayout
    css_url: str | None
    valid: bool
    error: str | None = None


def asset_content_type(asset_path: str) -> str | None:
    """MIME type for a whitelisted theme asset path, or ``None``."""
    return THEME_ASSET_TYPES.get(Path(asset_path).suffix.lower())


def asset_url(theme_id: str, asset_path: str, *, version: str) -> str:
    """Build the URL for one theme asset, escaping each path segment."""
    encoded = "/".join(quote(part, safe="") for part in asset_path.split("/"))
    return (
        f"/api/appearance/themes/{quote(theme_id, safe='')}/assets/{encoded}"
        f"?v={quote(version, safe='')}"
    )


def _contained_in_theme(layout: DataLayout, theme_id: str, rel_path: str) -> Path | None:
    """Resolve ``rel_path`` under ``data/themes/<theme_id>/`` with exact folder-name casing."""
    if not THEME_ID_RE.fullmatch(theme_id) or theme_id in BUILTIN_THEME_IDS:
        return None
    resolved = world_files.contained_file(layout.themes, f"{theme_id}/{rel_path}")
    if resolved is None:
        return None
    root = layout.themes.resolve()
    parts = resolved.relative_to(root).parts
    if parts[0] != theme_id:
        return None
    return resolved


def resolve_asset(layout: DataLayout, theme_id: str, asset_path: str) -> Path | None:
    """Resolve one whitelisted regular file inside a currently valid external theme."""
    if asset_content_type(asset_path) is None:
        return None
    if not _load_external_theme(layout, theme_id).valid:
        return None
    return _contained_in_theme(layout, theme_id, asset_path)


def _invalid_theme(dir_name: str, error: str) -> DiscoveredTheme:
    return DiscoveredTheme(
        id=dir_name,
        dir_name=dir_name,
        name=dir_name,
        description="",
        author="",
        version="",
        color_scheme="auto",
        layout=ThemeLayout(),
        css_url=None,
        valid=False,
        error=error,
    )


def _load_external_theme(layout: DataLayout, dir_name: str) -> DiscoveredTheme:
    if not THEME_ID_RE.fullmatch(dir_name):
        return _invalid_theme(
            dir_name, "主题目录名须以小写字母或数字开头，仅含小写字母、数字、连字符和下划线"
        )
    if dir_name in BUILTIN_THEME_IDS:
        return _invalid_theme(dir_name, f"主题标识「{dir_name}」与内置主题重名")

    manifest_path = _contained_in_theme(layout, dir_name, MANIFEST_FILENAME)
    if manifest_path is None:
        return _invalid_theme(dir_name, f"缺少 {MANIFEST_FILENAME}")

    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        logger.warning("Ignoring unreadable theme manifest %s", dir_name)
        return _invalid_theme(dir_name, f"{MANIFEST_FILENAME} 不是合法的 UTF-8 JSON")

    try:
        manifest = ThemeManifest.model_validate(raw)
    except ValidationError as exc:
        first = exc.errors()[0]
        loc = ".".join(str(part) for part in first.get("loc", ()))
        msg = first.get("msg", "格式无效")
        detail = f"{loc}: {msg}" if loc else msg
        return _invalid_theme(dir_name, f"{MANIFEST_FILENAME} 校验失败（{detail}）")

    if manifest.id is not None and manifest.id != dir_name:
        return _invalid_theme(dir_name, f"theme.json 中的 id（{manifest.id}）与目录名不一致")

    if Path(manifest.css).suffix.lower() != ".css":
        return _invalid_theme(dir_name, "theme.json 中的 css 必须指向 .css 文件")

    css_file = _contained_in_theme(layout, dir_name, manifest.css)
    if css_file is None:
        return _invalid_theme(dir_name, f"找不到或不允许读取样式文件：{manifest.css}")

    stat = css_file.stat()
    rev = f"{stat.st_mtime_ns}-{stat.st_size}"

    return DiscoveredTheme(
        id=dir_name,
        dir_name=dir_name,
        name=manifest.name,
        description=manifest.description,
        author=manifest.author,
        version=manifest.version,
        color_scheme=manifest.color_scheme,
        layout=manifest.layout,
        css_url=asset_url(dir_name, manifest.css, version=rev),
        valid=True,
    )


def list_external_themes(layout: DataLayout) -> list[DiscoveredTheme]:
    """Scan ``data/themes/`` and return every external theme folder (valid or broken)."""
    root = layout.themes
    if not root.is_dir():
        return []

    discovered: list[DiscoveredTheme] = []
    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        if entry.name.startswith(".") or world_files.is_alias(entry) or not entry.is_dir():
            continue
        discovered.append(_load_external_theme(layout, entry.name))
    return discovered


def is_available_theme(layout: DataLayout, theme_id: str) -> bool:
    """Whether ``theme_id`` names a built-in theme or a currently valid external theme."""
    if theme_id in BUILTIN_THEME_IDS:
        return True
    if not THEME_ID_RE.fullmatch(theme_id):
        return False
    return _load_external_theme(layout, theme_id).valid


def load_appearance(layout: DataLayout) -> AppearanceState:
    return per_world.load_state(
        layout.appearance_state_file,
        AppearanceState,
        APPEARANCE_SCHEMA_VERSION,
        label="appearance",
    )


def save_appearance(
    layout: DataLayout, *, theme_id: str, color_mode: ColorMode
) -> AppearanceState:
    def mutate(state: AppearanceState) -> None:
        state.theme_id = theme_id
        state.color_mode = color_mode

    return per_world.update_state(
        _write_lock,
        layout.appearance_state_file,
        AppearanceState,
        APPEARANCE_SCHEMA_VERSION,
        label="appearance",
        state_dir=layout.state,
        mutate=mutate,
        error_type=AppearanceStateError,
    )
