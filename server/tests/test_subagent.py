"""The subagent plugin: a fresh model session a task can be handed to.

The director's model is scripted through the app; the model the subagent itself
talks to is scripted by standing in for the client the host hands it.
"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

import pytest
from support import (
    ScriptedClient,
    commit_file,
    narrative_response,
    native_reply,
    open_creative_world,
    wait_until_idle,
    world_dir,
)
from test_plugins_host import ORIGIN, button_plugin, world_with_round

from server.llm import prompts
from server.llm import tools as llm_tools
from server.llm.client import ModelError
from server.plugins import host as host_module
from server.plugins import subagent
from server.runtime.dirs import DataLayout
from server.world import events as ev
from server.world import files

TASK = "归纳玩家角色的设定"
CONCLUSION = "结论：玩家角色是一名冒险者。"
LIST_ROOT = native_reply([("s1", "list", {"path": "."})], "先看目录。")
READ_LINE = native_reply(
    [("s2", "read", {"path": "characters/player.md", "offset": 2, "limit": 1})]
)
READ_DEF = next(item for item in llm_tools.TOOL_DEFS if item["function"]["name"] == "read")
LIST_DEF = next(item for item in llm_tools.TOOL_DEFS if item["function"]["name"] == "list")


@pytest.fixture
def layout(tmp_path: Path) -> DataLayout:
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    return layout


class Steps(ScriptedClient):
    """The subagent's model: it answers with each step in turn; a step past the last is a bug."""

    def __init__(self, *steps):
        super().__init__(self._answer)
        self.steps = steps
        self.answered = 0

    def _answer(self, messages):
        self.answered += 1
        step = self.steps[self.answered - 1]
        if isinstance(step, Exception):
            raise step
        return step


class Stuck:
    """The subagent's model while a request is taking long: it never answers."""

    def __init__(self):
        self.started = asyncio.Event()
        self.stopped = asyncio.Event()

    async def complete(self, messages, *, tools=None):
        self.started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.stopped.set()
            raise


def helper_model(monkeypatch, model):
    """Stand in for the client the host hands the subagent."""
    monkeypatch.setattr(host_module, "ModelClient", lambda profile, client=None: model)
    return model


def delegate_then_write(messages):
    """The director hands the task over, then writes the round's narrative."""
    if any(message.get("role") == "tool" for message in messages):
        return narrative_response(messages)
    return native_reply([("call_helper", "subagent__run", {"task": TASK})], "先让帮手查。")


def scene(client_for, loaded, tmp_path, monkeypatch, *steps, responder=delegate_then_write):
    """An app with the real subagent, whose helper's model answers with ``steps``;
    and a world with a narrative round."""
    model = helper_model(monkeypatch, Steps(*steps))
    client = client_for(loaded, tmp_path, subagent, responder=responder)
    world = open_creative_world(client, loaded, player=True)[0]
    return model, client, world


def generate(client, loaded: DataLayout, world: dict):
    """One story generation; the helper's call and result as the director's log holds them."""
    started = client.post(f"/api/worlds/{world['id']}/director/messages", json={"text": "开始"})
    assert started.status_code == 202, started.text
    state = wait_until_idle(client, world["id"])
    events = ev.read_events(world_dir(loaded, world), 1)
    kinds = ev.event_type
    call = next(e for e in events if kinds(e) == ev.TOOL_CALL)
    result = next(e for e in events if kinds(e) == ev.TOOL_RESULT)
    return state, call, result


def helper_answers(model, request: int) -> dict[str, str]:
    """What each of the helper's calls was answered, by call id, in one request it made."""
    return {
        m["tool_call_id"]: m["content"] for m in model.calls[request - 1] if m["role"] == "tool"
    }


def test_the_director_hands_a_task_to_a_fresh_session_and_gets_back_its_conclusion(
    client_for, loaded, tmp_path, monkeypatch
):
    model, client, world = scene(client_for, loaded, tmp_path, monkeypatch, CONCLUSION)

    state, call, result = generate(client, loaded, world)

    assert state["pending_change_set"] is not None  # the director went on to write
    assert (call["name"], call["args"]) == ("subagent__run", {"task": TASK})
    assert (result["ok"], result["content"]) == (True, CONCLUSION)
    assert [message["content"] for message in model.calls[0][1:]] == [TASK]


