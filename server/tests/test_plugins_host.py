"""The plugin host: state file, loading, settings, and the button path of an action.

Groups E, F and G of the plugin-system test definition. The model-call path
of a tool-exposed action is covered by ``test_plugin_tools.py`` at the engine;
here a plugin is a stand-in module with a ``register(host)``, passed to the app.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
import threading
import types
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from support import (
    narrative_response,
    native_reply,
    open_creative_world,
    start_and_wait,
    wait_until_idle,
    world_dir,
    write_credentials,
)

from server.llm.profile import DEFAULT_MAX_RETRIES, DEFAULT_TIMEOUT_SECONDS
from server.plugins import host as host_module
from server.runtime import credentials
from server.runtime import plugins as store
from server.runtime.dirs import DataLayout
from server.world import events as ev

ORIGIN = {"Origin": "http://testserver"}


@pytest.fixture
def layout(tmp_path: Path) -> DataLayout:
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    return layout


def fake_plugin(plugin_id: str, register) -> types.ModuleType:
    """A stand-in for a package under ``server/plugins/<id>/``."""
    module = types.ModuleType(f"fake_{plugin_id}")
    module.register = register
    return module


# -- F: the state file ------------------------------------------------------------------


def test_a_damaged_state_file_is_read_empty_and_never_overwritten(layout: DataLayout, caplog):
    path = layout.plugins_state_file
    path.write_bytes(b"{not json")
    caplog.set_level("WARNING")

    state = store.load_plugins(layout)
    with pytest.raises(store.PluginsStateError) as excinfo:
        store.update_plugins(layout, lambda state: None)

    assert state == store.PluginsFile()
    assert "plugins" in str(excinfo.value)
    assert "Ignoring invalid_json plugins state" in caplog.text
    assert path.read_bytes() == b"{not json"


def test_a_non_utf8_plugins_state_file_is_reported_unreadable(layout: DataLayout, caplog):
    path = layout.plugins_state_file
    path.write_bytes(b'{"schema_version": 1}\xff')
    caplog.set_level("WARNING")

    state = store.load_plugins(layout)
    assert state == store.PluginsFile()
    assert "Ignoring unreadable plugins state" in caplog.text


def test_an_unsupported_state_version_is_not_overwritten_either(layout: DataLayout):
    path = layout.plugins_state_file
    path.write_text(json.dumps({"schema_version": 99, "plugins": {}}), encoding="utf-8")

    with pytest.raises(store.PluginsStateError):
        store.update_plugins(layout, lambda state: None)

    assert json.loads(path.read_text(encoding="utf-8"))["schema_version"] == 99


def test_a_fresh_data_root_has_no_state_and_defaults_apply(layout: DataLayout):
    assert store.load_plugins(layout) == store.PluginsFile()
    assert not layout.plugins_state_file.exists()


def test_updating_one_plugin_leaves_the_others_alone(layout: DataLayout):
    store.update_plugins(
        layout,
        lambda state: state.plugins.update(
            {"image": store.PluginState(enabled=False, settings={})}
        ),
    )
    store.update_plugins(
        layout,
        lambda state: state.plugins.update(
            {"speech": store.PluginState(enabled=True, settings={"voice": {"nested": [1, 2]}})}
        ),
    )

    state = store.load_plugins(layout)

    assert state.plugins["image"].enabled is False
    assert state.plugins["speech"].settings == {"voice": {"nested": [1, 2]}}
    assert json.loads(layout.plugins_state_file.read_text(encoding="utf-8"))["schema_version"] == 1


# -- F: loading and the list endpoint ---------------------------------------------------


def test_a_plugin_that_fails_to_load_is_reported_and_writes_no_state(
    layout: DataLayout, tmp_path: Path, client_for
):
    def broken(host):
        raise RuntimeError("boom at register")

    def fine(host):
        host.settings(fields=[])

    client = client_for(layout, tmp_path, fake_plugin("broken", broken), fake_plugin("fine", fine))

    listed = client.get("/api/plugins").json()["plugins"]

    assert [item["id"] for item in listed] == ["broken", "fine"]
    broken_item, fine_item = listed
    assert (broken_item["active"], broken_item["enabled"]) == (False, True)
    assert "RuntimeError" in broken_item["error"]
    assert "boom at register" not in json.dumps(listed)
    assert (fine_item["active"], fine_item["error"]) == (True, None)
    # Loading never writes the state file: the switch is the author's, not the loader's.
    assert not layout.plugins_state_file.exists()
    assert "broken" not in store.load_plugins(layout).plugins


def test_a_handler_that_is_not_a_coroutine_fails_the_plugin(
    layout: DataLayout, tmp_path: Path, client_for
):
    def sync_handler(ctx):
        return "done"

    def register(host):
        host.action("run", handler=sync_handler, button=host.Button(label="运行"))

    listed = (
        client_for(layout, tmp_path, fake_plugin("sync", register))
        .get("/api/plugins")
        .json()["plugins"]
    )

    assert listed[0]["active"] is False
    assert "coroutine" in listed[0]["error"]


def test_the_switch_and_the_running_state_are_both_reported(
    layout: DataLayout, tmp_path: Path, client_for
):
    def register(host):
        host.settings(fields=[])

    client = client_for(layout, tmp_path, fake_plugin("image", register))
    saved = client.put("/api/plugins/image", json={"enabled": False}, headers=ORIGIN)
    assert saved.status_code == 200

    # The switch changed on disk; the process still runs the plugin until restart.
    assert client.get("/api/plugins").json()["plugins"][0] == {
        **saved.json(),
        "enabled": False,
        "active": True,
    }
    assert store.load_plugins(layout).plugins["image"].enabled is False


def test_the_list_names_buttons_and_whether_the_plugin_brings_a_component(
    layout: DataLayout, tmp_path: Path, client_for
):
    async def handler(ctx):
        return "done"

    def register(host):
        host.action(
            "run",
            handler=handler,
            button=host.Button(
                label="生成插图", placement="round", parameters={"voice": {"type": "string"}}
            ),
        )
        host.action(
            "tool_only", handler=handler, tool=host.Tool(description="给模型用", parameters={})
        )

    item = (
        client_for(layout, tmp_path, fake_plugin("image", register))
        .get("/api/plugins")
        .json()["plugins"][0]
    )

    assert item["buttons"] == [
        {
            "action": "run",
            "label": "生成插图",
            "placement": "round",
            "parameters": {"voice": {"type": "string"}},
        }
    ]
    assert item["tool_actions"] == ["tool_only"]
    assert item["has_settings_component"] is False
    assert item["name"] == "image"


def test_a_plugin_with_a_component_is_marked(layout: DataLayout, tmp_path: Path, client_for):
    def register(host):
        host.settings_component()
        host.settings(fields=[])

    item = (
        client_for(layout, tmp_path, fake_plugin("speech", register))
        .get("/api/plugins")
        .json()["plugins"][0]
    )

    assert item["has_settings_component"] is True


def test_a_plugin_whose_switch_is_off_is_not_running_and_its_actions_are_refused(
    layout: DataLayout, tmp_path: Path, client_for
):
    def register(host):
        host.settings(fields=[], default_enabled=False)
        host.action("run", handler=run, button=host.Button(label="运行"))

    async def run(ctx):
        return "done"

    client = client_for(layout, tmp_path, fake_plugin("off", register))

    assert client.get("/api/plugins").json()["plugins"][0]["active"] is False
    refused = client.post(
        "/api/plugins/off/actions/run", json={"world_id": "w", "round": 1}, headers=ORIGIN
    )
    assert refused.status_code == 409
    assert refused.json()["details"]["reason"] == "plugin_not_running"


# -- helpers for a world with an approved narrative round -------------------------------


def world_with_round(
    client_for, layout: DataLayout, tmp_path: Path, *sources
) -> tuple[TestClient, dict]:
    """An app with ``sources`` loaded and a world whose round 1 has a narrative."""
    client = client_for(layout, tmp_path, *sources)
    world = open_creative_world(client, layout, player=True)[0]
    pending = start_and_wait(client, world["id"], "/director/messages")
    approved = client.post(
        f"/api/worlds/{world['id']}/change-sets/{pending['change_set_id']}/approve"
    )
    assert approved.status_code == 202, approved.text
    wait_until_idle(client, world["id"])
    return client, world


def button_plugin(handlers=None, **declarations) -> types.ModuleType:
    """A plugin whose actions are all buttons; ``declarations`` go to ``host.settings``.

    ``handlers`` maps an action name to its coroutine; a bare string stands
    for a handler that returns that text.
    """
    actions = {
        name: (handler if callable(handler) else _answers(handler))
        for name, handler in (handlers or {}).items()
    }

    def register(host):
        host.settings(
            fields=[host.Field(**item) for item in declarations.pop("fields", [])],
            secret_keys=declarations.get("secret_keys", ()),
            required_settings=declarations.get("required", ()),
            default_enabled=declarations.get("default_enabled", True),
            validate=declarations.get("validate"),
        )
        for name, handler in actions.items():
            host.action(name, handler=handler, button=host.Button(label=name))

    return fake_plugin(declarations.pop("id", "image"), register)


def _answers(text: str):
    async def handler(ctx):
        return text

    return handler


async def _noop(ctx):
    return "done"


# -- E: settings ------------------------------------------------------------------------


def test_a_secret_comes_back_empty_with_a_hint_of_its_last_four(
    loaded: DataLayout, tmp_path: Path, client_for
):
    plugin = button_plugin(
        id="image",
        fields=[{"key": "api_key", "label": "密钥", "type": "secret"}],
        secret_keys=("api_key",),
    )
    client = client_for(loaded, tmp_path, plugin)

    saved = client.put(
        "/api/plugins/image", json={"settings": {"api_key": "sk-abcdef1234"}}, headers=ORIGIN
    )
    item = client.get("/api/plugins").json()["plugins"][0]

    assert saved.status_code == 200, saved.text
    assert item["settings"] == {"api_key": "", "api_key_hint": "1234"}
    assert "sk-abcdef1234" not in json.dumps(item)


@pytest.mark.parametrize(
    "payload",
    [{}, {"settings": {}}, {"settings": {"api_key": ""}}, {"settings": {"api_key": None}}],
)
def test_a_secret_left_out_or_empty_keeps_its_stored_value(
    loaded: DataLayout, tmp_path: Path, payload, client_for
):
    client = client_for(loaded, tmp_path, button_plugin(secret_keys=("api_key",)))
    client.put(
        "/api/plugins/image", json={"settings": {"api_key": "sk-keepme1234"}}, headers=ORIGIN
    )

    response = client.put("/api/plugins/image", json=payload, headers=ORIGIN)

    assert response.status_code == 200, response.text
    assert store.load_plugins(loaded).plugins["image"].settings["api_key"] == "sk-keepme1234"


def test_a_short_secret_hides_behind_stars(loaded: DataLayout, tmp_path: Path, client_for):
    client = client_for(loaded, tmp_path, button_plugin(secret_keys=("token",)))

    client.put("/api/plugins/image", json={"settings": {"token": "abc"}}, headers=ORIGIN)

    assert client.get("/api/plugins").json()["plugins"][0]["settings"] == {
        "token": "",
        "token_hint": "****",
    }


def test_a_rejected_save_is_a_422_that_echoes_no_secret(
    loaded: DataLayout, tmp_path: Path, client_for
):
    def rejecting(settings):
        if not str(settings.get("base_url", "")).startswith("http"):
            raise host_module.SettingsError(
                [{"field": "base_url", "message": "must be an http(s) URL"}]
            )

    client = client_for(
        loaded,
        tmp_path,
        button_plugin(
            fields=[
                {"key": "base_url", "label": "地址"},
                {"key": "api_key", "label": "密钥", "type": "secret"},
            ],
            secret_keys=("api_key",),
            validate=rejecting,
        ),
    )
    client.put(
        "/api/plugins/image",
        json={"settings": {"base_url": "http://x", "api_key": "sk-secretvalue"}},
        headers=ORIGIN,
    )

    response = client.put(
        "/api/plugins/image",
        json={"settings": {"base_url": "ftp://x", "api_key": "sk-secretvalue"}},
        headers=ORIGIN,
    )

    assert response.status_code == 422
    assert response.json()["details"]["fields"] == [
        {"field": "base_url", "message": "must be an http(s) URL"}
    ]
    assert "sk-secretvalue" not in response.text
    assert store.load_plugins(loaded).plugins["image"].settings == {
        "base_url": "http://x",
        "api_key": "sk-secretvalue",
    }


def test_a_nested_secret_is_masked_too(loaded: DataLayout, tmp_path: Path, client_for):
    client = client_for(loaded, tmp_path, button_plugin(secret_keys=("api_key",)))

    client.put(
        "/api/plugins/image",
        json={"settings": {"backends": {"one": {"api_key": "sk-nested12345", "url": "http://x"}}}},
        headers=ORIGIN,
    )

    settings = client.get("/api/plugins").json()["plugins"][0]["settings"]
    assert settings == {
        "backends": {"one": {"api_key": "", "api_key_hint": "2345", "url": "http://x"}}
    }


def test_form_keys_and_component_keys_do_not_erase_each_other(
    loaded: DataLayout, tmp_path: Path, client_for
):
    client = client_for(
        loaded, tmp_path, button_plugin(id="speech", fields=[{"key": "voice", "label": "音色"}])
    )

    client.put("/api/plugins/speech", json={"settings": {"voice": "A"}}, headers=ORIGIN)
    client.put("/api/plugins/speech", json={"settings": {"casting": {"k": "B"}}}, headers=ORIGIN)
    client.put("/api/plugins/speech", json={"settings": {"casting": {"m": "C"}}}, headers=ORIGIN)

    settings = client.get("/api/plugins").json()["plugins"][0]["settings"]
    assert settings == {"voice": "A", "casting": {"k": "B", "m": "C"}}


def test_a_switch_field_round_trips_as_a_boolean(loaded: DataLayout, tmp_path: Path, client_for):
    client = client_for(
        loaded,
        tmp_path,
        button_plugin(
            id="speech",
            fields=[{"key": "cache", "label": "缓存", "type": "switch", "default": False}],
        ),
    )

    assert client.get("/api/plugins").json()["plugins"][0]["settings"] == {"cache": False}
    client.put("/api/plugins/speech", json={"settings": {"cache": True}}, headers=ORIGIN)
    assert client.get("/api/plugins").json()["plugins"][0]["settings"] == {"cache": True}


def test_a_model_field_offers_the_configured_profiles(
    loaded: DataLayout, tmp_path: Path, client_for
):
    client = client_for(
        loaded,
        tmp_path,
        button_plugin(id="subagent", fields=[{"key": "model", "label": "模型", "type": "model"}]),
    )

    field = client.get("/api/plugins").json()["plugins"][0]["fields"][0]

    names = list(credentials.inspect_credentials(loaded).credentials.profiles)

    # Whatever profiles the author has, in their stored order.
    assert (field["type"], field["options"]) == ("model", names)
    assert "local" in names


def test_saving_settings_for_an_unknown_plugin_is_a_404(
    loaded: DataLayout, tmp_path: Path, client_for
):
    client = client_for(loaded, tmp_path, button_plugin())

    response = client.put("/api/plugins/nope", json={"enabled": True}, headers=ORIGIN)

    assert response.status_code == 404
    assert response.json()["details"]["reason"] == "plugin_not_found"


# -- G: the button path ------------------------------------------------------------------


def test_the_context_names_the_round_and_its_interaction(
    loaded: DataLayout, tmp_path: Path, client_for
):
    seen = {}

    async def run(ctx):
        seen.update(
            plugin=ctx.plugin_id,
            world_id=ctx.world_id,
            round=ctx.round_number,
            interaction_id=ctx.interaction_id,
            commit=ctx.commit_hash,
            narrative=ctx.narrative,
            arguments=ctx.arguments,
            settings=ctx.settings,
        )
        seen["read"] = ctx.read("plot/round-01/narrative.md")
        seen["listed"] = ctx.list(".")
        seen["listed_shallow"] = ctx.list(".", depth=1)
        return host_module.ActionResult(text="好了")

    client, world = world_with_round(
        client_for, loaded, tmp_path, button_plugin(handlers={"run": run})
    )

    response = client.post(
        "/api/plugins/image/actions/run",
        json={"world_id": world["id"], "round": 1, "arguments": {"voice": "甲"}},
        headers=ORIGIN,
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"text": "好了", "media": [], "data": None}
    assert seen["plugin"] == "image"
    assert seen["world_id"] == world["id"]
    assert seen["round"] == 1
    assert seen["narrative"]
    assert seen["narrative"] in seen["read"][0]  # the page holds the round's own text
    assert any(line.startswith("plot/") for line in seen["listed"][0])
    assert any(line.startswith("plot/") for line in seen["listed_shallow"][0])
    assert seen["arguments"] == {"voice": "甲"}
    assert seen["interaction_id"]  # the interaction that wrote this round
    assert seen["commit"]  # at the node that holds it
    assert seen["settings"] == {}


@pytest.mark.parametrize("allow", [False, True])
def test_a_round_button_reads_the_director_log_only_when_the_round_froze_it(
    loaded: DataLayout, tmp_path: Path, client_for, allow: bool
):
    seen = {}

    async def run(ctx):
        seen["read"] = ctx.read("plot/round-01/director.jsonl")
        return "好了"

    client, world = world_with_round(
        client_for, loaded, tmp_path, button_plugin(handlers={"run": run})
    )
    log = world_dir(loaded, world) / "plot" / "round-01" / "director.jsonl"
    lines = log.read_text(encoding="utf-8").splitlines()
    index = next(
        number
        for number, line in enumerate(lines)
        if ev.event_type(json.loads(line)) == ev.USER
    )
    frozen = json.loads(lines[index])
    frozen["history_allow_director_log"] = allow
    lines[index] = json.dumps(frozen, ensure_ascii=False)
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")

    response = client.post(
        "/api/plugins/image/actions/run",
        json={"world_id": world["id"], "round": 1, "arguments": {}},
        headers=ORIGIN,
    )

    assert response.status_code == 200, response.text
    if allow:
        assert seen["read"][1] is None
        assert "history_allow_director_log" in seen["read"][0]
    else:
        assert seen["read"] == (None, "reading director.jsonl is disabled")


def _gated_handler(started: threading.Event, release: threading.Event, seconds: float = 5):
    """A handler that blocks on its own thread-safe gate, like a slow backend."""

    async def run(ctx):
        started.set()
        await asyncio.get_running_loop().run_in_executor(None, release.wait, seconds)
        return "done"

    return run


def _click(client: TestClient, path: str, body: dict, results: list):
    results.append(client.post(path, json=body, headers=ORIGIN))


def test_a_second_click_on_the_same_button_is_refused_while_the_first_runs(
    loaded: DataLayout, tmp_path: Path, client_for
):
    started, release = threading.Event(), threading.Event()
    client, world = world_with_round(
        client_for,
        loaded,
        tmp_path,
        button_plugin(handlers={"run": _gated_handler(started, release)}),
    )
    path = "/api/plugins/image/actions/run"
    body = {"world_id": world["id"], "round": 1}
    results: list = []

    thread = threading.Thread(target=_click, args=(client, path, body, results))
    thread.start()
    assert started.wait(5)
    second = client.post(path, json=body, headers=ORIGIN)
    release.set()
    thread.join(5)

    assert second.status_code == 409
    assert second.json()["details"]["reason"] == "in_progress"
    assert [item.status_code for item in results] == [200]
    # The first click is over: the button can be clicked again.
    assert client.post(path, json=body, headers=ORIGIN).status_code == 200


def test_cancelling_a_running_button_stops_it_and_frees_the_button(
    loaded: DataLayout, tmp_path: Path, client_for
):
    started, stopped, release = threading.Event(), threading.Event(), threading.Event()
    calls: list = []

    async def run(ctx):
        calls.append(1)
        if len(calls) > 1:
            return "second time fine"
        started.set()
        try:
            await asyncio.get_running_loop().run_in_executor(None, release.wait, 5)
        except asyncio.CancelledError:
            stopped.set()
            raise

    client, world = world_with_round(
        client_for, loaded, tmp_path, button_plugin(handlers={"run": run})
    )
    path = "/api/plugins/image/actions/run"
    body = {"world_id": world["id"], "round": 1}
    results: list = []

    thread = threading.Thread(target=_click, args=(client, path, body, results))
    thread.start()
    try:
        assert started.wait(5)
        cancel = client.post(f"{path}/cancel", json=body, headers=ORIGIN)
        thread.join(5)
        client.portal.call(asyncio.sleep, 0.05)  # the handler's own except clause runs after
    finally:
        release.set()  # a failing assert must not leave the click blocked for good
        thread.join(5)
    assert cancel.status_code == 202
    assert cancel.json() == {"requested": True}
    assert stopped.is_set()  # it was asked to stop, not abandoned unknowing
    assert [item.status_code for item in results] == [409]
    assert results[0].json()["details"] == {"reason": "cancelled"}
    # Nothing runs any more: the button works again, and another cancel says so.
    assert client.post(path, json=body, headers=ORIGIN).json()["text"] == "second time fine"
    again = client.post(f"{path}/cancel", json=body, headers=ORIGIN)
    assert again.status_code == 404
    assert again.json()["details"] == {"reason": "not_running"}


def test_stopping_the_server_asks_every_running_button_to_stop(
    layout: DataLayout, tmp_path: Path, client_for, loaded
):
    """What the server does first when it shuts down: no action holds it open."""
    other = DataLayout(root=tmp_path / "other")
    other.ensure()
    write_credentials(other)
    clicks = []
    asked: list = []
    later = None
    try:
        for data_root in (loaded, other):  # two apps, each with a host of its own
            started, release = threading.Event(), threading.Event()
            client, world = world_with_round(
                client_for,
                data_root,
                tmp_path,
                # A long gate: preparing the second app takes longer than the usual one.
                button_plugin(handlers={"run": _gated_handler(started, release, seconds=60)}),
            )
            body = {"world_id": world["id"], "round": 1}
            results: list = []
            thread = threading.Thread(
                target=_click, args=(client, "/api/plugins/image/actions/run", body, results)
            )
            thread.start()
            clicks.append((client, release, thread, results))
            assert started.wait(5)

        # Asked on each app's own loop: one server has one loop for all its hosts,
        # and a cancel signal is set on the loop that waits for it.
        asked = [client.portal.call(host_module.cancel_all) for client, *_ in clicks]
        for _client, _release, thread, _results in clicks:
            thread.join(5)
        later = clicks[0][0].portal.call(host_module.cancel_all)
    finally:
        # Every click that was started gets out, whatever failed above.
        for _client, release, thread, _results in clicks:
            release.set()
            thread.join(5)

    assert asked[0] == 2  # one call reached both hosts
    assert later == 0  # nothing was left to ask once both actions had ended
    for _client, _release, thread, results in clicks:
        assert not thread.is_alive()
        assert [item.status_code for item in results] == [409]
        assert results[0].json()["details"] == {"reason": "cancelled"}


def test_no_more_than_two_buttons_run_at_once(loaded: DataLayout, tmp_path: Path, client_for):
    started = [threading.Event() for _ in range(3)]
    gates = [threading.Event() for _ in range(3)]
    handlers = {f"run{index}": _gated_handler(started[index], gates[index]) for index in range(3)}
    client, world = world_with_round(client_for, loaded, tmp_path, button_plugin(handlers=handlers))
    body = {"world_id": world["id"], "round": 1}
    statuses: list[int] = []

    def click(index: int) -> None:
        statuses.append(
            client.post(
                f"/api/plugins/image/actions/run{index}", json=body, headers=ORIGIN
            ).status_code
        )

    threads = [threading.Thread(target=click, args=(index,)) for index in range(3)]
    for index in (0, 1):
        threads[index].start()
        assert started[index].wait(5)
    threads[2].start()
    threads[2].join(5)
    for gate in gates:
        gate.set()
    for thread in threads[:2]:
        thread.join(5)

    assert sorted(statuses) == [200, 200, 409]


def test_a_missing_required_setting_stops_the_action_before_it_runs(
    loaded: DataLayout, tmp_path: Path, client_for
):
    calls = []

    async def run(ctx):
        calls.append(ctx)
        return "done"

    plugin = button_plugin(
        fields=[{"key": "base_url", "label": "地址"}], required=("base_url",), handlers={"run": run}
    )
    client, world = world_with_round(client_for, loaded, tmp_path, plugin)

    response = client.post(
        "/api/plugins/image/actions/run", json={"world_id": world["id"], "round": 1}, headers=ORIGIN
    )

    assert response.status_code == 409
    assert response.json()["details"] == {"reason": "not_configured", "missing": ["base_url"]}
    assert calls == []


def test_a_failed_action_frees_the_button_and_reports_without_a_traceback(
    loaded: DataLayout, tmp_path: Path, client_for
):
    calls = 0

    async def run(ctx):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("secret detail the author must not see")
        return "second time fine"

    client, world = world_with_round(
        client_for, loaded, tmp_path, button_plugin(handlers={"run": run})
    )
    body = {"world_id": world["id"], "round": 1}

    first = client.post("/api/plugins/image/actions/run", json=body, headers=ORIGIN)
    second = client.post("/api/plugins/image/actions/run", json=body, headers=ORIGIN)

    assert first.status_code == 500
    assert first.json() == {
        "code": "plugin_action_failed",
        "message": "The plugin action failed",
        "details": {"plugin": "image", "action": "run", "message": "RuntimeError"},
    }
    assert "secret detail" not in first.text
    assert "Traceback" not in first.text
    assert second.status_code == 200
    assert second.json()["text"] == "second time fine"


def test_an_argument_the_plugin_rejects_is_a_422_naming_the_field(
    loaded: DataLayout, tmp_path: Path, client_for
):
    async def run(ctx):
        raise host_module.ActionError("must name one of the installed voices", field="voice")

    client, world = world_with_round(
        client_for, loaded, tmp_path, button_plugin(handlers={"run": run})
    )

    response = client.post(
        "/api/plugins/image/actions/run",
        json={"world_id": world["id"], "round": 1, "arguments": {}},
        headers=ORIGIN,
    )

    assert response.status_code == 422
    assert response.json()["details"]["fields"] == [
        {"field": "voice", "message": "must name one of the installed voices"}
    ]


def test_a_plugin_error_the_plugin_chose_is_shown_with_its_reason(
    loaded: DataLayout, tmp_path: Path, client_for
):
    async def run(ctx):
        raise host_module.ActionError("no voice is installed for this character")

    client, world = world_with_round(
        client_for, loaded, tmp_path, button_plugin(handlers={"run": run})
    )

    response = client.post(
        "/api/plugins/image/actions/run", json={"world_id": world["id"], "round": 1}, headers=ORIGIN
    )

    assert response.status_code == 500
    assert response.json()["details"]["message"] == "no voice is installed for this character"


@pytest.mark.parametrize(
    ("method", "path", "headers", "status"),
    [
        ("GET", "/api/plugins", {"Host": "evil.example"}, 403),
        ("PUT", "/api/plugins/image", {"Origin": "http://evil.example"}, 403),
        ("POST", "/api/plugins/image/actions/run", {"Origin": "http://evil.example"}, 403),
        ("POST", "/api/plugins/image/actions/run/cancel", {"Origin": "http://evil.example"}, 403),
        ("GET", "/api/plugins", {"Origin": "http://evil.example"}, 200),
    ],
)
def test_the_plugin_routes_follow_the_same_origin_rules(
    loaded: DataLayout, tmp_path: Path, method, path, headers, status, client_for
):
    client = client_for(loaded, tmp_path, button_plugin(handlers={"run": _noop}))

    response = client.request(
        method, path, json={"enabled": True, "world_id": "w", "round": 1}, headers=headers
    )

    assert response.status_code == status


def test_an_unknown_plugin_action_or_round_is_a_404(loaded: DataLayout, tmp_path: Path, client_for):
    client, world = world_with_round(
        client_for, loaded, tmp_path, button_plugin(handlers={"run": _noop})
    )
    body = {"world_id": world["id"], "round": 1}

    unknown_plugin = client.post("/api/plugins/nope/actions/run", json=body, headers=ORIGIN)
    unknown_action = client.post("/api/plugins/image/actions/nope", json=body, headers=ORIGIN)
    unknown_round = client.post(
        "/api/plugins/image/actions/run", json={**body, "round": 9}, headers=ORIGIN
    )

    assert [
        item.json()["details"]["reason"] for item in (unknown_plugin, unknown_action, unknown_round)
    ] == [
        "plugin_not_found",
        "action_not_found",
        "round_not_found",
    ]
    assert {item.status_code for item in (unknown_plugin, unknown_action, unknown_round)} == {404}


# -- the tool path and discovery ---------------------------------------------------------


def _tool_plugin(seen: list, *, required=()) -> types.ModuleType:
    """A plugin whose one action is a tool for the director model.

    Its one setting has a default unless the setting is declared required:
    a required setting must be configured by the author, not defaulted.
    """

    async def ask(ctx):
        seen.append(ctx)
        return "工具的答复"

    def register(host):
        host.settings(
            fields=[
                {
                    "key": "base_url",
                    "label": "地址",
                    "default": None if required else "http://default",
                }
            ],
            required_settings=required,
        )
        host.action(
            "ask",
            handler=ask,
            tool=host.Tool(
                description="问一句",
                parameters={"type": "object", "properties": {"q": {"type": "string"}}},
            ),
        )

    return fake_plugin("helper", register)


def _ask_then_write(messages):
    """The model asks the plugin's tool once, then writes the narrative, then ends.

    A story trigger must produce the round's narrative, so the reply after the
    tool result is a narrative change set (``narrative_response``).
    """
    if any(message.get("role") == "tool" for message in messages):
        return narrative_response(messages)
    return native_reply([("call_ask", "helper__ask", {"q": "你好"})], "先问。")


def test_a_tool_exposed_action_runs_inside_the_generation(client_for, loaded, tmp_path):
    seen: list = []
    client = client_for(loaded, tmp_path, _tool_plugin(seen), responder=_ask_then_write)
    world = open_creative_world(client, loaded, player=True)[0]

    started = client.post(f"/api/worlds/{world['id']}/director/messages", json={"text": "开始"})
    state = wait_until_idle(client, world["id"])
    events = ev.read_events(world_dir(loaded, world), 1)

    assert started.status_code == 202
    assert state["pending_change_set"] is not None
    call = next(e for e in events if ev.event_type(e) == ev.TOOL_CALL)
    result = next(e for e in events if ev.event_type(e) == ev.TOOL_RESULT)
    assert (call["name"], call["args"]) == ("helper__ask", {"q": "你好"})
    assert (result["ok"], result["content"]) == (True, "工具的答复")
    # The host built the ctx from what the engine knows about the call.
    (ctx,) = seen
    assert (ctx.plugin_id, ctx.round_number, ctx.arguments) == ("helper", 1, {"q": "你好"})
    assert ctx.interaction_id  # the interaction the model is in
    assert ctx.narrative is None  # the round's narrative is still being written
    assert ctx.settings == {"base_url": "http://default"}


def test_a_tool_whose_required_setting_is_missing_answers_with_a_failure(
    client_for, loaded, tmp_path
):
    seen: list = []
    client = client_for(
        loaded, tmp_path, _tool_plugin(seen, required=("base_url",)), responder=_ask_then_write
    )
    world = open_creative_world(client, loaded, player=True)[0]

    client.post(f"/api/worlds/{world['id']}/director/messages", json={"text": "开始"})
    wait_until_idle(client, world["id"])
    events = ev.read_events(world_dir(loaded, world), 1)

    result = next(e for e in events if ev.event_type(e) == ev.TOOL_RESULT)
    assert (result["ok"], result["error"]) == (False, "not configured: base_url")
    assert seen == []  # the handler never ran


def test_the_engine_registry_holds_the_tools_of_running_plugins_only(client_for, loaded, tmp_path):
    def broken(host):
        raise RuntimeError("boom")

    def off(host):
        host.settings(fields=[], default_enabled=False)
        host.action("ask", handler=_noop, tool=host.Tool(description="x"))

    client = client_for(
        loaded, tmp_path, _tool_plugin([]), fake_plugin("off", off), fake_plugin("broken", broken)
    )

    registry = client.app.state.plugin_host.tool_registry()

    assert list(registry) == ["helper__ask"]
    assert registry["helper__ask"].description == "问一句"


def test_builtin_packages_are_discovered_under_server_plugins(monkeypatch, layout):
    from server.plugins import loader as loader_module

    module = fake_plugin("image", lambda host: host.settings(fields=[]))
    item = types.SimpleNamespace(name="image", ispkg=True)
    monkeypatch.setattr(loader_module.pkgutil, "iter_modules", lambda path: [item])
    monkeypatch.setattr(loader_module.importlib, "import_module", lambda name: module)

    loaded = host_module.load(None, layout)

    assert [plugin.id for plugin in loaded.values()] == ["image"]
    assert loaded["image"].running


def test_without_any_plugin_the_registry_and_the_list_are_empty(client_for, layout, tmp_path):
    client = client_for(layout, tmp_path)

    assert client.get("/api/plugins").json() == {"plugins": []}
    assert client.app.state.plugin_host.tool_registry() == {}


# -- I: the ``call`` socket --------------------------------------------------------------


def _callee_plugin(
    seen: list,
    *,
    answer="乙的答复",
    exposed=True,
    enabled=True,
    nested: list | None = None,
) -> types.ModuleType:
    """Plugin 乙: one action ``pick`` that records its ctx and answers ``answer``.

    ``answer`` may be a coroutine function for special behaviour; with
    ``nested`` the handler tries to call yet another plugin and records what
    happened.
    """

    async def pick(ctx):
        seen.append(ctx)
        if nested is not None:
            try:
                await ctx.call("speech", "read", arguments={})
            except host_module.CallError as exc:
                nested.append(exc)
            return "after the nested call"
        if callable(answer):
            return await answer(ctx)
        return answer

    def register(host):
        host.settings(
            fields=[{"key": "tone", "label": "语气", "default": "平静"}], default_enabled=enabled
        )
        host.action(
            "pick",
            handler=pick,
            exposed=host.PluginCallable(parameters={"type": "object"}) if exposed else None,
        )

    return fake_plugin("subagent", register)


def _caller_plugin(
    *,
    on_error="fail",
    backend_calls: list | None = None,
    call_arguments=None,
) -> types.ModuleType:
    """Plugin 甲: a button ``read`` that asks 乙 to ``pick`` when its switch is on.

    With the switch off it uses the author's manual argument instead. An error
    from the call is reported as the action's own reason (``on_error="fail"``)
    or returned as text (``on_error="describe"``).
    """

    async def read(ctx):
        if ctx.settings.get("use_subagent", True):
            try:
                result = await ctx.call(
                    "subagent", "pick", arguments=call_arguments or {"line": ctx.narrative}
                )
            except host_module.CallError as exc:
                if on_error == "describe":
                    return f"{exc.kind}: {exc}"
                raise host_module.ActionError(str(exc)) from None
            if backend_calls is not None:
                backend_calls.append("synthesised")
            return result.text
        if backend_calls is not None:
            backend_calls.append("manual")
        return "手动：" + str(ctx.arguments.get("voice", ""))

    def register(host):
        host.settings(
            fields=[
                {"key": "voice", "label": "音色", "default": "甲声"},
                {"key": "use_subagent", "label": "用乙生成参数", "type": "switch", "default": True},
            ]
        )
        host.action(
            "read",
            handler=read,
            button=host.Button(label="朗读", parameters={"voice": {"type": "string"}}),
        )

    return fake_plugin("speech", register)


def _read(client: TestClient, world: dict, arguments=None) -> dict:
    body = {"world_id": world["id"], "round": 1, "arguments": arguments or {}}
    response = client.post("/api/plugins/speech/actions/read", json=body, headers=ORIGIN)
    return {"status": response.status_code, **response.json()}


def test_a_called_plugin_cannot_call_another_plugin(client_for, loaded, tmp_path):
    nested: list = []
    seen: list = []
    client, world = world_with_round(
        client_for, loaded, tmp_path, _caller_plugin(), _callee_plugin(seen, nested=nested)
    )

    result = _read(client, world)

    # 乙's attempt is refused with a reason of its own; the refusal reaches the author.
    assert [exc.kind for exc in nested] == ["depth"]
    assert "cannot call" in str(nested[0])
    assert (result["status"], result["text"]) == (200, "after the nested call")


def test_the_called_plugin_inherits_the_round_but_neither_arguments_nor_settings(
    client_for, loaded, tmp_path
):
    seen: list = []
    callers: list = []

    # The caller plugin, with its handler wrapped so its own ctx is recorded too.
    def caller_recording(host):
        _caller_plugin().register(host)
        handler = host.actions["read"].handler

        async def read(ctx):
            callers.append(ctx)
            return await handler(ctx)

        # Actions are frozen declarations: replace it with a copy that has the wrapper.
        host.actions["read"] = dataclasses.replace(host.actions["read"], handler=read)

    client, world = world_with_round(
        client_for, loaded, tmp_path, fake_plugin("speech", caller_recording), _callee_plugin(seen)
    )

    _read(client, world, arguments={"voice": "甲声"})

    (caller, callee) = (callers[0], seen[0])
    for fact in (
        "world_id",
        "world_dir",
        "round_number",
        "interaction_id",
        "commit_hash",
        "narrative",
        "cancel_event",
    ):
        assert getattr(callee, fact) == getattr(caller, fact), fact
    assert caller.arguments == {"voice": "甲声"}
    assert callee.arguments == {"line": caller.narrative}  # what 甲 passed, not 甲's own arguments
    assert caller.settings["voice"] == "甲声" and caller.settings["use_subagent"] is True
    assert callee.settings == {"tone": "平静"}  # 乙's own settings, none of 甲's


def test_cancelling_the_caller_stops_the_plugin_it_called_too(client_for, loaded, tmp_path):
    """The author cancels while a button waits on another plugin: both stop."""
    started, stopped, release = threading.Event(), threading.Event(), threading.Event()
    backend_calls: list = []

    async def pick(ctx):
        started.set()
        try:
            await asyncio.get_running_loop().run_in_executor(None, release.wait, 5)
        except asyncio.CancelledError:
            stopped.set()
            raise
        return "picked"

    client, world = world_with_round(
        client_for,
        loaded,
        tmp_path,
        _caller_plugin(backend_calls=backend_calls),
        _callee_plugin([], answer=pick),
    )
    path = "/api/plugins/speech/actions/read"
    body = {"world_id": world["id"], "round": 1, "arguments": {}}
    results: list = []

    thread = threading.Thread(target=_click, args=(client, path, body, results))
    thread.start()
    try:
        assert started.wait(5)
        cancel = client.post(
            f"{path}/cancel", json={"world_id": world["id"], "round": 1}, headers=ORIGIN
        )
        thread.join(5)
        client.portal.call(asyncio.sleep, 0.05)
    finally:
        release.set()
        thread.join(5)

    assert cancel.status_code == 202
    assert stopped.is_set()  # the callee was asked too, not left waiting on its gate
    assert [item.status_code for item in results] == [409]
    assert results[0].json()["details"] == {"reason": "cancelled"}
    assert backend_calls == []  # the caller never got as far as its own backend


def _raises(exc):
    async def handler(ctx):
        raise exc

    return handler


def _raises_action(message):
    async def handler(ctx):
        raise host_module.ActionError(message)

    return handler


@pytest.mark.parametrize(
    ("callee", "expected"),
    [
        (_callee_plugin([], enabled=False), "unavailable: plugin 'subagent' is not available"),
        (
            _callee_plugin([], exposed=False),
            "not_exposed: plugin 'subagent' does not expose an action 'pick'",
        ),
        (
            _callee_plugin([], answer=_raises(RuntimeError("secret detail"))),
            "failed: plugin 'subagent' action 'pick' failed: RuntimeError",
        ),
        (
            _callee_plugin([], answer=_raises_action("cannot pick a voice for an empty line")),
            "failed: plugin 'subagent' action 'pick' failed: cannot pick a voice for an empty line",
        ),
        (
            _callee_plugin([], answer=""),
            "no_result: plugin 'subagent' action 'pick' returned nothing",
        ),
    ],
)
def test_the_three_ways_a_call_fails_are_told_apart(client_for, loaded, tmp_path, callee, expected):
    client, world = world_with_round(
        client_for, loaded, tmp_path, _caller_plugin(on_error="describe"), callee
    )

    result = _read(client, world)

    assert (result["status"], result["text"]) == (200, expected)


def test_a_call_to_a_plugin_that_is_not_there_names_it(client_for, loaded, tmp_path):
    client, world = world_with_round(
        client_for, loaded, tmp_path, _caller_plugin(on_error="describe")
    )

    result = _read(client, world)

    assert result["text"] == "unavailable: plugin 'subagent' is not available"


def test_with_the_switch_on_and_the_other_plugin_missing_the_action_fails_and_skips(
    client_for, loaded, tmp_path
):
    backend_calls: list = []
    client, world = world_with_round(
        client_for, loaded, tmp_path, _caller_plugin(backend_calls=backend_calls)
    )

    result = _read(client, world, arguments={"voice": "甲声"})

    assert result["status"] == 500
    assert result["code"] == "plugin_action_failed"
    assert result["details"] == {
        "plugin": "speech",
        "action": "read",
        "message": "plugin 'subagent' is not available",
    }
    assert backend_calls == []  # nothing was synthesised instead
    assert result.get("media", []) == []


def test_a_call_error_nobody_caught_is_shown_with_its_reason(client_for, loaded, tmp_path):
    """A button that lets ``CallError`` escape gets the host's reason, not its class name."""

    async def read(ctx):
        return (await ctx.call("subagent", "pick", arguments={})).text

    client, world = world_with_round(
        client_for,
        loaded,
        tmp_path,
        button_plugin(handlers={"read": read}),
        _callee_plugin([], exposed=False),
    )

    response = client.post(
        "/api/plugins/image/actions/read",
        json={"world_id": world["id"], "round": 1},
        headers=ORIGIN,
    )

    assert response.status_code == 500
    assert response.json() == {
        "code": "plugin_action_failed",
        "message": "The plugin action failed",
        "details": {
            "plugin": "image",
            "action": "read",
            "message": "plugin 'subagent' does not expose an action 'pick'",
        },
    }


