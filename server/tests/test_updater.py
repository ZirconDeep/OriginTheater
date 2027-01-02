"""Tests for update checking, SHA-256 staging, restart handoff, applier and rollback."""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tarfile
import threading
import time
import zipfile
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.errors import Conflict
from server.main import Server, build_server, main
from server.runtime.dirs import DataLayout
from server.runtime.updater import (
    RESTART_FOR_UPDATE_EXIT_CODE,
    UpdateManager,
    _validate_download_url,
    detect_install_mode,
    is_newer_version,
    parse_version,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_script_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


apply_mod = _load_script_module("apply_update", REPO_ROOT / "scripts" / "apply_update.py")
package_mod = _load_script_module("package_release", REPO_ROOT / "scripts" / "package_release.py")


def _make_prebuilt_install(
    root: Path,
    *,
    version: str = "0.1.0",
    extra_server_file: tuple[str, str] | None = None,
    extra_asset: tuple[str, str] | None = None,
    start_bat: str = "@echo off\r\necho v1\r\n",
) -> Path:
    """Create a realistic prebuilt OriginTheater directory with user data."""
    (root / "server").mkdir(parents=True, exist_ok=True)
    (root / "server" / "__init__.py").write_text(f'VERSION = "{version}"\n', encoding="utf-8")
    if extra_server_file:
        rel, text = extra_server_file
        target = root / "server" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    (root / "web" / "dist" / "assets").mkdir(parents=True, exist_ok=True)
    (root / "web" / "dist" / "index.html").write_text(f"<html>{version}</html>", encoding="utf-8")
    if extra_asset:
        rel, text = extra_asset
        (root / "web" / "dist" / "assets" / rel).write_text(text, encoding="utf-8")

    (root / "scripts").mkdir(parents=True, exist_ok=True)
    (root / "scripts" / "start.sh").write_text("#!/bin/sh\necho start\n", encoding="utf-8")
    (root / "scripts" / "start.ps1").write_text("Write-Host start\r\n", encoding="utf-8")
    (root / "scripts" / "apply_update.py").write_bytes(
        (REPO_ROOT / "scripts" / "apply_update.py").read_bytes()
    )

    (root / ".python-version").write_text("3.11\n", encoding="utf-8")
    (root / "LICENSE").write_text("AGPL\n", encoding="utf-8")
    (root / "README.md").write_text(f"# OriginTheater {version}\n", encoding="utf-8")
    (root / "README.zh-CN.md").write_text(f"# OriginTheater {version}\n", encoding="utf-8")
    (root / "pyproject.toml").write_text(
        f'[project]\nname = "origintheater"\nversion = "{version}"\n', encoding="utf-8"
    )
    (root / "uv.lock").write_text(f"version = 1\n# {version}\n", encoding="utf-8")
    (root / "start.bat").write_bytes(start_bat.encode("utf-8"))
    (root / "release-manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "tag": f"v{version}",
                "version": version,
                "managed_dirs": ["scripts", "server", "web/dist"],
                "managed_files": [
                    ".python-version",
                    "LICENSE",
                    "README.md",
                    "README.zh-CN.md",
                    "pyproject.toml",
                    "release-manifest.json",
                    "start.bat",
                    "uv.lock",
                ],
            }
        ),
        encoding="utf-8",
    )

    # User data & venv that must NEVER be modified or removed.
    (root / "data" / "worlds" / "my-world").mkdir(parents=True, exist_ok=True)
    (root / "data" / "worlds" / "my-world" / "world.json").write_text(
        '{"id": "w1", "name": "Keep Me"}\n', encoding="utf-8"
    )
    (root / "data" / "credentials.json").write_text('{"active": "ollama"}\n', encoding="utf-8")
    (root / "data" / "prompts").mkdir(parents=True, exist_ok=True)
    (root / "data" / "prompts" / "preset.json").write_text(
        '{"schema_version": 2}\n', encoding="utf-8"
    )
    (root / ".venv").mkdir(exist_ok=True)
    (root / ".venv" / "marker.txt").write_text("venv-kept\n", encoding="utf-8")
    (root / "my-personal-notes.txt").write_text("untouched\n", encoding="utf-8")
    return root


def _build_release_files(
    tag: str,
    *,
    pyproject_version: str | None = None,
    extra_entries: dict[str, bytes] | None = None,
    start_bat: bytes = b"@echo off\r\necho v1\r\n",
) -> dict[str, bytes]:
    ver = pyproject_version or tag.lstrip("vV")
    files: dict[str, bytes] = {
        ".python-version": b"3.11\n",
        "LICENSE": b"AGPL\n",
        "README.md": f"# OriginTheater {ver}\n".encode(),
        "README.zh-CN.md": f"# OriginTheater {ver}\n".encode(),
        "pyproject.toml": f'[project]\nname = "origintheater"\nversion = "{ver}"\n'.encode(),
        "uv.lock": f"version = 1\n# {ver}\n".encode(),
        "start.bat": start_bat,
        "scripts/start.sh": f"#!/bin/sh\necho {ver}\n".encode(),
        "scripts/start.ps1": f"Write-Host {ver}\r\n".encode(),
        "scripts/apply_update.py": (REPO_ROOT / "scripts" / "apply_update.py").read_bytes(),
        "server/__init__.py": f'VERSION = "{ver}"\n'.encode(),
        "server/new_module.py": b"VALUE = 42\n",
        "web/dist/index.html": f"<html>{ver}</html>".encode(),
        "web/dist/assets/index-new.js": f"console.log('{ver}')\n".encode(),
        "release-manifest.json": json.dumps(
            {
                "schema_version": 1,
                "tag": tag,
                "version": ver,
                "managed_dirs": ["scripts", "server", "web/dist"],
                "managed_files": [
                    ".python-version",
                    "LICENSE",
                    "README.md",
                    "README.zh-CN.md",
                    "pyproject.toml",
                    "release-manifest.json",
                    "start.bat",
                    "uv.lock",
                ],
            }
        ).encode(),
    }
    if extra_entries:
        files.update(extra_entries)
    return files


