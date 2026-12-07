"""Boundary guards for the split history derivations."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "server"


def imported(module_path: Path) -> set[str]:
    """Every module path a file imports (including imported names)."""
    tree = ast.parse(module_path.read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            modules.add(module)
            modules.update(f"{module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
    return modules


def test_the_history_module_is_gone_and_not_imported():
    assert not (SERVER / "world" / "history.py").exists()
    offenders: list[str] = []
    for path in SERVER.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                if node.module == "server.world.history" or (
                    node.module == "server.world"
                    and any(alias.name == "history" for alias in node.names)
                ):
                    offenders.append(path.relative_to(ROOT).as_posix())
            elif isinstance(node, ast.Import) and any(
                alias.name == "server.world.history" for alias in node.names
            ):
                offenders.append(path.relative_to(ROOT).as_posix())
    assert offenders == []


def test_event_interactions_are_pure_and_reading_owns_ordered_events():
    interactions = SERVER / "world" / "events" / "interactions.py"
    modules = imported(interactions)
    assert (
        not {
            "server.world.rounds",
            "server.world.events.cache",
            "server.world.events.reader",
        }
        & modules
    )
    tree = ast.parse(interactions.read_text(encoding="utf-8"))
    names = {
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    }
    assert "ordered_events" not in names

    reader = SERVER / "world" / "events" / "reader.py"
    reader_names = {
        node.name
        for node in ast.parse(reader.read_text(encoding="utf-8")).body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    }
    assert "ordered_events" in reader_names
    definitions = []
    for path in SERVER.rglob("*.py"):
        body = ast.parse(path.read_text(encoding="utf-8")).body
        if any(
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == "ordered_events"
            for node in body
        ):
            definitions.append(path.relative_to(ROOT).as_posix())
    assert definitions == ["server/world/events/reader.py"]
    events_init = SERVER / "world" / "events" / "__init__.py"
    exports = next(
        node.value
        for node in ast.parse(events_init.read_text(encoding="utf-8")).body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "__all__" for target in node.targets)
    )
    assert "ordered_events" in {
        element.value for element in exports.elts if isinstance(element, ast.Constant)
    }


def test_new_modules_depend_in_one_direction():
    def module_names(name: str) -> set[str]:
        return imported(SERVER / "world" / f"{name}.py")

    views = module_names("views")
    assert "server.world.log_state" not in views
    assert "server.world.attribution" not in views

    log_state = module_names("log_state")
    assert "server.world.attribution" not in log_state
    assert "server.world.views" not in log_state

    attribution = module_names("attribution")
    assert "server.world.log_state" not in attribution
    assert "server.world.views" not in attribution

    for name in ("events/__init__", "events/reader", "events/interactions"):
        modules = imported(SERVER / "world" / f"{name}.py")
        assert (
            not {
                "server.world.log_state",
                "server.world.attribution",
                "server.world.views",
            }
            & modules
        )


def test_no_private_round_cache_alias_is_left():
    needle = "_round_events_" + "cached"
    offenders = [
        path.relative_to(ROOT).as_posix()
        for path in SERVER.rglob("*.py")
        if needle in path.read_text(encoding="utf-8")
    ]
    assert offenders == []


def test_plugins_do_not_import_engine_and_tool_contract_is_leaf():
    contract = imported(SERVER / "tool_contract.py")
    assert not any(
        m.startswith(
            (
                "server.engine",
                "server.plugins",
                "server.api",
                "server.interface",
                "server.runtime",
                "server.world",
            )
        )
        for m in contract
    )
    offenders = []
    for path in (SERVER / "plugins").rglob("*.py"):
        if any(m.startswith("server.engine") for m in imported(path)):
            offenders.append(path.relative_to(ROOT).as_posix())
    assert offenders == []