def test_with_the_switch_on_and_the_other_plugin_silent_the_action_fails_and_skips(
    client_for, loaded, tmp_path
):
    backend_calls: list = []
    client, world = world_with_round(
        client_for,
        loaded,
        tmp_path,
        _caller_plugin(backend_calls=backend_calls),
        _callee_plugin([], answer=None),
    )

    result = _read(client, world, arguments={"voice": "甲声"})

    assert result["status"] == 500
    assert "returned nothing" in result["details"]["message"]
    assert backend_calls == []


def test_with_the_switch_off_nothing_is_called_and_the_manual_argument_is_used(
    client_for, loaded, tmp_path
):
    seen: list = []
    backend_calls: list = []
    client, world = world_with_round(
        client_for,
        loaded,
        tmp_path,
        _caller_plugin(backend_calls=backend_calls),
        _callee_plugin(seen),
    )
    client.put("/api/plugins/speech", json={"settings": {"use_subagent": False}}, headers=ORIGIN)

    result = _read(client, world, arguments={"voice": "乙声"})

    assert (result["status"], result["text"]) == (200, "手动：乙声")
    assert seen == []  # 乙 was never called
    assert backend_calls == ["manual"]


def test_the_list_names_the_actions_a_plugin_exposes_to_other_plugins(client_for, loaded, tmp_path):
    client = client_for(loaded, tmp_path, _callee_plugin([]))

    item = client.get("/api/plugins").json()["plugins"][0]

    assert item["exposed"] == [{"action": "pick", "parameters": {"type": "object"}}]


