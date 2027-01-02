"""External UI theme discovery, asset security, and global appearance endpoints."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server.app import REPO_ROOT, create_app
from server.runtime import themes
from server.runtime.dirs import DataLayout

ORIGIN = {"Origin": "http://testserver"}


@pytest.fixture
def layout(tmp_path: Path) -> DataLayout:
    value = DataLayout(root=tmp_path / "data")
    value.ensure()
    return value


@pytest.fixture
def client(layout: DataLayout, tmp_path: Path) -> TestClient:
    app = create_app(layout=layout, web_dist=tmp_path / "dist", mount_web=False)
    return TestClient(app)


def _write_theme(
    layout: DataLayout,
    dir_name: str,
    manifest: dict | str | None,
    *,
    css: str | None = ":root { --ot-accent: #7c3aed; }\n",
    css_name: str = "theme.css",
) -> Path:
    folder = layout.themes / dir_name
    folder.mkdir(parents=True, exist_ok=True)
    if isinstance(manifest, dict):
        (folder / "theme.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    elif isinstance(manifest, str):
        (folder / "theme.json").write_text(manifest, encoding="utf-8")
    if css is not None:
        target = folder / css_name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(css, encoding="utf-8")
    return folder


def test_builtin_theme_ids_match_frontend_theme_directories():
    web_themes = REPO_ROOT / "web" / "src" / "themes"
    if not web_themes.is_dir():
        pytest.skip("web/src/themes not present")
    manifest_dirs = {
        entry.name
        for entry in web_themes.iterdir()
        if entry.is_dir() and (entry / "theme.json").is_file()
    }
    if not manifest_dirs:
        pytest.skip("no built-in theme manifests yet")
    assert manifest_dirs == themes.BUILTIN_THEME_IDS
    for name in sorted(manifest_dirs):
        raw = json.loads((web_themes / name / "theme.json").read_text(encoding="utf-8"))
        manifest = themes.ThemeManifest.model_validate(raw)
        assert manifest.id == name


def test_default_appearance_and_empty_external_list(client: TestClient, layout: DataLayout):
    appearance = client.get("/api/appearance")
    assert appearance.status_code == 200
    assert appearance.json() == {"theme_id": "default", "color_mode": "system"}

    response = client.get("/api/appearance/themes")
    assert response.status_code == 200
    body = response.json()
    assert body["themes"] == []
    assert body["themes_dir"] == str(layout.themes)


def test_discovers_valid_and_broken_external_themes_without_crashing(
    client: TestClient, layout: DataLayout
):
    _write_theme(
        layout,
        "velvet-night",
        {
            "schema_version": 1,
            "id": "velvet-night",
            "name": "丝绒夜幕",
            "description": "高对比暗夜与顶栏布局",
            "author": "Tester",
            "version": "1.2.0",
            "color_scheme": "dark",
            "layout": {
                "nav": "top",
                "story": "drawer-right",
                "world_list": "cards",
                "density": "spacious",
            },
            "css": "styles/main.css",
        },
        css_name="styles/main.css",
    )
    _write_theme(layout, "missing-manifest", None)
    _write_theme(layout, "broken-json", "{bad json")
    _write_theme(layout, "blank-name", {"schema_version": 1, "name": "   "})
    _write_theme(layout, "bool-schema", {"schema_version": True, "name": "Bool"})
    _write_theme(layout, "default", {"schema_version": 1, "name": "Collision"})
    _write_theme(layout, "wrong-id", {"schema_version": 1, "id": "other-id", "name": "Wrong Id"})
    _write_theme(
        layout,
        "missing-css",
        {"schema_version": 1, "name": "No CSS", "css": "nope.css"},
        css=None,
    )
    _write_theme(layout, "BadCaps", {"schema_version": 1, "name": "Bad Folder"})
    (layout.themes / ".hidden-theme").mkdir()

    response = client.get("/api/appearance/themes")
    assert response.status_code == 200
    by_dir = {item["dir_name"]: item for item in response.json()["themes"]}

    assert ".hidden-theme" not in by_dir
    valid = by_dir["velvet-night"]
    assert valid["valid"] is True
    assert valid["error"] is None
    assert valid["name"] == "丝绒夜幕"
    assert valid["color_scheme"] == "dark"
    assert valid["layout"] == {
        "nav": "top",
        "story": "drawer-right",
        "world_list": "cards",
        "density": "spacious",
    }
    assert valid["css_url"].startswith(
        "/api/appearance/themes/velvet-night/assets/styles/main.css?v="
    )

    for broken_name in (
        "missing-manifest",
        "broken-json",
        "blank-name",
        "bool-schema",
        "default",
        "wrong-id",
        "missing-css",
        "BadCaps",
    ):
        assert by_dir[broken_name]["valid"] is False, broken_name
        assert by_dir[broken_name]["error"]
        assert by_dir[broken_name]["css_url"] is None

    # Exact folder-name casing is enforced even on case-insensitive filesystems.
    assert themes.is_available_theme(layout, "badcaps") is False
    assert themes.resolve_asset(layout, "badcaps", "theme.css") is None


@pytest.mark.parametrize(
    "bad_css",
    [
        "../outside.css",
        "..\\outside.css",
        "/theme.css",
        ".hidden.css",
        "assets/bg.png",
        "theme.css?v=1",
        "theme.css#frag",
    ],
)
def test_unsafe_manifest_css_marks_theme_invalid(layout: DataLayout, bad_css: str):
    (layout.themes / "outside.css").write_text("body{}", encoding="utf-8")
    folder = _write_theme(
        layout,
        "bad-css-theme",
        {"schema_version": 1, "name": "Bad CSS", "css": bad_css},
        css="body{}",
    )
    (folder / ".hidden.css").write_text("body{}", encoding="utf-8")
    (folder / "assets").mkdir(exist_ok=True)
    (folder / "assets" / "bg.png").write_bytes(b"\x89PNG")

    discovered = {item.id: item for item in themes.list_external_themes(layout)}
    assert discovered["bad-css-theme"].valid is False
    assert themes.is_available_theme(layout, "bad-css-theme") is False


def test_switch_appearance_persists_builtin_and_external_and_handles_deletion(
    client: TestClient, layout: DataLayout
):
    folder = _write_theme(layout, "aurora", {"schema_version": 1, "name": "极光"})

    res = client.put(
        "/api/appearance",
        json={"theme_id": "default", "color_mode": "dark"},
        headers=ORIGIN,
    )
    assert res.status_code == 200
    assert res.json() == {"theme_id": "default", "color_mode": "dark"}

    res2 = client.put(
        "/api/appearance",
        json={"theme_id": "aurora", "color_mode": "light"},
        headers=ORIGIN,
    )
    assert res2.status_code == 200
    assert client.get("/api/appearance").json() == {
        "theme_id": "aurora",
        "color_mode": "light",
    }

    # Deleting the active external theme must not crash GET /api/appearance*;
    # re-saving the deleted ID is refused, while switching back succeeds.
    for child in list(folder.rglob("*"))[::-1]:
        child.unlink() if child.is_file() else child.rmdir()
    folder.rmdir()

    listed = client.get("/api/appearance/themes")
    assert listed.status_code == 200
    assert listed.json()["themes"] == []
    assert client.get("/api/appearance").json()["theme_id"] == "aurora"

    res_missing = client.put(
        "/api/appearance",
        json={"theme_id": "aurora", "color_mode": "dark"},
        headers=ORIGIN,
    )
    assert res_missing.status_code == 404
    assert res_missing.json()["details"]["reason"] == "theme_not_found"

    res_recover = client.put(
        "/api/appearance",
        json={"theme_id": "default", "color_mode": "system"},
        headers=ORIGIN,
    )
    assert res_recover.status_code == 200


def test_switch_appearance_rejects_missing_or_invalid_theme(
    client: TestClient, layout: DataLayout
):
    _write_theme(layout, "broken", "{bad")

    for bad_id in ("does-not-exist", "broken", "default\n"):
        res = client.put(
            "/api/appearance",
            json={"theme_id": bad_id, "color_mode": "system"},
            headers=ORIGIN,
        )
        assert res.status_code == 404
        assert res.json()["details"]["reason"] == "theme_not_found"

    for invalid_payload in (
        {"theme_id": "default", "color_mode": "sepia"},
        {"theme_id": "", "color_mode": "system"},
        {"theme_id": "default", "color_mode": "system", "extra": True},
    ):
        res = client.put("/api/appearance", json=invalid_payload, headers=ORIGIN)
        assert res.status_code == 422, invalid_payload
        assert res.json()["code"] == "invalid_request"


@pytest.mark.parametrize(
    "raw_content",
    [
        "{corrupt",
        json.dumps({"schema_version": 99, "theme_id": "default", "color_mode": "dark"}),
        json.dumps({"schema_version": 1, "theme_id": "", "color_mode": "dark"}),
        json.dumps({"schema_version": 1, "theme_id": "../evil", "color_mode": "dark"}),
        json.dumps({"schema_version": 1, "theme_id": "default\n", "color_mode": "dark"}),
    ],
)
def test_corrupt_appearance_file_reads_default_and_refuses_overwrite(
    client: TestClient, layout: DataLayout, raw_content: str
):
    layout.appearance_state_file.write_text(raw_content, encoding="utf-8")

    current = client.get("/api/appearance")
    assert current.status_code == 200
    assert current.json() == {"theme_id": "default", "color_mode": "system"}

    saved = client.put(
        "/api/appearance",
        json={"theme_id": "default", "color_mode": "dark"},
        headers=ORIGIN,
    )
    assert saved.status_code == 409
    assert saved.json()["details"]["reason"] == "appearance_state"
    assert layout.appearance_state_file.read_text(encoding="utf-8") == raw_content


def test_serves_whitelisted_theme_assets_and_blocks_unsafe_paths_and_types(
    client: TestClient, layout: DataLayout
):
    folder = _write_theme(
        layout,
        "paper",
        {"schema_version": 1, "name": "Paper"},
        css="body { color: #222; }\n",
    )
    (folder / "assets").mkdir()
    (folder / "assets" / "bg.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (folder / "assets" / "evil.js").write_text("alert(1)", encoding="utf-8")
    (folder / "assets" / "evil.html").write_text("<script>1</script>", encoding="utf-8")
    (folder / "assets" / "evil.svg").write_text("<svg/>", encoding="utf-8")
    (folder / ".secret.css").write_text("body{}", encoding="utf-8")
    (layout.themes / "outside.css").write_text("body{}", encoding="utf-8")

    # Broken/colliding theme directories must never serve assets.
    _write_theme(layout, "broken-assets", None, css="body { color: red; }")
    _write_theme(layout, "default", {"schema_version": 1, "name": "Spoof"}, css="body{}")

    css_res = client.get("/api/appearance/themes/paper/assets/theme.css")
    assert css_res.status_code == 200
    assert css_res.headers["content-type"].startswith("text/css")
    assert css_res.headers["x-content-type-options"] == "nosniff"
    assert css_res.headers["cache-control"] == "private, no-cache"
    assert "color: #222" in css_res.text

    png_res = client.get("/api/appearance/themes/paper/assets/assets/bg.png")
    assert png_res.status_code == 200
    assert png_res.headers["content-type"] == "image/png"

    for forbidden in (
        "theme.json",
        "assets/evil.js",
        "assets/evil.html",
        "assets/evil.svg",
        ".secret.css",
        "%2e%2e/outside.css",
        "..%2Foutside.css",
        "..\\outside.css",
    ):
        resp = client.get(f"/api/appearance/themes/paper/assets/{forbidden}")
        assert resp.status_code == 404, forbidden
        assert resp.json()["details"]["reason"] == "theme_asset"

    assert themes.resolve_asset(layout, "paper", "../outside.css") is None
    assert themes.resolve_asset(layout, "paper", "/outside.css") is None
    assert client.get("/api/appearance/themes/broken-assets/assets/theme.css").status_code == 404
    assert client.get("/api/appearance/themes/default/assets/theme.css").status_code == 404


def test_theme_routes_enforce_local_guard(client: TestClient, layout: DataLayout):
    _write_theme(layout, "paper", {"schema_version": 1, "name": "Paper"})

    assert client.get("/api/appearance", headers={"Host": "evil.example"}).status_code == 403
    assert client.get("/api/appearance/themes", headers={"Host": "evil.example"}).status_code == 403
    asset_res = client.get(
        "/api/appearance/themes/paper/assets/theme.css", headers={"Host": "evil.example"}
    )
    assert asset_res.status_code == 403
    assert (
        client.put(
            "/api/appearance",
            json={"theme_id": "default", "color_mode": "dark"},
            headers={"Origin": "http://evil.example"},
        ).status_code
        == 403
    )


def test_symlinked_theme_asset_or_folder_is_refused(
    client: TestClient, layout: DataLayout, tmp_path: Path
):
    outside = tmp_path / "outside.css"
    outside.write_text("body { color: red; }", encoding="utf-8")
    folder = _write_theme(layout, "linked", {"schema_version": 1, "name": "Linked"})
    link = folder / "alias.css"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("symlinks unavailable on this platform")

    assert themes.resolve_asset(layout, "linked", "alias.css") is None

    linked_dir = layout.themes / "linked-dir"
    linked_dir.symlink_to(folder, target_is_directory=True)
    discovered_ids = {item.dir_name for item in themes.list_external_themes(layout)}
    assert "linked-dir" not in discovered_ids
    assert themes.is_available_theme(layout, "linked-dir") is False
    assert themes.resolve_asset(layout, "linked-dir", "theme.css") is None
    assert (
        client.put(
            "/api/appearance",
            json={"theme_id": "linked-dir", "color_mode": "system"},
            headers=ORIGIN,
        ).status_code
        == 404
    )

    sym_manifest_dir = layout.themes / "sym-manifest"
    sym_manifest_dir.mkdir()
    (sym_manifest_dir / "theme.css").write_text("body{}", encoding="utf-8")
    (sym_manifest_dir / "theme.json").symlink_to(folder / "theme.json")
    assert themes.is_available_theme(layout, "sym-manifest") is False
