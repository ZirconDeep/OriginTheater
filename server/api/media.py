"""Serving a media file a plugin made for one story round.

Media live outside the world under the data root. A request names the world,
the interaction that wrote the round's narrative, and the file; the whole
relative path goes through the world layer's containment check with the media
root as its root, and only file types on the whitelist are served. A served
file is immutable by name (it carries its content fingerprint), so it may be
cached for long; it is still the author's private data, hence ``private``.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse

from server.api.schemas import error_responses
from server.api.worlds import layout_of
from server.errors import NotFound
from server.runtime import media

router = APIRouter()

MEDIA_CACHE_CONTROL = "private, max-age=31536000, immutable"


@router.get(
    "/media/{world_id}/{interaction_id}/{filename}",
    response_class=FileResponse,
    responses=error_responses(404, 422),
)
async def read_media(
    request: Request, world_id: str, interaction_id: str, filename: str
) -> FileResponse:
    resolved = media.resolve(layout_of(request), world_id, interaction_id, filename)
    if resolved is None:
        raise NotFound("Media not found", reason="media")
    return FileResponse(
        resolved,
        media_type=media.content_type(filename),
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": MEDIA_CACHE_CONTROL},
    )
