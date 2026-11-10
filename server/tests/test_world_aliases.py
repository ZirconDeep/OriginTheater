"""World writes must not bypass reserved paths through filesystem aliases."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from server.runtime.dirs import DataLayout
from server.world import effects
from server.world import events as ev
from server.world.skeleton import create_world, world_dir_name


@pytest.fixture
def layout(tmp_path: Path) -> DataLayout:
    value = DataLayout(root=tmp_path / "data")
    value.ensure()
    return value


@pytest.fixture
def world(layout: DataLayout) -> Path:
    identity = create_world(layout, "雾港")
    return layout.worlds / world_dir_name("雾港", identity.id)


def test_apply_change_set_refuses_a_directory_alias_into_reserved_paths(world: Path):
    target = world / "plot" / "round-01"
    target.mkdir(parents=True)
    alias = world / "alias"
    if os.name == "nt":
        result = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(alias), str(target)],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            pytest.skip(f"junctions are not available: {result.stderr.strip()}")
    else:
        try:
            alias.symlink_to(target, target_is_directory=True)
        except (OSError, NotImplementedError):
            pytest.skip("directory aliases are not available")

    with pytest.raises(ValueError, match="alias"):
        effects.apply_change_set(
            world,
            line="main",
            round_no=1,
            applied=(
                ev.FileOp(
                    path="alias/narrative.md",
                    op="create",
                    content="---\ntype: Character\ntitle: 康\ndescription: 守门人\n---\n\n绕过\n",
                ),
            ),
        )

    assert not (target / "narrative.md").exists()