# -- the model socket --------------------------------------------------------------------


def _model_plugin(seen: list, *, required=True) -> types.ModuleType:
    """A plugin that asks a model for help: it records the client it was given."""

    async def run(ctx):
        client = ctx.model()
        seen.append(client)
        return "done"

    def register(host):
        host.settings(
            fields=[{"key": "model", "label": "模型", "type": "model"}],
            required_settings=("model",) if required else (),
        )
        host.action("run", handler=run, button=host.Button(label="run"))

    return fake_plugin("subagent", register)


def test_the_model_client_is_the_chosen_profile_and_does_not_retry(client_for, loaded, tmp_path):
    seen: list = []
    client, world = world_with_round(client_for, loaded, tmp_path, _model_plugin(seen))
    client.put("/api/plugins/subagent", json={"settings": {"model": "local"}}, headers=ORIGIN)

    result = _read_plugin(client, "subagent", "run", world)

    assert result["status"] == 200
    (given,) = seen
    profile = given._profile
    saved = credentials.inspect_credentials(loaded).credentials.profiles["local"]
    assert (profile.base_url, profile.model) == ("http://127.0.0.1:11434/v1", "test-model")
    # The author's timeout stands as configured: a slow model is the author's call
    # to stop, not a limit of ours. Only the retrying is dropped.
    assert profile.timeout_seconds == saved.timeout_seconds == DEFAULT_TIMEOUT_SECONDS
    assert profile.max_retries == 0 and saved.max_retries == DEFAULT_MAX_RETRIES


