"""插件包目录与版本指针。

磁盘是插件包内容与版本的权威源；PG 只存安装记录、启停状态、配置与审计。
本模块只做路径解析、原子读写与包解压，不接触数据库。
"""

from __future__ import annotations

import io
import json
import logging
import os
import shutil
import stat
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from plugin_bus.errors import PluginConflict, PluginPackageInvalid
from plugin_bus.manifest import Manifest, load_manifest, parse_semver

logger = logging.getLogger(__name__)

MAX_ARCHIVE_FILES = 5000
# 用户级停用区目录名；只隔离二进制包，启停状态仍以 PG 为准。
DISABLED_DIR_NAME = "plugins-disabled"

# 随代码发布的内置插件源码根：只读、进程内运行，发布级不复制到用户目录。
SYS_PLUGINS_ROOT = Path(__file__).resolve().parent / "sys_plugins"


def safe_component(value: str, fallback: str = "plugin") -> str:
    """把插件 ID / 版本号清洗成安全的目录名。"""
    cleaned = "".join(
        char for char in str(value or "") if char.isalnum() or char in {"-", "_", "."}
    )[:96]
    return cleaned or fallback


def plugin_dir(user_id: str, plugin_id: str) -> Path:
    from agent.config import plugin_user_root

    return plugin_user_root(user_id) / safe_component(plugin_id)


def versions_dir(user_id: str, plugin_id: str) -> Path:
    return plugin_dir(user_id, plugin_id) / "versions"


def version_dir(user_id: str, plugin_id: str, version: str) -> Path:
    return versions_dir(user_id, plugin_id) / safe_component(version, "0.0.0")


def disabled_plugin_dir(user_id: str, plugin_id: str) -> Path:
    """用户级停用区：``users/{uid}/plugins-disabled/{plugin_id}``。"""
    from agent.config import plugin_user_root

    return plugin_user_root(user_id) / DISABLED_DIR_NAME / safe_component(plugin_id)


def resolve_version_dir(user_id: str, plugin_id: str, version: str) -> Path:
    """优先返回启用区版本目录；不存在时回退停用区。"""
    active = version_dir(user_id, plugin_id, version)
    if active.is_dir():
        return active
    disabled = disabled_plugin_dir(user_id, plugin_id) / safe_component(version, "0.0.0")
    return disabled if disabled.is_dir() else active


def version_exists(user_id: str, plugin_id: str, version: str) -> bool:
    return resolve_version_dir(user_id, plugin_id, version).is_dir()


def data_dir(user_id: str, plugin_id: str) -> Path:
    return plugin_dir(user_id, plugin_id) / "data"


def logs_dir(user_id: str, plugin_id: str) -> Path:
    return plugin_dir(user_id, plugin_id) / "logs"


def stdio_log_path(user_id: str, plugin_id: str) -> Path:
    return logs_dir(user_id, plugin_id) / "stdio.log"


def current_path(user_id: str, plugin_id: str) -> Path:
    return plugin_dir(user_id, plugin_id) / "current.json"


def ensure_plugin_dirs(user_id: str, plugin_id: str, version: str) -> None:
    """创建版本目录、data 与 logs；失败直接抛出，由调用方回滚。"""
    version_dir(user_id, plugin_id, version).mkdir(parents=True, exist_ok=True)
    data_dir(user_id, plugin_id).mkdir(parents=True, exist_ok=True)
    logs_dir(user_id, plugin_id).mkdir(parents=True, exist_ok=True)


def read_current(user_id: str, plugin_id: str) -> str:
    path = current_path(user_id, plugin_id)
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig") or "{}")
    except (OSError, json.JSONDecodeError):
        return ""
    version = payload.get("version") if isinstance(payload, dict) else ""
    return str(version or "").strip()


