"""Tests for the process logging configuration."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from server.logging_setup import LOG_FILENAME, configure_logging, resolve_level
from server.runtime.dirs import DataLayout


@pytest.fixture
def layout(tmp_path: Path) -> DataLayout:
    layout = DataLayout(root=tmp_path / "data")
    layout.ensure()
    return layout


@pytest.fixture
def restore_root_logging():
    root = logging.getLogger()
    saved_handlers = list(root.handlers)
    saved_level = root.level
    yield
    for handler in list(root.handlers):
        if getattr(handler, "_origintheater_handler", False):
            root.removeHandler(handler)
            handler.close()
    for handler in saved_handlers:
        if handler not in root.handlers:
            root.addHandler(handler)
    root.setLevel(saved_level)


def owned_handlers() -> list[logging.Handler]:
    return [
        handler
        for handler in logging.getLogger().handlers
        if getattr(handler, "_origintheater_handler", False)
    ]


def test_file_logging_writes_under_the_data_root(layout: DataLayout, restore_root_logging):
    configure_logging(layout, to_file=True, level="DEBUG")

    logging.getLogger("server.test").info("hello from the test")

    text = (layout.logs_dir / LOG_FILENAME).read_text(encoding="utf-8")
    assert "hello from the test" in text
    assert "INFO server.test" in text


def test_configure_is_idempotent(layout: DataLayout, restore_root_logging):
    configure_logging(layout, to_file=False)
    configure_logging(layout, to_file=False)

    assert len(owned_handlers()) == 1


def test_to_file_false_skips_the_file_handler(layout: DataLayout, restore_root_logging):
    configure_logging(layout, to_file=False)

    assert not (layout.logs_dir / LOG_FILENAME).exists()


def test_level_resolution_reads_the_environment(monkeypatch: pytest.MonkeyPatch):
    assert resolve_level("debug") == logging.DEBUG
    monkeypatch.setenv("ORIGINTHEATER_LOG_LEVEL", "warning")
    assert resolve_level() == logging.WARNING
    monkeypatch.setenv("ORIGINTHEATER_LOG_LEVEL", "nonsense")
    assert resolve_level() == logging.INFO