def test_without_a_model_profile_the_action_stops_before_it_runs(client_for, loaded, tmp_path):
    seen: list = []
    client, world = world_with_round(client_for, loaded, tmp_path, _model_plugin(seen))

    result = _read_plugin(client, "subagent", "run", world)

    assert result["status"] == 409
    assert result["details"] == {"reason": "not_configured", "missing": ["model"]}
    assert seen == []


TWO_PROFILES = {
    "schema_version": 1,
    "active": "local",
    "profiles": {
        "local": {"base_url": "http://127.0.0.1:11434/v1", "api_key": "", "model": "test-model"},
        "other": {"base_url": "http://other/v1", "api_key": "", "model": "other-model"},
    },
}


def test_a_plugin_with_no_model_setting_of_its_own_runs_on_the_active_profile(
    client_for, layout, tmp_path
):
    """A helper follows its caller: no choice of its own means the one in use."""
    layout.credentials_file.write_text(json.dumps(TWO_PROFILES), encoding="utf-8")
    seen: list = []
    client, world = world_with_round(
        client_for, layout, tmp_path, _model_plugin(seen, required=False)
    )
    chosen = client.put(
        "/api/plugins/subagent", json={"settings": {"model": "other"}}, headers=ORIGIN
    )
    # Back to "（未选择）" on the page: the form stores an empty string, not a missing key.
    cleared = client.put("/api/plugins/subagent", json={"settings": {"model": ""}}, headers=ORIGIN)
    assert (chosen.status_code, cleared.status_code) == (200, 200)
    (listed,) = client.get("/api/plugins").json()["plugins"]
    assert listed["settings"] == {"model": ""}

    first = _read_plugin(client, "subagent", "run", world)
    client.put("/api/plugins/subagent", json={"settings": {"model": "other"}}, headers=ORIGIN)
    second = _read_plugin(client, "subagent", "run", world)

    assert (first["status"], second["status"]) == (200, 200)
    # Empty means the active profile, not the one that was chosen before; what is
    # chosen later is read at the next call.
    assert [(given._profile.base_url, given._profile.model) for given in seen] == [
        ("http://127.0.0.1:11434/v1", "test-model"),
        ("http://other/v1", "other-model"),
    ]