def write_current(user_id: str, plugin_id: str, version: str) -> None:
    """原子切换版本指针，失败不破坏原文件。"""
    path = current_path(user_id, plugin_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": version}
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    with tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        dir=str(path.parent),
        prefix=".current.",
        suffix=".tmp",
        delete=False,
    ) as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
        temporary = Path(handle.name)
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def list_versions(user_id: str, plugin_id: str) -> list[str]:
    """合并启用区与停用区的版本，停用不影响版本共存与回滚。"""
    found: set[str] = set()
    for root in (versions_dir(user_id, plugin_id), disabled_plugin_dir(user_id, plugin_id)):
        if not root.is_dir():
            continue
        found.update(
            child.name
            for child in root.iterdir()
            if child.is_dir() and parse_semver(child.name) is not None
        )
    return sorted(found, key=lambda item: parse_semver(item) or (0, 0, 0))


def move_plugin_versions(user_id: str, plugin_id: str, *, disabled: bool) -> int:
    """在启用区与停用区之间搬移版本目录；返回实际搬移数量。

    停用只隔离包文件，``current.json`` 与插件数据保持原位；重新启用时
    按原版本指针恢复，无需重新安装。
    """
    active = versions_dir(user_id, plugin_id)
    parked = disabled_plugin_dir(user_id, plugin_id)
    source, target = (active, parked) if disabled else (parked, active)
    if not source.is_dir():
        return 0
    target.mkdir(parents=True, exist_ok=True)
    moved = 0
    for child in list(source.iterdir()):
        if not child.is_dir() or parse_semver(child.name) is None:
            continue
        destination = target / child.name
        if destination.exists():
            # 目标已存在时保留目标，删除源目录，避免两边各留一份。
            shutil.rmtree(child, ignore_errors=True)
            continue
        try:
            shutil.move(str(child), str(destination))
            moved += 1
        except OSError:
            logger.warning("搬移插件版本失败: %s -> %s", child, destination, exc_info=True)
    try:
        source.rmdir()
    except OSError:
        pass
    return moved


def latest_version(user_id: str, plugin_id: str) -> str:
    versions = list_versions(user_id, plugin_id)
    return versions[-1] if versions else ""


@dataclass(frozen=True)
class InstalledPlugin:
    plugin_id: str
    version: str
    path: Path
    source: str
    manifest: Manifest

    def summary(self) -> dict[str, object]:
        return {
            "plugin_id": self.plugin_id,
            "version": self.version,
            "path": str(self.path),
            "source": self.source,
        }


def _load_from_version_dir(
    directory: Path, *, source: str, project_level: bool = False
) -> InstalledPlugin | None:
    try:
        manifest = load_manifest(
            directory / "manifest.json",
            source=source,
            project_level=project_level,
        )
    except Exception:
        logger.debug("跳过无效插件版本目录: %s", directory, exc_info=True)
        return None
    return InstalledPlugin(
        plugin_id=manifest.plugin_id,
        version=manifest.version,
        path=directory,
        source=source,
        manifest=manifest,
    )


def _plugin_index_roots(user_id: str) -> list[Path]:
    """索引签名只看版本指针，避免遍历插件包内的大文件。

    安装、启停、卸载都会主动失效索引，因此不需要把 versions/ 全量纳入签名。
    """
    from agent.config import plugin_user_root

    root = plugin_user_root(user_id)
    if not root.is_dir():
        return [root]
    pointers = [
        child / "current.json"
        for child in root.iterdir()
        if child.is_dir()
        and not child.name.startswith(".")
        and child.name != DISABLED_DIR_NAME
    ]
    return pointers or [root]


def _scan_user_plugin_entries(user_id: str) -> list[dict[str, Any]]:
    """构建用户插件索引：只读 current.json 与 manifest，正文不进入索引。"""
    from agent.config import plugin_user_root

    root = plugin_user_root(user_id)
    entries: list[dict[str, Any]] = []
    if not root.is_dir():
        return entries
    for child in root.iterdir():
        if not child.is_dir() or child.name.startswith(".") or child.name == DISABLED_DIR_NAME:
            continue
        plugin_id = child.name
        version = read_current(user_id, plugin_id)
        if not version:
            versions = list_versions(user_id, plugin_id)
            version = versions[-1] if versions else ""
        if not version:
            continue
        directory = resolve_version_dir(user_id, plugin_id, version)
        try:
            manifest = load_manifest(directory / "manifest.json", source="user")
        except Exception:
            logger.debug("跳过无效用户插件: %s", directory, exc_info=True)
            continue
        entries.append(
            {
                "plugin_id": plugin_id,
                "version": version,
                "path": str(directory),
                "source": "user",
                "manifest": manifest.raw,
            }
        )
    return entries


