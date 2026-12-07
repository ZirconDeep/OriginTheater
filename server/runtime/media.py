"""The media library: files a plugin produced, kept outside the world.

Media are local files under ``data/media/<world id>/<interaction id>/``. The
world never refers to them and the director model never sees them; they only
enrich the author's experience. A media file belongs to the interaction that
wrote the narrative of the round it is shown with, so it follows the text
through rollbacks and line switches.

The directory is the index: there is no index file that a concurrent write
could lose entries from. Only file types on the whitelist are served, decided
by extension, never by looking at the content or at the runtime; and every
path goes through the world layer's containment check with the media root as
its root, so a crafted name cannot reach outside it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from server.runtime.dirs import DataLayout
from server.runtime.fs import write_bytes_atomic
from server.world import files as world_files

# Served only by extension, and only these: a web page or an SVG could script
# against the app, so they never count as media.
MEDIA_TYPES: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
    ".m4a": "audio/mp4",
}

FINGERPRINT_LENGTH = 16
META_SUFFIX = "-meta.json"
_PLAIN_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_FINGERPRINT = re.compile(rf"[0-9a-f]{{{FINGERPRINT_LENGTH}}}")
logger = logging.getLogger(__name__)


@dataclass(frozen=True, order=True)
class MediaRef:
    """One media file: which plugin made it, for which interaction, under what name."""

    plugin: str
    interaction_id: str
    filename: str

    @property
    def content_type(self) -> str | None:
        return content_type(self.filename)


def content_type(filename: str) -> str | None:
    """The MIME type the whitelist gives this file name, or ``None``."""
    return MEDIA_TYPES.get(Path(filename).suffix.lower())


def fingerprint(data: bytes) -> str:
    """A short content fingerprint: the first characters of the SHA-256."""
    return hashlib.sha256(data).hexdigest()[:FINGERPRINT_LENGTH]


def reference(plugin_id: str, interaction_id: str, mark: str, extension: str) -> MediaRef:
    """The file a plugin's output has: ``<plugin>-<fingerprint>.<extension>``.

    The fingerprint is the content's, so the same output is stored once and
    a plugin can ask whether it already exists before doing the work again.
    """
    ext = extension.lower().lstrip(".")
    if not _FINGERPRINT.fullmatch(mark):
        raise ValueError("a media fingerprint must be sixteen hex characters")
    if f".{ext}" not in MEDIA_TYPES:
        raise ValueError(f".{ext} is not a media type this app serves")
    return MediaRef(
        plugin=plugin_id, interaction_id=interaction_id, filename=f"{plugin_id}-{mark}.{ext}"
    )


def _folder(layout: DataLayout, world_id: str, interaction_id: str) -> Path | None:
    if not _PLAIN_ID.fullmatch(world_id) or not _PLAIN_ID.fullmatch(interaction_id):
        return None
    return layout.media / world_id / interaction_id


def resolve(layout: DataLayout, world_id: str, interaction_id: str, filename: str) -> Path | None:
    """The regular file a media request names, or ``None`` when it may not be read.

    The whole relative path goes through the world layer's containment check
    with the media root as its root: traversal, absolute paths, backslashes,
    hidden segments and symbolic links are all refused there. A file whose
    type is not on the whitelist does not resolve either.
    """
    if content_type(filename) is None:
        return None
    resolved = world_files.contained_file(layout.media, f"{world_id}/{interaction_id}/{filename}")
    if resolved is None:
        return None
    return resolved


def _plugin_from_filename(filename: str) -> str:
    """Extract the plugin id from ``<plugin>-<16hex>.<ext>``, supporting hyphens in ids."""
    stem = Path(filename).stem
    if "-" not in stem:
        return ""
    prefix, mark = stem.rsplit("-", 1)
    if _FINGERPRINT.fullmatch(mark) and _PLAIN_ID.fullmatch(prefix):
        return prefix
    return ""


def list_media(layout: DataLayout, world_id: str, interaction_id: str) -> list[MediaRef]:
    """The media of one interaction, by file name; nothing outside the whitelist."""
    folder = _folder(layout, world_id, interaction_id)
    if folder is None or not folder.is_dir():
        return []
    refs = []
    try:
        entries = sorted(folder.iterdir())
    except FileNotFoundError:
        return []  # removed by something else between the check and the listing
    for entry in entries:
        # Hidden entries and aliases are invisible, as they are in the world layer.
        if (
            not entry.name.startswith(".")
            and content_type(entry.name) is not None
            and world_files.contained_file(
                layout.media, f"{world_id}/{interaction_id}/{entry.name}"
            )
            is not None
        ):
            plugin = _plugin_from_filename(entry.name)
            if not plugin:
                continue
            refs.append(MediaRef(plugin=plugin, interaction_id=interaction_id, filename=entry.name))
    return refs


def find_in_world(
    layout: DataLayout, world_id: str, plugin_id: str, mark: str, extension: str
) -> Path | None:
    """A stored file with this plugin, fingerprint and type, from any interaction of the world.

    Output a plugin made for an earlier interaction is still that output; a
    caller that finds it here may copy it into its own interaction.
    """
    filename = f"{plugin_id}-{mark}.{extension.lower().lstrip('.')}"
    if not _PLAIN_ID.fullmatch(world_id) or content_type(filename) is None:
        return None
    folder = layout.media / world_id
    if not folder.is_dir():
        return None
    try:
        for candidate in sorted(folder.glob(f"*/{filename}")):
            interaction_dir = candidate.parent.name
            if not _PLAIN_ID.fullmatch(interaction_dir):
                continue
            resolved = world_files.contained_file(
                layout.media, f"{world_id}/{interaction_dir}/{filename}"
            )
            if resolved is not None:
                return resolved
    except FileNotFoundError:
        return None
    return None


def interactions_with_media(layout: DataLayout, world_id: str) -> set[str]:
    """The interaction directories a world has under the media root, from one listing.

    A directory may still hold nothing this app serves; callers list its files
    only for the interactions they are about to show.
    """
    if not _PLAIN_ID.fullmatch(world_id):
        return set()
    folder = layout.media / world_id
    try:
        return {
            entry.name
            for entry in folder.iterdir()
            if entry.is_dir() and _PLAIN_ID.fullmatch(entry.name)
        }
    except FileNotFoundError:
        return set()  # not there any more: nothing to show


def find_existing(
    layout: DataLayout,
    world_id: str,
    interaction_id: str,
    plugin_id: str,
    mark: str,
    extension: str,
) -> MediaRef | None:
    """The stored file with this plugin, fingerprint and type, if one was made before."""
    ref = reference(plugin_id, interaction_id, mark, extension)
    folder = _folder(layout, world_id, interaction_id)
    if folder is None or world_files.contained_file(folder, ref.filename) is None:
        return None
    return ref


def store(layout: DataLayout, world_id: str, ref: MediaRef, data: bytes) -> Path:
    """Write one media file whole: a reader never sees a half of it.

    The interaction's directory is created here, on first write.
    """
    folder = _folder(layout, world_id, ref.interaction_id)
    if folder is None:
        raise ValueError("world and interaction ids must be plain ids")
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / ref.filename
    write_bytes_atomic(target, data)
    return target


def meta_filename(plugin_id: str) -> str:
    """The sidecar JSON file a plugin may store beside an interaction's media.

    JSON is never on ``MEDIA_TYPES``, so ``resolve`` never serves this file
    directly; the story endpoint reads it and passes the parsed object through
    without interpreting its structure.
    """
    if not _PLAIN_ID.fullmatch(plugin_id):
        raise ValueError("a plugin id must be a plain id")
    return f"{plugin_id}{META_SUFFIX}"


def encode_meta(data: dict[str, Any]) -> bytes:
    """Encode a plugin's JSON metadata strictly (rejecting non-dict and NaN/Inf)."""
    if not isinstance(data, dict):
        raise ValueError("plugin metadata must be a JSON object")
    return json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")