def _make_tar_gz_bytes(
    top_dir: str, files: dict[str, bytes], *, symlink: str | None = None
) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for rel, data in sorted(files.items()):
            arcname = f"{top_dir}/{rel}" if top_dir else rel
            info = tarfile.TarInfo(name=arcname)
            info.size = len(data)
            info.mode = 0o755 if rel == "scripts/start.sh" else 0o644
            tf.addfile(info, fileobj=io.BytesIO(data))
        if symlink is not None:
            link = tarfile.TarInfo(name=f"{top_dir}/{symlink}")
            link.type = tarfile.SYMTYPE
            link.linkname = "/etc/passwd"
            tf.addfile(link)
    return buf.getvalue()


def _make_zip_bytes(top_dir: str, files: dict[str, bytes], *, symlink: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel, data in sorted(files.items()):
            arcname = f"{top_dir}/{rel}" if top_dir else rel
            info = zipfile.ZipInfo(arcname)
            info.create_system = 3
            info.external_attr = (0o100644) << 16
            zf.writestr(info, data)
        if symlink is not None:
            info = zipfile.ZipInfo(f"{top_dir}/{symlink}")
            info.create_system = 3
            info.external_attr = (0o120777) << 16
            zf.writestr(info, b"/etc/passwd")
    return buf.getvalue()


def _release_payload(
    tag: str, assets: list[tuple[str, bytes]], *, draft: bool = False
) -> dict[str, Any]:
    return {
        "tag_name": tag,
        "name": f"OriginTheater {tag}",
        "body": "Bug fixes and improvements.",
        "html_url": f"https://github.com/ZirconDeep/OriginTheater/releases/tag/{tag}",
        "published_at": "2027-01-02T00:00:00Z",
        "draft": draft,
        "assets": [
            {
                "name": name,
                "size": len(data),
                "browser_download_url": (
                    f"https://github.com/ZirconDeep/OriginTheater/releases/download/{tag}/{name}"
                ),
            }
            for name, data in assets
        ],
    }


def _mock_http_factory(routes: dict[str, tuple[int, bytes | dict[str, Any]]]):
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        calls.append(url)
        if url not in routes:
            return httpx.Response(404, json={"message": "Not Found"})
        status, body = routes[url]
        if isinstance(body, dict):
            return httpx.Response(status, json=body)
        return httpx.Response(status, content=body, headers={"content-length": str(len(body))})

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport)
    return (lambda: client), calls, client