def discover_user_plugins(user_id: str) -> dict[str, InstalledPlugin]:
    """扫描用户目录：以 ``current.json`` 指向的版本为准。

    索引缓存 ``cache/index/plugins-{uid}.json`` 只保存元信息与 manifest 原文；
    缓存损坏或路径失效时自动回退实时扫描。
    """
    found: dict[str, InstalledPlugin] = {}
    try:
        from agent import file_index
        from plugin_bus.manifest import manifest_from_dict

        entries = file_index.get(
            "plugins",
            user_id,
            _plugin_index_roots(user_id),
            lambda: _scan_user_plugin_entries(user_id),
        )
        for entry in entries:
            directory = Path(str(entry.get("path") or ""))
            raw = entry.get("manifest")
            if not directory.is_dir() or not isinstance(raw, dict):
                # 快照过期（手工删除/搬移）时整体回退实时扫描，避免漏掉插件。
                raise RuntimeError("stale plugin index")
            manifest = manifest_from_dict(raw, source=str(entry.get("source") or "user"))
            found[manifest.plugin_id] = InstalledPlugin(
                plugin_id=manifest.plugin_id,
                version=manifest.version,
                path=directory,
                source=str(entry.get("source") or "user"),
                manifest=manifest,
            )
    except Exception:
        logger.debug("用户插件索引不可用，回退实时扫描", exc_info=True)
        found.clear()
        for entry in _scan_user_plugin_entries(user_id):
            item = _load_from_version_dir(
                Path(str(entry["path"])), source="user"
            )
            if item is not None:
                found[item.plugin_id] = item
    return found


def discover_sys_plugins() -> dict[str, InstalledPlugin]:
    """扫描随包的进程内内置插件：``sys_plugins/{plugin_id}/manifest.json``。"""
    found: dict[str, InstalledPlugin] = {}
    if not SYS_PLUGINS_ROOT.is_dir():
        return found
    for child in SYS_PLUGINS_ROOT.iterdir():
        if not child.is_dir() or child.name.startswith(("_", ".")):
            continue
        if not (child / "manifest.json").is_file():
            continue
        item = _load_from_version_dir(child, source="builtin")
        if item is not None:
            found[item.plugin_id] = item
    return found


def _tree_signature(root: Path) -> str:
    """内置插件源码签名：文件数、总大小与最大 mtime。"""
    latest = 0
    total = 0
    count = 0
    try:
        for path in root.rglob("*"):
            if not path.is_file() or path.suffix == ".pyc":
                continue
            try:
                stat_result = path.stat()
            except OSError:
                continue
            latest = max(latest, stat_result.st_mtime_ns)
            total += stat_result.st_size
            count += 1
    except OSError:
        pass
    return f"{count}:{total}:{latest}"