def store_meta(
    layout: DataLayout, world_id: str, interaction_id: str, plugin_id: str, data: dict[str, Any]
) -> Path:
    """Write one plugin's metadata JSON whole into its interaction directory."""
    return store_meta_bytes(layout, world_id, interaction_id, plugin_id, encode_meta(data))


def store_meta_bytes(
    layout: DataLayout, world_id: str, interaction_id: str, plugin_id: str, raw: bytes
) -> Path:
    """Write already-encoded plugin metadata bytes atomically."""
    folder = _folder(layout, world_id, interaction_id)
    if folder is None:
        raise ValueError("world and interaction ids must be plain ids")
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / meta_filename(plugin_id)
    write_bytes_atomic(target, raw)
    return target


def read_meta(
    layout: DataLayout, world_id: str, interaction_id: str, plugin_id: str
) -> dict[str, Any] | None:
    """Read one plugin's metadata JSON safely, or ``None`` when absent or invalid."""
    if not _PLAIN_ID.fullmatch(plugin_id):
        return None
    resolved = world_files.contained_file(
        layout.media, f"{world_id}/{interaction_id}/{meta_filename(plugin_id)}"
    )
    if resolved is None:
        return None
    return _load_meta_file(resolved)


def list_meta(layout: DataLayout, world_id: str, interaction_id: str) -> dict[str, dict[str, Any]]:
    """All valid plugin metadata objects for one interaction, keyed by plugin id."""
    folder = _folder(layout, world_id, interaction_id)
    if folder is None or not folder.is_dir():
        return {}
    try:
        entries = sorted(folder.iterdir())
    except FileNotFoundError:
        return {}
    result: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if entry.name.startswith(".") or not entry.name.endswith(META_SUFFIX):
            continue
        plugin_id = entry.name[: -len(META_SUFFIX)]
        if not _PLAIN_ID.fullmatch(plugin_id):
            continue
        resolved = world_files.contained_file(
            layout.media, f"{world_id}/{interaction_id}/{entry.name}"
        )
        if resolved is None:
            continue
        parsed = _load_meta_file(resolved)
        if parsed is not None:
            result[plugin_id] = parsed
    return result


def _load_meta_file(path: Path) -> dict[str, Any] | None:
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (UnicodeDecodeError, json.JSONDecodeError):
        logger.warning("Ignoring unreadable plugin metadata file %s", path.name)
        return None
    if not isinstance(parsed, dict):
        logger.warning("Ignoring non-object plugin metadata file %s", path.name)
        return None
    return parsed