def _wait_for_stage_phase(
    client: TestClient, expected: set[str], timeout: float = 5.0
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        last = client.get("/api/updates").json()
        if last["phase"] in expected:
            return last
        time.sleep(0.02)
    raise AssertionError(f"Timed out waiting for phase in {expected}, got {last}")


# --- Version & mode helpers --------------------------------------------------


def test_semver_comparison_handles_multi_digit_and_prerelease():
    assert is_newer_version("0.1.0", "v0.2.0")
    assert is_newer_version("0.2.0", "v0.10.0")
    assert not is_newer_version("0.10.0", "0.2.0")
    assert not is_newer_version("0.1.0", "v0.1.0")
    assert is_newer_version("1.0.0-rc.1", "1.0.0-rc.2")
    assert is_newer_version("1.0.0-rc.2", "1.0.0")
    assert not is_newer_version("1.0.0", "1.0.0-rc.9")
    assert parse_version("v1.2.3+build.5") == parse_version("1.2.3")
    with pytest.raises(ValueError):
        parse_version("not-a-version")


def test_detect_install_mode(tmp_path: Path):
    prebuilt = _make_prebuilt_install(tmp_path / "prebuilt")
    assert detect_install_mode(prebuilt) == "prebuilt"

    git_dir = tmp_path / "git-repo"
    (git_dir / ".git").mkdir(parents=True)
    assert detect_install_mode(git_dir) == "source"

    web_src = tmp_path / "web-src"
    (web_src / "web" / "src").mkdir(parents=True)
    (web_src / "web" / "package.json").write_text("{}", encoding="utf-8")
    assert detect_install_mode(web_src) == "source"


# --- API & UpdateManager flows -----------------------------------------------


def test_get_updates_never_makes_network_calls(tmp_path: Path):
    app_root = _make_prebuilt_install(tmp_path / "app")
    factory, calls, _ = _mock_http_factory({})
    app = create_app(
        layout=DataLayout(root=app_root / "data"),
        web_dist=app_root / "web" / "dist",
        app_root=app_root,
        update_http_client=factory,
        supervised=True,
        update_platform="linux",
    )
    with TestClient(app) as client:
        res = client.get("/api/updates")
        assert res.status_code == 200
        body = res.json()
        assert body["install_mode"] == "prebuilt"
        assert body["supervised"] is True
        assert body["phase"] == "idle"
        assert body["checked_at"] is None
        assert calls == []


def test_check_handles_404_and_draft_and_http_errors(tmp_path: Path):
    app_root = _make_prebuilt_install(tmp_path / "app")
    latest_url = "https://api.github.com/repos/ZirconDeep/OriginTheater/releases/latest"

    factory_404, calls_404, _ = _mock_http_factory({latest_url: (404, {"message": "Not Found"})})
    app_404 = create_app(
        layout=DataLayout(root=app_root / "data"),
        web_dist=app_root / "web" / "dist",
        app_root=app_root,
        update_http_client=factory_404,
        supervised=True,
    )
    with TestClient(app_404) as client:
        res = client.post("/api/updates/check")
        assert res.status_code == 200
        data = res.json()
        assert data["phase"] == "idle"
        assert data["update_available"] is False
        assert data["latest"] is None
        assert data["check_notice"]
        assert calls_404 == [latest_url]

    factory_500, _, _ = _mock_http_factory({latest_url: (503, {"message": "down"})})
    app_500 = create_app(
        layout=DataLayout(root=app_root / "data"),
        web_dist=app_root / "web" / "dist",
        app_root=app_root,
        update_http_client=factory_500,
        supervised=True,
    )
    with TestClient(app_500) as client:
        res = client.post("/api/updates/check")
        assert res.status_code == 502
        assert res.json()["code"] == "update_failed"


@pytest.mark.parametrize("platform_name,ext", [("linux", "tar.gz"), ("win32", "zip")])
def test_check_stage_and_apply_supervised_flow(tmp_path: Path, platform_name: str, ext: str):
    app_root = _make_prebuilt_install(tmp_path / "app", version="0.1.0")
    tag = "v0.2.0"
    asset_name = f"OriginTheater-{tag}.{ext}"
    files = _build_release_files(tag)
    archive_bytes = (
        _make_tar_gz_bytes(f"OriginTheater-{tag}", files)
        if ext == "tar.gz"
        else _make_zip_bytes(f"OriginTheater-{tag}", files)
    )
    digest = hashlib.sha256(archive_bytes).hexdigest()
    sums_bytes = f"{digest}  {asset_name}\n".encode()

    latest_url = "https://api.github.com/repos/ZirconDeep/OriginTheater/releases/latest"
    dl_base = f"https://github.com/ZirconDeep/OriginTheater/releases/download/{tag}"
    release_body = _release_payload(
        tag, [(asset_name, archive_bytes), ("SHA256SUMS.txt", sums_bytes)]
    )
    factory, _, _ = _mock_http_factory(
        {
            latest_url: (200, release_body),
            f"{dl_base}/SHA256SUMS.txt": (200, sums_bytes),
            f"{dl_base}/{asset_name}": (200, archive_bytes),
        }
    )

    restarted = False

    def trigger_restart() -> None:
        nonlocal restarted
        restarted = True

    app = create_app(
        layout=DataLayout(root=app_root / "data"),
        web_dist=app_root / "web" / "dist",
        app_root=app_root,
        update_http_client=factory,
        request_restart=trigger_restart,
        supervised=True,
        update_platform=platform_name,
    )
    with TestClient(app) as client:
        checked = client.post("/api/updates/check")
        assert checked.status_code == 200
        body = checked.json()
        assert body["phase"] == "idle"
        assert body["update_available"] is True
        assert body["latest"]["asset_name"] == asset_name
        assert body["latest"]["downloadable"] is True

        staged_resp = client.post("/api/updates/stage")
        assert staged_resp.status_code == 202
        ready = _wait_for_stage_phase(client, {"ready", "error"})
        assert ready["phase"] == "ready", ready
        # Re-checking while staged must return phase="ready" (not "checking").
        rechecked = client.post("/api/updates/check")
        assert rechecked.status_code == 200
        assert rechecked.json()["phase"] == "ready"
        assert ready["staged"]["version"] == "0.2.0"
        assert ready["staged"]["sha256"] == digest
        assert ready["staged"]["apply_requested"] is False
        assert (app_root / ".update" / "apply.py").is_file()
        assert (app_root / ".update" / "pending.json").is_file()

        # Apply fails with 409 when a world generation or plugin action is active.
        app.state.generation.runs.begin("world-1")
        busy_resp = client.post("/api/updates/apply")
        assert busy_resp.status_code == 409
        assert busy_resp.json()["details"]["reason"] == "busy"
        app.state.generation.runs.end("world-1")

        plugin_cancel = asyncio.Event()
        app.state.plugin_host._button_cancels[("demo", "run", "w1", 1)] = plugin_cancel
        try:
            plugin_busy = client.post("/api/updates/apply")
            assert plugin_busy.status_code == 409
            assert plugin_busy.json()["details"]["reason"] == "busy"
        finally:
            app.state.plugin_host._button_cancels.clear()

        apply_resp = client.post("/api/updates/apply")
        assert apply_resp.status_code == 202
        assert apply_resp.json() == {
            "restarting": True,
            "supervised": True,
            "target_version": "0.2.0",
            "tag": "v0.2.0",
        }
        pending = json.loads((app_root / ".update" / "pending.json").read_text(encoding="utf-8"))
        assert pending["apply_requested"] is True
        assert apply_mod.has_pending_apply(app_root) is True

        # Wait past the 250ms restart delay so the callback runs.
        deadline = time.monotonic() + 2.0
        while not restarted and time.monotonic() < deadline:
            time.sleep(0.02)
        assert restarted is True


def test_apply_unsupervised_marks_pending_without_restarting(tmp_path: Path):
    app_root = _make_prebuilt_install(tmp_path / "app", version="0.1.0")
    tag = "v0.2.0"
    asset_name = f"OriginTheater-{tag}.tar.gz"
    archive_bytes = _make_tar_gz_bytes(f"OriginTheater-{tag}", _build_release_files(tag))
    sums_bytes = f"{hashlib.sha256(archive_bytes).hexdigest()}  {asset_name}\n".encode()
    latest_url = "https://api.github.com/repos/ZirconDeep/OriginTheater/releases/latest"
    dl_base = f"https://github.com/ZirconDeep/OriginTheater/releases/download/{tag}"
    release_body = _release_payload(
        tag, [(asset_name, archive_bytes), ("SHA256SUMS.txt", sums_bytes)]
    )
    factory, _, _ = _mock_http_factory(
        {
            latest_url: (200, release_body),
            f"{dl_base}/SHA256SUMS.txt": (200, sums_bytes),
            f"{dl_base}/{asset_name}": (200, archive_bytes),
        }
    )
    restarted = False

    def mark_restarted() -> None:
        nonlocal restarted
        restarted = True

    app = create_app(
        layout=DataLayout(root=app_root / "data"),
        web_dist=app_root / "web" / "dist",
        app_root=app_root,
        update_http_client=factory,
        request_restart=mark_restarted,
        supervised=False,
        update_platform="linux",
    )
    with TestClient(app) as client:
        assert client.post("/api/updates/check").status_code == 200
        assert client.post("/api/updates/stage").status_code == 202
        assert _wait_for_stage_phase(client, {"ready"})["phase"] == "ready"

        res = client.post("/api/updates/apply")
        assert res.status_code == 202
        assert res.json()["restarting"] is False
        assert res.json()["supervised"] is False
        assert restarted is False
        assert apply_mod.has_pending_apply(app_root) is True


def test_source_mode_can_check_but_refuses_stage_and_apply(tmp_path: Path):
    source_root = tmp_path / "repo"
    (source_root / ".git").mkdir(parents=True)
    tag = "v0.2.0"
    latest_url = "https://api.github.com/repos/ZirconDeep/OriginTheater/releases/latest"
    factory, _, _ = _mock_http_factory(
        {latest_url: (200, _release_payload(tag, [(f"OriginTheater-{tag}.tar.gz", b"x")]))}
    )
    app = create_app(
        layout=DataLayout(root=source_root / "data"),
        web_dist=source_root / "web" / "dist",
        app_root=source_root,
        update_http_client=factory,
        supervised=True,
        update_platform="linux",
    )
    with TestClient(app) as client:
        checked = client.post("/api/updates/check")
        assert checked.status_code == 200
        assert checked.json()["install_mode"] == "source"
        assert checked.json()["update_available"] is True

        stage = client.post("/api/updates/stage")
        assert stage.status_code == 409
        assert stage.json()["details"]["reason"] == "source_mode"

        apply_res = client.post("/api/updates/apply")
        assert apply_res.status_code == 409
        assert apply_res.json()["details"]["reason"] == "source_mode"


def test_stage_rejects_sha256_mismatch(tmp_path: Path):
    app_root = _make_prebuilt_install(tmp_path / "app")
    tag = "v0.2.0"
    asset_name = f"OriginTheater-{tag}.tar.gz"
    archive_bytes = _make_tar_gz_bytes(f"OriginTheater-{tag}", _build_release_files(tag))
    bad_sums = f"{'0' * 64}  {asset_name}\n".encode()
    latest_url = "https://api.github.com/repos/ZirconDeep/OriginTheater/releases/latest"
    dl_base = f"https://github.com/ZirconDeep/OriginTheater/releases/download/{tag}"
    bad_release = _release_payload(
        tag, [(asset_name, archive_bytes), ("SHA256SUMS.txt", bad_sums)]
    )
    factory, _, _ = _mock_http_factory(
        {
            latest_url: (200, bad_release),
            f"{dl_base}/SHA256SUMS.txt": (200, bad_sums),
            f"{dl_base}/{asset_name}": (200, archive_bytes),
        }
    )
    app = create_app(
        layout=DataLayout(root=app_root / "data"),
        web_dist=app_root / "web" / "dist",
        app_root=app_root,
        update_http_client=factory,
        supervised=True,
        update_platform="linux",
    )
    with TestClient(app) as client:
        assert client.post("/api/updates/check").status_code == 200
        assert client.post("/api/updates/stage").status_code == 202
        errored = _wait_for_stage_phase(client, {"error", "ready"})
        assert errored["phase"] == "error"
        assert "SHA-256" in errored["error"]
        assert not (app_root / ".update" / "pending.json").exists()


@pytest.mark.parametrize(
    "bad_archive_kind",
    ["traversal", "symlink", "protected_data", "version_mismatch"],
)
def test_stage_rejects_malicious_or_mismatched_archives(tmp_path: Path, bad_archive_kind: str):
    app_root = _make_prebuilt_install(tmp_path / "app")
    tag = "v0.2.0"
    asset_name = f"OriginTheater-{tag}.tar.gz"
    if bad_archive_kind == "traversal":
        files = _build_release_files(tag, extra_entries={"../escape.txt": b"evil"})
        archive_bytes = _make_tar_gz_bytes(f"OriginTheater-{tag}", files)
    elif bad_archive_kind == "symlink":
        archive_bytes = _make_tar_gz_bytes(
            f"OriginTheater-{tag}", _build_release_files(tag), symlink="server/evil_link"
        )
    elif bad_archive_kind == "protected_data":
        files = _build_release_files(tag, extra_entries={"data/credentials.json": b"hacked"})
        archive_bytes = _make_tar_gz_bytes(f"OriginTheater-{tag}", files)
    else:
        files = _build_release_files(tag, pyproject_version="0.9.9")
        archive_bytes = _make_tar_gz_bytes(f"OriginTheater-{tag}", files)

    sums_bytes = f"{hashlib.sha256(archive_bytes).hexdigest()}  {asset_name}\n".encode()
    latest_url = "https://api.github.com/repos/ZirconDeep/OriginTheater/releases/latest"
    dl_base = f"https://github.com/ZirconDeep/OriginTheater/releases/download/{tag}"
    release_body = _release_payload(
        tag, [(asset_name, archive_bytes), ("SHA256SUMS.txt", sums_bytes)]
    )
    factory, _, _ = _mock_http_factory(
        {
            latest_url: (200, release_body),
            f"{dl_base}/SHA256SUMS.txt": (200, sums_bytes),
            f"{dl_base}/{asset_name}": (200, archive_bytes),
        }
    )
    app = create_app(
        layout=DataLayout(root=app_root / "data"),
        web_dist=app_root / "web" / "dist",
        app_root=app_root,
        update_http_client=factory,
        supervised=True,
        update_platform="linux",
    )
    with TestClient(app) as client:
        assert client.post("/api/updates/check").status_code == 200
        assert client.post("/api/updates/stage").status_code == 202
        errored = _wait_for_stage_phase(client, {"error", "ready"})
        assert errored["phase"] == "error"
        assert not (app_root / ".update" / "pending.json").exists()
        creds = (app_root / "data" / "credentials.json").read_text(encoding="utf-8")
        assert creds == '{"active": "ollama"}\n'


def test_discard_and_persisted_stage_and_result_dismiss(tmp_path: Path):
    app_root = _make_prebuilt_install(tmp_path / "app", version="0.1.0")
    tag = "v0.2.0"
    asset_name = f"OriginTheater-{tag}.tar.gz"
    archive_bytes = _make_tar_gz_bytes(f"OriginTheater-{tag}", _build_release_files(tag))
    sums_bytes = f"{hashlib.sha256(archive_bytes).hexdigest()}  {asset_name}\n".encode()
    latest_url = "https://api.github.com/repos/ZirconDeep/OriginTheater/releases/latest"
    dl_base = f"https://github.com/ZirconDeep/OriginTheater/releases/download/{tag}"
    release_body = _release_payload(
        tag, [(asset_name, archive_bytes), ("SHA256SUMS.txt", sums_bytes)]
    )
    factory, _, _ = _mock_http_factory(
        {
            latest_url: (200, release_body),
            f"{dl_base}/SHA256SUMS.txt": (200, sums_bytes),
            f"{dl_base}/{asset_name}": (200, archive_bytes),
        }
    )
    app = create_app(
        layout=DataLayout(root=app_root / "data"),
        web_dist=app_root / "web" / "dist",
        app_root=app_root,
        update_http_client=factory,
        supervised=True,
        update_platform="linux",
    )
    with TestClient(app) as client:
        assert client.post("/api/updates/check").status_code == 200
        assert client.post("/api/updates/stage").status_code == 202
        assert _wait_for_stage_phase(client, {"ready"})["phase"] == "ready"

    # A new UpdateManager restores the ready state from pending.json.
    restored = UpdateManager(
        app_root=app_root,
        current_version="0.1.0",
        http_client=factory,
        supervised=True,
    )
    assert restored.snapshot()["phase"] == "ready"
    assert restored.snapshot()["staged"]["version"] == "0.2.0"

    # Discarding cleans staging & pending.json.
    asyncio.run(restored.cancel_or_discard())
    assert restored.snapshot()["phase"] == "idle"
    assert not (app_root / ".update" / "pending.json").exists()

    # Result banner is readable and dismissible.
    (app_root / ".update").mkdir(parents=True, exist_ok=True)
    (app_root / ".update" / "last_result.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "status": "applied",
                "from_version": "0.1.0",
                "to_version": "0.2.0",
                "error": None,
                "at": "2027-01-02T03:00:00Z",
            }
        ),
        encoding="utf-8",
    )
    with TestClient(app) as client:
        assert client.get("/api/updates").json()["last_result"]["status"] == "applied"
        dismissed = client.delete("/api/updates/result")
        assert dismissed.status_code == 200
        assert dismissed.json()["last_result"] is None


