"""In-app update checking, staging (download + SHA-256 + safe extract) and restart handoff.

Checks GitHub Releases on explicit user request only (never automatically in
the background). Downloaded archives are verified against ``SHA256SUMS.txt``,
safely extracted into ``<app_root>/.update/staging/``, and applied while the
server is stopped by ``scripts/apply_update.py`` invoked from the launcher.
User data under ``data/`` is never touched.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import os
import re
import shutil
import stat
import sys
import tarfile
import threading
import tomllib
import zipfile
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urljoin, urlparse

import httpx

from server.errors import AppError, Conflict
from server.runtime.fs import read_json, write_bytes_atomic, write_text_atomic

logger = logging.getLogger(__name__)

DEFAULT_GITHUB_REPO = "ZirconDeep/OriginTheater"
UPDATE_REPO_ENV = "ORIGINTHEATER_UPDATE_REPO"
UPDATE_API_URL_ENV = "ORIGINTHEATER_UPDATE_API_URL"
SUPERVISED_ENV = "ORIGINTHEATER_SUPERVISED"
RESTART_FOR_UPDATE_EXIT_CODE = 75

UPDATE_DIR_NAME = ".update"
STAGING_DIR_NAME = "staging"
EXTRACTED_DIR_NAME = "extracted"
PENDING_FILE_NAME = "pending.json"
LAST_RESULT_FILE_NAME = "last_result.json"
RELEASE_MANIFEST_NAME = "release-manifest.json"
APPLIER_COPY_NAME = "apply.py"
CHECKSUMS_ASSET_NAME = "SHA256SUMS.txt"

FORBIDDEN_TOP_NAMES = frozenset({"data", ".venv", ".git", UPDATE_DIR_NAME})
REQUIRED_STAGED_FILES = (
    "pyproject.toml",
    "uv.lock",
    "web/dist/index.html",
    "scripts/start.sh",
    "scripts/start.ps1",
)
REQUIRED_STAGED_DIRS = ("server",)

MAX_CHECKSUMS_BYTES = 1 * 1024 * 1024  # 1 MiB
MAX_ARCHIVE_BYTES = 200 * 1024 * 1024  # 200 MiB
MAX_EXTRACTED_BYTES = 512 * 1024 * 1024  # 512 MiB
MAX_REDIRECTS = 5
CHECK_TIMEOUT_SECONDS = 15.0
DOWNLOAD_TIMEOUT = httpx.Timeout(connect=15.0, read=60.0, write=15.0, pool=15.0)
RESTART_DELAY_SECONDS = 0.25

_GITHUB_HOSTS = frozenset(
    {
        "github.com",
        "api.github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
        "github-releases.githubusercontent.com",
    }
)
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_SEMVER_RE = re.compile(
    r"^[vV]?(?P<major>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)\.(?P<patch>0|[1-9]\d*)"
    r"(?:-(?P<pre>[0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$"
)
_SHA256_LINE_RE = re.compile(r"^([0-9a-fA-F]{64})\s+\*?(.+?)\s*$")
_SAFE_TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")

InstallMode = Literal["prebuilt", "source"]
UpdatePhase = Literal[
    "idle",
    "checking",
    "downloading",
    "verifying",
    "extracting",
    "ready",
    "restarting",
    "error",
]


class UpdateError(AppError):
    """Remote update check or network failure (502)."""

    status_code = 502
    code = "update_failed"


class _ExtractCancelled(Exception):
    """Internal signal raised inside the extraction thread when cancelled."""


@dataclass(frozen=True, order=True)
class SemVer:
    major: int
    minor: int
    patch: int
    is_release: bool
    prerelease: tuple[tuple[int, int | str], ...]


def parse_version(raw: str) -> SemVer:
    """Parse a semantic version string such as ``v0.2.0`` or ``0.2.0-rc.1``."""
    text = raw.strip()
    match = _SEMVER_RE.fullmatch(text)
    if match is None:
        raise ValueError(f"Invalid semantic version: {raw!r}")
    pre_raw = match.group("pre")
    if not pre_raw:
        pre: tuple[tuple[int, int | str], ...] = ()
        is_release = True
    else:
        parts: list[tuple[int, int | str]] = []
        for ident in pre_raw.split("."):
            if not ident:
                raise ValueError(f"Invalid prerelease identifier in {raw!r}")
            if ident.isdigit():
                parts.append((0, int(ident)))
            else:
                parts.append((1, ident))
        pre = tuple(parts)
        is_release = False
    return SemVer(
        major=int(match.group("major")),
        minor=int(match.group("minor")),
        patch=int(match.group("patch")),
        is_release=is_release,
        prerelease=pre,
    )


def normalize_version(raw: str) -> str:
    """Return canonical version without a leading ``v``."""
    text = raw.strip()
    return text[1:] if text.startswith(("v", "V")) else text


def is_newer_version(current: str, candidate: str) -> bool:
    """Return True when ``candidate`` is strictly newer than ``current``."""
    return parse_version(candidate) > parse_version(current)


def detect_install_mode(app_root: Path) -> InstallMode:
    """Prebuilt releases ship without ``.git`` and without ``web/src``."""
    if (app_root / ".git").exists() or (
        (app_root / "web" / "src").is_dir() and (app_root / "web" / "package.json").is_file()
    ):
        return "source"
    return "prebuilt"


def is_supervised() -> bool:
    return os.environ.get(SUPERVISED_ENV) == "1"


def resolve_release_api_url() -> tuple[str, bool]:
    """Return ``(url, custom_override)`` for fetching the latest GitHub release."""
    custom = os.environ.get(UPDATE_API_URL_ENV, "").strip()
    if custom:
        return custom, True
    repo = os.environ.get(UPDATE_REPO_ENV, "").strip() or DEFAULT_GITHUB_REPO
    return f"https://api.github.com/repos/{repo}/releases/latest", False


def _utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _sanitize_html_url(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    text = raw.strip()
    if urlparse(text).scheme in ("http", "https"):
        return text
    return ""


@dataclass(frozen=True)
class ReleaseInfo:
    tag: str
    version: str
    name: str
    notes: str
    html_url: str
    published_at: str | None
    asset_name: str | None
    asset_size: int | None
    asset_url: str | None
    checksums_url: str | None


@dataclass(frozen=True)
class StagedUpdate:
    tag: str
    version: str
    from_version: str
    asset_name: str
    sha256: str
    staged_at: str
    staged_app_dir: str
    apply_requested: bool


@dataclass(frozen=True)
class UpdateResult:
    status: Literal["applied", "rolled_back", "failed"]
    from_version: str
    to_version: str
    error: str | None
    at: str


def _validate_download_url(url: str, *, custom_api_url: str | None) -> None:
    parsed = urlparse(url)
    if parsed.username or parsed.password:
        raise ValueError("下载地址不允许包含凭据信息")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ValueError(f"下载地址缺少主机名：{url!r}")
    if parsed.scheme == "https":
        if custom_api_url is not None:
            custom_parsed = urlparse(custom_api_url)
            if host == (custom_parsed.hostname or "").lower():
                return
        if host in _GITHUB_HOSTS:
            return
        raise ValueError(f"拒绝从不受信任的主机下载：{host}")
    if parsed.scheme == "http" and custom_api_url is not None:
        custom_parsed = urlparse(custom_api_url)
        custom_host = (custom_parsed.hostname or "").lower()
        if (
            custom_parsed.scheme == "http"
            and custom_host in _LOOPBACK_HOSTS
            and host == custom_host
            and parsed.port == custom_parsed.port
        ):
            return
    raise ValueError(f"下载地址必须使用 HTTPS：{url!r}")


@asynccontextmanager
async def _open_validated_stream(
    client: httpx.AsyncClient,
    url: str,
    *,
    headers: dict[str, str],
    timeout: httpx.Timeout | float,
    custom_api_url: str | None,
) -> AsyncIterator[httpx.Response]:
    """Stream a GET request while validating every redirect hop before following it."""
    current_url = url
    for _ in range(MAX_REDIRECTS + 1):
        _validate_download_url(current_url, custom_api_url=custom_api_url)
        cm = client.stream(
            "GET",
            current_url,
            headers=headers,
            timeout=timeout,
            follow_redirects=False,
        )
        response = await cm.__aenter__()
        if response.status_code in _REDIRECT_STATUSES:
            location = response.headers.get("location")
            await cm.__aexit__(None, None, None)
            if not location:
                raise RuntimeError("下载重定向缺少 Location 头")
            current_url = urljoin(current_url, location)
            continue
        try:
            yield response
        except BaseException as exc:
            await cm.__aexit__(type(exc), exc, exc.__traceback__)
            raise
        else:
            await cm.__aexit__(None, None, None)
        return
    raise RuntimeError("下载重定向次数超出上限")


def _parse_checksums(text: str, asset_name: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        match = _SHA256_LINE_RE.fullmatch(stripped)
        if match is None:
            continue
        digest, name = match.group(1).lower(), match.group(2).strip()
        if Path(name).name == asset_name:
            return digest
    raise ValueError(f"{CHECKSUMS_ASSET_NAME} 中未找到 {asset_name} 的校验值")


def _select_assets(
    tag: str, assets: list[dict[str, Any]], *, platform: str
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    by_name = {
        str(asset.get("name")): asset
        for asset in assets
        if isinstance(asset, dict) and isinstance(asset.get("name"), str)
    }
    preferred = (
        [f"OriginTheater-{tag}.zip"]
        if platform == "win32"
        else [f"OriginTheater-{tag}.tar.gz", f"OriginTheater-{tag}.zip"]
    )
    archive = next((by_name[name] for name in preferred if name in by_name), None)
    checksums = by_name.get(CHECKSUMS_ASSET_NAME)
    return archive, checksums


def _validate_archive_entry(raw_name: str, expected_top: str) -> tuple[str, ...]:
    name = raw_name
    while name.startswith("./"):
        name = name[2:]
    name = name.rstrip("/")
    if not name:
        raise ValueError("压缩包包含空路径条目")
    if "\\" in name or name.startswith("/") or ":" in name or "\x00" in name:
        raise ValueError(f"压缩包包含非法路径：{raw_name!r}")
    parts = tuple(name.split("/"))
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"压缩包包含越界路径：{raw_name!r}")
    if parts[0] != expected_top:
        raise ValueError(f"压缩包顶层目录不匹配，期望 {expected_top!r}，实际为 {parts[0]!r}")
    if len(parts) > 1 and parts[1].lower() in FORBIDDEN_TOP_NAMES:
        raise ValueError(f"压缩包试图写入受保护路径：{raw_name!r}")
    return parts


def _validate_release_manifest_dict(manifest: dict[str, Any]) -> None:
    if manifest.get("schema_version") != 1:
        raise ValueError("release-manifest.json 的 schema_version 不受支持")
    for field in ("managed_dirs", "managed_files"):
        items = manifest.get(field)
        if not isinstance(items, list):
            raise ValueError(f"release-manifest.json 缺少有效的 {field}")
        for rel in items:
            if (
                not isinstance(rel, str)
                or not rel
                or "\\" in rel
                or rel.startswith("/")
                or ":" in rel
                or "\x00" in rel
            ):
                raise ValueError(f"release-manifest.json 包含非法路径：{rel!r}")
            parts = rel.split("/")
            if (
                any(part in ("", ".", "..") for part in parts)
                or parts[0].lower() in FORBIDDEN_TOP_NAMES
            ):
                raise ValueError(f"release-manifest.json 包含受保护或越界路径：{rel!r}")


def _extract_archive_safely(
    archive_path: Path,
    extract_root: Path,
    *,
    tag: str,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Safely extract and validate a release archive into ``extract_root``."""
    expected_top = f"OriginTheater-{tag}"
    if extract_root.exists():
        shutil.rmtree(extract_root)
    extract_root.mkdir(parents=True, exist_ok=True)
    resolved_root = extract_root.resolve()

    def _check_cancelled() -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise _ExtractCancelled()

    total_written = 0
    if archive_path.name.endswith(".zip"):
        with zipfile.ZipFile(archive_path, "r") as zf:
            for info in zf.infolist():
                _check_cancelled()
                mode = (info.external_attr >> 16) & 0o170000
                if mode == stat.S_IFLNK or (mode not in (0, stat.S_IFREG, stat.S_IFDIR)):
                    raise ValueError(f"压缩包包含符号链接或特殊文件：{info.filename!r}")
                parts = _validate_archive_entry(info.filename, expected_top)
                target = (resolved_root / Path(*parts)).resolve()
                if not target.is_relative_to(resolved_root):
                    raise ValueError(f"压缩包路径越界：{info.filename!r}")
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, target.open("wb") as dst:
                    while True:
                        _check_cancelled()
                        chunk = src.read(65536)
                        if not chunk:
                            break
                        total_written += len(chunk)
                        if total_written > MAX_EXTRACTED_BYTES:
                            raise ValueError("压缩包解压后体积超出安全上限")
                        dst.write(chunk)
    elif archive_path.name.endswith(".tar.gz"):
        with tarfile.open(archive_path, "r:gz") as tf:
            for member in tf.getmembers():
                _check_cancelled()
                if member.issym() or member.islnk() or not (member.isfile() or member.isdir()):
                    raise ValueError(f"压缩包包含符号链接或特殊文件：{member.name!r}")
                parts = _validate_archive_entry(member.name, expected_top)
                target = (resolved_root / Path(*parts)).resolve()
                if not target.is_relative_to(resolved_root):
                    raise ValueError(f"压缩包路径越界：{member.name!r}")
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                extracted = tf.extractfile(member)
                if extracted is None:
                    raise ValueError(f"无法读取压缩包条目：{member.name!r}")
                target.parent.mkdir(parents=True, exist_ok=True)
                with extracted, target.open("wb") as dst:
                    while True:
                        _check_cancelled()
                        chunk = extracted.read(65536)
                        if not chunk:
                            break
                        total_written += len(chunk)
                        if total_written > MAX_EXTRACTED_BYTES:
                            raise ValueError("压缩包解压后体积超出安全上限")
                        dst.write(chunk)
    else:
        raise ValueError(f"不支持的发行包格式：{archive_path.name}")

    _check_cancelled()
    app_dir = resolved_root / expected_top
    if not app_dir.is_dir():
        raise ValueError(f"压缩包缺少目录 {expected_top}")
    for rel in REQUIRED_STAGED_FILES:
        if not (app_dir / rel).is_file():
            raise ValueError(f"新版本缺少必需文件：{rel}")
    for rel in REQUIRED_STAGED_DIRS:
        if not (app_dir / rel).is_dir():
            raise ValueError(f"新版本缺少必需目录：{rel}")

    pyproject = tomllib.loads((app_dir / "pyproject.toml").read_text(encoding="utf-8"))
    pkg_version = pyproject.get("project", {}).get("version")
    if not isinstance(pkg_version, str) or normalize_version(pkg_version) != normalize_version(tag):
        raise ValueError(f"发行包内版本（{pkg_version!r}）与发布标签（{tag!r}）不一致")

    manifest_path = app_dir / RELEASE_MANIFEST_NAME
    if manifest_path.is_file():
        manifest_data, reason = read_json(manifest_path)
        if reason is not None or not isinstance(manifest_data, dict):
            raise ValueError("新版本的 release-manifest.json 无法解析")
        _validate_release_manifest_dict(manifest_data)

    return app_dir


