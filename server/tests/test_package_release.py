"""Release packaging contract: tag validation, archive contents, modes and checksums."""

from __future__ import annotations

import hashlib
import importlib.util
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "package_release.py"

_spec = importlib.util.spec_from_file_location("package_release", SCRIPT_PATH)
package_release = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(package_release)

REPO_FILES = {
    "pyproject.toml": '[project]\nname = "origintheater"\nversion = "0.1.0"\n',
    "server/app.py": "app = object()\n",
    "server/tests/test_x.py": "def test_x():\n    assert True\n",
    "server/__pycache__/x.pyc": "cached bytecode\n",
    "web/dist/index.html": "<!doctype html>\n",
    "web/src/main.tsx": "export default 0;\n",
    "scripts/apply_update.py": "#!/usr/bin/env python3\n",
    "scripts/start.sh": "#!/usr/bin/env sh\n",
    "scripts/start.ps1": "exit 0\n",
    "start.bat": "@echo off\n",
    "README.md": "# readme\n",
    "README.zh-CN.md": "# readme\n",
    "LICENSE": "AGPL-3.0-or-later\n",
    "uv.lock": "version = 1\n",
    ".python-version": "3.11\n",
}


@pytest.fixture
def repo_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fake repository root with the files packaging requires."""
    root = tmp_path / "repo"
    for rel, text in REPO_FILES.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (root / "scripts" / "start.sh").chmod(0o755)
    monkeypatch.setattr(package_release, "REPO_ROOT", root)
    return root


def run_packaging(monkeypatch: pytest.MonkeyPatch, *args: str) -> None:
    monkeypatch.setattr(sys, "argv", ["package_release.py", *args])
    package_release.main()


@pytest.fixture
def packaged(repo_root: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The output directory of a successful `v0.1.0` packaging run."""
    out_dir = repo_root.parent / "dist-release"
    run_packaging(monkeypatch, "--tag", "v0.1.0", "--out-dir", str(out_dir))
    return out_dir


@pytest.mark.parametrize("tag", ["v9.9.9", "v0.1.0-evil", "../x"])
def test_tags_that_do_not_match_the_project_version_are_rejected(
    repo_root: Path, monkeypatch: pytest.MonkeyPatch, tag: str
) -> None:
    out_dir = repo_root.parent / "dist-release"
    with pytest.raises(SystemExit):
        run_packaging(monkeypatch, "--tag", tag, "--out-dir", str(out_dir))
    assert not out_dir.exists()


def test_archives_hold_the_prebuilt_runtime_only(packaged: Path) -> None:
    top = "OriginTheater-v0.1.0"
    with zipfile.ZipFile(packaged / f"{top}.zip") as archive:
        zip_names = set(archive.namelist())
        zip_start = archive.getinfo(f"{top}/scripts/start.sh")
    with tarfile.open(packaged / f"{top}.tar.gz") as archive:
        tar_members = {member.name: member for member in archive.getmembers()}

    for names in (zip_names, set(tar_members)):
        assert f"{top}/web/dist/index.html" in names
        assert f"{top}/scripts/start.sh" in names
        assert f"{top}/server/app.py" in names
        assert not [name for name in names if "/server/tests/" in name]
        assert not [name for name in names if "/web/src/" in name]
        assert not [name for name in names if "__pycache__" in name]

    assert (zip_start.external_attr >> 16) & 0o111 == 0o111
    assert tar_members[f"{top}/scripts/start.sh"].mode & 0o111 == 0o111


def test_checksum_manifest_matches_the_archives(packaged: Path) -> None:
    top = "OriginTheater-v0.1.0"
    lines = (packaged / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines()

    assert [line.split("  ", 1)[1] for line in lines] == [f"{top}.tar.gz", f"{top}.zip"]
    for line in lines:
        digest, name = line.split("  ", 1)
        assert digest == hashlib.sha256((packaged / name).read_bytes()).hexdigest()
