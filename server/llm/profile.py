"""Storage-agnostic model endpoint profile used by the llm client."""

from __future__ import annotations

from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

DEFAULT_TIMEOUT_SECONDS = 300.0
DEFAULT_MAX_RETRIES = 2


def normalize_base_url(value: str) -> str:
    """Validate and normalize a provider endpoint URL."""
    if not value.startswith(("http://", "https://")):
        raise ValueError("base_url must start with http:// or https://")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("base_url must include a host")
    if parts.username or parts.password:
        raise ValueError("base_url must not embed credentials")
    if parts.query:
        raise ValueError("base_url must not include a query string")
    if parts.fragment:
        raise ValueError("base_url must not include a fragment")
    try:
        _ = parts.port
    except ValueError:
        raise ValueError("base_url has an invalid port") from None
    return value.rstrip("/")


class ModelProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_url: str
    api_key: SecretStr = SecretStr("")
    model: str
    timeout_seconds: float = Field(default=DEFAULT_TIMEOUT_SECONDS, gt=0, le=3600)
    max_retries: int = Field(default=DEFAULT_MAX_RETRIES, ge=0, le=10)

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str) -> str:
        return normalize_base_url(value)

    @field_validator("model")
    @classmethod
    def _validate_model(cls, value: str) -> str:
        if not value:
            raise ValueError("model must not be empty")
        return value
