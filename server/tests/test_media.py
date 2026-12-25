"""The media library: files a plugin produced, kept outside the world (PS-D8).

The storage and path rules are unit-tested here; running an action that
produces media, and what the story endpoint shows, are covered at the end of
the file through the app.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from support import (
    commit_file,
    narrative_response,
    native_reply,
    open_creative_world,
    open_world,
    start_and_wait,
    wait_until_idle,
    world_dir,
)
from test_plugins_host import ORIGIN, _click, button_plugin, fake_plugin, world_with_round

from server.plugins import host as host_module
from server.runtime import media
from server.runtime.dirs import DataLayout

WORLD = "a" * 32
INTERACTION = "b" * 32


@pytest.fixture
def layout(tmp_path: Path) -> DataLayout:
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    return layout


def _place(layout: DataLayout, relative: str, content: bytes = b"x") -> Path:
    target = layout.media / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    return target


def test_the_media_root_is_a_data_directory_outside_any_world(layout: DataLayout):
    assert layout.media == layout.root / "media"


@pytest.mark.parametrize(
    "filename",
    [
        "image-abc.png",
        "speech-0123456789abcdef.mp3",
    ],
)
def test_a_whitelisted_file_resolves_inside_its_interaction_directory(layout: DataLayout, filename):
    _place(layout, f"{WORLD}/{INTERACTION}/{filename}")

    resolved = media.resolve(layout, WORLD, INTERACTION, filename)

    assert resolved == layout.media / WORLD / INTERACTION / filename
    assert resolved is not None and resolved.is_file()


@pytest.mark.parametrize(
    "filename",
    [
        "secret.png",  # not placed in this interaction directory (see below)
        "../secret.png",
        "..\\secret.png",
        "/etc/passwd",
        "C:/windows/win.ini",
        ".hidden.png",
        "sub/../../secret.png",
        "page.html",
        "logo.svg",
        "page.htm",
        "notes.txt",
        "no-extension",
    ],
)
def test_anything_outside_or_off_the_whitelist_does_not_resolve(layout: DataLayout, filename):
    _place(layout, f"{WORLD}/secret.png", b"secret")
    _place(layout, f"{WORLD}/{INTERACTION}/.hidden.png")
    _place(layout, f"{WORLD}/{INTERACTION}/page.html")
    _place(layout, f"{WORLD}/{INTERACTION}/logo.svg")
    _place(layout, f"{WORLD}/{INTERACTION}/page.htm")
    _place(layout, f"{WORLD}/{INTERACTION}/notes.txt")

    assert media.resolve(layout, WORLD, INTERACTION, filename) is None


@pytest.mark.parametrize(
    "bad",
    [
        ("", INTERACTION, "a.png"),
        (WORLD, "..", "a.png"),
        ("../x", INTERACTION, "a.png"),
        (WORLD, INTERACTION + "/..", "a.png"),
    ],
)
def test_a_world_or_interaction_id_that_is_not_a_plain_id_does_not_resolve(layout: DataLayout, bad):
    assert media.resolve(layout, *bad) is None


def test_the_type_comes_from_the_whitelist_by_extension():
    assert media.content_type("a.png") == "image/png"
    assert media.content_type("a.MP3") == "audio/mpeg"
    assert media.content_type("a.svg") is None
    assert media.content_type("a.html") is None


def test_the_directory_is_the_index_and_only_whitelisted_files_are_listed(layout: DataLayout):
    folder = layout.media / WORLD / INTERACTION
    img = f"image-{media.fingerprint(b'a')}.png"
    aud = f"speech-{media.fingerprint(b'b')}.mp3"
    media.store(layout, WORLD, media.MediaRef("image", INTERACTION, img), b"a")
    media.store(layout, WORLD, media.MediaRef("speech", INTERACTION, aud), b"b")
    (folder / "notes.txt").write_bytes(b"c")
    (folder / ".hidden.png").write_bytes(b"d")
    (folder / "page.html").write_bytes(b"e")
    (folder / "stray.wav").write_bytes(b"f")
    (folder / "old-1.png").write_bytes(b"g")

    listed = media.list_media(layout, WORLD, INTERACTION)

    assert [(item.plugin, item.filename, item.content_type) for item in listed] == [
        ("image", img, "image/png"),
        ("speech", aud, "audio/mpeg"),
    ]
    assert media.list_media(layout, WORLD, "c" * 32) == []


def test_one_listing_of_the_world_directory_names_the_interactions_that_have_media(
    layout: DataLayout,
):
    media.store(layout, WORLD, media.MediaRef("image", INTERACTION, "image-1.png"), b"a")
    (layout.media / WORLD / "empty").mkdir(parents=True)
    (layout.media / WORLD / "only-notes").mkdir(parents=True)
    (layout.media / WORLD / "only-notes" / "x.txt").write_bytes(b"t")

    assert media.interactions_with_media(layout, WORLD) == {INTERACTION, "empty", "only-notes"}
    assert media.interactions_with_media(layout, "d" * 32) == set()


def test_a_file_is_named_by_plugin_and_content_and_stored_whole(layout: DataLayout):
    data = b"\x89PNG" + bytes(64)
    fingerprint = media.fingerprint(data)
    reference = media.reference("image", INTERACTION, fingerprint, "png")

    assert reference.filename == f"image-{fingerprint}.png"
    media.store(layout, WORLD, reference, data)
    assert media.find_existing(layout, WORLD, INTERACTION, "image", fingerprint, "png") == reference
    assert media.find_existing(layout, WORLD, INTERACTION, "image", "0" * 16, "png") is None
    assert (layout.media / WORLD / INTERACTION / reference.filename).read_bytes() == data


def _media_plugin(calls: list, *, fail: bool = False, plugin_id: str = "image") -> types.ModuleType:
    """A plugin that "renders" an image: it asks the library first, then a backend."""

    async def make(ctx):
        data = b"\x89PNG" + str(ctx.arguments.get("seed", "one")).encode()
        mark = media.fingerprint(data)
        if ctx.media.reuse(mark, "png") is None:
            calls.append("backend")
            ctx.media.put(data, "png", fingerprint=mark)
        if fail:
            raise RuntimeError("failed after the work was done")
        return "done"

    def register(host):
        host.action(
            "make",
            handler=make,
            button=host.Button(label="生成", parameters={"seed": {"type": "string"}}),
        )

    return fake_plugin(plugin_id, register)


def _make(client: TestClient, world: dict, *, plugin="image", seed="one") -> dict:
    body = {"world_id": world["id"], "round": 1, "arguments": {"seed": seed}}
    response = client.post(f"/api/plugins/{plugin}/actions/make", json=body, headers=ORIGIN)
    return {"status": response.status_code, **response.json()}


def _story(client: TestClient, world: dict) -> dict:
    response = client.get(f"/api/worlds/{world['id']}/story")
    assert response.status_code == 200, response.text
    return response.json()


def _narrative_item(story: dict, number: int) -> dict:
    round_ = next(item for item in story["rounds"] if item["number"] == number)
    return next(item for item in round_["flow"] if item["part"] == "narrative")


def _one_narrative_per_interaction(messages):
    """Each interaction writes its narrative once, then ends.

    After an approval the loop resumes with the change-set feedback in the
    messages; the reply then is plain text, so the next round is a new interaction.
    """
    if any("<change_set" in str(message.get("content", "")) for message in messages):
        return "完成。"
    return narrative_response(messages)


def _advance_round(client: TestClient, world: dict) -> None:
    pending = start_and_wait(client, world["id"], "/director/messages")
    approved = client.post(
        f"/api/worlds/{world['id']}/change-sets/{pending['change_set_id']}/approve"
    )
    assert approved.status_code == 202, approved.text
    wait_until_idle(client, world["id"])


def test_an_action_produces_media_that_the_story_shows_under_its_round(
    client_for, loaded, tmp_path
):
    calls: list = []
    client, world = world_with_round(client_for, loaded, tmp_path, _media_plugin(calls))

    made = _make(client, world)

    item = _narrative_item(_story(client, world), 1)
    assert made["status"] == 200
    mark = media.fingerprint(b"\x89PNGone")
    expected = {
        "url": f"/api/media/{world['id']}/{item['interaction_id']}/image-{mark}.png",
        "type": "image/png",
        "plugin": "image",
    }
    assert made["media"] == [expected]
    assert item["media"] == [expected]


def test_served_media_has_its_whitelisted_type_and_immutable_caching(client_for, loaded, tmp_path):
    client, world = world_with_round(client_for, loaded, tmp_path, _media_plugin([]))
    (ref,) = _make(client, world)["media"]

    response = client.get(ref["url"])

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "private, max-age=31536000, immutable"
    assert response.content.startswith(b"\x89PNG")


def test_the_same_output_is_made_once_and_listed_once(client_for, loaded, tmp_path):
    calls: list = []
    client, world = world_with_round(client_for, loaded, tmp_path, _media_plugin(calls))

    first = _make(client, world)
    second = _make(client, world)

    assert calls == ["backend"]  # the second run found the file and asked no backend
    assert first["media"] == second["media"]
    assert [item["url"] for item in _narrative_item(_story(client, world), 1)["media"]] == [
        first["media"][0]["url"]
    ]


def test_a_failed_action_leaves_no_media_and_no_staging_behind(client_for, loaded, tmp_path):
    calls: list = []
    client, world = world_with_round(client_for, loaded, tmp_path, _media_plugin(calls, fail=True))

    made = _make(client, world)

    assert made["status"] == 500
    assert made.get("media", []) == []
    item = _narrative_item(_story(client, world), 1)
    assert item["media"] == []
    assert not (loaded.media / world["id"]).exists() or not any(
        (loaded.media / world["id"] / item["interaction_id"]).iterdir()
    )
    assert not [entry for entry in loaded.tmp.iterdir() if entry.name.startswith("media-")]


def test_media_is_never_read_from_outside_its_interaction_directory(client_for, loaded, tmp_path):
    client, world = world_with_round(client_for, loaded, tmp_path, _media_plugin([]))
    (ref,) = _make(client, world)["media"]
    interaction = ref["url"].split("/")[4]
    (loaded.media / world["id"] / "secret.png").write_bytes(b"secret")

    for name in ("../secret.png", "%2e%2e/secret.png", "..%2Fsecret.png", "..\\secret.png"):
        response = client.get(f"/api/media/{world['id']}/{interaction}/{name}")
        assert response.status_code == 404, name
        assert b"secret" not in response.content
    wrong_interaction = client.get(
        f"/api/media/{world['id']}/{'0' * 32}/{ref['url'].rsplit('/', 1)[1]}"
    )
    assert wrong_interaction.status_code == 404


def test_web_pages_and_svgs_are_never_served_as_media(client_for, loaded, tmp_path):
    client, world = world_with_round(client_for, loaded, tmp_path, _media_plugin([]))
    (ref,) = _make(client, world)["media"]
    folder = loaded.media / world["id"] / ref["url"].split("/")[4]
    for name in ("page.html", "logo.svg", "page.htm"):
        (folder / name).write_text("<script>alert(1)</script>", encoding="utf-8")
        response = client.get(f"/api/media/{world['id']}/{folder.name}/{name}")
        assert response.status_code == 404, name


def test_media_requests_follow_the_same_origin_rules(client_for, loaded, tmp_path):
    client, world = world_with_round(client_for, loaded, tmp_path, _media_plugin([]))
    (ref,) = _make(client, world)["media"]

    foreign_host = client.get(ref["url"], headers={"Host": "evil.example"})
    foreign_origin = client.get(ref["url"], headers={"Origin": "http://evil.example"})
    delete_foreign_origin = client.request(
        "DELETE", ref["url"], headers={"Origin": "http://evil.example"}
    )
    delete_without_origin = client.request("DELETE", ref["url"])

    assert foreign_host.status_code == 403
    assert foreign_origin.status_code == 200  # reads do not check Origin
    assert delete_foreign_origin.status_code == 403
    # Deleting media is deferred: there is no endpoint, so the method is not allowed.
    assert delete_without_origin.status_code == 405


def test_media_follows_the_narrative_through_rollback_and_line_switch(client_for, loaded, tmp_path):
    calls: list = []
    client = client_for(
        loaded, tmp_path, _media_plugin(calls), responder=_one_narrative_per_interaction
    )
    world = open_creative_world(client, loaded, player=True)[0]
    _advance_round(client, world)
    _advance_round(client, world)
    _make(client, world, seed="round-one")  # media under round 1
    body = {"world_id": world["id"], "round": 2, "arguments": {"seed": "round-two"}}
    made = client.post("/api/plugins/image/actions/make", json=body, headers=ORIGIN)
    assert made.status_code == 200
    story = _story(client, world)
    assert [len(_narrative_item(story, n)["media"]) for n in (1, 2)] == [1, 1]
    node_of_round_one = _narrative_item(story, 1)["node"]

    rolled = client.post(
        f"/api/worlds/{world['id']}/history/rollback", json={"node_sha": node_of_round_one}
    )

    assert rolled.status_code == 200, rolled.text
    story = _story(client, world)
    assert [item["number"] for item in story["rounds"]] == [1]
    assert len(_narrative_item(story, 1)["media"]) == 1  # round 1 keeps its own


def test_media_on_another_line_shows_only_for_that_line_s_interactions(
    client_for, loaded, tmp_path
):
    client = client_for(
        loaded, tmp_path, _media_plugin([]), responder=_one_narrative_per_interaction
    )
    world = open_creative_world(client, loaded, player=True)[0]
    _advance_round(client, world)
    _advance_round(client, world)
    _make(client, world, seed="round-one")
    body = {"world_id": world["id"], "round": 2, "arguments": {"seed": "round-two"}}
    assert (
        client.post("/api/plugins/image/actions/make", json=body, headers=ORIGIN).status_code == 200
    )
    node_of_round_one = _narrative_item(_story(client, world), 1)["node"]

    branched = client.post(
        f"/api/worlds/{world['id']}/history/branch",
        json={"node_sha": node_of_round_one, "name": "alt"},
    )
    switched = client.post(f"/api/worlds/{world['id']}/history/switch", json={"line": "alt"})

    assert branched.status_code == 200, branched.text
    assert switched.status_code == 200, switched.text
    story = _story(client, world)
    assert [item["number"] for item in story["rounds"]] == [1]
    assert len(_narrative_item(story, 1)["media"]) == 1


def test_a_hand_written_narrative_has_no_interaction_and_shows_no_media(
    client_for, loaded, tmp_path
):
    client = client_for(loaded, tmp_path, _media_plugin([]))
    world = open_world(client, loaded)
    commit_file(
        world_dir(loaded, world), "plot/round-01/narrative.md", "手写的正文\n", "round-01: hand"
    )

    item = _narrative_item(_story(client, world), 1)

    assert (item["interaction_id"], item["media"]) == (None, [])


def test_media_a_called_plugin_produces_hangs_on_the_same_round(client_for, loaded, tmp_path):
    def callee_register(host):
        async def render(ctx):
            ctx.media.put(b"\x89PNG-called", "png")
            return "rendered"

        host.settings(fields=[])
        host.action("render", handler=render, exposed=host.PluginCallable(parameters={}))

    def caller_register(host):
        async def make(ctx):
            result = await ctx.call("image", "render", arguments={})
            return result.text

        host.action("make", handler=make, button=host.Button(label="make"))

    client, world = world_with_round(
        client_for,
        loaded,
        tmp_path,
        fake_plugin("speech", caller_register),
        fake_plugin("image", callee_register),
    )

    made = _make(client, world, plugin="speech")

    (ref,) = made["media"]
    assert ref["plugin"] == "image"
    assert _narrative_item(_story(client, world), 1)["media"] == [ref]


def test_media_a_tool_exposed_action_makes_during_generation_hangs_on_the_round_being_written(
    client_for, loaded, tmp_path
):
    """A tool the director calls may produce media too; it lands under the round it was writing."""

    def register(host):
        async def illustrate(ctx):
            ctx.media.put(b"\x89PNG-tool", "png")
            return "插图已就绪"

        host.action(
            "illustrate",
            handler=illustrate,
            tool=host.Tool(description="配一张图", parameters={"type": "object", "properties": {}}),
        )

    def ask_then_write(messages):
        if any(message.get("role") == "tool" for message in messages):
            return narrative_response(messages)
        return native_reply([("call_ill", "image__illustrate", {})], "先配图。")

    client = client_for(loaded, tmp_path, fake_plugin("image", register), responder=ask_then_write)
    world = open_creative_world(client, loaded, player=True)[0]

    pending = start_and_wait(client, world["id"], "/director/messages")
    client.post(f"/api/worlds/{world['id']}/change-sets/{pending['change_set_id']}/approve")
    wait_until_idle(client, world["id"])

    item = _narrative_item(_story(client, world), 1)
    assert item["interaction_id"] == pending["interaction_id"]
    assert [(m["plugin"], m["type"]) for m in item["media"]] == [("image", "image/png")]


# -- review round: storage failure propagation, robust listing, cache across interactions -------


def test_a_storage_failure_after_the_first_file_propagates_and_cleans_tmp(
    client_for, loaded, tmp_path, monkeypatch
):
    calls: list = []

    async def make(ctx):
        for seed in ("one", "two"):
            data = f"\x89PNG{seed}".encode()
            if ctx.media.reuse(media.fingerprint(data), "png") is None:
                calls.append(seed)
                ctx.media.put(data, "png")
        return "done"

    client, world = world_with_round(
        client_for, loaded, tmp_path, button_plugin(handlers={"make": make})
    )
    real_store = media.store
    stored: list = []

    def flaky(layout, world_id, ref, data):
        stored.append(ref.filename)
        if len(stored) == 2:
            raise OSError("disk full")
        return real_store(layout, world_id, ref, data)

    monkeypatch.setattr(media, "store", flaky)

    made = _make(client, world)

    assert made["status"] == 500
    assert calls == ["one", "two"]
    assert not [entry for entry in loaded.tmp.iterdir() if entry.name.startswith("media-")]


def test_listing_tolerates_a_media_directory_that_vanishes(layout: DataLayout, monkeypatch):
    media.store(layout, WORLD, media.MediaRef("image", INTERACTION, "image-1.png"), b"x")

    def gone(self):
        raise FileNotFoundError("gone")

    monkeypatch.setattr(Path, "iterdir", gone)

    assert media.list_media(layout, WORLD, INTERACTION) == []
    assert media.interactions_with_media(layout, WORLD) == set()


def test_a_media_address_escapes_the_file_name():
    from server.api.narrative import media_url

    assert media_url("w", "i", "x#y.png") == "/api/media/w/i/x%23y.png"
    assert media_url("w", "i", "plain-1.png") == "/api/media/w/i/plain-1.png"


def test_an_abandoned_handler_cannot_stage_media_after_the_call_ended(client_for, loaded, tmp_path):
    staged: list = []
    started, release = threading.Event(), threading.Event()

    async def make(ctx):
        started.set()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.get_running_loop().run_in_executor(None, release.wait, 5)
        try:
            ctx.media.put(b"\x89PNG-late", "png")
            staged.append("staged")
        except host_module.ActionError:
            staged.append("refused")
        return "late"

    client, world = world_with_round(
        client_for, loaded, tmp_path, button_plugin(handlers={"make": make})
    )
    path = "/api/plugins/image/actions/make"
    body = {"world_id": world["id"], "round": 1}
    results: list = []

    thread = threading.Thread(target=_click, args=(client, path, body, results))
    thread.start()
    try:
        assert started.wait(5)
        cancel = client.post(f"{path}/cancel", json=body, headers=ORIGIN)
        thread.join(5)
    finally:
        release.set()
        thread.join(5)
    client.portal.call(asyncio.sleep, 0.2)  # let the abandoned handler reach its put

    assert cancel.status_code == 202
    assert [item.status_code for item in results] == [409]
    assert staged == ["refused"]
    assert not [entry for entry in loaded.tmp.iterdir() if entry.name.startswith("media-")]


def test_a_tool_finds_the_output_it_made_for_an_earlier_round(client_for, loaded, tmp_path):
    """A tool runs for a fresh interaction each time; its cache must still hit."""
    calls: list = []
    hits: list = []

    def register(host):
        async def illustrate(ctx):
            data = b"\x89PNG-same"
            mark = media.fingerprint(data)
            found = ctx.media.reuse(mark, "png")
            hits.append(found is not None)
            if found is None:
                calls.append("backend")
                ctx.media.put(data, "png")
            return "ready"

        host.action(
            "illustrate",
            handler=illustrate,
            tool=host.Tool(description="配图", parameters={"type": "object", "properties": {}}),
        )

    def ask_then_write(messages):
        # Per interaction: the tool call, the narrative, then done.
        has_tool = any(message.get("role") == "tool" for message in messages)
        approved = any("<change_set" in str(message.get("content", "")) for message in messages)
        if not has_tool:
            return native_reply([("call_ill", "image__illustrate", {})], "先配图。")
        return "完成。" if approved else narrative_response(messages)

    client = client_for(loaded, tmp_path, fake_plugin("image", register), responder=ask_then_write)
    world = open_creative_world(client, loaded, player=True)[0]
    _advance_round(client, world)
    _advance_round(client, world)

    assert calls == ["backend"]  # the second round reused the first round's file
    assert hits == [False, True]
    story = _story(client, world)
    assert [len(_narrative_item(story, n)["media"]) for n in (1, 2)] == [1, 1]


# -- opaque per-plugin metadata & structured ActionResult.data -------------------------------


def test_plugin_metadata_is_stored_beside_media_and_never_served_directly(
    client_for, loaded, tmp_path
):
    payload = {"segments": [{"speaker": "旁白", "file": "speech-1.wav", "nested": {"ok": True}}]}

    async def make(ctx):
        ctx.media.put(b"RIFFdata", "wav")
        ctx.media.put_meta(payload)
        assert ctx.media.get_meta() == payload
        return "done"

    client, world = world_with_round(
        client_for,
        loaded,
        tmp_path,
        fake_plugin(
            "speech", lambda host: host.action("make", make, button=host.Button(label="朗读"))
        ),
    )

    made = _make(client, world, plugin="speech")

    assert made["status"] == 200
    item = _narrative_item(_story(client, world), 1)
    assert item["plugin_data"] == {"speech": payload}
    assert len(item["media"]) == 1
    assert media.read_meta(loaded, world["id"], item["interaction_id"], "speech") == payload
    assert media.list_media(loaded, world["id"], item["interaction_id"])[0].filename.endswith(
        ".wav"
    )
    meta_response = client.get(
        f"/api/media/{world['id']}/{item['interaction_id']}/speech-meta.json"
    )
    assert meta_response.status_code == 404


def test_metadata_listing_ignores_hidden_corrupt_and_non_object_files(layout: DataLayout):
    folder = layout.media / WORLD / INTERACTION
    folder.mkdir(parents=True, exist_ok=True)
    media.store_meta(layout, WORLD, INTERACTION, "speech", {"order": [1, 2]})
    (folder / ".hidden-meta.json").write_text('{"x": 1}', encoding="utf-8")
    (folder / "broken-meta.json").write_text("{not json", encoding="utf-8")
    (folder / "array-meta.json").write_text("[1, 2]", encoding="utf-8")
    (folder / "bad.name-meta.json").write_text('{"x": 1}', encoding="utf-8")

    assert media.list_meta(layout, WORLD, INTERACTION) == {"speech": {"order": [1, 2]}}


def test_metadata_follows_rollback_and_hand_written_rounds_have_none(client_for, loaded, tmp_path):
    async def make(ctx):
        ctx.media.put_meta({"round": ctx.round_number})
        return "done"

    def register(host):
        host.action("make", handler=make, button=host.Button(label="标记"))

    client = client_for(
        loaded, tmp_path, fake_plugin("speech", register), responder=_one_narrative_per_interaction
    )
    world = open_creative_world(client, loaded, player=True)[0]
    _advance_round(client, world)
    _advance_round(client, world)
    assert (
        client.post(
            "/api/plugins/speech/actions/make",
            json={"world_id": world["id"], "round": 1},
            headers=ORIGIN,
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/plugins/speech/actions/make",
            json={"world_id": world["id"], "round": 2},
            headers=ORIGIN,
        ).status_code
        == 200
    )
    story = _story(client, world)
    assert _narrative_item(story, 1)["plugin_data"] == {"speech": {"round": 1}}
    assert _narrative_item(story, 2)["plugin_data"] == {"speech": {"round": 2}}

    node_one = _narrative_item(story, 1)["node"]
    assert (
        client.post(
            f"/api/worlds/{world['id']}/history/rollback", json={"node_sha": node_one}
        ).status_code
        == 200
    )
    assert _narrative_item(_story(client, world), 1)["plugin_data"] == {"speech": {"round": 1}}

    # Hand-written round has neither interaction nor plugin_data.
    world2 = open_world(client, loaded, name="手写")
    commit_file(world_dir(loaded, world2), "plot/round-01/narrative.md", "手写\n", "round-01: hand")
    assert _narrative_item(_story(client, world2), 1)["plugin_data"] == {}


def test_latest_put_meta_wins_and_staged_copy_cannot_be_mutated_by_caller(
    client_for, loaded, tmp_path
):
    async def make(ctx):
        ctx.media.put_meta({"step": 1})
        staged = ctx.media.get_meta()
        assert staged == {"step": 1}
        staged["step"] = 999
        assert ctx.media.get_meta() == {"step": 1}
        ctx.media.put_meta({"step": 2})
        return "done"

    client, world = world_with_round(
        client_for,
        loaded,
        tmp_path,
        fake_plugin(
            "speech", lambda host: host.action("make", make, button=host.Button(label="make"))
        ),
    )

    made = _make(client, world, plugin="speech")

    assert made["status"] == 200
    assert _narrative_item(_story(client, world), 1)["plugin_data"] == {"speech": {"step": 2}}


def test_a_failed_action_and_invalid_meta_leave_nothing_behind(client_for, loaded, tmp_path):
    async def make(ctx):
        mode = ctx.arguments.get("mode")
        if mode == "array":
            ctx.media.put_meta(["not", "a", "dict"])  # type: ignore[arg-type]
        elif mode == "nan":
            ctx.media.put_meta({"bad": float("nan")})
        else:
            ctx.media.put_meta({"ok": True})
            raise RuntimeError("boom")
        return "done"

    client, world = world_with_round(
        client_for, loaded, tmp_path, button_plugin(handlers={"make": make})
    )
    for mode in ("array", "nan", "fail"):
        response = client.post(
            "/api/plugins/image/actions/make",
            json={"world_id": world["id"], "round": 1, "arguments": {"mode": mode}},
            headers=ORIGIN,
        )
        assert response.status_code == 500, mode
    assert _narrative_item(_story(client, world), 1)["plugin_data"] == {}
    assert not [entry for entry in loaded.tmp.iterdir() if entry.name.startswith("media-")]


def test_an_action_can_return_structured_data_on_buttons_and_plugin_calls(
    client_for, loaded, tmp_path
):
    def callee_register(host):
        async def voices(ctx):
            return host.ActionResult(data={"voices": ["narrator", "hero"], "default": "narrator"})

        host.action(
            "voices",
            handler=voices,
            button=host.Button(label="刷新音色", placement="settings"),
            exposed=host.PluginCallable(parameters={}),
        )

    def caller_register(host):
        async def probe(ctx):
            reply = await ctx.call("speech", "voices", arguments={})
            return host.ActionResult(text="ok", data=reply.data)

        host.action("probe", handler=probe, button=host.Button(label="探测", placement="settings"))

    client = client_for(
        loaded,
        tmp_path,
        fake_plugin("speech", callee_register),
        fake_plugin("helper", caller_register),
    )

    direct = client.post("/api/plugins/speech/actions/voices", json={}, headers=ORIGIN)
    via_call = client.post("/api/plugins/helper/actions/probe", json={}, headers=ORIGIN)

    assert direct.status_code == 200
    assert direct.json()["data"] == {"voices": ["narrator", "hero"], "default": "narrator"}
    assert direct.json()["media"] == []
    assert via_call.status_code == 200
    assert via_call.json()["data"] == {"voices": ["narrator", "hero"], "default": "narrator"}
    assert via_call.json()["text"] == "ok"


def test_put_meta_is_refused_without_an_interaction(client_for, loaded, tmp_path):
    async def settings_btn(ctx):
        ctx.media.put_meta({"x": 1})
        return "done"

    def settings_register(host):
        host.action(
            "save", handler=settings_btn, button=host.Button(label="保存", placement="settings")
        )

    client, _world = world_with_round(
        client_for, loaded, tmp_path, fake_plugin("speech", settings_register)
    )
    settings_res = client.post("/api/plugins/speech/actions/save", json={}, headers=ORIGIN)
    assert settings_res.status_code == 500
    assert "round" in settings_res.json()["details"]["message"]


def test_put_meta_is_refused_after_cancellation(client_for, loaded, tmp_path):
    staged: list[str] = []
    started, release = threading.Event(), threading.Event()

    async def slow(ctx):
        started.set()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.get_running_loop().run_in_executor(None, release.wait, 5)
        try:
            ctx.media.put_meta({"late": True})
            staged.append("staged")
        except host_module.ActionError:
            staged.append("refused")
        return "late"

    client, world = world_with_round(
        client_for, loaded, tmp_path, button_plugin(handlers={"make": slow})
    )
    path = "/api/plugins/image/actions/make"
    body = {"world_id": world["id"], "round": 1}
    results: list = []
    thread = threading.Thread(target=_click, args=(client, path, body, results))
    thread.start()
    try:
        assert started.wait(5)
        cancel = client.post(f"{path}/cancel", json=body, headers=ORIGIN)
        thread.join(5)
    finally:
        release.set()
        thread.join(5)
    client.portal.call(asyncio.sleep, 0.2)

    assert cancel.status_code == 202
    assert staged == ["refused"]
    assert _narrative_item(_story(client, world), 1)["plugin_data"] == {}


def test_hyphenated_plugin_id_is_parsed_correctly_from_media_filename(layout: DataLayout):
    """P1-11: ``my-plugin-<16hex>.png`` belongs to ``my-plugin``, not ``my``."""
    mark = media.fingerprint(b"audio")
    ref = media.reference("my-plugin", INTERACTION, mark, "wav")
    media.store(layout, WORLD, ref, b"audio")

    listed = media.list_media(layout, WORLD, INTERACTION)

    assert [(item.plugin, item.filename) for item in listed] == [("my-plugin", ref.filename)]


def test_failed_or_empty_called_plugin_rolls_back_its_staged_media(client_for, loaded, tmp_path):
    """P1-4: callee media staged before failure or empty result must not commit with caller."""

    def callee_register(host):
        async def fail_after_put(ctx):
            ctx.media.put(b"\x89PNG-bad", "png")
            raise host.ActionError("callee boom")

        async def silent_put(ctx):
            ctx.media.put(b"\x89PNG-silent", "png")
            return host.ActionResult()

        host.action(
            "fail_after_put",
            handler=fail_after_put,
            exposed=host.PluginCallable(parameters={}),
        )
        host.action("silent_put", handler=silent_put, exposed=host.PluginCallable(parameters={}))

    def caller_register(host):
        async def make(ctx):
            target = ctx.arguments.get("target", "fail_after_put")
            with contextlib.suppress(host_module.CallError):
                await ctx.call("helper", target, arguments={})
            ctx.media.put(b"\x89PNG-good", "png")
            return "recovered"

        host.action("make", handler=make, button=host.Button(label="make"))

    client, world = world_with_round(
        client_for,
        loaded,
        tmp_path,
        fake_plugin("image", caller_register),
        fake_plugin("helper", callee_register),
    )

    res1 = client.post(
        "/api/plugins/image/actions/make",
        json={"world_id": world["id"], "round": 1, "arguments": {"target": "fail_after_put"}},
        headers=ORIGIN,
    )
    res2 = client.post(
        "/api/plugins/image/actions/make",
        json={"world_id": world["id"], "round": 1, "arguments": {"target": "silent_put"}},
        headers=ORIGIN,
    )

    assert res1.status_code == 200
    assert res2.status_code == 200
    items = _narrative_item(_story(client, world), 1)["media"]
    assert [m["plugin"] for m in items] == ["image"]


def test_nested_staging_rollback_preserves_prior_staged_bytes(loaded: DataLayout):
    from server.plugins.media import MediaStaging
    from server.runtime import media as media_store

    staging = MediaStaging(loaded)
    ref = media_store.reference("image", "a" * 32, "0123456789abcdef", "png")
    try:
        staging.stage(ref, b"\x89PNG-outer")
        mark = staging.checkpoint()
        staging.stage(ref, b"\x89PNG-inner")
        staging.rollback(mark)
        staging.commit("w1")
    finally:
        staging.discard()

    stored = loaded.media / "w1" / ("a" * 32) / ref.filename
    assert stored.read_bytes() == b"\x89PNG-outer"


def test_media_socket_read_returns_staged_and_stored_bytes(loaded: DataLayout):
    from server.plugins.media import MediaSocket, MediaStaging
    from server.runtime import media as media_store

    iid = "a" * 32
    staging = MediaStaging(loaded)
    staged_ref = media_store.reference("speech", iid, "1111111111111111", "wav")
    own_ref = media_store.reference("speech", iid, "0123456789abcdef", "wav")
    try:
        staging.stage(own_ref, b"RIFF-own")
        staging.commit("w1")
    finally:
        staging.discard()

    active = MediaStaging(loaded)
    try:
        active.stage(staged_ref, b"RIFF-staged")
        sock = MediaSocket(
            plugin_id="speech",
            world_id="w1",
            interaction_id=iid,
            staging=active,
        )
        assert sock.read(staged_ref) == b"RIFF-staged"
        assert sock.read(own_ref) == b"RIFF-own"
    finally:
        active.discard()

    no_interaction = MediaSocket(
        plugin_id="speech",
        world_id="w1",
        interaction_id=None,
        staging=MediaStaging(loaded),
    )
    assert no_interaction.read(own_ref) is None


def test_meta_loader_propagates_permission_error_but_ignores_corrupt_json(
    layout: DataLayout, monkeypatch, caplog
):
    from server.runtime import media as media_store

    iid = "b" * 32
    path = media_store.store_meta(layout, WORLD, iid, "speech", {"ok": True})
    path.write_text("{broken json", encoding="utf-8")
    with caplog.at_level("WARNING"):
        assert media_store.list_meta(layout, WORLD, iid) == {}
    assert "Ignoring unreadable plugin metadata" in caplog.text

    def denied(self, *args, **kwargs):
        raise PermissionError("access denied")

    monkeypatch.setattr(Path, "read_text", denied)
    with pytest.raises(PermissionError, match="access denied"):
        media_store.list_meta(layout, WORLD, iid)


def test_existing_rejects_symlink_inside_interaction_dir(loaded: DataLayout, tmp_path: Path):
    mark = "0123456789abcdef"
    ref = media.reference("image", INTERACTION, mark, "png")
    folder = loaded.media / WORLD / INTERACTION
    folder.mkdir(parents=True, exist_ok=True)
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"\x89PNG-outside")
    link = folder / ref.filename
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available")

    assert media.find_existing(loaded, WORLD, INTERACTION, "image", mark, "png") is None