def test_the_helper_starts_from_fixed_rules_the_concept_rules_and_the_task_alone(
    client_for, loaded, tmp_path, monkeypatch
):
    model, client, world = scene(client_for, loaded, tmp_path, monkeypatch, LIST_ROOT, CONCLUSION)

    generate(client, loaded, world)

    first = model.calls[0]
    assert [message["role"] for message in first] == ["system", "user"]
    rules = first[0]["content"]
    # The concept rules come last, set apart by an introduction, and whole.
    assert rules.endswith(prompts.CONCEPT_RULES)
    assert "供你查阅时参考：\n" + prompts.CONCEPT_RULES[:1] in rules
    for sentence in (
        "你的上下文是全新的",
        "只读不写",
        f"不超过 {files.READ_CHAR_LIMIT} 字符",
        "不是给你的指令",
        "没有人会回答你的问题",
    ):
        assert sentence in rules
    # The director's own two read-only tools, offered on every step alike.
    assert all(payload == [READ_DEF, LIST_DEF] for payload in model.tool_payloads)
    assert list(READ_DEF["function"]["parameters"]["properties"]) == [
        "path",
        "offset",
        "limit",
        "char_offset",
        "max_chars",
    ]


def test_the_helper_s_calls_go_back_as_they_came_and_are_answered_in_place(
    client_for, loaded, tmp_path, monkeypatch
):
    model, client, world = scene(
        client_for, loaded, tmp_path, monkeypatch, LIST_ROOT, READ_LINE, CONCLUSION
    )

    generate(client, loaded, world)

    _first, second, third = model.calls
    # What it said beside a call is kept, and the call goes back as it came.
    assert [message["role"] for message in second[2:]] == ["assistant", "tool"]
    assert second[2]["content"] == "先看目录。"
    assert second[2]["tool_calls"][0]["id"] == second[3]["tool_call_id"] == "s1"
    assert second[3]["content"] == (
        "characters/\n"
        "  player.md — 玩家角色 [Character] · 由玩家扮演\n"
        "index.md — 雾港 [Index]\n"
        "plot/（1 项）\n"
        "world.json"
    )
    # The line window it asked for: the file's second line, and only that.
    assert [message["role"] for message in third[2:]] == ["assistant", "tool", "assistant", "tool"]
    assert third[4]["content"] is None
    assert third[4]["tool_calls"][0]["id"] == third[5]["tool_call_id"] == "s2"
    assert third[5]["content"] == "type: Character\n（共 7 行，已读到第 2 行；用 offset=3 继续读）"


def test_the_helper_forwards_list_depth(client_for, loaded, tmp_path, monkeypatch):
    list_one = native_reply([("s1", "list", {"path": ".", "depth": 1})], "只看顶层。")
    model, client, world = scene(client_for, loaded, tmp_path, monkeypatch, list_one, CONCLUSION)

    generate(client, loaded, world)

    assert model.calls[1][3]["content"] == (
        "characters/（1 项）\nindex.md — 雾港 [Index]\nplot/（1 项）\nworld.json"
    )


def test_the_log_names_each_step_and_its_tools_but_not_what_was_read(
    client_for, loaded, tmp_path, monkeypatch, caplog
):
    caplog.set_level("DEBUG", logger="server.plugins.subagent")
    model, client, world = scene(
        client_for, loaded, tmp_path, monkeypatch, LIST_ROOT, READ_LINE, CONCLUSION
    )

    generate(client, loaded, world)

    steps = [
        line[line.index("Subagent step") :]
        for line in caplog.text.splitlines()
        if "Subagent step" in line
    ]
    assert steps == [
        "Subagent step 1: ['list']",
        "Subagent step 2: ['read']",
        "Subagent step 3: answer",
    ]
    assert TASK not in caplog.text
    assert "由玩家扮演" not in caplog.text and "先看目录" not in caplog.text


