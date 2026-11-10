"""Health endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Request

from server.api.schemas import HealthResponse

router = APIRouter()


@router.get("/health", response_model=HealthResponse)
async def health(request: Request) -> HealthResponse:
    app = request.app
    return HealthResponse(
        status="ok",
        version=app.version,
        data_dir=str(app.state.layout.root),
    )
