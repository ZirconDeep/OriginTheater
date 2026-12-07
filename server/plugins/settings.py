"""Plugin settings as the browser and the plugin see them.

A plugin declares which of its settings are secrets. The browser never gets a
secret back: it sees an empty field and a hint with the last four characters,
and an empty field on save means "keep what is stored". Everything else merges
key by key, so a form and a plugin's own component can each write their own
keys without erasing the other's.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any


def secret_hint(secret: str) -> str:
    """The last four characters of a secret, or ``****`` when it is too short."""
    return secret[-4:] if len(secret) >= 8 else "****"


def mask_secrets(value: Any, secret_keys: Iterable[str]) -> Any:
    """A copy of ``value`` fit for the browser: secrets emptied, hints added.

    A secret is recognised by its key name at any depth.
    """
    keys = frozenset(secret_keys)
    return _mask(value, keys)


def _mask(value: Any, keys: frozenset[str]) -> Any:
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if key in keys and item is not None and item != "":
                out[key] = ""
                if isinstance(item, str):
                    out[f"{key}_hint"] = secret_hint(item)
            else:
                out[key] = _mask(item, keys)
        return out
    if isinstance(value, list):
        return [_mask(item, keys) for item in value]
    return value


def merge_settings(stored: Any, incoming: Any, secret_keys: Iterable[str]) -> Any:
    """``incoming`` over ``stored``, without ever losing a secret by accident.

    Dictionaries merge key by key at every depth. A secret that arrives
    missing, ``None`` or empty keeps its stored value; any other value
    replaces it. Lists and scalars are replaced as a whole.
    """
    keys = frozenset(secret_keys)
    return _merge(stored, incoming, keys)


def _merge(stored: Any, incoming: Any, keys: frozenset[str]) -> Any:
    if not isinstance(incoming, dict) or not isinstance(stored, dict):
        return incoming
    out = dict(stored)
    for key, item in incoming.items():
        if key in keys and (item is None or item == ""):
            continue  # keep what is stored
        if isinstance(item, dict) and isinstance(stored.get(key), dict):
            out[key] = _merge(stored[key], item, keys)
        else:
            out[key] = item
    return out


def value_at(settings: Any, dotted_path: str) -> Any:
    """The value under a dotted path (``a.b``), or ``None``."""
    current = settings
    for part in dotted_path.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current
