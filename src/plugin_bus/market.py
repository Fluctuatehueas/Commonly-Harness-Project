"""插件市场仓库（发布侧）。

目录布局::

    <PLUGIN_MARKET_ROOT>/{user_id}/{plugin_id}/{version}/
        package/            # 解压后的插件包，manifest.json 已按表单覆盖重写
        publish.json        # 发布元数据：sha256、大小、发布者、时间

市场目录只存“作者发布出来的内容”，用户安装后的运行目录仍由
``agent.config.PLUGIN_ROOT`` 管理，两者互不覆盖。
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from plugin_bus import scanner, storage
from plugin_bus.errors import PluginConflict, PluginNotFound, PluginPackageInvalid
from plugin_bus.manifest import Manifest, load_manifest, manifest_from_dict

logger = logging.getLogger(__name__)

MARKET_SOURCE = "market"
PACKAGE_DIRNAME = "package"
PUBLISH_FILENAME = "publish.json"
TMP_DIRNAME = ".tmp"
YANKED_DIRNAME = ".yanked"


def _config() -> Any:
    from agent import config

    return config


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def market_root() -> Path:
    """市场仓库根目录；不存在时创建。"""
    root = Path(_config().PLUGIN_MARKET_ROOT)
    root.mkdir(parents=True, exist_ok=True)
    return root


def _safe_user(user_id: str) -> str:
    from agent.identity import safe_user_id

    return safe_user_id(user_id)


def user_root(user_id: str) -> Path:
    return market_root() / _safe_user(user_id)


def version_dir(user_id: str, plugin_id: str, version: str) -> Path:
    return (
        user_root(user_id)
        / storage.safe_component(plugin_id)
        / storage.safe_component(version, "0.0.0")
    )


def package_dir(user_id: str, plugin_id: str, version: str) -> Path:
    return version_dir(user_id, plugin_id, version) / PACKAGE_DIRNAME


def relative_package_path(user_id: str, plugin_id: str, version: str) -> str:
    """返回相对市场根的包路径，供 DB 存储。"""
    return package_dir(user_id, plugin_id, version).relative_to(market_root()).as_posix()


def resolve_package_path(package_path: str) -> Path:
    """把 DB 里的相对路径还原为绝对路径，拒绝越界。"""
    root = market_root()
    candidate = (root / str(package_path or "")).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as error:
        raise PluginPackageInvalid(f"市场包路径越界: {package_path!r}") from error
    return candidate


def _dir_digest(root: Path) -> tuple[str, int]:
    """对包内容做稳定摘要（按相对路径排序），返回 (sha256, 字节数)。"""
    digest = hashlib.sha256()
    total = 0
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        relative = path.relative_to(root).as_posix()
        data = path.read_bytes()
        total += len(data)
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(data)
    return digest.hexdigest(), total


def _write_manifest(package: Path, raw: dict[str, Any]) -> None:
    (package / "manifest.json").write_text(
        json.dumps(raw, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def draft_from_manifest(manifest: Manifest) -> dict[str, Any]:
    """把清单转成前端表单草稿。"""
    return {
        "plugin_id": manifest.plugin_id,
        "name": manifest.name,
        "version": manifest.version,
        "description": manifest.description,
        "author": {
            "name": manifest.author_name,
            "homepage": manifest.author_homepage,
        },
        "license": manifest.license,
        "tags": list(manifest.tags),
        "capabilities": list(manifest.capabilities),
        "permissions": list(manifest.permissions),
        "runtime": manifest.runtime.to_dict(),
        "transport": manifest.transport.to_dict(),
        "harnessVersion": {
            "min": manifest.harness_version.minimum,
            "max": manifest.harness_version.maximum,
        },
        "configSchema": dict(manifest.config_schema),
        "changelog": list(manifest.changelog),
    }


def apply_metadata(manifest: Manifest, metadata: dict[str, Any] | None) -> Manifest:
    """把表单覆盖项合并进清单并重新校验。

    只允许改展示/权限类字段；``plugin_id``、``version``、``runtime``、``transport``
    保持包内声明，避免市场条目与实际执行方式不一致。
    """
    if not metadata:
        return manifest

    raw = dict(manifest.raw)
    raw["source"] = MARKET_SOURCE

    for key in ("name", "description", "license"):
        value = metadata.get(key)
        if isinstance(value, str) and value.strip():
            raw[key] = value.strip()

    author = dict(raw.get("author") or {})
    if isinstance(metadata.get("author_name"), str) and metadata["author_name"].strip():
        author["name"] = metadata["author_name"].strip()
    if isinstance(metadata.get("author_homepage"), str):
        author["homepage"] = metadata["author_homepage"].strip()
    raw["author"] = author

    if isinstance(metadata.get("tags"), list):
        raw["tag"] = [str(item).strip() for item in metadata["tags"] if str(item).strip()]
    if isinstance(metadata.get("capabilities"), list):
        raw["capabilities"] = [
            str(item).strip() for item in metadata["capabilities"] if str(item).strip()
        ]
    if isinstance(metadata.get("permissions"), list):
        raw["permissions"] = [
            str(item).strip() for item in metadata["permissions"] if str(item).strip()
        ]

    harness = dict(raw.get("harnessVersion") or {})
    if isinstance(metadata.get("harness_min"), str) and metadata["harness_min"].strip():
        harness["min"] = metadata["harness_min"].strip()
    if isinstance(metadata.get("harness_max"), str) and metadata["harness_max"].strip():
        harness["max"] = metadata["harness_max"].strip()
    raw["harnessVersion"] = harness

    if isinstance(metadata.get("changelog"), list):
        raw["changelog"] = metadata["changelog"]

    return manifest_from_dict(raw, source=MARKET_SOURCE)


def inspect_archive(data: bytes, *, max_bytes: int) -> dict[str, Any]:
    """解析上传包：返回表单草稿、扫描结果与摘要，不落市场目录。"""
    root = market_root()
    temporary = root / TMP_DIRNAME
    temporary.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=temporary) as tmp:
        package = storage.safe_extract_zip(
            data, Path(tmp) / "extract", max_bytes=max_bytes
        )
        manifest = load_manifest(package / "manifest.json", source=MARKET_SOURCE)
        report = scanner.scan_directory(package, max_bytes=max_bytes)
        if not report.ok:
            raise PluginPackageInvalid(
                "静态扫描未通过: "
                + "; ".join(issue.message for issue in report.issues if issue.level == "high")
            )
        digest, size = _dir_digest(package)
        return {
            "draft": draft_from_manifest(manifest),
            "manifest": manifest.raw,
            "sha256": digest,
            "size_bytes": size,
            "scan": report.to_dict(),
        }


async def publish_archive(
    data: bytes,
    *,
    user_id: str,
    metadata: dict[str, Any] | None = None,
    max_bytes: int,
    overwrite: bool = False,
    sandbox_backend: Any | None = None,
    verify: bool = False,
) -> dict[str, Any]:
    """发布一个版本：校验 → 可选沙箱试运行 → 落到市场目录 → 返回 DB 记录字段。"""
    root = market_root()
    temporary = root / TMP_DIRNAME
    temporary.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(dir=temporary) as tmp:
        package = storage.safe_extract_zip(
            data, Path(tmp) / "extract", max_bytes=max_bytes
        )
        source_manifest = load_manifest(package / "manifest.json", source=MARKET_SOURCE)
        manifest = apply_metadata(source_manifest, metadata)
        if manifest.version != source_manifest.version:
            raise PluginPackageInvalid("表单不能修改 version；升级请发布新版本")
        if manifest.plugin_id != source_manifest.plugin_id:
            raise PluginPackageInvalid("表单不能修改 plugin_id")

        # 表单覆盖结果写回包内清单，保证市场条目与安装后的清单一致
        _write_manifest(package, manifest.raw)

        report = scanner.scan_directory(package, max_bytes=max_bytes)
        if not report.ok:
            raise PluginPackageInvalid(
                "静态扫描未通过: "
                + "; ".join(issue.message for issue in report.issues if issue.level == "high")
            )

        if verify and sandbox_backend is not None:
            from plugin_bus.sandbox_verify import verify_package

            await verify_package(
                package_root=package,
                manifest=manifest,
                sandbox_backend=sandbox_backend,
                required=False,
            )

        destination = version_dir(user_id, manifest.plugin_id, manifest.version)
        if destination.exists():
            if not overwrite:
                raise PluginConflict(
                    f"该版本已存在: {manifest.plugin_id}@{manifest.version}",
                    plugin_id=manifest.plugin_id,
                )
            shutil.rmtree(destination, ignore_errors=True)

        destination.mkdir(parents=True, exist_ok=True)
        target = destination / PACKAGE_DIRNAME
        shutil.move(str(package), str(target))

        digest, size = _dir_digest(target)
        publish_payload = {
            "user_id": user_id,
            "plugin_id": manifest.plugin_id,
            "version": manifest.version,
            "sha256": digest,
            "size_bytes": size,
            "published_at": _now_iso(),
            "updated_at": _now_iso(),
            "scan": report.to_dict(),
        }
        (destination / PUBLISH_FILENAME).write_text(
            json.dumps(publish_payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    return _entry_from_publish(
        user_id=user_id,
        manifest=manifest,
        package_path=relative_package_path(user_id, manifest.plugin_id, manifest.version),
        sha256=digest,
        size_bytes=size,
    )


def update_metadata(
    user_id: str,
    plugin_id: str,
    version: str,
    metadata: dict[str, Any] | None,
) -> dict[str, Any]:
    """只改已发布版本的展示/权限元数据，并重写包内清单。"""
    destination = version_dir(user_id, plugin_id, version)
    package = destination / PACKAGE_DIRNAME
    if not package.is_dir():
        raise PluginNotFound(plugin_id)

    current = load_manifest(package / "manifest.json", source=MARKET_SOURCE)
    manifest = apply_metadata(current, metadata)
    if manifest.version != current.version or manifest.plugin_id != current.plugin_id:
        raise PluginPackageInvalid("不能修改 plugin_id 或 version")
    _write_manifest(package, manifest.raw)

    digest, size = _dir_digest(package)
    publish_path = destination / PUBLISH_FILENAME
    payload: dict[str, Any] = {}
    try:
        payload = json.loads(publish_path.read_text(encoding="utf-8-sig") or "{}")
    except (OSError, json.JSONDecodeError):
        payload = {}
    payload.update(
        {
            "user_id": user_id,
            "plugin_id": plugin_id,
            "version": version,
            "sha256": digest,
            "size_bytes": size,
            "updated_at": _now_iso(),
        }
    )
    publish_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    return _entry_from_publish(
        user_id=user_id,
        manifest=manifest,
        package_path=relative_package_path(user_id, plugin_id, version),
        sha256=digest,
        size_bytes=size,
    )


def yank_version(user_id: str, plugin_id: str, version: str) -> bool:
    """下架一个版本：移动到 ``.yanked``，市场不再展示，已安装用户不受影响。"""
    source = version_dir(user_id, plugin_id, version)
    if not source.is_dir():
        return False
    target = (
        market_root()
        / YANKED_DIRNAME
        / _safe_user(user_id)
        / storage.safe_component(plugin_id)
        / storage.safe_component(version, "0.0.0")
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    shutil.move(str(source), str(target))
    return True


def yank_plugin(user_id: str, plugin_id: str) -> int:
    """下架整个插件，返回移动的版本数。"""
    source = user_root(user_id) / storage.safe_component(plugin_id)
    if not source.is_dir():
        return 0
    target = (
        market_root()
        / YANKED_DIRNAME
        / _safe_user(user_id)
        / storage.safe_component(plugin_id)
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    count = sum(1 for item in source.iterdir() if item.is_dir())
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    shutil.move(str(source), str(target))
    return count


def list_published_entries() -> list[dict[str, Any]]:
    """扫描市场仓库，返回目录服务可直接使用的条目。"""
    root = market_root()
    items: list[dict[str, Any]] = []
    for user_dir in sorted(root.iterdir()):
        if not user_dir.is_dir() or user_dir.name.startswith("."):
            continue
        for plugin_dir in sorted(user_dir.iterdir()):
            if not plugin_dir.is_dir() or plugin_dir.name.startswith("."):
                continue
            for version_path in sorted(plugin_dir.iterdir()):
                if not version_path.is_dir() or version_path.name.startswith("."):
                    continue
                item = _load_entry(user_dir.name, plugin_dir.name, version_path)
                if item is not None:
                    items.append(item)
    return items


def _load_entry(
    user_component: str, plugin_component: str, version_path: Path
) -> dict[str, Any] | None:
    package = version_path / PACKAGE_DIRNAME
    publish_path = version_path / PUBLISH_FILENAME
    if not (package / "manifest.json").is_file():
        return None
    try:
        manifest = load_manifest(package / "manifest.json", source=MARKET_SOURCE)
        publish = json.loads(publish_path.read_text(encoding="utf-8-sig") or "{}")
    except Exception:
        logger.debug("跳过无效市场条目: %s", version_path, exc_info=True)
        return None

    sha256 = str(publish.get("sha256") or "")
    size_bytes = int(publish.get("size_bytes") or 0)
    if not sha256:
        sha256, size_bytes = _dir_digest(package)

    return {
        "plugin_id": manifest.plugin_id,
        "name": manifest.name,
        "version": manifest.version,
        "description": manifest.description,
        "author": {
            "name": manifest.author_name,
            "homepage": manifest.author_homepage,
        },
        "license": manifest.license,
        "tag": list(manifest.tags),
        "source": MARKET_SOURCE,
        "capabilities": list(manifest.capabilities),
        "permissions": list(manifest.permissions),
        "runtime": manifest.runtime.to_dict(),
        "transport": manifest.transport.to_dict(),
        "harnessVersion": {
            "min": manifest.harness_version.minimum,
            "max": manifest.harness_version.maximum,
        },
        "configSchema": dict(manifest.config_schema),
        "like": 0,
        "downloadCount": 0,
        "changelog": list(manifest.changelog),
        "publisher_user_id": str(publish.get("user_id") or user_component),
        "updated_at": str(publish.get("updated_at") or ""),
        "dist": {
            "path": str(package),
            "sha256": sha256,
            "size": size_bytes,
            "url": "",
        },
    }


def _entry_from_publish(
    *,
    user_id: str,
    manifest: Manifest,
    package_path: str,
    sha256: str,
    size_bytes: int,
) -> dict[str, Any]:
    return {
        "user_id": user_id,
        "plugin_id": manifest.plugin_id,
        "version": manifest.version,
        "name": manifest.name,
        "description": manifest.description,
        "author": {
            "name": manifest.author_name,
            "homepage": manifest.author_homepage,
        },
        "tags": list(manifest.tags),
        "capabilities": list(manifest.capabilities),
        "permissions": list(manifest.permissions),
        "license": manifest.license,
        "harness_version": {
            "min": manifest.harness_version.minimum,
            "max": manifest.harness_version.maximum,
        },
        "runtime_kind": manifest.runtime.kind,
        "transport_kind": manifest.transport.kind,
        "manifest": manifest.raw,
        "package_path": package_path,
        "sha256": sha256,
        "size_bytes": size_bytes,
        "status": "published",
    }


__all__ = [
    "MARKET_SOURCE",
    "market_root",
    "user_root",
    "version_dir",
    "package_dir",
    "relative_package_path",
    "resolve_package_path",
    "draft_from_manifest",
    "apply_metadata",
    "inspect_archive",
    "publish_archive",
    "update_metadata",
    "yank_version",
    "yank_plugin",
    "list_published_entries",
]