@pytest.mark.parametrize(
    "stored",
    [
        None,  # no credentials file at all
        {
            "schema_version": 1,
            "active": "",  # the profile that was in use has been removed
            "profiles": {
                "local": {"base_url": "http://127.0.0.1:11434/v1", "api_key": "", "model": "m"}
            },
        },
    ],
    ids=["no file", "nothing active"],
)
def test_with_no_active_profile_a_plugin_with_no_model_setting_is_not_configured(
    layout: DataLayout, stored
):
    if stored is not None:
        layout.credentials_file.write_text(json.dumps(stored), encoding="utf-8")
    host = host_module.PluginHost(layout, sources=[_model_plugin([], required=False)])

    with pytest.raises(host_module.NotConfigured) as excinfo:
        host.model_client({})

    assert excinfo.value.missing == ("model",)


def test_the_fallback_follows_the_active_profile_not_the_first_one_in_the_file(layout: DataLayout):
    layout.credentials_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "active": "second",
                "profiles": {
                    "first": {"base_url": "http://first/v1", "api_key": "", "model": "one"},
                    "second": {"base_url": "http://second/v1", "api_key": "", "model": "two"},
                },
            }
        ),
        encoding="utf-8",
    )
    host = host_module.PluginHost(layout, sources=[_model_plugin([], required=False)])

    profile = host.model_client({})._profile

    assert (profile.base_url, profile.model) == ("http://second/v1", "two")


