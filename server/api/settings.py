"""Model settings endpoints: read, save and test provider profiles.

The credentials file is global runtime state, so these routes never take a
world lock and never touch a world repository. Reads are lenient on purpose:
a missing or damaged file is a state the settings page must repair, not a
server error. Validation details only name fields and reasons; a submitted
API key never appears in a response, error payload or log line.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import ValidationError

from server.api.schemas import (
    CredentialsModelsRequest,
    CredentialsModelsResponse,
    CredentialsPayload,
    CredentialsTestRequest,
    CredentialsTestResponse,
    CredentialsUpdate,
    ProfilePayload,
    ProfileUpdate,
    error_responses,
)
from server.api.worlds import layout_of
from server.errors import InvalidRequest
from server.llm.client import discover_models, probe_models
from server.llm.profile import DEFAULT_TIMEOUT_SECONDS, ModelProfile
from server.runtime import credentials as store
from server.runtime.credentials import CredentialsFile
from server.runtime.dirs import DataLayout

PROBE_TIMEOUT_SECONDS = 10.0

_INSPECTION_ERRORS = {
    "missing": "尚未配置模型凭据，请新建一个提供商配置。",
    "unreadable": "无法读取凭据文件，请检查文件权限后重试。",
    "invalid_json": "凭据文件不是合法的 JSON，可在下方重新填写并保存。",
    "unsupported_version": "凭据文件版本不受支持，请重新填写并保存以修复。",
}


class SettingsRoute(APIRoute):
    """Replace FastAPI validation errors with sanitized field details.

    Pydantic includes the submitted value in ``error["input"]``; echoing it
    would leak API keys, so these routes report only field paths and reasons.
    """

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def settings_handler(request: Request):
            try:
                return await handler(request)
            except RequestValidationError as exc:
                raise InvalidRequest(
                    "Request validation failed",
                    details={"fields": _safe_request_fields(exc.errors())},
                ) from None

        return settings_handler


router = APIRouter(route_class=SettingsRoute)


def _safe_request_fields(errors: list[dict[str, Any]]) -> list[dict[str, str]]:
    fields: list[dict[str, str]] = []
    for error in errors:
        loc = [str(part) for part in error.get("loc", ()) if part != "body"]
        fields.append(
            {
                "field": ".".join(loc) or "body",
                "message": str(error.get("msg", "invalid")),
            }
        )
    return fields


def _profile_fields(exc: ValidationError, prefix: str) -> list[dict[str, str]]:
    fields: list[dict[str, str]] = []
    for error in exc.errors():
        loc = [str(part) for part in error["loc"]]
        message = str(error["msg"])
        if message.startswith("Value error, "):
            message = message[len("Value error, ") :]
        fields.append(
            {
                "field": ".".join([prefix, *loc]) if loc else prefix,
                "message": message,
            }
        )
    return fields


def _profile_payload(profile: ModelProfile) -> ProfilePayload:
    key = profile.api_key.get_secret_value()
    return ProfilePayload(
        base_url=profile.base_url,
        model=profile.model,
        timeout_seconds=profile.timeout_seconds,
        max_retries=profile.max_retries,
        api_key_set=bool(key),
        api_key_hint=store.api_key_hint(profile) if key else "",
    )


def _credentials_payload(state: CredentialsFile) -> CredentialsPayload:
    return CredentialsPayload(
        valid=True,
        active=state.active,
        profiles={name: _profile_payload(profile) for name, profile in state.profiles.items()},
    )


def _inspection_payload(inspection: store.CredentialsInspection) -> CredentialsPayload:
    if inspection.credentials is not None:
        return _credentials_payload(inspection.credentials)
    error = _INSPECTION_ERRORS.get(inspection.reason or "", "凭据文件不可用。")
    if inspection.reason == "invalid_fields" and inspection.fields:
        error = f"凭据文件字段不合法（{', '.join(inspection.fields)}），可在下方重新填写并保存。"
    return CredentialsPayload(valid=False, error=error, active="", profiles={})


def _resolve_api_key(
    requested: str | None, base_url: str, existing: ModelProfile | None, field: str
) -> str:
    """Resolve the key semantics: omitted keeps only when base_url matches."""
    if requested is not None:
        return requested
    if existing is None:
        return ""
    stored_key = existing.api_key.get_secret_value()
    if not stored_key:
        return ""
    if existing.base_url.strip().rstrip("/") == base_url.strip().rstrip("/"):
        return stored_key
    raise InvalidRequest(
        "base_url changed; re-enter api_key or clear it explicitly",
        details={
            "fields": [{"field": field, "message": "修改接口地址后请重新填写或显式清空 API key"}]
        },
    )


def _build_profile(
    update: ProfileUpdate, existing: ModelProfile | None, *, key_field: str = "api_key"
) -> ModelProfile:
    """Resolve the key semantics: omitted keeps (same base_url), empty clears, text replaces."""
    api_key = _resolve_api_key(update.api_key, update.base_url, existing, key_field)
    values: dict[str, Any] = {
        "base_url": update.base_url,
        "model": update.model,
        "api_key": api_key,
    }
    if update.timeout_seconds is not None:
        values["timeout_seconds"] = update.timeout_seconds
    if update.max_retries is not None:
        values["max_retries"] = update.max_retries
    return ModelProfile(**values)


def _existing_profiles(layout: DataLayout) -> dict[str, ModelProfile]:
    inspection = store.inspect_credentials(layout)
    if inspection.credentials is None:
        return {}
    return inspection.credentials.profiles


@router.get("/credentials", response_model=CredentialsPayload)
async def get_credentials(request: Request) -> CredentialsPayload:
    return _inspection_payload(store.inspect_credentials(layout_of(request)))


@router.put(
    "/credentials",
    response_model=CredentialsPayload,
    responses=error_responses(422),
)
async def put_credentials(request: Request, payload: CredentialsUpdate) -> CredentialsPayload:
    layout = layout_of(request)
    existing = _existing_profiles(layout)
    profiles: dict[str, ModelProfile] = {}
    fields: list[dict[str, str]] = []
    for name, update in payload.profiles.items():
        name_error = store.profile_name_error(name)
        if name_error is not None:
            fields.append({"field": f"profiles.{name}", "message": name_error})
            continue
        try:
            profiles[name] = _build_profile(
                update, existing.get(name), key_field=f"profiles.{name}.api_key"
            )
        except ValidationError as exc:
            fields.extend(_profile_fields(exc, f"profiles.{name}"))
        except InvalidRequest as exc:
            fields.extend((exc.details or {}).get("fields", []))
    if payload.active and payload.active not in payload.profiles:
        fields.append({"field": "active", "message": "active must name a defined profile"})
    if fields:
        raise InvalidRequest("Request validation failed", details={"fields": fields})

    state = CredentialsFile(active=payload.active, profiles=profiles)
    try:
        saved = store.save_credentials(layout, state)
    except store.CredentialsInvalid as exc:
        raise InvalidRequest(
            "Credentials could not be saved",
            details={"fields": [{"field": name, "message": "invalid"} for name in exc.fields]},
        ) from None
    return _credentials_payload(saved)


@router.post(
    "/credentials/test",
    response_model=CredentialsTestResponse,
    responses=error_responses(422),
)
async def test_credentials(
    request: Request, payload: CredentialsTestRequest
) -> CredentialsTestResponse:
    existing = _existing_profiles(layout_of(request)).get(payload.name or "")
    try:
        profile = _build_profile(payload.profile, existing, key_field="profile.api_key")
    except ValidationError as exc:
        raise InvalidRequest(
            "Request validation failed",
            details={"fields": _profile_fields(exc, "profile")},
        ) from None

    result = await probe_models(
        profile.base_url,
        profile.api_key.get_secret_value(),
        timeout=min(profile.timeout_seconds, PROBE_TIMEOUT_SECONDS),
    )
    return CredentialsTestResponse(
        ok=result.ok,
        latency_ms=round(result.latency_ms, 1),
        status=result.status,
        cause=result.cause,
        message=result.message,
    )


@router.post(
    "/credentials/models",
    response_model=CredentialsModelsResponse,
    responses=error_responses(422),
)
async def list_models(
    request: Request, payload: CredentialsModelsRequest
) -> CredentialsModelsResponse:
    """Discover model ids without requiring a model name.

    A saved profile contributes its stored key only when the caller names it
    and leaves ``api_key`` unset; an explicit empty string means no key. This
    mirrors the save and test contracts and never echoes a key back.
    """
    existing = _existing_profiles(layout_of(request)).get(payload.name or "")
    api_key = _resolve_api_key(payload.api_key, payload.base_url, existing, "api_key")
    timeout = payload.timeout_seconds
    if timeout is None:
        timeout = DEFAULT_TIMEOUT_SECONDS
    result = await discover_models(
        payload.base_url,
        api_key,
        timeout=min(timeout, PROBE_TIMEOUT_SECONDS),
    )
    return CredentialsModelsResponse(
        ok=result.ok,
        latency_ms=round(result.latency_ms, 1),
        status=result.status,
        cause=result.cause,
        message=result.message,
        models=list(result.models),
    )
