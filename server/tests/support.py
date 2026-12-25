"""Shared helpers for asynchronous API tests."""

from __future__ import annotations

import itertools
import json
import re
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from fastapi.testclient import TestClient

from server.app import create_app
from server.llm.client import ModelReply
from server.llm.tools import NativeCall
from server.runtime import players
from server.runtime.dirs import DataLayout
from server.runtime.fs import write_text_atomic
from server.world import effects, git, rounds
from server.world import events as ev
from server.world.paths import NARRATIVE_FILE

NARRATIVE_RE = re.compile(r"plot/round-\d+/narrative\.md")

PLAYER_CONCEPT = "---\ntype: Character\ntitle: 玩家角色\ndescription: 由玩家扮演\n---\n\n人设\n"

PLAYER_PATH = "characters/player.md"

LORE = "---\ntype: Lore\ntitle: 城\ndescription: 雾港\n---\n\n旧城\n"


def designate_player(
    layout: DataLayout,
    world_id: str,
    world: Path,
    *,
    path: str = PLAYER_PATH,
) -> None:
    """Create, commit and designate a player character as runtime state."""
    target = world / path
    target.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(target, PLAYER_CONCEPT)
    git.commit_paths(world, "add player character", paths=[path])
    players.set_player(layout, world_id, path)


#: Call ids for scripted replies that do not fix one themselves.
_issued_ids = itertools.count(1)


def native_reply(calls: Sequence = (), text: str = "") -> ModelReply:
    """A native reply built from ``(name, arguments)`` pairs.

    A triple ``(id, name, arguments)`` fixes the call id; a pair gets a fresh
    one, the way a provider issues ids, so no two scripted replies share an id.
    """
    if not calls:
        return ModelReply.from_text(text)
    wire = []
    native = []
    for call in calls:
        call_id, name, args = call if len(call) == 3 else (f"call-{next(_issued_ids)}", *call)
        wire.append(
            {
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
            }
        )
        native.append(NativeCall(call_id, name, args))
    return ModelReply(
        wire_content=json.dumps({"content": text or None, "tool_calls": wire}, ensure_ascii=False),
        text=text,
        calls=tuple(native),
    )


def as_reply(scripted) -> ModelReply:
    """A plain-text reply or a list of ``(name, arguments)`` pairs as a reply."""
    if isinstance(scripted, ModelReply):
        return scripted
    if isinstance(scripted, str):
        return ModelReply.from_text(scripted)
    return native_reply(scripted)


class ScriptedClient:
    """A fake model that answers through a responder and never hits the network."""

    def __init__(self, responder) -> None:
        self._responder = responder
        self.calls: list[list[dict]] = []
        self.tool_payloads: list[list[dict] | None] = []

    async def complete(
        self, messages: list[dict], *, tools: list[dict] | None = None
    ) -> ModelReply:
        self.calls.append([dict(message) for message in messages])
        self.tool_payloads.append(tools)
        return as_reply(self._responder(messages))


def commit_file(world: Path, name: str, content: str, message: str, *, line: str = "main") -> str:
    """Write one world file and commit it, returning the commit sha."""
    target = world / name
    target.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(target, content)
    return git.commit_paths(world, message=message, line=line, paths=[name])


CHANGE_SET_CONCEPT = "---\ntype: Lore\ntitle: 潮汐\ndescription: 每日两次\n---\n\n海水上涨\n"