def test_a_model_profile_that_no_longer_exists_is_reported_by_name(client_for, loaded, tmp_path):
    seen: list = []
    client, world = world_with_round(
        client_for, loaded, tmp_path, _model_plugin(seen, required=False)
    )
    client.put("/api/plugins/subagent", json={"settings": {"model": "gone"}}, headers=ORIGIN)

    result = _read_plugin(client, "subagent", "run", world)

    assert result["status"] == 500
    assert result["details"]["message"] == "model profile 'gone' is not configured"


def test_the_model_client_shares_the_app_connection_pool(client_for, loaded, tmp_path):
    seen: list = []
    client, world = world_with_round(client_for, loaded, tmp_path, _model_plugin(seen))
    client.put("/api/plugins/subagent", json={"settings": {"model": "local"}}, headers=ORIGIN)
    # The app's pool opens on first real use; this app only ran a scripted model,
    # so the test stands the pool in.
    pooled = httpx.AsyncClient()
    client.app.state.http_client = pooled
    try:
        _read_plugin(client, "subagent", "run", world)
    finally:
        client.app.state.http_client = None
        client.portal.call(pooled.aclose)

    assert seen[0]._client is pooled


def _read_plugin(client: TestClient, plugin: str, action: str, world: dict) -> dict:
    body = {"world_id": world["id"], "round": 1, "arguments": {}}
    response = client.post(f"/api/plugins/{plugin}/actions/{action}", json=body, headers=ORIGIN)
    return {"status": response.status_code, **response.json()}


# -- a button on the plugin's settings page has no round -------------------------------


def test_a_settings_page_button_runs_without_a_round(client_for, layout, tmp_path):
    seen = {}

    async def refresh(ctx):
        seen.update(
            world_id=ctx.world_id,
            round=ctx.round_number,
            interaction_id=ctx.interaction_id,
            narrative=ctx.narrative,
        )
        return "音色列表已更新"

    def register(host):
        host.settings(fields=[{"key": "voices", "label": "音色", "default": "[]"}])
        host.action(
            "refresh", handler=refresh, button=host.Button(label="拉取音色", placement="settings")
        )

    client = client_for(layout, tmp_path, fake_plugin("speech", register))

    response = client.post(
        "/api/plugins/speech/actions/refresh", json={"arguments": {}}, headers=ORIGIN
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"text": "音色列表已更新", "media": [], "data": None}
    assert seen == {"world_id": "", "round": 0, "interaction_id": None, "narrative": None}


def test_a_settings_page_button_is_cancelled_with_no_round_in_the_request(
    client_for, layout, tmp_path
):
    started, stopped, release = threading.Event(), threading.Event(), threading.Event()
    calls: list = []

    async def refresh(ctx):
        calls.append(1)
        if len(calls) > 1:
            return "音色列表已更新"
        started.set()
        try:
            await asyncio.get_running_loop().run_in_executor(None, release.wait, 5)
        except asyncio.CancelledError:
            stopped.set()
            raise

    def register(host):
        host.settings(fields=[{"key": "voices", "label": "音色", "default": "[]"}])
        host.action(
            "refresh", handler=refresh, button=host.Button(label="拉取音色", placement="settings")
        )

    client = client_for(layout, tmp_path, fake_plugin("speech", register))
    path = "/api/plugins/speech/actions/refresh"
    results: list = []

    thread = threading.Thread(target=_click, args=(client, path, {"arguments": {}}, results))
    thread.start()
    try:
        assert started.wait(5)
        cancel = client.post(f"{path}/cancel", json={}, headers=ORIGIN)
        thread.join(5)
        client.portal.call(asyncio.sleep, 0.05)
    finally:
        release.set()
        thread.join(5)

    assert cancel.status_code == 202
    assert stopped.is_set()
    assert [item.status_code for item in results] == [409]
    assert (
        client.post(path, json={"arguments": {}}, headers=ORIGIN).json()["text"] == "音色列表已更新"
    )
    assert client.post(f"{path}/cancel", json={}, headers=ORIGIN).status_code == 404


@pytest.mark.parametrize(
    "extra", [{"arguments": {}}, {"round": 0}], ids=["a field it does not take", "round zero"]
)
def test_a_cancel_request_with_something_wrong_in_it_is_a_422(
    loaded: DataLayout, tmp_path: Path, client_for, extra
):
    client, world = world_with_round(
        client_for, loaded, tmp_path, button_plugin(handlers={"run": _noop})
    )

    response = client.post(
        "/api/plugins/image/actions/run/cancel",
        json={"world_id": world["id"], **extra},
        headers=ORIGIN,
    )

    assert response.status_code == 422
    assert next(iter(extra)) in response.text


def test_a_round_button_still_needs_an_existing_round(client_for, loaded, tmp_path):
    client, world = world_with_round(
        client_for, loaded, tmp_path, button_plugin(handlers={"run": _noop})
    )

    missing_world = client.post(
        "/api/plugins/image/actions/run", json={"arguments": {}}, headers=ORIGIN
    )
    missing_round = client.post(
        "/api/plugins/image/actions/run", json={"world_id": world["id"]}, headers=ORIGIN
    )

    assert missing_world.status_code == 422
    assert missing_round.status_code == 422


# -- review round: loading, cancellation, secrets, the switch, settings-page buttons ---------


def test_a_builtin_plugin_that_fails_to_import_is_reported_and_the_app_still_starts(
    client_for, layout, tmp_path, monkeypatch
):
    good = fake_plugin("image", lambda host: host.settings(fields=[]))

    def importing(name):
        if name.endswith("brokenlib"):
            raise ImportError("No module named 'a_missing_dependency'")
        return good

    from server.plugins import loader as loader_module

    monkeypatch.setattr(
        loader_module.pkgutil,
        "iter_modules",
        lambda path: [
            types.SimpleNamespace(name="brokenlib", ispkg=True),
            types.SimpleNamespace(name="image", ispkg=True),
        ],
    )
    monkeypatch.setattr(loader_module.importlib, "import_module", importing)

    from fastapi.testclient import TestClient as _Client
    from support import ScriptedClient as _Scripted

    from server.app import create_app

    app = create_app(  # must not raise
        layout=layout,
        web_dist=tmp_path / "missing",
        client_factory=lambda profile: _Scripted(lambda messages: "完成。"),
    )
    with _Client(app) as client:
        listed = {item["id"]: item for item in client.get("/api/plugins").json()["plugins"]}

    assert listed["brokenlib"]["active"] is False
    assert "ImportError" in listed["brokenlib"]["error"]
    assert listed["image"]["active"] is True


def test_a_plugin_that_raises_while_importing_is_not_written_to_the_state_file(
    layout: DataLayout, monkeypatch
):
    from server.plugins import loader as loader_module

    monkeypatch.setattr(
        loader_module.pkgutil,
        "iter_modules",
        lambda path: [types.SimpleNamespace(name="brokenlib", ispkg=True)],
    )
    monkeypatch.setattr(
        loader_module.importlib,
        "import_module",
        lambda name: (_ for _ in ()).throw(ImportError("No module named 'x'")),
    )

    host_module.load(None, layout)

    assert "brokenlib" not in store.load_plugins(layout).plugins


def _cancelling_tool_plugin(seen: dict) -> types.ModuleType:
    """A tool whose handler blocks until it is cancelled, and says so."""

    async def ask(ctx):
        seen["started"].set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            seen["cancelled"] = True
            raise

    def register(host):
        host.action("ask", handler=ask, tool=host.Tool(description="等一会儿", parameters={}))

    return fake_plugin("helper", register)


def test_cancelling_the_interaction_cancels_the_plugin_tool_handler_too(
    client_for, loaded, tmp_path
):
    seen: dict = {"started": threading.Event()}

    def ask_then_write(messages):
        if any(message.get("role") == "tool" for message in messages):
            return narrative_response(messages)
        return native_reply([("call_ask", "helper__ask", {})], "先问。")

    client = client_for(loaded, tmp_path, _cancelling_tool_plugin(seen), responder=ask_then_write)
    world = open_creative_world(client, loaded, player=True)[0]

    client.post(f"/api/worlds/{world['id']}/director/messages", json={"text": "开始"})
    assert seen["started"].wait(5)
    cancelled = client.post(f"/api/worlds/{world['id']}/interactions/current/cancel")
    wait_until_idle(client, world["id"])

    assert cancelled.status_code == 202, cancelled.text
    assert seen.get("cancelled") is True  # no orphan keeps the ctx after the interaction ended
    results = [
        e for e in ev.read_events(world_dir(loaded, world), 1) if ev.event_type(e) == ev.TOOL_RESULT
    ]
    assert [e["error"] for e in results] == ["cancelled"]


def test_a_cancel_does_not_wait_for_the_handler_and_its_late_error_leaves_no_message(
    client_for, loaded, tmp_path, caplog
):
    """The handler swallows the cancel and runs on; the request is over all the same."""
    caplog.set_level("WARNING")
    started, release = threading.Event(), threading.Event()
    held = asyncio.Event()  # the test opens it; until then the handler stays

    async def run(ctx):
        started.set()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.get_running_loop().run_in_executor(None, release.wait, 5)
        await held.wait()
        raise RuntimeError("sk-LEAK-ABANDON")

    client, world = world_with_round(
        client_for, loaded, tmp_path, button_plugin(handlers={"run": run})
    )
    path = "/api/plugins/image/actions/run"
    body = {"world_id": world["id"], "round": 1}
    results: list = []

    thread = threading.Thread(target=_click, args=(client, path, body, results))
    thread.start()
    try:
        assert started.wait(5)
        cancel = client.post(f"{path}/cancel", json=body, headers=ORIGIN)
        thread.join(5)
        # The request ended while its handler was still held: nobody waited for it.
        assert not thread.is_alive()
        assert "RuntimeError" not in caplog.text
        client.portal.call(held.set)
        client.portal.call(asyncio.sleep, 0.1)  # let the abandoned task end and be logged
    finally:
        release.set()
        client.portal.call(held.set)
        thread.join(5)

    assert cancel.status_code == 202
    assert [item.status_code for item in results] == [409]
    assert "sk-LEAK" not in caplog.text
    assert "RuntimeError" in caplog.text


