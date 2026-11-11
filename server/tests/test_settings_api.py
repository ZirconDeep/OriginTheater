"""Tests for the model settings endpoints (K01-K12).

These routes read and write global runtime state, so the tests also guard the
two invariants that matter beyond the API shape: an API key never appears in a
response or log line, and saving never touches a world repository.
"""

from __future__ import annotations

import json
import logging
from functools import partial
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from support import (
    commit_total,
    designate_player,
    make_app,
    wait_until_idle,
    world_dir,
)

from server.api import settings as settings_api
from server.llm.client import discover_models, probe_models
from server.llm.profile import ModelProfile
from server.runtime.credentials import (
    CredentialsMissing,
    api_key_hint,
    ensure_default_credentials,
    inspect_credentials,
    load_credentials,
)
from server.runtime.dirs import DataLayout

SECRET = "sk-test-secret-9876"
PROFILE = {
    "base_url": "http://127.0.0.1:11434/v1",
    "model": "test-model",
    "api_key": SECRET,
    "timeout_seconds": 30,
    "max_retries": 1,
}


@pytest.fixture
def layout(tmp_path: Path) -> DataLayout:
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    return layout


@pytest.fixture
def client(layout: DataLayout, tmp_path: Path) -> TestClient:
    with TestClient(make_app(layout, tmp_path)) as test_client:
        yield test_client


def credentials_file(layout: DataLayout) -> Path:
    return layout.credentials_file


def save_payload(**overrides) -> dict:
    payload = {"active": "main", "profiles": {"main": dict(PROFILE)}}
    payload.update(overrides)
    return payload


def open_world_with_player(client: TestClient, layout: DataLayout) -> dict:
    world = client.post("/api/worlds", json={"name": "雾港"}).json()
    assert client.post(f"/api/worlds/{world['id']}/open").status_code == 200
    designate_player(layout, world["id"], world_dir(layout, world))
    return world


def generate(client: TestClient, world_id: str):
    return client.post(
        f"/api/worlds/{world_id}/generations", json={"trigger": {"type": "continue"}}
    )


# K01 -----------------------------------------------------------------------


def test_get_credentials_on_a_fresh_data_root(client: TestClient):
    response = client.get("/api/credentials")

    assert response.status_code == 200
    payload = response.json()
    assert payload["valid"] is True
    assert payload["active"] == "ollama"
    assert set(payload["profiles"]) == {"ollama", "lm-studio", "openai"}
    ollama = payload["profiles"]["ollama"]
    assert ollama["base_url"] == "http://127.0.0.1:11434/v1"
    assert ollama["model"] == "qwen3:14b"
    assert ollama["api_key_set"] is False


def test_missing_default_profiles_are_added_without_touching_the_rest(
    client: TestClient, layout: DataLayout
):
    update = client.put(
        "/api/credentials",
        json={
            "active": "ollama",
            "profiles": {
                "ollama": {
                    "base_url": "http://127.0.0.1:11434/v1",
                    "model": "my-model",
                    "api_key": SECRET,
                }
            },
        },
    )
    assert update.status_code == 200

    with TestClient(make_app(layout, layout.root.parent)) as restarted:
        payload = restarted.get("/api/credentials").json()

    assert payload["valid"] is True
    assert payload["active"] == "ollama"
    assert set(payload["profiles"]) == {"ollama", "lm-studio", "openai"}
    # The user's own profile kept its key and model.
    assert payload["profiles"]["ollama"]["model"] == "my-model"
    assert payload["profiles"]["ollama"]["api_key_set"] is True
    stored = load_credentials(layout).profiles["ollama"]
    assert stored.api_key.get_secret_value() == SECRET


def test_deleted_default_profiles_come_back_on_restart(client: TestClient, layout: DataLayout):
    emptied = client.put("/api/credentials", json={"active": "", "profiles": {}})
    assert emptied.status_code == 200

    with TestClient(make_app(layout, layout.root.parent)) as restarted:
        payload = restarted.get("/api/credentials").json()

    assert payload["valid"] is True
    # The defaults come back, but a deliberately cleared active stays empty.
    assert set(payload["profiles"]) == {"ollama", "lm-studio", "openai"}
    assert payload["active"] == ""


