"""Model credentials: multi-profile OpenAI-compatible endpoints.

The credentials file is the only source of provider profile configuration. It lives in
the runtime data root (never in a world, never in version control), and the
API key is wrapped in ``SecretStr`` so formatting or logging mistakes cannot
leak it. Invalid or missing credentials fail only at generation time; the
settings API uses the lenient :func:`inspect_credentials` view so a damaged
file can be repaired from the interface.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from server.llm.profile import ModelProfile
from server.runtime.dirs import DataLayout
from server.runtime.fs import read_json, write_text_atomic

logger = logging.getLogger(__name__)

CREDENTIALS_SCHEMA_VERSION = 1
PROFILE_NAME_MAX_LENGTH = 64

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")

InspectionReason = Literal[
    "missing",
    "unreadable",
    "invalid_json",
    "unsupported_version",
    "invalid_fields",
]


class CredentialsMissing(RuntimeError):
    """No usable credentials file exists."""


class CredentialsInvalid(RuntimeError):
    """Credentials were rejected before writing, or could not be read back."""

    def __init__(self, message: str, *, fields: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.fields = fields


def profile_name_error(name: str) -> str | None:
    """Return why a profile name is unusable, or None when it is valid.

    Names are stored verbatim as object keys, so surrounding whitespace is
    rejected instead of silently normalized (which could merge two names).
    """
    if not name:
        return "profile name must not be empty"
    if name != name.strip():
        return "profile name must not start or end with whitespace"
    if len(name) > PROFILE_NAME_MAX_LENGTH:
        return f"profile name must be at most {PROFILE_NAME_MAX_LENGTH} characters"
    if _CONTROL_CHARS.search(name):
        return "profile name must not contain control characters"
    return None


class CredentialsFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int = CREDENTIALS_SCHEMA_VERSION
    active: str = ""
    profiles: dict[str, ModelProfile] = Field(default_factory=dict)

    @field_validator("profiles")
    @classmethod
    def _validate_profile_names(cls, value: dict[str, ModelProfile]) -> dict[str, ModelProfile]:
        for name in value:
            error = profile_name_error(name)
            if error is not None:
                raise ValueError(error)
        return value

    @model_validator(mode="after")
    def _validate_active(self) -> CredentialsFile:
        if self.active and self.active not in self.profiles:
            raise ValueError("active must name a defined profile")
        return self

    def active_profile(self) -> tuple[str, ModelProfile]:
        profile = self.profiles.get(self.active)
        if profile is None:
            raise CredentialsMissing(f"active profile {self.active!r} is not defined")
        return self.active, profile


#: Provider profiles added to the credentials file at every start when they
#: are missing. They cover common local and hosted OpenAI-compatible endpoints;
#: same-name profiles already configured by the user are never touched.
DEFAULT_PROFILES: dict[str, ModelProfile] = {
    "ollama": ModelProfile(base_url="http://127.0.0.1:11434/v1", model="qwen3:14b"),
    "lm-studio": ModelProfile(base_url="http://127.0.0.1:1234/v1", model="local-model"),
    "openai": ModelProfile(base_url="https://api.openai.com/v1", model="gpt-4o-mini"),
}
DEFAULT_ACTIVE_PROFILE = "ollama"


@dataclass(frozen=True)
class CredentialsInspection:
    """A lenient read of the credentials file.

    ``credentials`` is None when the file cannot be used; ``reason`` says why so the
    settings page can explain it and offer a repair. ``fields`` only carries
    field paths, never submitted values.
    """

    credentials: CredentialsFile | None
    reason: InspectionReason | None = None
    fields: tuple[str, ...] = ()

    @property
    def valid(self) -> bool:
        return self.credentials is not None


def api_key_hint(profile: ModelProfile) -> str:
    """The last four characters of a key, or ``****`` when it is too short."""
    key = profile.api_key.get_secret_value()
    if len(key) < 8:
        return "****"
    return key[-4:]


def _validation_fields(exc: ValidationError) -> tuple[str, ...]:
    return tuple(
        ".".join(str(part) for part in error["loc"]) or "credentials" for error in exc.errors()
    )


def inspect_credentials(layout: DataLayout) -> CredentialsInspection:
    """Read the file without raising: missing or damaged is a repairable state."""
    payload, reason = read_json(layout.credentials_file)
    if reason is not None:
        return CredentialsInspection(None, reason)
    try:
        state = CredentialsFile.model_validate(payload)
    except ValidationError as exc:
        return CredentialsInspection(None, "invalid_fields", _validation_fields(exc))
    if state.schema_version != CREDENTIALS_SCHEMA_VERSION:
        return CredentialsInspection(None, "unsupported_version")
    return CredentialsInspection(state)


def load_credentials(layout: DataLayout) -> CredentialsFile:
    """Strict read for the generation path: no file, no profile or no active is fatal."""
    path = layout.credentials_file
    inspection = inspect_credentials(layout)
    if inspection.credentials is None:
        if inspection.reason == "missing":
            raise CredentialsMissing(f"credentials file {path} does not exist")
        if inspection.reason == "unreadable":
            raise CredentialsMissing(f"credentials file {path} is not readable")
        if inspection.reason == "invalid_json":
            raise CredentialsMissing(f"credentials file {path} is not valid JSON")
        if inspection.reason == "unsupported_version":
            raise CredentialsMissing(f"credentials file {path} has an unsupported schema_version")
        fields = ", ".join(inspection.fields)
        raise CredentialsMissing(f"credentials file {path} is invalid (fields: {fields})")
    if not inspection.credentials.profiles:
        raise CredentialsMissing(f"credentials file {path} defines no profiles")
    if not inspection.credentials.active:
        raise CredentialsMissing(f"credentials file {path} has no active profile")
    state = inspection.credentials
    logger.info("Loaded %d model profile(s); active=%s", len(state.profiles), state.active)
    return state


def _serialize(state: CredentialsFile) -> str:
    payload = {
        "schema_version": CREDENTIALS_SCHEMA_VERSION,
        "active": state.active,
        "profiles": {
            name: {
                "base_url": profile.base_url,
                "api_key": profile.api_key.get_secret_value(),
                "model": profile.model,
                "timeout_seconds": profile.timeout_seconds,
                "max_retries": profile.max_retries,
            }
            for name, profile in state.profiles.items()
        },
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def save_credentials(layout: DataLayout, state: CredentialsFile) -> CredentialsFile:
    """Validate and atomically replace the credentials file."""
    try:
        state = CredentialsFile.model_validate(state.model_dump())
    except ValidationError as exc:
        raise CredentialsInvalid(
            "credentials are invalid", fields=_validation_fields(exc)
        ) from None

    path = layout.credentials_file
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, _serialize(state))
    logger.info(
        "Saved %d model profile(s); active=%s",
        len(state.profiles),
        state.active or "<none>",
    )
    return state


def active_profile(layout: DataLayout) -> tuple[str, ModelProfile]:
    return load_credentials(layout).active_profile()


def ensure_default_credentials(layout: DataLayout) -> CredentialsFile | None:
    """Add the default provider profiles that are not configured yet.

    Existing profiles (same name) and ``active`` are never touched, so the
    function both seeds a fresh data root and tops up an existing file with
    the missing defaults. A damaged file is left alone for the settings page
    to repair; a failed write is logged and swallowed so startup never blocks.
    """
    inspection = inspect_credentials(layout)
    if inspection.credentials is None:
        if inspection.reason != "missing":
            return None
        # No file at all: bring the whole default set in at once.
        state = CredentialsFile(
            active=DEFAULT_ACTIVE_PROFILE,
            profiles=dict(DEFAULT_PROFILES),
        )
    else:
        missing = {
            name: profile
            for name, profile in DEFAULT_PROFILES.items()
            if name not in inspection.credentials.profiles
        }
        if not missing:
            return inspection.credentials
        state = CredentialsFile(
            active=inspection.credentials.active,
            profiles={**inspection.credentials.profiles, **missing},
        )
    try:
        return save_credentials(layout, state)
    except (CredentialsInvalid, OSError):
        logger.exception("Could not add the default provider profiles")
        return None