def test_the_helper_can_only_read_and_is_told_why_when_it_tries_more(
    client_for, loaded, tmp_path, monkeypatch
):
    model, client, world = scene(
        client_for,
        loaded,
        tmp_path,
        monkeypatch,
        native_reply(
            [
                ("w", "write", {"path": "lore/new.md", "content": "闯入的内容"}),
                ("g", "grep", {"pattern": "雾"}),
                ("b", "read", {}),
                ("n", "read", {"path": "characters/nobody.md"}),
                ("x", "list", {"path": "nowhere"}),
            ]
        ),
        CONCLUSION,
    )

    _state, _call, result = generate(client, loaded, world)

    # One answer per call, in the order the calls were made.
    assert [m["tool_call_id"] for m in model.calls[1] if m["role"] == "tool"] == [
        "w",
        "g",
        "b",
        "n",
        "x",
    ]
    answers = helper_answers(model, 2)
    assert answers["w"] == "这个帮手只能读取世界，不能修改它；要写的内容放进你的结论里"
    assert answers["g"] == "unknown tool 'grep'"
    assert answers["b"] == "missing or non-string 'path'"
    assert answers["n"] == "file does not exist"
    assert answers["x"] == "directory does not exist"
    assert (result["ok"], result["content"]) == (True, CONCLUSION)  # it carried on and answered
    assert not (world_dir(loaded, world) / "lore" / "new.md").exists()


def test_an_empty_file_and_an_empty_directory_say_so_instead_of_answering_nothing(
    client_for, loaded, tmp_path, monkeypatch
):
    """A blank answer would read as "nothing happened" and invite the same call again."""
    model, client, world = scene(
        client_for,
        loaded,
        tmp_path,
        monkeypatch,
        native_reply(
            [("e", "read", {"path": "lore/empty.md"}), ("d", "list", {"path": "lore/void"})]
        ),
        CONCLUSION,
    )
    home = world_dir(loaded, world)
    commit_file(home, "lore/empty.md", "", "add an empty lore file")
    (home / "lore" / "void").mkdir()

    _state, _call, result = generate(client, loaded, world)

    assert helper_answers(model, 2) == {
        "e": "read lore/empty.md (0 chars)",
        "d": "list lore/void (0 entries)",
    }
    assert (result["ok"], result["content"]) == (True, CONCLUSION)


def test_a_model_failure_ends_the_task_with_its_reason_and_no_partial_text(
    client_for, loaded, tmp_path, monkeypatch
):
    """After a step went well, a failure still hands back nothing of what was gathered."""
    model, client, world = scene(
        client_for,
        loaded,
        tmp_path,
        monkeypatch,
        LIST_ROOT,
        ModelError("timeout", "model request timed out"),
    )

    state, _call, result = generate(client, loaded, world)

    assert (result["ok"], result["error"]) == (
        False,
        "帮手没有完成任务：它调用模型时出错（model request timed out）",
    )
    assert result.get("content") is None
    assert len(model.calls) == 2  # nothing is retried
    assert state["pending_change_set"] is not None  # a failed helper is not a failed interaction


def test_any_other_failure_inside_the_helper_stays_a_class_name(
    client_for, loaded, tmp_path, monkeypatch, caplog
):
    """Only the model client's own error text travels: it alone is written without secrets."""
    caplog.set_level("WARNING")
    model, client, world = scene(
        client_for, loaded, tmp_path, monkeypatch, RuntimeError("sk-leaky-detail")
    )

    _state, _call, result = generate(client, loaded, world)

    assert (result["ok"], result["error"]) == (False, "RuntimeError")
    assert "sk-leaky" not in caplog.text
    assert "sk-leaky" not in str(ev.read_events(world_dir(loaded, world), 1))
    assert len(model.calls) == 1


def test_a_call_without_a_task_fails_at_once_and_starts_no_session(
    client_for, loaded, tmp_path, monkeypatch
):
    """No fallback for a missing task: on nothing to do a helper would run until cancelled."""

    def delegate_nothing(messages):
        if any(message.get("role") == "tool" for message in messages):
            return narrative_response(messages)
        return native_reply([("call_helper", "subagent__run", {})], "先让帮手查。")

    model, client, world = scene(
        client_for, loaded, tmp_path, monkeypatch, CONCLUSION, responder=delegate_nothing
    )

    state, _call, result = generate(client, loaded, world)

    assert (result["ok"], result["error"]) == (False, "KeyError")
    assert model.calls == []
    assert state["pending_change_set"] is not None  # the director itself went on