def test_a_second_start_writes_nothing(client: TestClient, layout: DataLayout):
    before = credentials_file(layout).read_bytes()

    with TestClient(make_app(layout, layout.root.parent)):
        pass

    assert credentials_file(layout).read_bytes() == before


# K02 -----------------------------------------------------------------------


def test_save_a_profile_and_never_echo_the_key(client: TestClient, layout: DataLayout):
    response = client.put("/api/credentials", json=save_payload())

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["valid"] is True
    assert payload["active"] == "main"
    profile = payload["profiles"]["main"]
    assert profile["api_key_set"] is True
    assert profile["api_key_hint"] == "9876"
    assert profile["timeout_seconds"] == 30
    assert profile["max_retries"] == 1
    assert profile["base_url"].endswith("/v1")
    assert SECRET not in response.text

    stored = json.loads(credentials_file(layout).read_text(encoding="utf-8"))
    assert stored["profiles"]["main"]["api_key"] == SECRET
    credential_read = client.get("/api/credentials")
    assert credential_read.status_code == 200
    assert SECRET not in credential_read.text
    assert load_credentials(layout).active_profile()[0] == "main"


# K03 -----------------------------------------------------------------------


def test_omitting_the_key_keeps_the_stored_one(client: TestClient, layout: DataLayout):
    assert client.put("/api/credentials", json=save_payload()).status_code == 200
    update = save_payload()
    update["profiles"]["main"].pop("api_key")

    response = client.put("/api/credentials", json=update)

    assert response.status_code == 200, response.text
    assert response.json()["profiles"]["main"]["api_key_set"] is True
    assert response.json()["profiles"]["main"]["api_key_hint"] == "9876"
    assert load_credentials(layout).profiles["main"].api_key.get_secret_value() == SECRET


# K04 -----------------------------------------------------------------------


def test_an_empty_key_clears_the_stored_one(client: TestClient, layout: DataLayout):
    assert client.put("/api/credentials", json=save_payload()).status_code == 200
    update = save_payload()
    update["profiles"]["main"]["api_key"] = ""

    response = client.put("/api/credentials", json=update)

    assert response.status_code == 200, response.text
    assert response.json()["profiles"]["main"]["api_key_set"] is False
    assert response.json()["profiles"]["main"]["api_key_hint"] == ""
    assert load_credentials(layout).profiles["main"].api_key.get_secret_value() == ""


# K05 -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "base_url",
    [
        "ftp://127.0.0.1/v1",
        "http://user:secret@127.0.0.1/v1",
        "http://127.0.0.1/v1?api_key=secret",
        "http://127.0.0.1/v1#frag",
    ],
)
def test_invalid_base_url_is_rejected_without_touching_the_file(
    client: TestClient, layout: DataLayout, base_url: str
):
    assert client.put("/api/credentials", json=save_payload()).status_code == 200
    before = credentials_file(layout).read_bytes()
    update = save_payload()
    update["profiles"]["main"]["base_url"] = base_url

    response = client.put("/api/credentials", json=update)

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "invalid_request"
    field = body["details"]["fields"][0]
    assert field["field"] == "profiles.main.base_url"
    assert "secret" not in response.text
    assert credentials_file(layout).read_bytes() == before


# K06 -----------------------------------------------------------------------


def test_active_must_name_a_defined_profile(client: TestClient, layout: DataLayout):
    response = client.put(
        "/api/credentials",
        json={"active": "missing", "profiles": {"main": dict(PROFILE)}},
    )

    assert response.status_code == 422
    assert response.json()["details"]["fields"][0]["field"] == "active"
    # The rejected save leaves the file's profiles (defaults or the user's) untouched.
    stored = json.loads(credentials_file(layout).read_text(encoding="utf-8"))
    assert set(stored["profiles"]) == {"ollama", "lm-studio", "openai"}
    assert stored["active"] == "ollama"