class UpdateManager:
    """Owns manual update checks, background staging, and restart handoff."""

    def __init__(
        self,
        *,
        app_root: Path,
        current_version: str,
        http_client: Callable[[], httpx.AsyncClient],
        is_busy: Callable[[], bool] | None = None,
        request_restart: Callable[[], None] | None = None,
        supervised: bool | None = None,
        platform: str | None = None,
    ) -> None:
        self.app_root = app_root.expanduser().resolve()
        self.current_version = normalize_version(current_version)
        self._http_client = http_client
        self._is_busy = is_busy or (lambda: False)
        self._request_restart = request_restart
        self._supervised_override = supervised
        self._platform = platform or sys.platform

        self._phase: UpdatePhase = "idle"
        self._cancelling: bool = False
        self._checked_at: str | None = None
        self._check_notice: str | None = None
        self._latest: ReleaseInfo | None = None
        self._staged: StagedUpdate | None = None
        self._bytes_downloaded: int = 0
        self._total_bytes: int | None = None
        self._error: str | None = None
        self._task: asyncio.Task[None] | None = None
        self._restart_handle: asyncio.TimerHandle | None = None

        self._load_persisted_state()

    @property
    def update_dir(self) -> Path:
        return self.app_root / UPDATE_DIR_NAME

    @property
    def staging_dir(self) -> Path:
        return self.update_dir / STAGING_DIR_NAME

    @property
    def pending_file(self) -> Path:
        return self.update_dir / PENDING_FILE_NAME

    @property
    def last_result_file(self) -> Path:
        return self.update_dir / LAST_RESULT_FILE_NAME

    @property
    def install_mode(self) -> InstallMode:
        return detect_install_mode(self.app_root)

    @property
    def supervised(self) -> bool:
        if self._supervised_override is not None:
            return self._supervised_override
        return is_supervised()

    @property
    def is_restarting(self) -> bool:
        return self._phase == "restarting"

    def _load_persisted_state(self) -> None:
        """Restore a valid staged update from disk if it is newer than current version."""
        data, reason = read_json(self.pending_file)
        if reason is not None or not isinstance(data, dict):
            return
        try:
            tag = str(data["tag"])
            version = normalize_version(str(data["version"]))
            staged_rel = str(data["staged_app_dir"])
            staging_root = self.staging_dir.resolve()
            staged_path = (self.update_dir / staged_rel).resolve()
            if (
                not staged_path.is_relative_to(staging_root)
                or staged_path == staging_root
                or not staged_path.is_dir()
                or not is_newer_version(self.current_version, version)
            ):
                self._cleanup_staging()
                return
            self._staged = StagedUpdate(
                tag=tag,
                version=version,
                from_version=normalize_version(str(data.get("from_version", self.current_version))),
                asset_name=str(data.get("asset_name", "")),
                sha256=str(data.get("sha256", "")),
                staged_at=str(data.get("staged_at", "")),
                staged_app_dir=staged_rel,
                apply_requested=bool(data.get("apply_requested", False)),
            )
            self._phase = "ready"
        except (KeyError, ValueError, OSError):
            self._cleanup_staging()

    def _read_last_result(self) -> UpdateResult | None:
        data, reason = read_json(self.last_result_file)
        if reason is not None or not isinstance(data, dict):
            return None
        status = data.get("status")
        if status not in ("applied", "rolled_back", "failed"):
            return None
        return UpdateResult(
            status=status,
            from_version=str(data.get("from_version") or "0.0.0"),
            to_version=str(data.get("to_version") or "0.0.0"),
            error=str(data["error"]) if data.get("error") is not None else None,
            at=str(data.get("at") or ""),
        )

    def _cleanup_staging(self) -> None:
        shutil.rmtree(self.staging_dir, ignore_errors=True)
        with contextlib.suppress(OSError):
            self.pending_file.unlink(missing_ok=True)
        self._staged = None

    def _update_available(self) -> bool:
        if self._latest is None:
            return False
        try:
            return is_newer_version(self.current_version, self._latest.version)
        except ValueError:
            return False

    def snapshot(self) -> dict[str, Any]:
        """Return a JSON-serializable status snapshot for ``GET /api/updates``."""
        last_result = self._read_last_result()
        progress = (
            {
                "bytes_downloaded": self._bytes_downloaded,
                "total_bytes": self._total_bytes,
            }
            if self._phase in ("downloading", "verifying", "extracting")
            else None
        )
        return {
            "current_version": self.current_version,
            "install_mode": self.install_mode,
            "supervised": self.supervised,
            "phase": self._phase,
            "update_available": self._update_available(),
            "checked_at": self._checked_at,
            "check_notice": self._check_notice,
            "latest": (
                {
                    "tag": self._latest.tag,
                    "version": self._latest.version,
                    "name": self._latest.name,
                    "notes": self._latest.notes,
                    "html_url": self._latest.html_url,
                    "published_at": self._latest.published_at,
                    "asset_name": self._latest.asset_name,
                    "asset_size": self._latest.asset_size,
                    "downloadable": (
                        self._latest.asset_url is not None
                        and self._latest.checksums_url is not None
                    ),
                }
                if self._latest is not None
                else None
            ),
            "staged": (
                {
                    "tag": self._staged.tag,
                    "version": self._staged.version,
                    "asset_name": self._staged.asset_name,
                    "sha256": self._staged.sha256,
                    "staged_at": self._staged.staged_at,
                    "apply_requested": self._staged.apply_requested,
                }
                if self._staged is not None
                else None
            ),
            "progress": progress,
            "error": self._error,
            "last_result": (
                {
                    "status": last_result.status,
                    "from_version": last_result.from_version,
                    "to_version": last_result.to_version,
                    "error": last_result.error,
                    "at": last_result.at,
                }
                if last_result is not None
                else None
            ),
        }

    def _reject_if_in_progress(self) -> None:
        if self._cancelling or self._phase in (
            "checking",
            "downloading",
            "verifying",
            "extracting",
            "restarting",
        ):
            raise Conflict("当前已有更新任务正在进行", reason="update_in_progress")

    async def check(self) -> dict[str, Any]:
        """Query GitHub Releases for the latest non-draft release."""
        self._reject_if_in_progress()

        self._phase = "checking"
        self._error = None
        self._check_notice = None
        api_url, _custom = resolve_release_api_url()
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": f"OriginTheater/{self.current_version}",
        }
        try:
            client = self._http_client()
            response = await client.get(
                api_url,
                headers=headers,
                timeout=CHECK_TIMEOUT_SECONDS,
                follow_redirects=True,
            )
            if response.status_code == 404:
                self._latest = None
                self._checked_at = _utc_now()
                self._check_notice = "远端仓库暂未找到已发布的正式版本"
            elif response.status_code >= 400:
                raise UpdateError(
                    f"检查更新失败（HTTP {response.status_code}）",
                    details={"status": response.status_code},
                )
            else:
                payload = response.json()
                if not isinstance(payload, dict):
                    raise UpdateError("远端返回了无效的发布信息")
                if payload.get("draft"):
                    self._latest = None
                    self._checked_at = _utc_now()
                    self._check_notice = "远端仓库暂未找到已发布的正式版本"
                else:
                    tag = str(payload.get("tag_name") or "").strip()
                    if not tag or not _SAFE_TAG_RE.fullmatch(tag) or ".." in tag:
                        raise UpdateError(f"远端发布标签不合法：{tag!r}")
                    try:
                        parse_version(tag)
                    except ValueError as exc:
                        raise UpdateError(f"无法解析远端版本号：{tag!r}") from exc

                    assets = payload.get("assets")
                    asset_list = assets if isinstance(assets, list) else []
                    archive, checksums = _select_assets(tag, asset_list, platform=self._platform)
                    self._latest = ReleaseInfo(
                        tag=tag,
                        version=normalize_version(tag),
                        name=str(payload.get("name") or tag),
                        notes=str(payload.get("body") or ""),
                        html_url=_sanitize_html_url(payload.get("html_url")),
                        published_at=(
                            str(payload["published_at"]) if payload.get("published_at") else None
                        ),
                        asset_name=str(archive["name"]) if archive is not None else None,
                        asset_size=(
                            int(archive["size"])
                            if archive and isinstance(archive.get("size"), int)
                            else None
                        ),
                        asset_url=(
                            str(archive["browser_download_url"])
                            if archive and isinstance(archive.get("browser_download_url"), str)
                            else None
                        ),
                        checksums_url=(
                            str(checksums["browser_download_url"])
                            if checksums and isinstance(checksums.get("browser_download_url"), str)
                            else None
                        ),
                    )
                    self._checked_at = _utc_now()
        except UpdateError:
            raise
        except (httpx.HTTPError, ValueError) as exc:
            raise UpdateError(f"检查更新失败：{exc}") from exc
        finally:
            if self._phase == "checking":
                self._phase = "ready" if self._staged is not None else "idle"
        return self.snapshot()

    def start_stage(self) -> dict[str, Any]:
        """Start background download, SHA-256 verification and extraction."""
        if self.install_mode != "prebuilt":
            raise Conflict("当前为源码模式，请通过 git pull 更新代码", reason="source_mode")
        self._reject_if_in_progress()
        if self._latest is None or not self._update_available():
            raise Conflict("没有可下载的新版本，请先检查更新", reason="no_update_available")
        if self._latest.asset_url is None or self._latest.asset_name is None:
            raise Conflict("该版本未提供当前平台可用的发行包", reason="asset_missing")
        if self._latest.checksums_url is None:
            raise Conflict(
                f"该版本缺少 {CHECKSUMS_ASSET_NAME} 校验文件，已拒绝下载",
                reason="checksums_missing",
            )

        release = self._latest
        self._cleanup_staging()
        self._phase = "downloading"
        self._error = None
        self._bytes_downloaded = 0
        self._total_bytes = release.asset_size

        task = asyncio.create_task(self._stage_worker(release))
        self._task = task
        task.add_done_callback(self._on_stage_done)
        return self.snapshot()

    def _on_stage_done(self, task: asyncio.Task[None]) -> None:
        if self._task is task:
            self._task = None
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.error("Unexpected error in update staging worker", exc_info=exc)

    async def _stage_worker(self, release: ReleaseInfo) -> None:
        api_url, custom_override = resolve_release_api_url()
        custom_api_url = api_url if custom_override else None
        headers = {"User-Agent": f"OriginTheater/{self.current_version}"}
        part_path = self.staging_dir / f"{release.asset_name}.part"
        archive_path = self.staging_dir / str(release.asset_name)
        extract_root = self.staging_dir / EXTRACTED_DIR_NAME
        try:
            assert release.checksums_url is not None
            assert release.asset_url is not None
            assert release.asset_name is not None

            client = self._http_client()
            # 1. Stream SHA256SUMS.txt with hop-by-hop redirect validation and size cap.
            sums_chunks = bytearray()
            async with _open_validated_stream(
                client,
                release.checksums_url,
                headers=headers,
                timeout=DOWNLOAD_TIMEOUT,
                custom_api_url=custom_api_url,
            ) as sums_resp:
                if sums_resp.status_code >= 400:
                    raise RuntimeError(
                        f"下载 {CHECKSUMS_ASSET_NAME} 失败（HTTP {sums_resp.status_code}）"
                    )
                async for chunk in sums_resp.aiter_bytes(16384):
                    if not chunk:
                        continue
                    if len(sums_chunks) + len(chunk) > MAX_CHECKSUMS_BYTES:
                        raise RuntimeError(f"{CHECKSUMS_ASSET_NAME} 体积异常")
                    sums_chunks.extend(chunk)
            expected_sha = _parse_checksums(
                sums_chunks.decode("utf-8"), release.asset_name
            )

            # 2. Stream archive to staging with hop-by-hop redirect validation and SHA-256.
            self.staging_dir.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256()
            async with _open_validated_stream(
                client,
                release.asset_url,
                headers=headers,
                timeout=DOWNLOAD_TIMEOUT,
                custom_api_url=custom_api_url,
            ) as response:
                if response.status_code >= 400:
                    raise RuntimeError(f"下载发行包失败（HTTP {response.status_code}）")
                content_length = response.headers.get("content-length")
                if content_length and content_length.isdigit():
                    total = int(content_length)
                    if total > MAX_ARCHIVE_BYTES:
                        raise RuntimeError("发行包体积超出安全上限")
                    self._total_bytes = total
                with part_path.open("wb") as fh:
                    async for chunk in response.aiter_bytes(65536):
                        if not chunk:
                            continue
                        self._bytes_downloaded += len(chunk)
                        if self._bytes_downloaded > MAX_ARCHIVE_BYTES:
                            raise RuntimeError("发行包体积超出安全上限")
                        fh.write(chunk)
                        digest.update(chunk)

            # 3. Verify SHA-256 digest.
            self._phase = "verifying"
            actual_sha = digest.hexdigest().lower()
            if not hmac.compare_digest(actual_sha, expected_sha):
                raise RuntimeError("SHA-256 校验失败，发行包可能已损坏或被篡改")
            os.replace(part_path, archive_path)

            # 4. Safely extract off the event loop with cooperative cancellation.
            self._phase = "extracting"
            cancel_event = threading.Event()
            loop = asyncio.get_running_loop()
            extract_future = loop.run_in_executor(
                None,
                lambda: _extract_archive_safely(
                    archive_path,
                    extract_root,
                    tag=release.tag,
                    cancel_event=cancel_event,
                ),
            )
            try:
                app_dir = await asyncio.shield(extract_future)
            except asyncio.CancelledError:
                cancel_event.set()
                with contextlib.suppress(Exception):
                    await extract_future
                raise

            with contextlib.suppress(OSError):
                archive_path.unlink(missing_ok=True)

            # Copy the trusted applier script outside scripts/ before restart.
            self._copy_applier_script()

            staged_rel = app_dir.relative_to(self.update_dir).as_posix()
            staged_at = _utc_now()
            staged = StagedUpdate(
                tag=release.tag,
                version=release.version,
                from_version=self.current_version,
                asset_name=release.asset_name,
                sha256=actual_sha,
                staged_at=staged_at,
                staged_app_dir=staged_rel,
                apply_requested=False,
            )
            self._write_pending(staged)
            self._staged = staged
            self._phase = "ready"
            logger.info("Staged update %s (%s)", staged.tag, staged.sha256[:12])
        except asyncio.CancelledError:
            # Leave phase transition to cancel_or_discard() / shutdown() so no
            # concurrent start_stage() can race before cleanup finishes.
            self._cleanup_staging()
            raise
        except Exception as exc:
            logger.warning("Failed to stage update %s: %s", release.tag, exc)
            self._cleanup_staging()
            self._phase = "error"
            self._error = str(exc)

    def _copy_applier_script(self) -> None:
        src = self.app_root / "scripts" / "apply_update.py"
        if not src.is_file():
            raise RuntimeError("缺少更新应用脚本 scripts/apply_update.py")
        self.update_dir.mkdir(parents=True, exist_ok=True)
        write_bytes_atomic(self.update_dir / APPLIER_COPY_NAME, src.read_bytes())

    def _write_pending(self, staged: StagedUpdate) -> None:
        self.update_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": 1,
            "tag": staged.tag,
            "version": staged.version,
            "from_version": staged.from_version,
            "asset_name": staged.asset_name,
            "sha256": staged.sha256,
            "staged_at": staged.staged_at,
            "staged_app_dir": staged.staged_app_dir,
            "apply_requested": staged.apply_requested,
        }
        write_text_atomic(
            self.pending_file, json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        )

    async def cancel_or_discard(self) -> dict[str, Any]:
        """Cancel an active download/extraction or remove a staged update."""
        if self._phase == "restarting":
            raise Conflict("服务正在重启应用更新，无法取消", reason="update_restarting")
        if self._cancelling or self._phase == "checking":
            raise Conflict("当前已有更新任务正在进行", reason="update_in_progress")

        self._cancelling = True
        try:
            task = self._task
            if task is not None and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            self._cleanup_staging()
            self._phase = "idle"
            self._error = None
            self._bytes_downloaded = 0
            self._total_bytes = None
            return self.snapshot()
        finally:
            self._cancelling = False

    def request_apply(self) -> dict[str, Any]:
        """Mark the staged update for apply and trigger graceful restart when supervised."""
        if self.install_mode != "prebuilt":
            raise Conflict("当前为源码模式，不支持应用内覆盖升级", reason="source_mode")
        if self._phase == "restarting":
            raise Conflict("服务正在重启应用更新", reason="update_restarting")
        if self._cancelling or self._phase in (
            "checking",
            "downloading",
            "verifying",
            "extracting",
        ):
            raise Conflict("当前已有更新任务正在进行", reason="update_in_progress")
        if self._phase != "ready" or self._staged is None:
            raise Conflict("没有已就绪的暂存更新，请先下载更新", reason="no_staged_update")

        staged_path = (self.update_dir / self._staged.staged_app_dir).resolve()
        if not staged_path.is_dir():
            self._cleanup_staging()
            self._phase = "idle"
            raise Conflict("暂存的更新文件已不存在，请重新下载", reason="no_staged_update")

        if self._is_busy():
            raise Conflict(
                "当前有正在进行的生成或插件任务，请等待完成或取消后再重启升级",
                reason="busy",
            )

        self._copy_applier_script()
        updated = StagedUpdate(
            tag=self._staged.tag,
            version=self._staged.version,
            from_version=self._staged.from_version,
            asset_name=self._staged.asset_name,
            sha256=self._staged.sha256,
            staged_at=self._staged.staged_at,
            staged_app_dir=self._staged.staged_app_dir,
            apply_requested=True,
        )
        self._write_pending(updated)
        self._staged = updated

        restarting = self.supervised and self._request_restart is not None
        if restarting:
            self._phase = "restarting"
            assert self._request_restart is not None
            loop = asyncio.get_running_loop()
            self._restart_handle = loop.call_later(RESTART_DELAY_SECONDS, self._request_restart)
            logger.info(
                "Scheduled restart (exit %d) to apply update %s",
                RESTART_FOR_UPDATE_EXIT_CODE,
                updated.tag,
            )

        return {
            "restarting": restarting,
            "supervised": self.supervised,
            "target_version": updated.version,
            "tag": updated.tag,
        }

    def dismiss_result(self) -> dict[str, Any]:
        """Clear the last upgrade/rollback result banner."""
        with contextlib.suppress(OSError):
            self.last_result_file.unlink(missing_ok=True)
        return self.snapshot()

    async def shutdown(self) -> None:
        """Cancel any in-flight staging task and pending restart timer on shutdown."""
        if self._restart_handle is not None:
            self._restart_handle.cancel()
            self._restart_handle = None
        task = self._task
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