def test_main_exits_with_restart_code_when_update_restart_requested(monkeypatch):
    def fake_run(self: Server) -> None:
        self.request_restart()

    monkeypatch.setattr(Server, "run", fake_run)
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == RESTART_FOR_UPDATE_EXIT_CODE


# --- Standalone apply_update.py: apply, commit, rollback ---------------------


def _stage_dir_for_apply(
    app_root: Path,
    *,
    tag: str = "v0.2.0",
    from_version: str = "0.1.0",
    start_bat: bytes = b"@echo off\r\necho v1\r\n",
) -> Path:
    staged_root = app_root / ".update" / "staging" / "extracted" / f"OriginTheater-{tag}"
    for rel, data in _build_release_files(tag, start_bat=start_bat).items():
        target = staged_root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    (app_root / ".update" / "pending.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "tag": tag,
                "version": tag.lstrip("v"),
                "from_version": from_version,
                "apply_requested": True,
                "staged_app_dir": f"staging/extracted/OriginTheater-{tag}",
            }
        ),
        encoding="utf-8",
    )
    return staged_root


def test_applier_replaces_managed_files_removes_stale_and_preserves_data(tmp_path: Path):
    app_root = _make_prebuilt_install(
        tmp_path / "app",
        version="0.1.0",
        extra_server_file=("obsolete.py", "OLD = True\n"),
        extra_asset=("index-old.js", "console.log('old')\n"),
    )
    _stage_dir_for_apply(app_root, tag="v0.2.0")

    assert apply_mod.main(["--has-pending", "--root", str(app_root)]) == 0
    assert apply_mod.main(["--apply", "--root", str(app_root)]) == 0

    # New files are in place, stale files are gone.
    assert 'VERSION = "0.2.0"' in (app_root / "server" / "__init__.py").read_text(encoding="utf-8")
    assert (app_root / "server" / "new_module.py").is_file()
    assert not (app_root / "server" / "obsolete.py").exists()
    assert (app_root / "web" / "dist" / "assets" / "index-new.js").is_file()
    assert not (app_root / "web" / "dist" / "assets" / "index-old.js").exists()
    assert 'version = "0.2.0"' in (app_root / "pyproject.toml").read_text(encoding="utf-8")
    if os.name != "nt":
        assert (app_root / "scripts" / "start.sh").stat().st_mode & 0o111

    # User data, venv, and custom files are untouched.
    assert (app_root / "data" / "worlds" / "my-world" / "world.json").is_file()
    creds = (app_root / "data" / "credentials.json").read_text(encoding="utf-8")
    assert creds == '{"active": "ollama"}\n'
    assert (app_root / "data" / "prompts" / "preset.json").is_file()
    assert (app_root / ".venv" / "marker.txt").read_text(encoding="utf-8") == "venv-kept\n"
    assert (app_root / "my-personal-notes.txt").read_text(encoding="utf-8") == "untouched\n"

    # Backup stays until --commit.
    assert (app_root / ".update" / "backup" / "backup-manifest.json").is_file()
    assert apply_mod.main(["--commit", "--root", str(app_root)]) == 0
    assert not (app_root / ".update" / "backup").exists()
    assert not (app_root / ".update" / "staging").exists()

    result = json.loads((app_root / ".update" / "last_result.json").read_text(encoding="utf-8"))
    assert result["status"] == "applied"
    assert result["from_version"] == "0.1.0"
    assert result["to_version"] == "0.2.0"
    assert result["error"] is None