# K07 -----------------------------------------------------------------------


def test_deleting_the_active_profile_clears_active_without_switching(
    client: TestClient, layout: DataLayout
):
    assert (
        client.put(
            "/api/credentials",
            json={
                "active": "main",
                "profiles": {"main": dict(PROFILE), "spare": dict(PROFILE)},
            },
        ).status_code
        == 200
    )
    world = open_world_with_player(client, layout)

    response = client.put(
        "/api/credentials",
        json={"active": "", "profiles": {"spare": dict(PROFILE)}},
    )

    assert response.status_code == 200, response.text
    assert response.json()["active"] == ""
    assert inspect_credentials(layout).valid is True
    with pytest.raises(CredentialsMissing):
        load_credentials(layout)
    generation = generate(client, world["id"])
    assert generation.status_code == 503
    assert generation.json()["code"] == "credentials_missing"


def test_deleting_another_profile_keeps_active(client: TestClient, layout: DataLayout):
    assert (
        client.put(
            "/api/credentials",
            json={
                "active": "main",
                "profiles": {"main": dict(PROFILE), "spare": dict(PROFILE)},
            },
        ).status_code
        == 200
    )

    response = client.put(
        "/api/credentials", json={"active": "main", "profiles": {"main": dict(PROFILE)}}
    )

    assert response.status_code == 200
    assert response.json()["active"] == "main"
    assert list(response.json()["profiles"]) == ["main"]


def test_saving_an_empty_set_is_allowed(client: TestClient, layout: DataLayout):
    response = client.put("/api/credentials", json={"active": "", "profiles": {}})

    assert response.status_code == 200
    payload = response.json()
    assert payload["valid"] is True
    assert payload["profiles"] == {}
    assert credentials_file(layout).is_file()
    with pytest.raises(CredentialsMissing):
        load_credentials(layout)


# K08 -----------------------------------------------------------------------


def test_a_corrupt_file_is_reported_and_repairable(client: TestClient, layout: DataLayout):
    world = open_world_with_player(client, layout)
    credentials_file(layout).write_text("{not json", encoding="utf-8")

    broken = client.get("/api/credentials")
    assert broken.status_code == 200
    assert broken.json()["valid"] is False
    assert broken.json()["error"]
    assert broken.json()["profiles"] == {}

    unrepaired = generate(client, world["id"])
    assert unrepaired.status_code == 503

    repaired = client.put("/api/credentials", json=save_payload())
    assert repaired.status_code == 200
    assert repaired.json()["valid"] is True

    accepted = generate(client, world["id"])
    assert accepted.status_code == 202, accepted.text
    assert wait_until_idle(client, world["id"])["pending_change_set"] is None


@pytest.mark.parametrize(
    "content",
    [
        json.dumps({"schema_version": 2, "active": "", "profiles": {}}),
        json.dumps({"schema_version": 1, "active": "missing", "profiles": {}}),
        json.dumps({"schema_version": 1, "active": "main", "profiles": "nope"}),
    ],
)
def test_unusable_files_are_reported_as_invalid(
    client: TestClient, layout: DataLayout, content: str
):
    credentials_file(layout).write_text(content, encoding="utf-8")

    response = client.get("/api/credentials")

    assert response.status_code == 200
    payload = response.json()
    assert payload["valid"] is False
    assert payload["error"]
    assert payload["profiles"] == {}


# K09 -----------------------------------------------------------------------


def test_the_key_never_reaches_responses_errors_or_logs(
    client: TestClient, layout: DataLayout, caplog: pytest.LogCaptureFixture
):
    caplog.set_level(logging.DEBUG)

    saved = client.put("/api/credentials", json=save_payload())
    read = client.get("/api/credentials")
    bad = save_payload()
    bad["profiles"]["main"]["base_url"] = "ftp://leak"
    rejected = client.put("/api/credentials", json=bad)
    malformed = client.put(
        "/api/credentials", json={"active": "main", "profiles": {"main": {"api_key": SECRET}}}
    )

    assert rejected.status_code == 422
    assert malformed.status_code == 422
    for response in (saved, read, rejected, malformed):
        assert SECRET not in response.text
    assert SECRET not in caplog.text
    for record in caplog.records:
        assert SECRET not in record.getMessage()