def make_pending(
    world: Path,
    *,
    number: int = 1,
    line: str = "main",
    files: tuple[dict, ...] | None = None,
) -> str:
    """Stage one open interaction with an undecided change set.

    The change set is written to the round log without committing, exactly as
    the loop leaves it while the author decides. Its channel follows the files:
    a narrative write is a story input, anything else a director message.
    """
    interaction_id = "1" * 32
    payload = files or ({"path": "lore/tide.md", "op": "create", "content": CHANGE_SET_CONCEPT},)
    narrative = rounds.round_relative_path(number, NARRATIVE_FILE)
    advances = any(entry["path"] == narrative for entry in payload)
    user = ev.user_event(
        interaction_no=1,
        interaction_id=interaction_id,
        event_id="u" * 32,
        round_no=number,
        mode="creative",
        channel=ev.CHANNEL_STORY if advances else ev.CHANNEL_DIRECTOR,
        kind=ev.KIND_CONTINUE if advances else ev.KIND_MESSAGE,
        text=None if advances else "补个设定",
    )
    change_set = ev.change_set_event(
        interaction_id=interaction_id,
        in_reply_to="u" * 32,
        event_id="a" * 32,
        round_no=number,
        mode="creative",
        step=0,
        files=list(payload),
        before_sha256={entry["path"]: None for entry in payload},
    )
    effects.stage_records(world, line=line, round_no=number, records=(user, change_set))
    return "a" * 32


def write_credentials(layout: DataLayout) -> None:
    """Write one local model profile so generation endpoints pass the gate."""
    layout.credentials_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "active": "local",
                "profiles": {
                    "local": {
                        "base_url": "http://127.0.0.1:11434/v1",
                        "api_key": "",
                        "model": "test-model",
                    }
                },
            }
        ),
        encoding="utf-8",
    )


def write_call(path: str, content: str) -> list[tuple]:
    """One ``write`` tool call."""
    return [("write", {"path": path, "content": content})]


def narrative_response(messages: list[dict], body: str = "正文") -> list[tuple]:
    """One narrative write call for the round the prompt names."""
    path = NARRATIVE_RE.search(messages[0]["content"]).group(0)
    return write_call(path, body)


def concept_response(path: str, content: str = LORE) -> Callable:
    def responder(messages: list[dict]) -> list[tuple]:
        return write_call(path, content)

    return responder


def read_response(path: str) -> Callable:
    def responder(messages: list[dict]) -> list[tuple]:
        return [("read", {"path": path})]

    return responder


def delete_response(path: str) -> Callable:
    def responder(messages: list[dict]) -> list[tuple]:
        return [("delete", {"path": path})]

    return responder


def writes_responder(*, writes: dict[str, str], deletes: tuple[str, ...] = ()) -> Callable:
    def responder(messages: list[dict]) -> list[tuple]:
        calls = [call for path, content in writes.items() for call in write_call(path, content)]
        calls += [("delete", {"path": path}) for path in deletes]
        return calls

    return responder


def is_new_interaction(messages: list[dict]) -> bool:
    """Whether this model call opens a fresh interaction (its input tail T is last).

    A resume continues after a tool result or a change-set feedback message,
    while a new interaction's request ends with the current input tail, which
    starts with the mode line.
    """
    last = messages[-1] if messages else {}
    content = last.get("content")
    return (
        last.get("role") == "user" and isinstance(content, str) and content.startswith("当前模式：")
    )


def first_turn(reply):
    """Use ``reply`` on an interaction's first reply, then answer text.

    The loop resumes by appending messages, so a longer list means this is a
    continuation; answering text there ends the interaction like a real model.
    """

    def responder(messages: list[dict]):
        if is_new_interaction(messages):
            return reply(messages)
        return "完成。"

    return responder


def narrative_then_done():
    """A narrative change set on an interaction's first reply, text afterwards.

    The loop resumes by appending messages, so a longer message list means this
    is a continuation: answering text there ends the interaction the way a real
    model would, instead of submitting the same change set forever.
    """

    def responder(messages: list[dict]):
        if is_new_interaction(messages):
            return narrative_response(messages)
        return "完成。"

    return responder


def narrative_times(count: int):
    """Answer ``count`` narrative change sets, then a plain-text reply."""

    state = {"left": count}

    def responder(messages: list[dict]):
        if state["left"] > 0:
            state["left"] -= 1
            return narrative_response(messages)
        return "完成。"

    return responder