def test_applier_rollback_restores_previous_version_and_preserves_data(tmp_path: Path):
    app_root = _make_prebuilt_install(
        tmp_path / "app",
        version="0.1.0",
        extra_server_file=("obsolete.py", "OLD = True\n"),
        extra_asset=("index-old.js", "console.log('old')\n"),
        start_bat="@echo off\r\necho v1\r\n",
    )
    _stage_dir_for_apply(app_root, tag="v0.2.0", start_bat=b"@echo off\r\necho v2\r\n")

    assert apply_mod.main(["--apply", "--root", str(app_root)]) == 0
    assert 'VERSION = "0.2.0"' in (app_root / "server" / "__init__.py").read_text(encoding="utf-8")
    assert b"echo v2" in (app_root / "start.bat").read_bytes()

    # Simulate launcher rollback after failed uv sync or health check.
    assert apply_mod.main(["--rollback", "--root", str(app_root), "--reason", "健康检查超时"]) == 0

    assert 'VERSION = "0.1.0"' in (app_root / "server" / "__init__.py").read_text(encoding="utf-8")
    assert (app_root / "server" / "obsolete.py").read_text(encoding="utf-8") == "OLD = True\n"
    assert not (app_root / "server" / "new_module.py").exists()
    assert (app_root / "web" / "dist" / "assets" / "index-old.js").is_file()
    assert not (app_root / "web" / "dist" / "assets" / "index-new.js").exists()
    assert b"echo v1" in (app_root / "start.bat").read_bytes()
    creds = (app_root / "data" / "credentials.json").read_text(encoding="utf-8")
    assert creds == '{"active": "ollama"}\n'

    result = json.loads((app_root / ".update" / "last_result.json").read_text(encoding="utf-8"))
    assert result["status"] == "rolled_back"
    assert result["from_version"] == "0.1.0"
    assert result["to_version"] == "0.2.0"
    assert result["error"] == "健康检查超时"
    assert not (app_root / ".update" / "backup").exists()


