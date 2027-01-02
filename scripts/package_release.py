"""Package a prebuilt OriginTheater release archive (zip + tar.gz + SHA256SUMS)."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import tarfile
import tomllib
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SAFE_TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")

ROOT_FILES = (
    ".python-version",
    "LICENSE",
    "README.md",
    "README.zh-CN.md",
    "pyproject.toml",
    "start.bat",
    "uv.lock",
)

SCRIPT_FILES = (
    "scripts/apply_update.py",
    "scripts/start.ps1",
    "scripts/start.sh",
)

RELEASE_MANIFEST_NAME = "release-manifest.json"
MANAGED_DIRS = ("scripts", "server", "web/dist")

EXECUTABLE_PATHS = frozenset({"scripts/start.sh"})
EXCLUDED_NAMES = frozenset({"__pycache__"})
EXCLUDED_SUFFIXES = frozenset({".pyc", ".pyo"})


def _read_project_version(pyproject_path: Path) -> str:
    data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    version = data.get("project", {}).get("version")
    if not isinstance(version, str) or not version.strip():
        raise SystemExit(f"Could not read [project].version from {pyproject_path}")
    return version.strip()


def _should_skip(rel_parts: tuple[str, ...]) -> bool:
    if any(part in EXCLUDED_NAMES for part in rel_parts):
        return True
    name = rel_parts[-1]
    return any(name.endswith(suffix) for suffix in EXCLUDED_SUFFIXES)


def _collect_entries(root: Path) -> list[tuple[Path, str]]:
    """Return sorted ``(source_path, archive_relative_posix_path)`` entries."""
    missing: list[str] = []
    entries: list[tuple[Path, str]] = []

    for rel in (*ROOT_FILES, *SCRIPT_FILES):
        src = root / rel
        if not src.is_file():
            missing.append(rel)
        else:
            entries.append((src, rel))

    dist_index = root / "web" / "dist" / "index.html"
    if not dist_index.is_file():
        raise SystemExit(
            "Missing web/dist/index.html; run `npm run build --prefix web` before packaging."
        )

    if missing:
        raise SystemExit(f"Missing required release file(s): {', '.join(missing)}")

    server_root = root / "server"
    tests_root = server_root / "tests"
    for src in server_root.rglob("*"):
        if not src.is_file():
            continue
        if src.is_relative_to(tests_root):
            continue
        rel_parts = src.relative_to(root).parts
        if _should_skip(rel_parts):
            continue
        entries.append((src, "/".join(rel_parts)))

    dist_root = root / "web" / "dist"
    for src in dist_root.rglob("*"):
        if not src.is_file():
            continue
        rel_parts = src.relative_to(root).parts
        if _should_skip(rel_parts):
            continue
        entries.append((src, "/".join(rel_parts)))

    entries.sort(key=lambda item: item[1])
    return entries


def _build_release_manifest(tag: str, version: str) -> bytes:
    payload = {
        "schema_version": 1,
        "tag": tag,
        "version": version,
        "managed_dirs": list(MANAGED_DIRS),
        "managed_files": sorted((*ROOT_FILES, RELEASE_MANIFEST_NAME)),
    }
    return (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _iter_archive_items(
    entries: list[tuple[Path, str]], extra_entries: dict[str, bytes]
) -> list[tuple[str, bytes]]:
    items: list[tuple[str, bytes]] = [(rel, src.read_bytes()) for src, rel in entries]
    items.extend(extra_entries.items())
    items.sort(key=lambda item: item[0])
    return items


def _write_zip(
    archive_path: Path, top_dir: str, items: list[tuple[str, bytes]]
) -> None:
    with zipfile.ZipFile(archive_path, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel, data in items:
            arcname = f"{top_dir}/{rel}"
            mode = 0o755 if rel in EXECUTABLE_PATHS else 0o644
            info = zipfile.ZipInfo(arcname)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3  # Unix mode bits
            info.external_attr = (0o100000 | mode) << 16
            zf.writestr(info, data)


def _write_tar_gz(
    archive_path: Path, top_dir: str, items: list[tuple[str, bytes]]
) -> None:
    with tarfile.open(archive_path, mode="w:gz") as tf:
        for rel, data in items:
            arcname = f"{top_dir}/{rel}"
            info = tarfile.TarInfo(name=arcname)
            info.size = len(data)
            info.mode = 0o755 if rel in EXECUTABLE_PATHS else 0o644
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            tf.addfile(info, fileobj=io.BytesIO(data))


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True, help="Release tag, e.g. v0.1.0")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("dist-release"),
        help="Output directory for release archives (default: dist-release)",
    )
    args = parser.parse_args()

    tag = args.tag.strip()
    if not SAFE_TAG_RE.fullmatch(tag) or ".." in tag:
        raise SystemExit(f"Invalid --tag {tag!r}: only [A-Za-z0-9._+-] without '..' is allowed")

    version = _read_project_version(REPO_ROOT / "pyproject.toml")
    expected = f"v{version}"
    if tag != expected:
        raise SystemExit(
            f"Release tag {tag!r} does not match pyproject.toml version {expected!r}"
        )

    entries = _collect_entries(REPO_ROOT)
    items = _iter_archive_items(
        entries, {RELEASE_MANIFEST_NAME: _build_release_manifest(tag, version)}
    )
    top_dir = f"OriginTheater-{tag}"
    out_dir: Path = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    zip_path = out_dir / f"{top_dir}.zip"
    tar_path = out_dir / f"{top_dir}.tar.gz"

    _write_zip(zip_path, top_dir, items)
    _write_tar_gz(tar_path, top_dir, items)

    checksum_lines = [
        f"{_sha256_file(path)}  {path.name}\n"
        for path in sorted((zip_path, tar_path), key=lambda p: p.name)
    ]
    sums_path = out_dir / "SHA256SUMS.txt"
    sums_path.write_text("".join(checksum_lines), encoding="utf-8", newline="\n")

    print(f"Packaged {len(items)} files into:")
    print(f"  {zip_path}")
    print(f"  {tar_path}")
    print(f"  {sums_path}")


if __name__ == "__main__":
    main()