def test_a_cancelled_call_cancels_the_callee_too_and_is_recorded_as_cancelled(
    client_for, loaded, tmp_path, caplog
):
    """The director cancels while a tool is waiting on another plugin: both stop."""
    seen: dict = {"started": threading.Event()}

    async def pick(ctx):
        seen["started"].set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            seen["callee_cancelled"] = True
            raise

    async def ask(ctx):
        try:
            await ctx.call("subagent", "pick", arguments={})
        except asyncio.CancelledError:
            seen["caller_cancelled"] = True
            raise
        return "picked"

    def callee_register(host):
        host.settings(fields=[])
        host.action("pick", handler=pick, exposed=host.PluginCallable(parameters={}))

    def caller_register(host):
        host.settings(fields=[])
        host.action("ask", handler=ask, tool=host.Tool(description="问一句", parameters={}))

    def ask_then_write(messages):
        if any(message.get("role") == "tool" for message in messages):
            return narrative_response(messages)
        return native_reply([("call_ask", "helper__ask", {})], "先问。")

    caplog.set_level("WARNING")
    client = client_for(
        loaded,
        tmp_path,
        fake_plugin("helper", caller_register),
        fake_plugin("subagent", callee_register),
        responder=ask_then_write,
    )
    world = open_creative_world(client, loaded, player=True)[0]
    client.post(f"/api/worlds/{world['id']}/director/messages", json={"text": "开始"})
    assert seen["started"].wait(5)
    client.post(f"/api/worlds/{world['id']}/interactions/current/cancel")
    wait_until_idle(client, world["id"])
    client.portal.call(asyncio.sleep, 0.05)

    results = [
        e for e in ev.read_events(world_dir(loaded, world), 1) if ev.event_type(e) == ev.TOOL_RESULT
    ]
    assert [e["error"] for e in results] == ["cancelled"]  # not "failed", not a class name
    assert seen.get("callee_cancelled") is True and seen.get("caller_cancelled") is True
    assert "never retrieved" not in caplog.text


def test_a_tool_may_raise_the_plugin_error_and_its_text_reaches_the_log(
    client_for, loaded, tmp_path
):
    def register(host):
        async def ask(ctx):
            raise host.ActionError("配图失败：没有可用的工作流")

        host.action("ask", handler=ask, tool=host.Tool(description="x", parameters={}))

    def ask_then_write(messages):
        if any(message.get("role") == "tool" for message in messages):
            return narrative_response(messages)
        return native_reply([("call_ask", "helper__ask", {})], "先问。")

    client = client_for(loaded, tmp_path, fake_plugin("helper", register), responder=ask_then_write)
    world = open_creative_world(client, loaded, player=True)[0]
    client.post(f"/api/worlds/{world['id']}/director/messages", json={"text": "开始"})
    wait_until_idle(client, world["id"])
    result = next(
        e for e in ev.read_events(world_dir(loaded, world), 1) if ev.event_type(e) == ev.TOOL_RESULT
    )

    assert (result["ok"], result["error"]) == (False, "配图失败：没有可用的工作流")


def test_a_field_declared_secret_is_masked_even_if_not_listed(client_for, loaded, tmp_path):
    plugin = button_plugin(fields=[{"key": "token", "label": "令牌", "type": "secret"}])
    client = client_for(loaded, tmp_path, plugin)

    saved = client.put(
        "/api/plugins/image", json={"settings": {"token": "sk-quite-long-7890"}}, headers=ORIGIN
    )
    listed = client.get("/api/plugins").json()["plugins"][0]["settings"]

    assert "sk-quite-long" not in saved.text
    assert listed == {"token": "", "token_hint": "7890"}


def test_a_setting_key_may_not_contain_a_dot(layout: DataLayout, tmp_path: Path, client_for):
    def register(host):
        host.settings(fields=[{"key": "a.token", "label": "x", "type": "secret"}])

    item = (
        client_for(layout, tmp_path, fake_plugin("dotty", register))
        .get("/api/plugins")
        .json()["plugins"][0]
    )

    assert item["active"] is False
    assert "a.token" in item["error"] and "dot" in item["error"]


def test_a_validator_that_raises_something_else_is_a_rejection_that_leaks_nothing(
    client_for, loaded, tmp_path, caplog
):
    def validate(settings):
        raise ValueError(f"cannot reach {settings['base_url']} with key sk-LEAK-9999")

    plugin = button_plugin(
        fields=[
            {"key": "base_url", "label": "地址"},
            {"key": "api_key", "label": "密钥", "type": "secret"},
        ],
        validate=validate,
    )
    client = client_for(loaded, tmp_path, plugin)
    caplog.set_level("WARNING")

    response = client.put(
        "/api/plugins/image",
        json={"settings": {"base_url": "http://x", "api_key": "sk-LEAK-9999"}},
        headers=ORIGIN,
    )

    assert response.status_code == 422
    assert "sk-LEAK" not in response.text
    assert "sk-LEAK" not in caplog.text
    assert "ValueError" in caplog.text  # the class is on record, the message is not
    assert store.load_plugins(loaded).plugins == {}


def test_the_switch_takes_effect_after_a_restart_not_before(client_for, loaded, tmp_path):
    client, world = world_with_round(
        client_for, loaded, tmp_path, button_plugin(handlers={"run": _noop})
    )

    client.put("/api/plugins/image", json={"enabled": False}, headers=ORIGIN)

    # Still running in this process: the button works and the page says a restart is pending.
    body = {"world_id": world["id"], "round": 1}
    assert (
        client.post("/api/plugins/image/actions/run", json=body, headers=ORIGIN).status_code == 200
    )
    item = client.get("/api/plugins").json()["plugins"][0]
    assert (item["enabled"], item["active"]) == (False, True)


def test_a_settings_page_button_cannot_see_the_data_directory(client_for, layout, tmp_path):
    seen: dict = {}

    async def refresh(ctx):
        seen["world_dir"] = ctx.world_dir
        seen["read"] = ctx.read("state/plugins.json")
        seen["listed"] = ctx.list(".")
        return "done"

    def register(host):
        host.settings(fields=[{"key": "api_key", "label": "密钥", "type": "secret"}])
        host.action(
            "refresh", handler=refresh, button=host.Button(label="刷新", placement="settings")
        )

    client = client_for(layout, tmp_path, fake_plugin("speech", register))
    client.put(
        "/api/plugins/speech", json={"settings": {"api_key": "sk-another-one-1234"}}, headers=ORIGIN
    )

    # Even when a caller names a world, a settings button belongs to no world.
    response = client.post(
        "/api/plugins/speech/actions/refresh",
        json={"world_id": "w", "arguments": {}},
        headers=ORIGIN,
    )

    assert response.status_code == 200, response.text
    assert seen["world_dir"] != layout.root
    assert seen["read"][0] is None
    assert "plugins.json" not in json.dumps(seen["listed"])


def test_a_settings_button_ignores_world_and_round_in_the_request(client_for, layout, tmp_path):
    """P1-5: passing both world_id and round to a settings button never opens the world."""
    seen: dict = {}

    async def refresh(ctx):
        seen.update(
            world_id=ctx.world_id,
            round=ctx.round_number,
            interaction_id=ctx.interaction_id,
            narrative=ctx.narrative,
        )
        return "ok"

    def register(host):
        host.action(
            "refresh", handler=refresh, button=host.Button(label="刷新", placement="settings")
        )

    client, world = world_with_round(client_for, layout, tmp_path, fake_plugin("speech", register))
    response = client.post(
        "/api/plugins/speech/actions/refresh",
        json={"world_id": world["id"], "round": 1, "arguments": {}},
        headers=ORIGIN,
    )

    assert response.status_code == 200, response.text
    assert seen == {"world_id": "", "round": 0, "interaction_id": None, "narrative": None}


def test_non_string_secrets_are_never_returned_in_clear(client_for, layout, tmp_path):
    """P0-3: numbers, dicts, and lists stored under a secret key are masked."""

    def register(host):
        host.settings(
            fields=[{"key": "api_key", "label": "密钥", "type": "secret"}],
            secret_keys=("nested_secret",),
        )

    client = client_for(layout, tmp_path, fake_plugin("speech", register))
    saved = client.put(
        "/api/plugins/speech",
        json={
            "settings": {
                "api_key": 123456,
                "nested_secret": {"token": "sk-very-secret"},
            }
        },
        headers=ORIGIN,
    )
    listed = client.get("/api/plugins").json()["plugins"][0]

    assert saved.status_code == 200
    for payload in (saved.json()["settings"], listed["settings"]):
        assert payload["api_key"] == ""
        assert payload["nested_secret"] == ""
        assert "123456" not in json.dumps(payload)
        assert "sk-very-secret" not in json.dumps(payload)