def test_applier_refuses_source_checkout_and_protected_manifest(tmp_path: Path):
    source_root = _make_prebuilt_install(tmp_path / "src-app")
    (source_root / ".git").mkdir()
    _stage_dir_for_apply(source_root)
    assert apply_mod.has_pending_apply(source_root) is False
    assert apply_mod.main(["--apply", "--root", str(source_root)]) == 1

    bad_root = _make_prebuilt_install(tmp_path / "bad-manifest")
    staged = _stage_dir_for_apply(bad_root)
    (staged / "release-manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "managed_dirs": ["data", "server"],
                "managed_files": ["pyproject.toml"],
            }
        ),
        encoding="utf-8",
    )
    assert apply_mod.main(["--apply", "--root", str(bad_root)]) == 1
    assert 'VERSION = "0.1.0"' in (bad_root / "server" / "__init__.py").read_text(encoding="utf-8")


def test_applier_mid_swap_failure_auto_rolls_back(tmp_path: Path, monkeypatch):
    app_root = _make_prebuilt_install(tmp_path / "app", version="0.1.0")
    _stage_dir_for_apply(app_root, tag="v0.2.0")

    real_move = apply_mod._move_path
    failed_once = False

    def flaky_move(src: Path, dst: Path) -> None:
        nonlocal failed_once
        if not failed_once and dst == (app_root / "web" / "dist").resolve():
            failed_once = True
            raise OSError("simulated disk error")
        real_move(src, dst)

    monkeypatch.setattr(apply_mod, "_move_path", flaky_move)
    assert apply_mod.main(["--apply", "--root", str(app_root)]) == 1

    # Original server/ and web/dist/ were automatically restored.
    assert 'VERSION = "0.1.0"' in (app_root / "server" / "__init__.py").read_text(encoding="utf-8")
    index_html = (app_root / "web" / "dist" / "index.html").read_text(encoding="utf-8")
    assert "<html>0.1.0</html>" in index_html
    result = json.loads((app_root / ".update" / "last_result.json").read_text(encoding="utf-8"))
    assert result["status"] == "rolled_back"
    assert "simulated disk error" in (result["error"] or "")


def test_package_release_includes_applier_and_manifest():
    manifest = json.loads(package_mod._build_release_manifest("v0.1.0", "0.1.0").decode("utf-8"))
    assert manifest["schema_version"] == 1
    assert manifest["managed_dirs"] == ["scripts", "server", "web/dist"]
    assert "release-manifest.json" in manifest["managed_files"]
    assert "scripts/apply_update.py" in package_mod.SCRIPT_FILES
    assert sys.version_info >= (3, 11)


# --- Review regression tests -------------------------------------------------


def test_download_url_validation_and_hop_by_hop_redirect_rejection(tmp_path: Path):
    _validate_download_url(
        "https://objects.githubusercontent.com/release/a.tar.gz",
        custom_api_url=None,
    )
    _validate_download_url(
        "http://127.0.0.1:9999/assets/a.tar.gz",
        custom_api_url="http://127.0.0.1:9999/releases/latest",
    )
    with pytest.raises(ValueError):
        _validate_download_url("https://raw.githubusercontent.com/a/b", custom_api_url=None)
    with pytest.raises(ValueError):
        _validate_download_url("https://user:pass@github.com/a.tar.gz", custom_api_url=None)
    with pytest.raises(ValueError):
        _validate_download_url(
            "http://127.0.0.1:8765/api/worlds",
            custom_api_url="http://127.0.0.1:9999/releases/latest",
        )

    app_root = _make_prebuilt_install(tmp_path / "app")
    tag = "v0.2.0"
    asset_name = f"OriginTheater-{tag}.tar.gz"
    latest_url = "https://api.github.com/repos/ZirconDeep/OriginTheater/releases/latest"
    dl_base = f"https://github.com/ZirconDeep/OriginTheater/releases/download/{tag}"
    evil_url = "https://evil.example/payload.tar.gz"
    sums_bytes = f"{'a' * 64}  {asset_name}\n".encode()
    calls: list[str] = []

    def redirect_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        calls.append(url)
        if url == latest_url:
            return httpx.Response(
                200,
                json=_release_payload(
                    tag, [(asset_name, b"x"), ("SHA256SUMS.txt", sums_bytes)]
                ),
            )
        if url == f"{dl_base}/SHA256SUMS.txt":
            return httpx.Response(200, content=sums_bytes)
        if url == f"{dl_base}/{asset_name}":
            return httpx.Response(302, headers={"location": evil_url})
        return httpx.Response(200, content=b"should-never-be-fetched")

    client_obj = httpx.AsyncClient(transport=httpx.MockTransport(redirect_handler))
    app = create_app(
        layout=DataLayout(root=app_root / "data"),
        web_dist=app_root / "web" / "dist",
        app_root=app_root,
        update_http_client=lambda: client_obj,
        supervised=True,
        update_platform="linux",
    )
    with TestClient(app) as client:
        assert client.post("/api/updates/check").status_code == 200
        assert client.post("/api/updates/stage").status_code == 202
        errored = _wait_for_stage_phase(client, {"error", "ready"})
        assert errored["phase"] == "error"
        assert "不受信任" in (errored["error"] or "")
        # The untrusted redirect target must NEVER have been requested.
        assert evil_url not in calls