def once(*responders):
    """Use each responder once, then answer a plain-text reply that ends the loop."""
    scripted = list(responders)

    def responder(messages: list[dict]):
        if scripted:
            return scripted.pop(0)(messages)
        return "完成。"

    return responder


def make_app(layout: DataLayout, tmp_path: Path, responder=None, *, plugins=None):
    """An app whose model client answers with ``responder``.

    The default answers one narrative change set and then a plain-text reply, so
    a resumed loop terminates instead of repeating itself forever.
    """
    scripted = ScriptedClient(responder or narrative_then_done())
    return create_app(
        layout=layout,
        web_dist=tmp_path / "missing",
        client_factory=lambda profile: scripted,
        plugins=plugins,
    )


def client_for(app) -> TestClient:
    """A TestClient whose event loop stays alive for the client's lifetime.

    Background generation tasks are created on the app's event loop; a client
    used without the context manager shuts that loop down after each request,
    which cancels the running task. Always use it as a context manager.
    """
    return TestClient(app)


def world_dir(layout: DataLayout, world: dict) -> Path:
    return layout.worlds / world["dir_name"]


def open_world(client, layout: DataLayout, *, player: bool = False, name: str = "雾港") -> dict:
    """Create and open one world, optionally with a designated player."""
    world = client.post("/api/worlds", json={"name": name}).json()
    assert client.post(f"/api/worlds/{world['id']}/open").status_code == 200
    if player:
        designate_player(layout, world["id"], world_dir(layout, world))
    return world


def open_creative_world(client, layout: DataLayout, *, player: bool = False) -> tuple[dict, Path]:
    world = open_world(client, layout, player=player)
    switch(client, world["id"], "creative")
    return world, world_dir(layout, world)


def switch(client, world_id: str, mode: str):
    return client.post(f"/api/worlds/{world_id}/mode", json={"mode": mode})


def commit_total(path: Path) -> int:
    with git.repo_at(path) as repo:
        return sum(1 for _ in repo.get_walker())


def active_line_helper(path: Path) -> str | None:
    """The line HEAD points at, for assertions about a checkout."""
    with git.repo_at(path) as repo:
        return git.active_line(repo)


def last_commit_message(path: Path) -> str:
    with git.repo_at(path) as repo:
        tip = git.ref_sha(repo, "main")
        assert tip is not None
        return repo.object_store[tip.encode()].message.decode("utf-8")


def start_and_wait(
    client, world_id: str, path: str = "/generations", *, text: str | None = None
) -> dict:
    """Start a generation interaction and return the pending change set."""
    if path == "/director/messages":
        response = client.post(f"/api/worlds/{world_id}{path}", json={"text": text or "写吧"})
    else:
        response = client.post(
            f"/api/worlds/{world_id}{path}", json={"trigger": {"type": "continue"}}
        )
    assert response.status_code == 202, response.text
    run = wait_until_idle(client, world_id)
    pending = run["pending_change_set"]
    assert pending is not None, run
    return pending


def run_state(client, world_id: str) -> dict:
    response = client.get(f"/api/worlds/{world_id}/run")
    assert response.status_code == 200, response.text
    return response.json()


def wait_until_idle(
    client, world_id: str, *, timeout: float = 15.0, interval: float = 0.01
) -> dict:
    """Poll the run endpoint until the task is no longer busy.

    Uses one wall-clock deadline so every suite waits the same way, and reports
    the last state when it times out. A suspended loop (pending change set)
    counts as idle: it waits for the author, not for work.
    """
    deadline = time.monotonic() + timeout
    payload: dict | None = None
    while time.monotonic() < deadline:
        payload = run_state(client, world_id)
        if not payload["busy"]:
            return payload
        time.sleep(interval)
    raise AssertionError(f"the generation did not finish within {timeout}s: {payload}")