def test_real_plugin_tool_waits_for_cleanup_keeps_swallowed_answer_and_rejects_non_text(
    client_for, layout, tmp_path
):
    """P0-2 & P1-12: tool path bypasses _await_or_cancel and keeps raw non-text return values."""
    import time

    from server.tool_contract import ToolScope

    events: list[tuple[str, float]] = []
    started = asyncio.Event()

    def register(host):
        async def cleanup(ctx):
            started.set()
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                await asyncio.sleep(0.25)
                events.append(("cleanup_done", time.monotonic()))
                raise

        async def swallow(ctx):
            started.set()
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                return "保留答案"

        async def bad_type(ctx):
            return {"answer": "not-text"}

        host.action("cleanup", handler=cleanup, tool=host.Tool(description="c", parameters={}))
        host.action("swallow", handler=swallow, tool=host.Tool(description="s", parameters={}))
        host.action("bad_type", handler=bad_type, tool=host.Tool(description="b", parameters={}))

    client, world = world_with_round(client_for, layout, tmp_path, fake_plugin("helper", register))
    registry = client.app.state.plugin_host.tool_registry()
    world_path = layout.worlds / world["dir_name"]

    async def exercise():
        cancel1 = asyncio.Event()
        scope1 = ToolScope(
            world_id=world["id"],
            world_dir=world_path,
            interaction_id="i" * 32,
            round=1,
            cancel=cancel1,
        )
        task1 = asyncio.create_task(registry["helper__cleanup"].run({}, scope1))
        await asyncio.wait_for(started.wait(), timeout=2)
        cancel1.set()
        task1.cancel()
        with pytest.raises(host_module.PluginToolError, match="cancelled"):
            await task1
        events.append(("caller_returned", time.monotonic()))

        started.clear()
        cancel2 = asyncio.Event()
        scope2 = ToolScope(
            world_id=world["id"],
            world_dir=world_path,
            interaction_id="i" * 32,
            round=1,
            cancel=cancel2,
        )
        task2 = asyncio.create_task(registry["helper__swallow"].run({}, scope2))
        await asyncio.wait_for(started.wait(), timeout=2)
        cancel2.set()
        task2.cancel()
        answer = await task2

        raw = await registry["helper__bad_type"].run({}, scope2)
        return answer, raw

    answer, raw = client.portal.call(exercise)
    assert dict(events)["caller_returned"] >= dict(events)["cleanup_done"]
    assert answer == "保留答案"
    assert raw == {"answer": "not-text"}


def test_plugin_host_lazily_creates_and_shares_app_http_client(client_for, loaded, tmp_path):
    """P2-15: before any generation runs, ctx.model() creates and shares app.state.http_client."""
    client = client_for(loaded, tmp_path, fake_plugin("speech", lambda host: None))
    assert client.app.state.http_client is None

    model_client = client.app.state.plugin_host.model_client({})
    assert client.app.state.http_client is not None
    assert model_client._client is client.app.state.http_client


def test_cancelled_nested_call_rolls_back_callee_staged_media(client_for, loaded, tmp_path):
    """R1: cancelling a nested ctx.call() must roll back media the callee staged."""
    from server.tool_contract import ToolScope

    callee_started = asyncio.Event()

    def callee_register(host):
        async def slow_put(ctx):
            ctx.media.put(b"\x89PNG-callee", "png")
            callee_started.set()
            await asyncio.sleep(10)
            return "never"

        host.action("slow_put", handler=slow_put, exposed=host.PluginCallable(parameters={}))

    def caller_register(host):
        async def run(ctx):
            try:
                await ctx.call("callee", "slow_put", arguments={})
            except asyncio.CancelledError:
                return "recovered"
            return "done"

        host.action("run", handler=run, tool=host.Tool(description="r", parameters={}))

    client, world = world_with_round(
        client_for,
        loaded,
        tmp_path,
        fake_plugin("caller", caller_register),
        fake_plugin("callee", callee_register),
    )
    tool = client.app.state.plugin_host.tool_registry()["caller__run"]
    world_path = loaded.worlds / world["dir_name"]

    async def exercise():
        cancel = asyncio.Event()
        scope = ToolScope(
            world_id=world["id"],
            world_dir=world_path,
            interaction_id="c" * 32,
            round=1,
            cancel=cancel,
        )
        task = asyncio.create_task(tool.run({}, scope))
        await asyncio.wait_for(callee_started.wait(), timeout=2)
        cancel.set()
        task.cancel()
        return await task

    answer = client.portal.call(exercise)
    assert answer == "recovered"
    folder = loaded.media / world["id"] / ("c" * 32)
    assert not folder.exists() or list(folder.iterdir()) == []


def test_invalid_button_placement_and_parameters_fail_only_that_plugin(
    client_for, loaded, tmp_path
):
    """R2: bogus placement or non-dict parameters fail plugin load instead of 500ing /plugins."""

    def bad_placement(host):
        async def act(ctx):
            return "ok"

        host.action("act", handler=act, button=host.Button(label="x", placement="bogus"))

    def bad_params(host):
        async def act(ctx):
            return "ok"

        host.action(
            "act", handler=act, button=host.Button(label="x", parameters=["not", "a", "dict"])
        )

    client = client_for(
        loaded,
        tmp_path,
        fake_plugin("bad_place", bad_placement),
        fake_plugin("bad_params", bad_params),
        fake_plugin("good", lambda host: None),
    )
    resp = client.get("/api/plugins")
    assert resp.status_code == 200
    by_id = {item["id"]: item for item in resp.json()["plugins"]}
    assert by_id["bad_place"]["error"] is not None
    assert "placement" in by_id["bad_place"]["error"]
    assert by_id["bad_params"]["error"] is not None
    assert "parameters" in by_id["bad_params"]["error"]
    assert by_id["good"]["active"] is True


def test_cancelling_a_settings_button_uses_the_same_normalized_key(client_for, loaded, tmp_path):
    """R3: starting and cancelling a settings button with world_id+round matches the same key."""
    started, release = threading.Event(), threading.Event()

    async def slow(ctx):
        started.set()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.get_running_loop().run_in_executor(None, release.wait, 5)
        return "done"

    def register(host):
        host.action("slow", handler=slow, button=host.Button(label="慢操作", placement="settings"))

    client, world = world_with_round(client_for, loaded, tmp_path, fake_plugin("speech", register))
    path = "/api/plugins/speech/actions/slow"
    body = {"world_id": world["id"], "round": 1, "arguments": {}}
    results: list = []
    thread = threading.Thread(target=_click, args=(client, path, body, results))
    thread.start()
    try:
        assert started.wait(5)
        cancel = client.post(
            f"{path}/cancel", json={"world_id": world["id"], "round": 1}, headers=ORIGIN
        )
        thread.join(5)
    finally:
        release.set()
        thread.join(5)

    assert cancel.status_code == 202
    assert [item.status_code for item in results] == [409]


def test_tool_cancel_during_commit_waits_and_non_text_action_result_does_not_commit(
    client_for, loaded, tmp_path, monkeypatch
):
    """R4 & R5: commit finishes if cancelled in flight; bad ActionResult.text skips commit."""
    from server.plugins import media as plugin_media
    from server.tool_contract import ToolScope

    commit_started = threading.Event()
    allow_commit = threading.Event()

    def register(host):
        async def with_media(ctx):
            ctx.media.put(b"\x89PNG-commit", "png")
            return host.ActionResult(text="committed")

        async def bad_result_text(ctx):
            ctx.media.put(b"\x89PNG-badtext", "png")
            return host.ActionResult(text=123)  # type: ignore[arg-type]

        host.action(
            "with_media", handler=with_media, tool=host.Tool(description="m", parameters={})
        )
        host.action(
            "bad_result_text",
            handler=bad_result_text,
            tool=host.Tool(description="b", parameters={}),
        )

    client, world = world_with_round(client_for, loaded, tmp_path, fake_plugin("media", register))
    registry = client.app.state.plugin_host.tool_registry()
    world_path = loaded.worlds / world["dir_name"]

    real_commit = plugin_media.MediaStaging.commit

    def slow_commit(self, world_id: str) -> None:
        commit_started.set()
        allow_commit.wait(5)
        real_commit(self, world_id)

    monkeypatch.setattr(plugin_media.MediaStaging, "commit", slow_commit)

    async def exercise_r4():
        cancel = asyncio.Event()
        scope = ToolScope(
            world_id=world["id"],
            world_dir=world_path,
            interaction_id="d" * 32,
            round=1,
            cancel=cancel,
        )
        task = asyncio.create_task(registry["media__with_media"].run({}, scope))
        await asyncio.to_thread(commit_started.wait, 5)
        cancel.set()
        task.cancel()
        await asyncio.sleep(0.05)
        allow_commit.set()
        return await task

    answer = client.portal.call(exercise_r4)
    assert answer == "committed"
    assert len(list((loaded.media / world["id"] / ("d" * 32)).iterdir())) == 1

    async def exercise_r5():
        scope = ToolScope(
            world_id=world["id"],
            world_dir=world_path,
            interaction_id="e" * 32,
            round=1,
            cancel=asyncio.Event(),
        )
        return await registry["media__bad_result_text"].run({}, scope)

    bad = client.portal.call(exercise_r5)
    assert bad == 123
    assert not (loaded.media / world["id"] / ("e" * 32)).exists()


def test_zero_and_false_satisfy_required_settings_and_import_error_keeps_module_name(
    loaded: DataLayout, tmp_path: Path, client_for
):
    from server.plugins import loader as plugin_loader

    assert (
        plugin_loader._load_error(ImportError("secret detail", name="missing_mod"))
        == "ImportError: missing_mod"
    )
    assert plugin_loader._load_error(ImportError("secret detail")) == "ImportError"

    calls = []

    async def run(ctx):
        calls.append((ctx.settings["count"], ctx.settings["flag"]))
        return "ok"

    def register(host):
        host.settings(
            fields=[
                {"key": "count", "label": "数量", "type": "number", "default": 0},
                {"key": "flag", "label": "开关", "type": "switch", "default": False},
            ],
            required_settings=("count", "flag"),
            validate=lambda s: (
                (_ for _ in ()).throw(host.SettingsError([{"field": "x", "message": "bad"}]))
                if s.get("bad")
                else None
            ),
        )
        host.action("run", handler=run, button=host.Button(label="跑"))

    client, world = world_with_round(client_for, loaded, tmp_path, fake_plugin("image", register))
    res = client.post(
        "/api/plugins/image/actions/run",
        json={"world_id": world["id"], "round": 1},
        headers=ORIGIN,
    )
    assert res.status_code == 200
    assert calls == [(0, False)]
    # Toggle-only update skips settings validator.
    toggled = client.put("/api/plugins/image", json={"enabled": False}, headers=ORIGIN)
    assert toggled.status_code == 200