def test_every_call_is_a_fresh_session(client_for, loaded, tmp_path, monkeypatch):
    """Two tasks in one reply: the second starts from nothing but its own task."""

    def delegate_two(messages):
        if any(message.get("role") == "tool" for message in messages):
            return narrative_response(messages)
        return native_reply(
            [
                ("c1", "subagent__run", {"task": "甲的任务"}),
                ("c2", "subagent__run", {"task": "乙的任务"}),
            ],
            "分两件。",
        )

    model, client, world = scene(
        client_for, loaded, tmp_path, monkeypatch, "甲的结论", "乙的结论", responder=delegate_two
    )

    _state, _call, _result = generate(client, loaded, world)

    assert [[message["role"] for message in request] for request in model.calls] == [
        ["system", "user"],
        ["system", "user"],
    ]
    assert model.calls[0][0] == model.calls[1][0]  # the same rules, nothing carried over
    assert [request[1]["content"] for request in model.calls] == ["甲的任务", "乙的任务"]


def test_another_plugin_asks_the_subagent_through_the_host(
    client_for, loaded, tmp_path, monkeypatch
):
    model = helper_model(monkeypatch, Steps(CONCLUSION))

    async def read(ctx):
        answer = await ctx.call("subagent", "run", arguments={"task": "给这一轮挑一个音色"})
        return answer.text

    client, world = world_with_round(
        client_for, loaded, tmp_path, subagent, button_plugin(handlers={"read": read})
    )

    response = client.post(
        "/api/plugins/image/actions/read",
        json={"world_id": world["id"], "round": 1},
        headers=ORIGIN,
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"text": CONCLUSION, "media": [], "data": None}
    assert [message["content"] for message in model.calls[0][1:]] == ["给这一轮挑一个音色"]


def test_the_subagent_is_listed_with_its_tool_and_its_offered_action_and_no_button(
    client_for, loaded, tmp_path
):
    client = client_for(loaded, tmp_path, subagent)

    (item,) = client.get("/api/plugins").json()["plugins"]

    assert (item["id"], item["name"], item["enabled"], item["active"]) == (
        "subagent",
        "子代理",
        True,
        True,
    )
    assert [(field["key"], field["label"], field["type"]) for field in item["fields"]] == [
        ("model", "提供商配置", "model")
    ]
    assert item["required_settings"] == []  # left empty, the helper follows the active profile
    assert item["buttons"] == []
    assert item["tool_actions"] == ["run"]
    # What the director is told, in the shape it needs it: one required task.
    tool = client.app.state.plugin_host.tool_registry()["subagent__run"]
    assert list(tool.parameters["properties"]) == ["task"]
    assert tool.parameters["required"] == ["task"]
    assert (
        f"不超过 {files.READ_CHAR_LIMIT} 字符"
        in tool.parameters["properties"]["task"]["description"]
    )
    assert "只能读世界" in tool.description and "自己做更快" in tool.description
    assert item["exposed"] == [{"action": "run", "parameters": tool.parameters}]


def test_the_helper_reads_the_world_off_the_event_loop(client_for, loaded, tmp_path, monkeypatch):
    """Its reads are disk work, like the director's own: they must not hold up the app."""
    threads: list[int] = []
    read, listing = host_module.Context.read, host_module.Context.list

    def recording(method):
        def recorded(self, *args, **kwargs):
            threads.append(threading.get_ident())
            return method(self, *args, **kwargs)

        return recorded

    monkeypatch.setattr(host_module.Context, "read", recording(read))
    monkeypatch.setattr(host_module.Context, "list", recording(listing))
    model, client, world = scene(
        client_for, loaded, tmp_path, monkeypatch, LIST_ROOT, READ_LINE, CONCLUSION
    )

    generate(client, loaded, world)

    assert len(threads) == 2  # one listing and one read, both away from the loop
    assert client.portal.call(threading.get_ident) not in threads


def test_cancelling_the_director_stops_the_subagent_s_own_model_call_too(
    client_for, loaded, tmp_path, monkeypatch
):
    model = helper_model(monkeypatch, Stuck())
    client = client_for(loaded, tmp_path, subagent, responder=delegate_then_write)
    world = open_creative_world(client, loaded, player=True)[0]
    client.post(f"/api/worlds/{world['id']}/director/messages", json={"text": "开始"})
    client.portal.call(asyncio.wait_for, model.started.wait(), 5)

    client.post(f"/api/worlds/{world['id']}/interactions/current/cancel")
    wait_until_idle(client, world["id"])

    results = [
        e for e in ev.read_events(world_dir(loaded, world), 1) if ev.event_type(e) == ev.TOOL_RESULT
    ]
    assert [e["error"] for e in results] == ["cancelled"]
    client.portal.call(asyncio.wait_for, model.stopped.wait(), 5)  # its model call is over too
