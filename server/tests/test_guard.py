"""The local API guard: same-origin enforcement for state-changing requests."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.runtime.dirs import DataLayout


@pytest.fixture
def layout(tmp_path: Path) -> DataLayout:
    built = DataLayout(root=tmp_path / "data")
    built.ensure()
    return built


def make_client(layout: DataLayout, tmp_path: Path) -> TestClient:
    app = create_app(layout=layout, web_dist=tmp_path / "missing", mount_web=False)
    return TestClient(app)


def test_a_cross_site_write_is_rejected(layout: DataLayout, tmp_path: Path):
    """A browser page on another origin must not be able to write to the API."""
    with make_client(layout, tmp_path) as client:
        response = client.post(
            "/api/credentials/test",
            json={"name": "probe"},
            headers={"Origin": "http://evil.example", "Host": "127.0.0.1:8765"},
        )
        assert response.status_code == 403
        assert response.json()["code"] == "forbidden"


def test_a_same_origin_write_passes_the_guard(layout: DataLayout, tmp_path: Path):
    with make_client(layout, tmp_path) as client:
        response = client.post(
            "/api/credentials/test",
            json={"name": "probe"},
            headers={"Origin": "http://127.0.0.1:8765", "Host": "127.0.0.1:8765"},
        )
        assert response.status_code != 403


def test_a_write_without_an_origin_header_is_allowed(layout: DataLayout, tmp_path: Path):
    """Non-browser clients (curl, the test suite) send no Origin header."""
    with make_client(layout, tmp_path) as client:
        response = client.post(
            "/api/credentials/test",
            json={"name": "probe"},
            headers={"Host": "127.0.0.1:8765"},
        )
        assert response.status_code != 403


def test_a_foreign_host_is_rejected_even_for_gets(layout: DataLayout, tmp_path: Path):
    """DNS rebinding: a foreign Host must not reach any endpoint."""
    with make_client(layout, tmp_path) as client:
        response = client.get("/api/worlds", headers={"Host": "evil.example"})
        assert response.status_code == 403


def test_same_origin_gets_and_health_pass(layout: DataLayout, tmp_path: Path):
    with make_client(layout, tmp_path) as client:
        assert client.get("/api/health", headers={"Host": "127.0.0.1:8765"}).status_code == 200
        assert (
            client.get(
                "/api/worlds",
                headers={"Host": "127.0.0.1:8765", "Origin": "http://127.0.0.1:8765"},
            ).status_code
            != 403
        )


def test_cross_port_or_scheme_write_is_rejected(layout: DataLayout, tmp_path: Path):
    with make_client(layout, tmp_path) as client:
        for origin in ("http://127.0.0.1:5173", "https://127.0.0.1:8765", "http://localhost:8765"):
            resp = client.post(
                "/api/credentials/test",
                json={"name": "probe"},
                headers={"Host": "127.0.0.1:8765", "Origin": origin},
            )
            assert resp.status_code == 403, origin


def test_malformed_host_or_origin_is_rejected_with_403(layout: DataLayout, tmp_path: Path):
    with make_client(layout, tmp_path) as client:
        bad_host = client.get("/api/worlds", headers={"Host": "[::1"})
        bad_origin = client.post(
            "/api/credentials/test",
            json={"name": "probe"},
            headers={"Host": "127.0.0.1:8765", "Origin": "http://[::1"},
        )
        assert bad_host.status_code == 403
        assert bad_origin.status_code == 403
        assert client.get("/api/health", headers={"Host": "evil.example"}).status_code == 403