# K10 -----------------------------------------------------------------------


def test_saving_only_touches_the_credentials_file(client: TestClient, layout: DataLayout):
    world = open_world_with_player(client, layout)
    directory = world_dir(layout, world)
    before_files = {
        path.relative_to(directory): path.read_bytes()
        for path in directory.rglob("*")
        if path.is_file()
    }
    before_commits = commit_total(directory)
    director = layout.state / "director.jsonl"
    before_director = director.read_bytes() if director.is_file() else None

    assert client.put("/api/credentials", json=save_payload()).status_code == 200

    after_files = {
        path.relative_to(directory): path.read_bytes()
        for path in directory.rglob("*")
        if path.is_file()
    }
    assert after_files == before_files
    assert commit_total(directory) == before_commits
    if before_director is None:
        assert not director.exists()
    else:
        assert director.read_bytes() == before_director


# K11 -----------------------------------------------------------------------


def probe_with(monkeypatch, handler):
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(settings_api, "probe_models", partial(probe_models, transport=transport))


def test_probe_reports_success_with_latency(client: TestClient, layout: DataLayout, monkeypatch):
    assert client.put("/api/credentials", json=save_payload()).status_code == 200

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == httpx.URL("http://127.0.0.1:11434/v1/models")
        assert request.headers["authorization"] == f"Bearer {SECRET}"
        return httpx.Response(200, json={"data": []})

    probe_with(monkeypatch, handler)
    before = credentials_file(layout).read_bytes()

    response = client.post(
        "/api/credentials/test",
        json={"name": "main", "profile": {"base_url": PROFILE["base_url"], "model": "test-model"}},
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["ok"] is True
    assert payload["latency_ms"] >= 0
    assert payload["cause"] is None
    assert credentials_file(layout).read_bytes() == before


def test_probe_can_test_an_unsaved_draft(client: TestClient, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == httpx.URL("http://draft.example/v1/models")
        assert "authorization" not in request.headers
        return httpx.Response(200)

    probe_with(monkeypatch, handler)

    response = client.post(
        "/api/credentials/test",
        json={"profile": {"base_url": "http://draft.example/v1", "model": "m", "api_key": ""}},
    )

    assert response.status_code == 200
    assert response.json()["ok"] is True


@pytest.mark.parametrize(
    "failure, cause",
    [
        ("auth", "auth"),
        ("connection", "connection"),
        ("timeout", "timeout"),
        ("server", "server"),
    ],
)
def test_probe_maps_failures_to_generation_causes(
    client: TestClient, monkeypatch, failure: str, cause: str
):
    def handler(request: httpx.Request) -> httpx.Response:
        if failure == "auth":
            return httpx.Response(401)
        if failure == "server":
            return httpx.Response(503)
        if failure == "timeout":
            raise httpx.ReadTimeout("slow", request=request)
        raise httpx.ConnectError("refused", request=request)

    probe_with(monkeypatch, handler)

    response = client.post(
        "/api/credentials/test",
        json={"profile": {"base_url": "http://draft.example/v1", "model": "m"}},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is False
    assert payload["cause"] == cause
    assert payload["message"]


# Model discovery ------------------------------------------------------------


def discover_with(monkeypatch, handler):
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        settings_api, "discover_models", partial(discover_models, transport=transport)
    )


def test_models_endpoint_uses_the_stored_key_and_returns_the_full_list(
    client: TestClient, layout: DataLayout, monkeypatch
):
    assert client.put("/api/credentials", json=save_payload()).status_code == 200

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == httpx.URL("http://127.0.0.1:11434/v1/models")
        assert request.headers["authorization"] == f"Bearer {SECRET}"
        return httpx.Response(
            200,
            json={"data": [{"id": "z-model"}, {"id": "a-model"}]},
        )

    discover_with(monkeypatch, handler)
    before = credentials_file(layout).read_bytes()

    response = client.post(
        "/api/credentials/models",
        json={"name": "main", "base_url": PROFILE["base_url"]},
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["ok"] is True
    assert payload["models"] == ["a-model", "z-model"]
    assert payload["cause"] is None
    assert SECRET not in response.text
    assert credentials_file(layout).read_bytes() == before


def test_models_endpoint_accepts_a_draft_without_a_model_or_key(client: TestClient, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == httpx.URL("http://draft.example/v1/models")
        assert "authorization" not in request.headers
        return httpx.Response(200, json={"data": [{"id": "qwen3:14b"}]})

    discover_with(monkeypatch, handler)

    response = client.post(
        "/api/credentials/models",
        json={"base_url": "http://draft.example/v1"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["models"] == ["qwen3:14b"]


def test_models_endpoint_an_explicit_empty_key_removes_authorization(
    client: TestClient, monkeypatch
):
    def handler(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers
        return httpx.Response(401)

    assert client.put("/api/credentials", json=save_payload()).status_code == 200
    discover_with(monkeypatch, handler)

    response = client.post(
        "/api/credentials/models",
        json={
            "name": "main",
            "base_url": PROFILE["base_url"],
            "api_key": "",
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["ok"] is False
    assert payload["cause"] == "auth"
    assert payload["models"] == []
    assert SECRET not in response.text


def test_models_endpoint_an_explicit_key_overrides_the_stored_key(
    client: TestClient, layout: DataLayout, monkeypatch
):
    draft_key = "sk-draft-only-1234"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == f"Bearer {draft_key}"
        return httpx.Response(200, json={"data": [{"id": "draft-model"}]})

    assert client.put("/api/credentials", json=save_payload()).status_code == 200
    discover_with(monkeypatch, handler)
    before = credentials_file(layout).read_bytes()

    response = client.post(
        "/api/credentials/models",
        json={
            "name": "main",
            "base_url": PROFILE["base_url"],
            "api_key": draft_key,
        },
    )

    assert response.status_code == 200, response.text
    assert response.json()["models"] == ["draft-model"]
    assert draft_key not in response.text
    assert credentials_file(layout).read_bytes() == before


def test_models_endpoint_reports_an_unusable_body_as_protocol(client: TestClient, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not json")

    discover_with(monkeypatch, handler)

    response = client.post(
        "/api/credentials/models",
        json={"base_url": "http://draft.example/v1"},
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["ok"] is False
    assert payload["cause"] == "protocol"
    assert payload["models"] == []


def test_models_endpoint_rejects_a_bad_url_without_echoing_the_key(
    client: TestClient,
):
    response = client.post(
        "/api/credentials/models",
        json={"base_url": "ftp://example/v1", "api_key": SECRET},
    )

    assert response.status_code == 422
    assert SECRET not in response.text
    assert response.json()["details"]["fields"][0]["field"] == "base_url"


# K12 -----------------------------------------------------------------------


def test_a_damaged_file_still_starts_the_app_and_blocks_generation(
    layout: DataLayout, tmp_path: Path
):
    world_payload = {"name": "雾港"}
    credentials_file(layout).write_text("[broken", encoding="utf-8")

    with TestClient(make_app(layout, tmp_path)) as client:
        world = client.post("/api/worlds", json=world_payload).json()
        client.post(f"/api/worlds/{world['id']}/open")
        designate_player(layout, world["id"], world_dir(layout, world))

        response = generate(client, world["id"])

    assert response.status_code == 503
    assert response.json()["code"] == "credentials_missing"


def test_a_file_in_another_encoding_still_starts_the_app_and_blocks_generation(
    layout: DataLayout, tmp_path: Path
):
    """A credentials file saved as GBK is unreadable: repairable, never fatal."""
    damaged = json.dumps(save_payload(), ensure_ascii=False).replace("test-model", "本地模型")
    damaged = damaged.encode("gbk")
    with pytest.raises(UnicodeDecodeError):
        damaged.decode("utf-8")
    credentials_file(layout).write_bytes(damaged)

    with TestClient(make_app(layout, tmp_path)) as client:
        world = client.post("/api/worlds", json={"name": "雾港"}).json()
        client.post(f"/api/worlds/{world['id']}/open")
        designate_player(layout, world["id"], world_dir(layout, world))

        reported = client.get("/api/credentials")
        refused = generate(client, world["id"])

    assert reported.status_code == 200
    assert reported.json() == {
        "valid": False,
        "error": "无法读取凭据文件，请检查文件权限后重试。",
        "active": "",
        "profiles": {},
    }
    assert refused.status_code == 503
    assert refused.json()["code"] == "credentials_missing"
    # Adding the default profiles at startup leaves the damaged bytes alone.
    assert credentials_file(layout).read_bytes() == damaged


# W1 unit coverage ----------------------------------------------------------


def test_api_key_hint_only_reveals_short_keys(layout: DataLayout):
    short = ModelProfile(base_url="http://x", model="m", api_key="abc")
    long = ModelProfile(base_url="http://x", model="m", api_key="sk-1234567890")

    assert api_key_hint(short) == "****"
    assert api_key_hint(long) == "7890"


def test_ensuring_skips_a_damaged_file(layout: DataLayout):
    credentials_file(layout).write_text("{broken", encoding="utf-8")

    assert ensure_default_credentials(layout) is None
    assert credentials_file(layout).read_text(encoding="utf-8") == "{broken"


def test_omitted_api_key_is_not_reused_when_base_url_changes(layout: DataLayout, tmp_path: Path):
    client = TestClient(make_app(layout, tmp_path))
    saved = client.put(
        "/api/credentials",
        json={
            "active": "main",
            "profiles": {
                "main": {
                    "base_url": "http://127.0.0.1:8080/v1",
                    "model": "m",
                    "api_key": "sk-secret-1234",
                }
            },
        },
    )
    assert saved.status_code == 200
    for path, body in (
        (
            "/api/credentials",
            {
                "active": "main",
                "profiles": {"main": {"base_url": "http://127.0.0.1:9999/v1", "model": "m"}},
            },
        ),
        (
            "/api/credentials/test",
            {
                "name": "main",
                "profile": {"base_url": "http://127.0.0.1:9999/v1", "model": "m"},
            },
        ),
        (
            "/api/credentials/models",
            {"name": "main", "base_url": "http://127.0.0.1:9999/v1"},
        ),
    ):
        resp = (
            client.put(path, json=body)
            if path == "/api/credentials"
            else client.post(path, json=body)
        )
        assert resp.status_code == 422, (path, resp.text)


def test_same_base_url_reuses_key_and_empty_clears_auth(
    layout: DataLayout, tmp_path: Path, monkeypatch
):
    from server.llm import client as llm_client

    seen_auth: list[str | None] = []

    class FakeResponse:
        status_code = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return None

        async def aiter_bytes(self):
            yield b'{"data":[{"id":"m1"}]}'

    class FakeAsyncClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return None

        def stream(self, _method, _url, *, headers, **_kwargs):
            seen_auth.append(headers.get("Authorization"))
            return FakeResponse()

    monkeypatch.setattr(llm_client.httpx, "AsyncClient", FakeAsyncClient)
    client = TestClient(make_app(layout, tmp_path))
    assert (
        client.put(
            "/api/credentials",
            json={
                "active": "main",
                "profiles": {
                    "main": {
                        "base_url": "http://127.0.0.1:8080/v1",
                        "model": "m",
                        "api_key": "sk-secret-1234",
                    }
                },
            },
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/credentials/models",
            json={"name": "main", "base_url": "http://127.0.0.1:8080/v1/"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/credentials/models",
            json={"name": "main", "base_url": "http://127.0.0.1:8080/v1", "api_key": "sk-new-99"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/credentials/models",
            json={"name": "main", "base_url": "http://127.0.0.1:8080/v1", "api_key": ""},
        ).status_code
        == 200
    )
    assert seen_auth == ["Bearer sk-secret-1234", "Bearer sk-new-99", None]
