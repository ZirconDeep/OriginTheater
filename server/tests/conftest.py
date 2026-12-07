"""Fixtures the plugin test modules share.

A test client must stay open for the whole test: used outside its ``with``
block it shuts its event loop down as soon as the block ends, which cancels
the generation a test just started.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from support import make_app, write_credentials

from server.runtime.dirs import DataLayout


@pytest.fixture
def client_for():
    """A factory of test clients, closed only when the test is over."""

    def make(layout: DataLayout, tmp_path: Path, *sources, responder=None) -> TestClient:
        client = TestClient(make_app(layout, tmp_path, responder, plugins=list(sources)))
        client.__enter__()
        opened.append(client)
        return client

    opened: list[TestClient] = []
    yield make
    for client in opened:
        client.__exit__(None, None, None)


@pytest.fixture
def loaded(layout: DataLayout) -> DataLayout:
    """The data root with model credentials, as the generation endpoints need."""
    write_credentials(layout)
    return layout
