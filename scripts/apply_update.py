"""Standalone update applier with backup, commit and rollback.

Uses only the Python standard library so launchers (``scripts/start.sh`` and
``scripts/start.ps1``) can run a copied instance from ``.update/apply.py``
while the server is stopped and without importing ``server``.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import stat
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

UPDATE_DIR_NAME = ".update"
STAGING_DIR_NAME = "staging"
BACKUP_DIR_NAME = "backup"
BACKUP_FILES_DIR_NAME = "files"
BACKUP_MANIFEST_NAME = "backup-manifest.json"
PENDING_FILE_NAME = "pending.json"
LAST_RESULT_FILE_NAME = "last_result.json"
RELEASE_MANIFEST_NAME = "release-manifest.json"
APPLIER_COPY_NAME = "apply.py"

FORBIDDEN_TOP_NAMES = frozenset({"data", ".venv", ".git", UPDATE_DIR_NAME})
LEGACY_MANAGED_DIRS = ("scripts", "server", "web/dist")
LEGACY_MANAGED_FILES = (
    ".python-version",
    "LICENSE",
    "README.md",
    "README.zh-CN.md",
    "pyproject.toml",
    RELEASE_MANIFEST_NAME,
    "start.bat",
    "uv.lock",
)
EXECUTABLE_PATHS = frozenset({"scripts/start.sh"})
_REPARSE_ATTR = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)


class ApplyError(RuntimeError):
    """Raised when an update manifest or file operation fails validation."""


def _utc_now() -> str:
    # Use timezone.utc instead of datetime.UTC so fallback system Python 3.9/3.10 still runs.
    return (
        datetime.now(timezone.utc)  # noqa: UP017
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    tmp = path.parent / f".{path.name}.{uuid.uuid4().hex}.tmp"
    try:
        with tmp.open("wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)


def _read_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _is_symlink_or_reparse(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    if os.name == "nt":
        attrs = getattr(st, "st_file_attributes", 0)
        if attrs & _REPARSE_ATTR:
            return True
    return False


def _is_source_checkout(root: Path) -> bool:
    return (root / ".git").exists() or (
        (root / "web" / "src").is_dir() and (root / "web" / "package.json").is_file()
    )


def validate_managed_relpath(rel: str) -> str:
    """Validate a relative POSIX path belonging to a release package."""
    if not isinstance(rel, str) or not rel:
        raise ApplyError(f"Invalid managed path: {rel!r}")
    if "\\" in rel or rel.startswith("/") or ":" in rel or "\x00" in rel:
        raise ApplyError(f"Invalid managed path: {rel!r}")
    parts = rel.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ApplyError(f"Invalid managed path: {rel!r}")
    if parts[0].lower() in FORBIDDEN_TOP_NAMES:
        raise ApplyError(f"Managed path targets protected location: {rel!r}")
    return "/".join(parts)


def _safe_child(base: Path, rel: str) -> Path:
    """Resolve a validated relative path under ``base``, rejecting symlinks and junctions."""
    clean = validate_managed_relpath(rel)
    resolved_base = base.resolve()
    cur = resolved_base
    for part in clean.split("/"):
        cur = cur / part
        if _is_symlink_or_reparse(cur):
            raise ApplyError(f"Refusing to traverse symlink or reparse point: {rel!r}")
    resolved_target = cur.resolve()
    if not resolved_target.is_relative_to(resolved_base) or resolved_target == resolved_base:
        raise ApplyError(f"Path escapes base directory: {rel!r}")
    rel_resolved = resolved_target.relative_to(resolved_base)
    if rel_resolved.parts and rel_resolved.parts[0].lower() in FORBIDDEN_TOP_NAMES:
        raise ApplyError(f"Resolved path targets protected location: {rel!r}")
    return cur


def _load_release_manifest(
    app_dir: Path, *, fallback_from_dir: bool
) -> tuple[list[str], list[str]]:
    """Return ``(managed_dirs, managed_files)`` from ``release-manifest.json`` or fallback."""
    manifest_path = app_dir / RELEASE_MANIFEST_NAME
    if _is_symlink_or_reparse(manifest_path):
        raise ApplyError(f"Release manifest must not be a symlink: {manifest_path}")
    if manifest_path.exists():
        manifest = _read_json(manifest_path)
        if manifest is None:
            raise ApplyError(f"Corrupt or unreadable release manifest: {manifest_path}")
        if manifest.get("schema_version") != 1:
            raise ApplyError(f"Unsupported release manifest schema_version in {manifest_path}")
        raw_dirs = manifest.get("managed_dirs")
        raw_files = manifest.get("managed_files")
        if not isinstance(raw_dirs, list) or not isinstance(raw_files, list):
            raise ApplyError(f"Malformed release manifest in {manifest_path}")
        dirs = [validate_managed_relpath(item) for item in raw_dirs]
        files = [validate_managed_relpath(item) for item in raw_files]
        return dirs, files

    dirs = list(LEGACY_MANAGED_DIRS)
    if fallback_from_dir:
        files = sorted(
            validate_managed_relpath(entry.name)
            for entry in app_dir.iterdir()
            if entry.is_file()
            and not _is_symlink_or_reparse(entry)
            and entry.name.lower() not in FORBIDDEN_TOP_NAMES
        )
    else:
        files = list(LEGACY_MANAGED_FILES)
    return dirs, files


def _remove_path(path: Path) -> None:
    if _is_symlink_or_reparse(path) or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def _move_path(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() or _is_symlink_or_reparse(dst):
        _remove_path(dst)
    shutil.move(str(src), str(dst))


def _ensure_executables(root: Path) -> None:
    if os.name == "nt":
        return
    for rel in EXECUTABLE_PATHS:
        target = root / rel
        if target.is_file() and not _is_symlink_or_reparse(target):
            with contextlib.suppress(OSError):
                target.chmod(0o755)


def _resolve_staged_dir(root: Path, pending: dict[str, Any]) -> Path:
    raw = pending.get("staged_app_dir")
    if not isinstance(raw, str) or not raw:
        raise ApplyError("pending.json is missing staged_app_dir")
    update_dir = (root / UPDATE_DIR_NAME).resolve()
    staging_root = (update_dir / STAGING_DIR_NAME).resolve()
    candidate = (update_dir / raw).resolve()
    if not candidate.is_relative_to(staging_root) or candidate == staging_root:
        raise ApplyError("staged_app_dir escapes .update/staging")
    if not candidate.is_dir():
        raise ApplyError(f"Staged release directory does not exist: {candidate}")
    return candidate


def has_pending_apply(root: Path) -> bool:
    """Return True when a staged update is marked ready to apply."""
    resolved_root = root.resolve()
    if _is_source_checkout(resolved_root):
        return False
    pending = _read_json(resolved_root / UPDATE_DIR_NAME / PENDING_FILE_NAME)
    if pending is None or pending.get("apply_requested") is not True:
        return False
    try:
        _resolve_staged_dir(resolved_root, pending)
    except ApplyError:
        return False
    return True


def _restore_from_manifest(root: Path, backup_dir: Path, manifest: dict[str, Any]) -> None:
    """Idempotently restore backed-up paths and remove newly introduced paths."""
    backup_files = backup_dir / BACKUP_FILES_DIR_NAME
    backed_dirs = set(manifest.get("backed_up_dirs", []))
    backed_files = set(manifest.get("backed_up_files", []))

    # Only delete brand-new placed entries that have no backup; entries with a
    # backup are replaced only when their backup copy is still present so a
    # retried rollback never wipes an already-restored directory.
    for rel in manifest.get("placed_dirs", []):
        if rel in backed_dirs:
            continue
        target = _safe_child(root, rel)
        if target.exists() or _is_symlink_or_reparse(target):
            _remove_path(target)
    for rel in manifest.get("placed_files", []):
        if rel in backed_files:
            continue
        target = _safe_child(root, rel)
        if target.exists() or _is_symlink_or_reparse(target):
            _remove_path(target)

    for rel in manifest.get("backed_up_dirs", []):
        src = _safe_child(backup_files, rel)
        if src.exists():
            _move_path(src, _safe_child(root, rel))
    for rel in manifest.get("backed_up_files", []):
        src = _safe_child(backup_files, rel)
        if src.exists():
            _move_path(src, _safe_child(root, rel))
    _ensure_executables(root)


def _write_result(
    root: Path,
    *,
    status: str,
    from_version: str,
    to_version: str,
    error: str | None = None,
) -> None:
    _write_json_atomic(
        root / UPDATE_DIR_NAME / LAST_RESULT_FILE_NAME,
        {
            "schema_version": 1,
            "status": status,
            "from_version": from_version,
            "to_version": to_version,
            "error": error,
            "at": _utc_now(),
        },
    )


def _cleanup_transient_files(update_dir: Path, *, remove_backup: bool) -> None:
    if remove_backup:
        shutil.rmtree(update_dir / BACKUP_DIR_NAME, ignore_errors=True)
    shutil.rmtree(update_dir / STAGING_DIR_NAME, ignore_errors=True)
    with contextlib.suppress(OSError):
        (update_dir / PENDING_FILE_NAME).unlink(missing_ok=True)
    with contextlib.suppress(OSError):
        (update_dir / APPLIER_COPY_NAME).unlink(missing_ok=True)


def apply_update(root: Path) -> None:
    """Swap managed release files with the staged release, preserving backup for rollback."""
    resolved_root = root.resolve()
    if _is_source_checkout(resolved_root):
        raise ApplyError("Refusing to apply release archive inside a source checkout")

    update_dir = resolved_root / UPDATE_DIR_NAME
    pending_path = update_dir / PENDING_FILE_NAME
    pending = _read_json(pending_path)
    if pending is None or pending.get("apply_requested") is not True:
        raise ApplyError("No pending update with apply_requested=true")

    from_version = str(pending.get("from_version") or "0.0.0")
    to_version = str(pending.get("version") or "0.0.0")

    try:
        staged_dir = _resolve_staged_dir(resolved_root, pending)
        target_dirs, target_files = _load_release_manifest(staged_dir, fallback_from_dir=True)
        current_dirs, current_files = _load_release_manifest(
            resolved_root, fallback_from_dir=False
        )

        # Guard: every declared target dir/file must exist in staged_dir, and
        # no existing target location in root may traverse a symlink/junction.
        for rel in target_dirs:
            if not _safe_child(staged_dir, rel).is_dir():
                raise ApplyError(f"Staged release is missing required directory: {rel}")
        for rel in target_files:
            if not _safe_child(staged_dir, rel).is_file():
                raise ApplyError(f"Staged release is missing required file: {rel}")

        dirs_to_backup = list(dict.fromkeys([*current_dirs, *target_dirs]))
        skip_unchanged_files: set[str] = set()
        if "start.bat" in target_files:
            cur_bat = _safe_child(resolved_root, "start.bat")
            new_bat = _safe_child(staged_dir, "start.bat")
            if (
                cur_bat.is_file()
                and new_bat.is_file()
                and cur_bat.read_bytes() == new_bat.read_bytes()
            ):
                skip_unchanged_files.add("start.bat")

        files_to_backup = [
            rel
            for rel in dict.fromkeys([*current_files, *target_files])
            if rel not in skip_unchanged_files
        ]
        # Pre-validate all root paths before mutating anything.
        for rel in (*dirs_to_backup, *files_to_backup):
            _safe_child(resolved_root, rel)

        backup_dir = update_dir / BACKUP_DIR_NAME
        if backup_dir.exists():
            shutil.rmtree(backup_dir)
        backup_files_root = backup_dir / BACKUP_FILES_DIR_NAME
        backup_files_root.mkdir(parents=True, exist_ok=True)
    except Exception as exc:
        _write_result(
            resolved_root,
            status="failed",
            from_version=from_version,
            to_version=to_version,
            error=f"更新预检查失败（未改动当前版本）：{exc}",
        )
        _cleanup_transient_files(update_dir, remove_backup=False)
        raise ApplyError(f"Failed before swap: {exc}") from exc

    manifest: dict[str, Any] = {
        "schema_version": 1,
        "from_version": from_version,
        "to_version": to_version,
        "backed_up_dirs": [],
        "backed_up_files": [],
        "placed_dirs": [],
        "placed_files": [],
    }
    backup_manifest_path = backup_dir / BACKUP_MANIFEST_NAME
    _write_json_atomic(backup_manifest_path, manifest)

    try:
        # Phase 1: move existing managed directories and files into backup.
        for rel in dirs_to_backup:
            src = _safe_child(resolved_root, rel)
            if src.exists():
                _move_path(src, _safe_child(backup_files_root, rel))
                manifest["backed_up_dirs"].append(rel)
        for rel in files_to_backup:
            src = _safe_child(resolved_root, rel)
            if src.exists():
                _move_path(src, _safe_child(backup_files_root, rel))
                manifest["backed_up_files"].append(rel)
        _write_json_atomic(backup_manifest_path, manifest)

        # Phase 2: record each target before placing so mid-move failures stay tracked.
        for rel in target_dirs:
            manifest["placed_dirs"].append(rel)
            _write_json_atomic(backup_manifest_path, manifest)
            _move_path(_safe_child(staged_dir, rel), _safe_child(resolved_root, rel))
        for rel in target_files:
            if rel in skip_unchanged_files:
                continue
            manifest["placed_files"].append(rel)
            _write_json_atomic(backup_manifest_path, manifest)
            _move_path(_safe_child(staged_dir, rel), _safe_child(resolved_root, rel))
        _ensure_executables(resolved_root)
    except Exception as exc:
        # Immediate rollback on swap failure.
        try:
            _restore_from_manifest(resolved_root, backup_dir, manifest)
            _write_result(
                resolved_root,
                status="rolled_back",
                from_version=from_version,
                to_version=to_version,
                error=f"文件替换失败，已回滚：{exc}",
            )
            _cleanup_transient_files(update_dir, remove_backup=True)
        except Exception as rollback_exc:
            _write_result(
                resolved_root,
                status="failed",
                from_version=from_version,
                to_version=to_version,
                error=f"文件替换失败且回滚异常：{exc} / {rollback_exc}",
            )
            with contextlib.suppress(OSError):
                pending_path.unlink(missing_ok=True)
        raise ApplyError(f"Failed to apply update: {exc}") from exc

    # Clear pending marker so next start does not re-apply; keep backup until --commit.
    with contextlib.suppress(OSError):
        pending_path.unlink(missing_ok=True)


def commit_update(root: Path) -> None:
    """Finalize an applied update after the new server passes health checks."""
    resolved_root = root.resolve()
    update_dir = resolved_root / UPDATE_DIR_NAME
    backup_dir = update_dir / BACKUP_DIR_NAME
    manifest = _read_json(backup_dir / BACKUP_MANIFEST_NAME)
    if manifest is None:
        return

    _write_result(
        resolved_root,
        status="applied",
        from_version=str(manifest.get("from_version") or "0.0.0"),
        to_version=str(manifest.get("to_version") or "0.0.0"),
        error=None,
    )
    _cleanup_transient_files(update_dir, remove_backup=True)


def rollback_update(root: Path, *, reason: str) -> None:
    """Restore backed-up files after a failed uv sync or health check."""
    resolved_root = root.resolve()
    update_dir = resolved_root / UPDATE_DIR_NAME
    backup_dir = update_dir / BACKUP_DIR_NAME
    manifest = _read_json(backup_dir / BACKUP_MANIFEST_NAME)
    if manifest is None:
        raise ApplyError("No backup manifest available for rollback")

    from_version = str(manifest.get("from_version") or "0.0.0")
    to_version = str(manifest.get("to_version") or "0.0.0")
    try:
        _restore_from_manifest(resolved_root, backup_dir, manifest)
    except Exception as exc:
        _write_result(
            resolved_root,
            status="failed",
            from_version=from_version,
            to_version=to_version,
            error=f"{reason}；且自动回滚失败：{exc}",
        )
        raise ApplyError(f"Rollback failed: {exc}") from exc

    _write_result(
        resolved_root,
        status="rolled_back",
        from_version=from_version,
        to_version=to_version,
        error=reason,
    )
    _cleanup_transient_files(update_dir, remove_backup=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="OriginTheater install directory")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--has-pending", action="store_true", help="Exit 0 if an update is pending")
    mode.add_argument("--apply", action="store_true", help="Apply staged update with backup")
    mode.add_argument(
        "--commit", action="store_true", help="Commit applied update and clean backup"
    )
    mode.add_argument(
        "--rollback", action="store_true", help="Roll back failed update from backup"
    )
    parser.add_argument("--reason", default="新版本启动失败", help="Rollback reason for --rollback")
    args = parser.parse_args(argv)

    try:
        if args.has_pending:
            return 0 if has_pending_apply(args.root) else 1
        if args.apply:
            apply_update(args.root)
            return 0
        if args.commit:
            commit_update(args.root)
            return 0
        if args.rollback:
            rollback_update(args.root, reason=args.reason)
            return 0
    except ApplyError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