def test_draft_release_sanitized_html_url_and_missing_checksums(tmp_path: Path):
    app_root = _make_prebuilt_install(tmp_path / "app")
    tag = "v0.2.0"
    latest_url = "https://api.github.com/repos/ZirconDeep/OriginTheater/releases/latest"

    # Draft release is treated as no published release.
    draft_factory, _, _ = _mock_http_factory(
        {latest_url: (200, _release_payload(tag, [], draft=True))}
    )
    draft_app = create_app(
        layout=DataLayout(root=app_root / "data"),
        web_dist=app_root / "web" / "dist",
        app_root=app_root,
        update_http_client=draft_factory,
        supervised=True,
    )
    with TestClient(draft_app) as client:
        res = client.post("/api/updates/check")
        assert res.status_code == 200
        assert res.json()["phase"] == "idle"
        assert res.json()["latest"] is None
        assert res.json()["check_notice"]

    # javascript: html_url is stripped; missing SHA256SUMS.txt yields 409 checksums_missing.
    payload = _release_payload(tag, [(f"OriginTheater-{tag}.tar.gz", b"data")])
    payload["html_url"] = "javascript:alert(1)"
    factory, _, _ = _mock_http_factory({latest_url: (200, payload)})
    app = create_app(
        layout=DataLayout(root=app_root / "data"),
        web_dist=app_root / "web" / "dist",
        app_root=app_root,
        update_http_client=factory,
        supervised=True,
        update_platform="linux",
    )
    with TestClient(app) as client:
        checked = client.post("/api/updates/check")
        assert checked.status_code == 200
        assert checked.json()["latest"]["html_url"] == ""
        assert checked.json()["latest"]["downloadable"] is False

        stage = client.post("/api/updates/stage")
        assert stage.status_code == 409
        assert stage.json()["details"]["reason"] == "checksums_missing"


@pytest.mark.parametrize("kind", ["zip_symlink", "case_data"])
def test_stage_rejects_zip_symlink_and_case_variant_protected_dir(tmp_path: Path, kind: str):
    app_root = _make_prebuilt_install(tmp_path / "app")
    tag = "v0.2.0"
    asset_name = f"OriginTheater-{tag}.zip"
    if kind == "zip_symlink":
        archive_bytes = _make_zip_bytes(
            f"OriginTheater-{tag}", _build_release_files(tag), symlink="server/evil_link"
        )
    else:
        archive_bytes = _make_zip_bytes(
            f"OriginTheater-{tag}",
            _build_release_files(tag, extra_entries={"DATA/credentials.json": b"hacked"}),
        )
    sums_bytes = f"{hashlib.sha256(archive_bytes).hexdigest()}  {asset_name}\n".encode()
    latest_url = "https://api.github.com/repos/ZirconDeep/OriginTheater/releases/latest"
    dl_base = f"https://github.com/ZirconDeep/OriginTheater/releases/download/{tag}"
    release_body = _release_payload(
        tag, [(asset_name, archive_bytes), ("SHA256SUMS.txt", sums_bytes)]
    )
    factory, _, _ = _mock_http_factory(
        {
            latest_url: (200, release_body),
            f"{dl_base}/SHA256SUMS.txt": (200, sums_bytes),
            f"{dl_base}/{asset_name}": (200, archive_bytes),
        }
    )
    app = create_app(
        layout=DataLayout(root=app_root / "data"),
        web_dist=app_root / "web" / "dist",
        app_root=app_root,
        update_http_client=factory,
        supervised=True,
        update_platform="win32",
    )
    with TestClient(app) as client:
        assert client.post("/api/updates/check").status_code == 200
        assert client.post("/api/updates/stage").status_code == 202
        errored = _wait_for_stage_phase(client, {"error", "ready"})
        assert errored["phase"] == "error"


async def test_check_cancellation_recovers_phase_and_blocks_cancel_while_checking(tmp_path: Path):
    app_root = _make_prebuilt_install(tmp_path / "app")
    entered = asyncio.Event()
    release_wait = asyncio.Event()

    class SlowTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            entered.set()
            await release_wait.wait()
            return httpx.Response(404, json={"message": "Not Found"})

    client = httpx.AsyncClient(transport=SlowTransport())
    manager = UpdateManager(
        app_root=app_root,
        current_version="0.1.0",
        http_client=lambda: client,
        supervised=True,
    )
    check_task = asyncio.create_task(manager.check())
    await entered.wait()
    assert manager.snapshot()["phase"] == "checking"

    # cancel_or_discard must reject while check() is active.
    with pytest.raises(Conflict) as exc:
        await manager.cancel_or_discard()
    assert exc.value.details["reason"] == "update_in_progress"

    # Cancelling check() must restore phase to idle rather than wedging in checking.
    check_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await check_task
    assert manager.snapshot()["phase"] == "idle"
    await client.aclose()


