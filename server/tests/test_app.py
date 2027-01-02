"""Tests for the app factory, health endpoint, error mapping and static hosting."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from pydantic import BaseModel

from server.app import access_log_level, create_app, resolve_web_dist
from server.errors import (
    AppError,
    app_error_handler,
    internal_error_handler,
    validation_error_handler,
)
from server.main import (
    DEFAULT_PORT,
    PORT_ENV,
    SHUTDOWN_GRACE_SECONDS,
    Server,
    build_server,
    main,
    resolve_port,
)
from server.plugins import host as plugin_host
from server.runtime.dirs import DataLayout


@pytest.fixture
def layout(tmp_path: Path) -> DataLayout:
    return DataLayout(root=tmp_path / "data")


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>app</html>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    return dist


def test_health_reports_status_version_and_data_dir(layout: DataLayout, tmp_path: Path):
    client = TestClient(create_app(layout=layout, web_dist=tmp_path / "missing"))

    response = client.get("/api/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["version"]
    assert payload["data_dir"] == str(layout.root)


def test_create_app_prepares_layout_and_clears_tmp(layout: DataLayout):
    layout.ensure()
    (layout.tmp / "staging-1").mkdir()

    create_app(layout=layout, web_dist=layout.root / "missing")

    assert layout.worlds.is_dir()
    assert layout.state.is_dir()
    assert list(layout.tmp.iterdir()) == []


def test_unknown_api_route_is_json_404(layout: DataLayout, tmp_path: Path):
    client = TestClient(create_app(layout=layout, web_dist=tmp_path / "missing"))

    response = client.get("/api/nope")

    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


def test_spa_fallback_reports_missing_build(layout: DataLayout, tmp_path: Path):
    client = TestClient(create_app(layout=layout, web_dist=tmp_path / "missing"))

    response = client.get("/worlds/abc")

    assert response.status_code == 503
    assert response.json()["code"] == "web_dist_missing"


def test_api_stays_available_without_build(layout: DataLayout, tmp_path: Path):
    client = TestClient(create_app(layout=layout, web_dist=tmp_path / "missing"))

    assert client.get("/api/health").status_code == 200


def test_static_files_and_spa_fallback(layout: DataLayout, dist: Path):
    client = TestClient(create_app(layout=layout, web_dist=dist))

    assert client.get("/").text == "<html>app</html>"
    assert client.get("/worlds/abc").text == "<html>app</html>"
    assert client.get("/assets/app.js").text == "console.log(1)"


def test_spa_fallback_supports_head(layout: DataLayout, dist: Path):
    client = TestClient(create_app(layout=layout, web_dist=dist))

    response = client.head("/worlds/abc")

    assert response.status_code == 200
    assert response.content == b""


async def _asgi_get_body(app: FastAPI, path: str) -> bytes:
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"testserver")],
        "client": ("127.0.0.1", 12345),
        "server": ("127.0.0.1", 8765),
    }
    messages: list[dict] = []

    pending = [{"type": "http.request", "body": b"", "more_body": False}]
    responded = asyncio.Event()

    async def receive() -> dict:
        # A server delivers the request body once; a disconnect follows only
        # after the response has been sent, which newer Starlette waits for.
        if pending:
            return pending.pop()
        await responded.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict) -> None:
        messages.append(message)
        if message["type"] == "http.response.body" and not message.get("more_body", False):
            responded.set()

    await app(scope, receive, send)
    return b"".join(
        message.get("body", b"") for message in messages if message["type"] == "http.response.body"
    )


async def test_spa_fallback_does_not_escape_dist(layout: DataLayout, dist: Path, tmp_path: Path):
    (tmp_path / "secret.txt").write_text("top secret", encoding="utf-8")
    app = create_app(layout=layout, web_dist=dist)

    body = await _asgi_get_body(app, "/../secret.txt")

    assert body == b"<html>app</html>"


def test_resolve_web_dist_honors_env(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ORIGINTHEATER_WEB_DIST", str(tmp_path / "build"))

    assert resolve_web_dist() == (tmp_path / "build").resolve()


async def test_app_error_handler_shape():
    exc = AppError("boom", code="world_corrupt", status_code=409, details={"id": "x"})

    response = await app_error_handler(None, exc)

    assert response.status_code == 409
    assert json.loads(response.body) == {
        "code": "world_corrupt",
        "message": "boom",
        "details": {"id": "x"},
    }


async def test_validation_error_handler_shape():
    exc = RequestValidationError(
        [{"type": "missing", "loc": ("body", "name"), "msg": "Field required", "input": {}}]
    )

    response = await validation_error_handler(None, exc)

    payload = json.loads(response.body)
    assert response.status_code == 422
    assert payload["code"] == "invalid_request"
    assert payload["details"][0]["loc"] == ["body", "name"]


async def test_internal_error_handler_shape():
    response = await internal_error_handler(None, RuntimeError("boom"))

    assert response.status_code == 500
    assert json.loads(response.body)["code"] == "internal_error"


def test_create_app_registers_error_handlers(layout: DataLayout, tmp_path: Path):
    app = create_app(layout=layout, web_dist=tmp_path / "missing")

    assert {AppError, RequestValidationError, Exception} <= set(app.exception_handlers)


def test_app_error_reaches_the_client_through_the_stack():
    app = FastAPI()
    app.add_exception_handler(AppError, app_error_handler)

    @app.get("/missing")
    async def missing():
        raise AppError("World not found", code="world_not_found", status_code=404)

    response = TestClient(app).get("/missing")

    assert response.status_code == 404
    assert response.json() == {
        "code": "world_not_found",
        "message": "World not found",
        "details": None,
    }


def test_validation_error_reaches_the_client_through_the_stack():
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, validation_error_handler)

    class Body(BaseModel):
        name: str

    @app.post("/echo")
    async def echo(body: Body) -> Body:
        return body

    response = TestClient(app).post("/echo", json={})

    assert response.status_code == 422
    assert response.json()["code"] == "invalid_request"


def test_unexpected_error_reaches_the_client_through_the_stack():
    app = FastAPI()
    app.add_exception_handler(Exception, internal_error_handler)

    @app.get("/boom")
    async def boom():
        raise RuntimeError("boom")

    response = TestClient(app, raise_server_exceptions=False).get("/boom")

    assert response.status_code == 500
    assert response.json()["code"] == "internal_error"


def test_openapi_declares_the_error_contract(layout: DataLayout, tmp_path: Path):
    app = create_app(layout=layout, web_dist=tmp_path / "missing")

    schema = app.openapi()

    def schema_ref(operation: dict, status: str) -> str:
        return operation["responses"][status]["content"]["application/json"]["schema"]["$ref"]

    open_world = schema["paths"]["/api/worlds/{world_id}/open"]["post"]
    generate = schema["paths"]["/api/worlds/{world_id}/generations"]["post"]
    story = schema["paths"]["/api/worlds/{world_id}/story"]["get"]
    create = schema["paths"]["/api/worlds"]["post"]

    assert schema_ref(open_world, "404").endswith("/ErrorResponse")
    assert schema_ref(open_world, "409").endswith("/ErrorResponse")
    assert schema_ref(open_world, "422").endswith("/ErrorResponse")
    assert schema_ref(generate, "503").endswith("/ErrorResponse")
    assert schema_ref(story, "409").endswith("/ErrorResponse")
    assert schema_ref(create, "422").endswith("/ErrorResponse")
    assert "ErrorResponse" in schema["components"]["schemas"]
    for path_item in schema["paths"].values():
        for operation in path_item.values():
            responses = operation.get("responses", {}) if isinstance(operation, dict) else {}
            if "422" in responses:
                assert schema_ref(operation, "422").endswith("/ErrorResponse")


def test_media_reads_stay_out_of_the_access_log():
    assert access_log_level("/api/media/" + "a" * 32 + "/b" * 32 + "/image-1.png") == logging.DEBUG
    assert access_log_level("/api/appearance/themes/velvet/assets/theme.css") == logging.DEBUG
    assert access_log_level("/api/appearance") == logging.INFO
    assert access_log_level("/api/appearance/themes") == logging.INFO
    assert access_log_level("/api/plugins") == logging.INFO
    assert access_log_level("/api/worlds/w/run") == logging.DEBUG


def test_resolve_port_defaults_and_reads_env(monkeypatch):
    monkeypatch.delenv(PORT_ENV, raising=False)
    assert resolve_port() == DEFAULT_PORT

    monkeypatch.setenv(PORT_ENV, "9000")
    assert resolve_port() == 9000


@pytest.mark.parametrize("value", ["abc", "0", "70000"])
def test_resolve_port_rejects_invalid_values(monkeypatch, value: str):
    monkeypatch.setenv(PORT_ENV, value)

    with pytest.raises(SystemExit):
        resolve_port()


def test_access_log_level_quiets_status_polling():
    assert access_log_level("/api/worlds/abc/run") == logging.DEBUG
    assert access_log_level("/api/worlds/abc/director/messages") == logging.DEBUG
    assert access_log_level("/api/worlds/abc/story") == logging.INFO
    assert access_log_level("/api/worlds") == logging.INFO


def test_the_server_stops_plugin_actions_before_it_waits_for_requests(monkeypatch):
    order: list[str] = []

    def stop_plugin_actions() -> int:
        order.append("stop plugin actions")
        return 0

    async def wait_for_requests(self, sockets=None) -> None:
        order.append("wait for requests")

    monkeypatch.setattr(plugin_host, "cancel_all", stop_plugin_actions)
    monkeypatch.setattr(uvicorn.Server, "shutdown", wait_for_requests)
    server = build_server()

    asyncio.run(server.shutdown())

    # The other way round, an action that is still running would hold the shutdown:
    # uvicorn waits for requests before it tells the app to shut down.
    assert order == ["stop plugin actions", "wait for requests"]
    # What ignores the ask is not waited for for ever.
    assert server.config.timeout_graceful_shutdown is not None


def test_the_entry_point_runs_its_own_server_and_takes_a_ctrl_c_quietly(monkeypatch):
    calls: list[str] = []

    def stopped_by_ctrl_c(self) -> None:
        # uvicorn sends the signal again once a graceful stop is over.
        calls.append("Server.run")
        raise KeyboardInterrupt

    monkeypatch.setattr(Server, "run", stopped_by_ctrl_c)
    monkeypatch.setattr(uvicorn, "run", lambda *args, **kwargs: calls.append("uvicorn.run"))

    main()  # neither a traceback nor a non-zero exit

    # uvicorn's own entry would know nothing of stopping the plugin actions first.
    assert calls == ["Server.run"]
    assert build_server().config.timeout_graceful_shutdown == SHUTDOWN_GRACE_SECONDS
    assert 0 < SHUTDOWN_GRACE_SECONDS <= 10  # a few seconds, not a wait worth a second Ctrl+C
