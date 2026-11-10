"""Unified API error structure: {code, message, details}."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)


class AppError(Exception):
    """Domain error mapped to a stable {code, message, details} response."""

    status_code = 500
    code = "internal_error"

    def __init__(
        self,
        message: str,
        *,
        details: Any = None,
        code: str | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.details = details
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code


def error_payload(code: str, message: str, details: Any = None) -> dict[str, Any]:
    return {"code": code, "message": message, "details": details}


class InvalidRequest(AppError):
    """The request is semantically invalid (422)."""

    status_code = 422
    code = "invalid_request"


class Conflict(AppError):
    """The request conflicts with the current world state (409)."""

    status_code = 409
    code = "conflict"

    def __init__(self, message: str, *, reason: str, details: dict | None = None) -> None:
        merged = {"reason": reason}
        if details:
            merged.update(details)
        super().__init__(message, details=merged)


class NotFound(AppError):
    """A world, change set or history node does not exist (404)."""

    status_code = 404
    code = "not_found"

    def __init__(self, message: str, *, reason: str) -> None:
        super().__init__(message, details={"reason": reason})


class CredentialsUnavailable(AppError):
    """No usable model credentials are configured (503)."""

    status_code = 503
    code = "credentials_missing"


async def app_error_handler(_request: Request, exc: AppError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content=jsonable_encoder(error_payload(exc.code, exc.message, exc.details)),
    )


async def validation_error_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content=error_payload(
            "invalid_request",
            "Request validation failed",
            jsonable_encoder(exc.errors()),
        ),
    )


async def internal_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    logger.error("Unhandled error while serving a request", exc_info=exc)
    return JSONResponse(
        status_code=500,
        content=error_payload("internal_error", "Internal server error"),
    )
