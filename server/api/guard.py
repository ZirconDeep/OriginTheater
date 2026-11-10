"""Local API guard: same-origin enforcement for every state-changing request.

The server binds to 127.0.0.1, but any web page the user visits can also
send requests to localhost (browsers do not isolate loopback). Without this
check such a page could rewrite the model credentials or drive a world: a
cross-site ``POST`` is rejected before routing, and a DNS-rebinding reply
(that serves the app on a foreign ``Host``) never reaches an endpoint at
all. Same-origin GETs from the SPA and non-browser clients without an
``Origin`` header are unaffected.
"""

from __future__ import annotations

import logging
from urllib.parse import urlparse

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from server.errors import error_payload

logger = logging.getLogger(__name__)

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]", "testserver"})
# ``testserver`` is the Starlette TestClient's default Host header; the guard
# would otherwise reject every test request before routing.

# Endpoints the SPA must be able to reach on startup, before any user input.
# They are read-only or idempotent and cannot rewrite credentials or worlds.
_EXEMPT_PREFIXES = ("/api/health",)


def _effective_port(scheme: str, port: int | None) -> int | None:
    if port is not None:
        return port
    if scheme == "http":
        return 80
    if scheme == "https":
        return 443
    return None


def _parse_host(host: str | None) -> tuple[str, int | None] | None:
    if not host:
        return None
    try:
        parsed = urlparse(f"http://{host}")
    except ValueError:
        return None
    if parsed.path or parsed.query or parsed.fragment or parsed.username or parsed.password:
        return None
    hostname = parsed.hostname
    try:
        port = parsed.port
    except ValueError:
        return None
    if not hostname:
        return None
    return hostname, port


def _host_allowed(host: str | None) -> bool:
    """A loopback host, optionally with this server's port."""
    parsed = _parse_host(host)
    if parsed is None:
        return False
    name, _port = parsed
    return name in _LOCAL_HOSTS


def _origin_matches(origin: str | None, host: str | None, request_scheme: str) -> bool:
    if origin is None:
        return True
    parsed_host = _parse_host(host)
    if parsed_host is None:
        return False
    try:
        parsed_origin = urlparse(origin)
    except ValueError:
        return False
    if (
        parsed_origin.scheme not in ("http", "https")
        or not parsed_origin.hostname
        or parsed_origin.path not in ("", "/")
        or parsed_origin.query
        or parsed_origin.fragment
        or parsed_origin.username
        or parsed_origin.password
    ):
        return False
    try:
        origin_port = parsed_origin.port
    except ValueError:
        return False
    host_name, host_port = parsed_host
    if parsed_origin.hostname not in _LOCAL_HOSTS or parsed_origin.hostname != host_name:
        return False
    return (
        _effective_port(parsed_origin.scheme, origin_port)
        == _effective_port(request_scheme, host_port)
        and parsed_origin.scheme == request_scheme
    )


def request_allowed(request: Request) -> bool:
    """Whether this request may reach the API (see the module docstring)."""
    host = request.headers.get("host")
    if not _host_allowed(host):
        return False
    path = request.url.path
    if any(path == prefix or path.startswith(prefix + "/") for prefix in _EXEMPT_PREFIXES):
        return True
    if request.method in SAFE_METHODS:
        return True
    return _origin_matches(request.headers.get("origin"), host, request.url.scheme)


class LocalGuardMiddleware(BaseHTTPMiddleware):
    """Rejects cross-site writes and foreign hosts with ``403 forbidden``."""

    def __init__(self, app, *, enabled: bool = True) -> None:
        super().__init__(app)
        self.enabled = enabled

    async def dispatch(self, request: Request, call_next):
        if self.enabled and not request_allowed(request):
            logger.warning(
                "Rejected a %s request to %s (host=%r, origin=%r)",
                request.method,
                request.url.path,
                request.headers.get("host"),
                request.headers.get("origin"),
            )
            return JSONResponse(
                status_code=403,
                content=error_payload("forbidden", "local access only"),
            )
        return await call_next(request)