async def test_cancel_during_extraction_waits_for_worker_thread_before_cleanup(
    tmp_path: Path, monkeypatch
):
    app_root = _make_prebuilt_install(tmp_path / "app")
    tag = "v0.2.0"
    asset_name = f"OriginTheater-{tag}.tar.gz"
    archive_bytes = _make_tar_gz_bytes(f"OriginTheater-{tag}", _build_release_files(tag))
    sums_bytes = f"{hashlib.sha256(archive_bytes).hexdigest()}  {asset_name}\n".encode()
    latest_url = "https://api.github.com/repos/ZirconDeep/OriginTheater/releases/latest"
    dl_base = f"https://github.com/ZirconDeep/OriginTheater/releases/download/{tag}"
    release_body = _release_payload(
        tag, [(asset_name, archive_bytes), ("SHA256SUMS.txt", sums_bytes)]
    )
    factory, _, http_client = _mock_http_factory(
        {
            latest_url: (200, release_body),
            f"{dl_base}/SHA256SUMS.txt": (200, sums_bytes),
            f"{dl_base}/{asset_name}": (200, archive_bytes),
        }
    )

    extract_started = threading.Event()
    worker_exited = threading.Event()

    def slow_extract(archive_path, extract_root, *, tag, cancel_event=None):
        extract_started.set()
        assert cancel_event is not None
        assert cancel_event.wait(timeout=5.0)
        worker_exited.set()
        raise RuntimeError("cancelled")

    monkeypatch.setattr("server.runtime.updater._extract_archive_safely", slow_extract)
    manager = UpdateManager(
        app_root=app_root,
        current_version="0.1.0",
        http_client=factory,
        supervised=True,
        platform="linux",
    )
    await manager.check()
    manager.start_stage()

    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, lambda: extract_started.wait(timeout=5.0))
    assert extract_started.is_set()

    snapshot = await manager.cancel_or_discard()
    # Extraction thread must have exited BEFORE cancel_or_discard returned.
    assert worker_exited.is_set()
    assert snapshot["phase"] == "idle"
    assert not (app_root / ".update" / "staging").exists()
    await http_client.aclose()


def test_build_server_wires_restart_hook_and_restarting_blocks_writes(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setenv("ORIGINTHEATER_DATA_DIR", str(tmp_path / "data"))
    server = build_server()
    server.config.load()
    loaded_app = server.config.loaded_app
    while not hasattr(loaded_app, "state") and hasattr(loaded_app, "app"):
        loaded_app = loaded_app.app
    assert loaded_app.state.updater._request_restart is not None

    # Invoking the wired callback marks the exact Server instance for exit code 75.
    loaded_app.state.updater._request_restart()
    assert server.restart_requested is True
    assert server.should_exit is True

    # While restarting, local mutating API calls get 409 while safe GETs stay open,
    # and cross-site / foreign-host writes still hit LocalGuardMiddleware (403) first.
    loaded_app.state.updater._phase = "restarting"
    with TestClient(loaded_app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/updates").status_code == 200
        write_res = client.post("/api/worlds", json={"name": "Blocked"})
        assert write_res.status_code == 409
        assert write_res.json()["details"]["reason"] == "update_restarting"

        cross_site = client.post(
            "/api/worlds",
            json={"name": "Evil"},
            headers={"Host": "127.0.0.1:8765", "Origin": "https://evil.example"},
        )
        assert cross_site.status_code == 403
        assert cross_site.json()["code"] == "forbidden"

        foreign_host = client.post(
            "/api/worlds",
            json={"name": "Evil"},
            headers={"Host": "evil.example"},
        )
        assert foreign_host.status_code == 403
        assert foreign_host.json()["code"] == "forbidden"


def test_applier_rejects_symlinks_corrupt_manifest_and_retries_rollback_idempotently(
    tmp_path: Path,
):
    # 1. Symlink inside root pointing to data/ must be rejected without touching data/.
    if os.name != "nt":
        sym_root = _make_prebuilt_install(tmp_path / "sym-app")
        shutil.rmtree(sym_root / "server")
        os.symlink(sym_root / "data", sym_root / "server")
        _stage_dir_for_apply(sym_root)
        assert apply_mod.main(["--apply", "--root", str(sym_root)]) == 1
        assert (sym_root / "data" / "credentials.json").is_file()
        assert not (sym_root / ".update" / "pending.json").exists()
        res = json.loads((sym_root / ".update" / "last_result.json").read_text(encoding="utf-8"))
        assert res["status"] == "failed"

    # 2. Corrupt release-manifest.json fails pre-check, clears pending.json & staging/.
    corrupt_root = _make_prebuilt_install(tmp_path / "corrupt-app")
    staged = _stage_dir_for_apply(corrupt_root)
    (staged / "release-manifest.json").write_text("{not valid json", encoding="utf-8")
    assert apply_mod.main(["--apply", "--root", str(corrupt_root)]) == 1
    assert not (corrupt_root / ".update" / "pending.json").exists()
    assert not (corrupt_root / ".update" / "staging").exists()
    res = json.loads((corrupt_root / ".update" / "last_result.json").read_text(encoding="utf-8"))
    assert res["status"] == "failed"

    # 3. Retried rollback does not wipe an already-restored directory.
    retry_root = _make_prebuilt_install(tmp_path / "retry-app", version="0.1.0")
    _stage_dir_for_apply(retry_root, tag="v0.2.0")
    assert apply_mod.main(["--apply", "--root", str(retry_root)]) == 0
    backup_dir = retry_root / ".update" / "backup"
    manifest = json.loads((backup_dir / "backup-manifest.json").read_text(encoding="utf-8"))
    # Simulate first rollback having already restored scripts/ before failing on server/.
    apply_mod._move_path(backup_dir / "files" / "scripts", retry_root / "scripts")
    assert not (backup_dir / "files" / "scripts").exists()
    # Second rollback attempt must preserve the already-restored scripts/ and finish cleanly.
    apply_mod._restore_from_manifest(retry_root, backup_dir, manifest)
    assert (retry_root / "scripts" / "start.sh").is_file()
    assert 'VERSION = "0.1.0"' in (retry_root / "server" / "__init__.py").read_text(
        encoding="utf-8"
    )
    assert not (retry_root / "server" / "new_module.py").exists()