def ensure_builtin_plugins(root: Path) -> None:
    """把随包内置插件同步到发布级目录：``{plugin_id}/{version}/``。

    发布级目录只读；源码里改动后按签名整体刷新。拷贝失败时保留现有目录，
    并回退到 ``sys_plugins`` 直接加载，不影响内置插件可用性。
    """
    source = SYS_PLUGINS_ROOT
    try:
        root.mkdir(parents=True, exist_ok=True)
        if not source.is_dir():
            return
        signature = _tree_signature(source)
        marker = root / ".builtin-version"
        if marker.is_file() and marker.read_text(encoding="utf-8").strip() == signature:
            return

        temporary = root.with_name(f"{root.name}.new-{os.getpid()}")
        if temporary.exists():
            shutil.rmtree(temporary)
        temporary.mkdir(parents=True)
        for child in source.iterdir():
            manifest_path = child / "manifest.json"
            if not child.is_dir() or not manifest_path.is_file():
                continue
            try:
                payload = json.loads(manifest_path.read_text(encoding="utf-8-sig") or "{}")
                version = safe_component(str(payload.get("version") or "0.0.0"), "0.0.0")
                plugin_id = safe_component(str(payload.get("plugin_id") or child.name))
            except (OSError, json.JSONDecodeError):
                logger.debug("跳过无效内置插件: %s", child, exc_info=True)
                continue
            shutil.copytree(
                child,
                temporary / plugin_id / version,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
        (temporary / ".builtin-version").write_text(signature, encoding="utf-8")
        if root.exists():
            shutil.rmtree(root)
        temporary.replace(root)
        logger.info("内置插件已刷新：%s", root)
    except OSError:
        logger.warning("同步内置插件失败，继续使用现有目录或 sys_plugins：%s", root, exc_info=True)
        temporary = root.with_name(f"{root.name}.new-{os.getpid()}")
        if temporary.exists():
            shutil.rmtree(temporary, ignore_errors=True)


def discover_builtin_plugins() -> dict[str, InstalledPlugin]:
    """扫描内置目录：发布级版本化目录优先，随包 sys_plugins 兜底。"""
    from agent.config import PLUGIN_BUILTIN_ROOT

    ensure_builtin_plugins(PLUGIN_BUILTIN_ROOT)
    found: dict[str, InstalledPlugin] = {}
    if PLUGIN_BUILTIN_ROOT.is_dir():
        for plugin_path in PLUGIN_BUILTIN_ROOT.iterdir():
            if not plugin_path.is_dir():
                continue
            versions = [
                child
                for child in plugin_path.iterdir()
                if child.is_dir() and parse_semver(child.name) is not None
            ]
            versions.sort(key=lambda item: parse_semver(item.name) or (0, 0, 0))
            if not versions:
                continue
            item = _load_from_version_dir(versions[-1], source="builtin")
            if item is not None:
                found[item.plugin_id] = item
    # 发布级目录存在时以它为准；拷贝失败时才用源码目录兜底。
    fallback = discover_sys_plugins()
    fallback.update(found)
    return fallback


def discover_project_plugins(project_root: Path | None) -> dict[str, InstalledPlugin]:
    """项目级插件：``<project>/.commonharness/plugins/{plugin_id}``。"""
    found: dict[str, InstalledPlugin] = {}
    if project_root is None:
        return found
    root = Path(project_root) / ".commonharness" / "plugins"
    if not root.is_dir():
        return found
    for child in root.iterdir():
        if not child.is_dir():
            continue
        item = _load_from_version_dir(child, source="project", project_level=True)
        if item is not None:
            found[item.plugin_id] = item
    return found


def discover_installed(
    user_id: str, project_root: Path | None = None
) -> dict[str, InstalledPlugin]:
    """按 项目级 > 用户级 > 系统内置 的覆盖顺序返回已安装插件。"""
    merged: dict[str, InstalledPlugin] = {}
    merged.update(discover_builtin_plugins())
    merged.update(discover_user_plugins(user_id))
    merged.update(discover_project_plugins(project_root))
    return merged


def remove_plugin_versions(user_id: str, plugin_id: str) -> None:
    """卸载时删除启用区与停用区的版本目录，保留 data 与 logs。"""
    for root in (versions_dir(user_id, plugin_id), disabled_plugin_dir(user_id, plugin_id)):
        if root.is_dir():
            shutil.rmtree(root, ignore_errors=False)
    current_path(user_id, plugin_id).unlink(missing_ok=True)


def usage(root: Path) -> tuple[int, int]:
    """返回 (文件数, 字节数)，忽略 __pycache__ 与 .pyc。"""
    files = 0
    size = 0
    if not root.is_dir():
        return files, size
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [name for name in dirnames if name != "__pycache__"]
        for filename in filenames:
            if filename.endswith(".pyc"):
                continue
            try:
                stat_result = (Path(dirpath) / filename).stat()
            except OSError:
                continue
            files += 1
            size += stat_result.st_size
    return files, size


def check_quota(user_id: str, *, max_bytes: int, max_plugins: int, adding: bool) -> None:
    from agent.config import plugin_user_root

    root = plugin_user_root(user_id)
    _, size = usage(root)
    if size > max_bytes:
        raise PluginConflict(
            f"用户插件目录超过配额（{size // (1024 * 1024)} MB），"
            f"上限 {max_bytes // (1024 * 1024)} MB"
        )
    if adding:
        count = len(discover_user_plugins(user_id))
        if count >= max_plugins:
            raise PluginConflict(f"插件数量超过上限 {max_plugins} 个")


def safe_extract_zip(data: bytes, destination: Path, *, max_bytes: int) -> Path:
    """校验并解压 ZIP，返回包含 manifest.json 的包根目录。"""
    destination.mkdir(parents=True, exist_ok=True)
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as error:
        raise PluginPackageInvalid(f"不是合法的 ZIP 包: {error}") from error

    with archive:
        members = archive.infolist()
        if len(members) > MAX_ARCHIVE_FILES:
            raise PluginPackageInvalid(
                f"包内文件过多（{len(members)}），上限 {MAX_ARCHIVE_FILES}"
            )
        total = sum(member.file_size for member in members)
        if total > max_bytes:
            raise PluginPackageInvalid(
                f"包解压后超过 {max_bytes // (1024 * 1024)} MB 限制"
            )
        for member in members:
            name = member.filename.replace("\\", "/")
            if name.startswith("/") or any(part == ".." for part in name.split("/")):
                raise PluginPackageInvalid(f"包内存在非法路径: {member.filename}")
            mode = member.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise PluginPackageInvalid(f"包内不允许符号链接: {member.filename}")
        archive.extractall(destination)

    root = find_package_root(destination)
    if root is None:
        raise PluginPackageInvalid("包内没有找到 manifest.json")
    return root


def find_package_root(extracted: Path) -> Path | None:
    """兼容「根目录直接放 manifest」与「单层目录包裹」两种包结构。"""
    if (extracted / "manifest.json").is_file():
        return extracted
    candidates = [
        child
        for child in extracted.iterdir()
        if child.is_dir() and (child / "manifest.json").is_file()
    ]
    if len(candidates) == 1:
        return candidates[0]
    return None


def resolve_ui_file(
    plugin_path: Path, entry: str
) -> Path | None:
    """解析 UI 静态文件，禁止路径穿越。"""
    relative = str(entry or "").replace("\\", "/").lstrip("/")
    parts = relative.split("/")
    if not relative or any(part in {"", ".", ".."} for part in parts):
        return None
    candidate = (plugin_path / relative).resolve()
    try:
        candidate.relative_to(plugin_path.resolve())
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def iter_package_files(root: Path) -> Iterable[tuple[Path, bytes]]:
    """遍历包内文件，供沙箱上传使用。"""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [name for name in dirnames if name != "__pycache__"]
        for filename in filenames:
            if filename.endswith(".pyc"):
                continue
            path = Path(dirpath) / filename
            try:
                yield path, path.read_bytes()
            except OSError:
                logger.debug("读取插件文件失败: %s", path, exc_info=True)


__all__ = [
    "InstalledPlugin",
    "safe_component",
    "plugin_dir",
    "versions_dir",
    "version_dir",
    "disabled_plugin_dir",
    "resolve_version_dir",
    "version_exists",
    "move_plugin_versions",
    "ensure_builtin_plugins",
    "data_dir",
    "logs_dir",
    "stdio_log_path",
    "current_path",
    "ensure_plugin_dirs",
    "read_current",
    "write_current",
    "list_versions",
    "latest_version",
    "discover_user_plugins",
    "discover_sys_plugins",
    "discover_builtin_plugins",
    "discover_project_plugins",
    "discover_installed",
    "remove_plugin_versions",
    "usage",
    "check_quota",
    "safe_extract_zip",
    "find_package_root",
    "resolve_ui_file",
    "iter_package_files",
]
