"""项目级 ``.commonharness`` 目录的读写。

目录职责（由本模块统一维护）：

    .commonharness/
      project.json      # 项目标记，Agent 只读或不读
      limits/           # 全局约束，≤10 个 md/txt，只把摘要注入上下文
      preferences/      # 项目偏好，1 个文件，与用户偏好同级
      version/          # 版本文档，不进上下文，只用于快捷选项提示
      skills/           # 项目级技能，仅命令系统可发现
      plugins/          # 项目级插件，仅在沙箱内运行

摘要约定：limits 文件头部用 YAML frontmatter 提供 ``title`` / ``abstract`` /
``keywords``；没有 frontmatter 时取第一个标题与第一段正文兜底。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

try:
    import yaml
except Exception:  # pragma: no cover
    yaml = None  # type: ignore[assignment]

HARNESS_DIR = ".commonharness"
PROJECT_SUBDIRS = ("limits", "preferences", "version", "skills", "plugins")
LIMITS_MAX_FILES = 10
LIMITS_EXTS = {".md", ".txt"}
PREFERENCES_MAX_FILES = 1
VERSION_EXTS = {".md", ".txt"}
MAX_ABSTRACT_CHARS = 160
MAX_PREFERENCES_CHARS = 4000
SAMPLE_LIMITS_NAME = "00-example.md"

SAMPLE_LIMITS_CONTENT = """---
title: 示例约束
abstract: 示例文件，说明约束目录的写法；可直接删除或替换成你的项目约束。
keywords: [示例, 约束]
---

# 示例约束

- 本项目禁止提交任何密钥、口令或真实用户数据。
- 不要改写 `.commonharness/project.json`。
- 删除文件前先确认没有其它模块引用。
"""


def harness_dir(root: Path) -> Path:
    """返回项目根下的 ``.commonharness`` 目录。"""
    return Path(root) / HARNESS_DIR


def ensure_project_layout(root: Path, *, seed: bool = True) -> None:
    """创建项目级目录；``limits`` 为空时写入一个示例文件。"""
    base = harness_dir(root)
    base.mkdir(parents=True, exist_ok=True)
    for name in PROJECT_SUBDIRS:
        (base / name).mkdir(parents=True, exist_ok=True)
    if not seed:
        return
    limits_dir = base / "limits"
    if any(limits_dir.iterdir()):
        return
    try:
        (limits_dir / SAMPLE_LIMITS_NAME).write_text(
            SAMPLE_LIMITS_CONTENT, encoding="utf-8"
        )
    except OSError:
        # 示例文件写入失败不影响项目创建；用户可稍后手动补齐。
        pass


def _parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """拆分 YAML frontmatter 与正文；没有 frontmatter 时返回空字典。"""
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end < 0:
        return {}, text
    raw = text[3:end]
    body = text[end + 4 :]
    if yaml is None:
        return {}, body
    try:
        data = yaml.safe_load(raw)
    except Exception:
        return {}, body
    return (data if isinstance(data, dict) else {}), body


def _first_paragraph(body: str) -> str:
    """取正文第一段非标题文本作为摘要兜底。"""
    for line in body.splitlines():
        text = line.strip()
        if not text or text.startswith(("#", "-", ">", "```", "|")):
            continue
        return text
    return ""


def _normalize_keywords(value: Any) -> list[str]:
    if isinstance(value, str):
        return [item.strip() for item in value.replace("，", ",").split(",") if item.strip()]
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


def describe_document(path: Path, body: str, front: dict[str, Any]) -> dict[str, Any]:
    """把单个 md/txt 文件解析成统一摘要结构。"""
    title = str(front.get("title") or "").strip()
    if not title:
        for line in body.splitlines():
            text = line.strip()
            if text.startswith("#"):
                title = text.lstrip("#").strip()
                break
    abstract = str(front.get("abstract") or front.get("summary") or "").strip()
    if not abstract:
        abstract = _first_paragraph(body)
    return {
        "name": path.name,
        "path": str(path),
        "title": title or path.stem,
        "abstract": abstract[:MAX_ABSTRACT_CHARS],
        "keywords": _normalize_keywords(front.get("keywords")),
    }


def read_document(path: Path) -> dict[str, Any]:
    """读取单个文档；失败时返回只含文件名的兜底结构。"""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return {
            "name": path.name,
            "path": str(path),
            "title": path.stem,
            "abstract": "",
            "keywords": [],
        }
    front, body = _parse_frontmatter(text)
    return describe_document(path, body, front)


def _iter_docs(directory: Path, exts: set[str]) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(
        (
            path
            for path in directory.iterdir()
            if path.is_file() and path.suffix.lower() in exts
        ),
        key=lambda item: item.name.casefold(),
    )


def load_limits(root: Path) -> list[dict[str, Any]]:
    """读取约束目录，最多 ``LIMITS_MAX_FILES`` 个。"""
    directory = harness_dir(root) / "limits"
    return [read_document(path) for path in _iter_docs(directory, LIMITS_EXTS)][
        :LIMITS_MAX_FILES
    ]


def render_constraints(limits: list[dict[str, Any]]) -> str:
    """把约束摘要渲染成一张表，注入系统提示。"""
    if not limits:
        return ""
    lines = [
        "## 项目约束表（只含摘要）",
        "命中某条约束时，先用文件工具读取完整文件，再按原文执行；未命中不要读取全文。",
        "",
        "| 编号 | 约束 | 摘要 | 文件 |",
        "| :-- | :-- | :-- | :-- |",
    ]
    for index, item in enumerate(limits, start=1):
        abstract = str(item.get("abstract") or "").replace("|", "／")
        title = str(item.get("title") or item.get("name") or "").replace("|", "／")
        lines.append(
            f"| C{index} | {title} | {abstract} | `/.commonharness/limits/{item['name']}` |"
        )
    return "\n".join(lines)


def load_preferences(root: Path) -> dict[str, Any] | None:
    """读取项目偏好文件；只认第一个文件。"""
    directory = harness_dir(root) / "preferences"
    docs = _iter_docs(directory, LIMITS_EXTS)
    if not docs:
        return None
    path = docs[0]
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return None
    if not text.strip():
        return None
    return {"name": path.name, "text": text[:MAX_PREFERENCES_CHARS]}


def list_version_docs(root: Path) -> list[dict[str, Any]]:
    """读取版本文档摘要；目录本身不进入上下文。"""
    directory = harness_dir(root) / "version"
    result: list[dict[str, Any]] = []
    for path in _iter_docs(directory, VERSION_EXTS):
        item = read_document(path)
        item["version"] = _extract_version(item.get("title") or "", path.stem)
        result.append(item)
    return result


def _extract_version(title: str, fallback: str) -> str:
    """从标题里提取 vX.Y.Z；没有时退回文件名。"""
    import re

    match = re.search(r"[vV]\d+(?:\.\d+){0,3}", f"{title} {fallback}")
    return match.group(0) if match else ""


def _skill_manifest(skill_dir: Path) -> dict[str, Any]:
    """读取技能描述：优先 metadata.json，其次 SKILL.md frontmatter。"""
    data: dict[str, Any] = {}
    metadata = skill_dir / "metadata.json"
    if metadata.is_file():
        try:
            raw = json.loads(metadata.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            raw = None
        if isinstance(raw, dict):
            data.update(raw)
    skill_file = skill_dir / "SKILL.md"
    if skill_file.is_file():
        try:
            text = skill_file.read_text(encoding="utf-8-sig")
        except OSError:
            text = ""
        front, body = _parse_frontmatter(text)
        for key in ("name", "title", "description"):
            if not data.get(key) and front.get(key):
                data[key] = front[key]
        if not data.get("description"):
            data["description"] = _first_paragraph(body)
    return data


def list_project_skills(root: Path) -> list[dict[str, Any]]:
    """列出项目级技能（``.commonharness/skills/<name>/SKILL.md``）。"""
    directory = harness_dir(root) / "skills"
    if not directory.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for child in sorted(directory.iterdir(), key=lambda item: item.name.casefold()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        if not (child / "SKILL.md").is_file():
            continue
        meta = _skill_manifest(child)
        items.append(
            {
                "name": child.name,
                "title": str(meta.get("title") or meta.get("name") or child.name),
                "description": str(meta.get("description") or "")[:MAX_ABSTRACT_CHARS],
                "path": str(child),
                "source": "project",
                "enabled": True,
            }
        )
    return items


def read_project_skill(root: Path, name: str) -> str | None:
    """读取项目级技能正文；不存在或越界时返回 None。"""
    safe = "".join(char for char in str(name or "") if char.isalnum() or char in {"-", "_", "."})
    if not safe:
        return None
    path = harness_dir(root) / "skills" / safe / "SKILL.md"
    if not path.is_file():
        return None
    try:
        return path.read_text(encoding="utf-8-sig")
    except OSError:
        return None


def list_project_plugins(root: Path) -> list[dict[str, Any]]:
    """列出项目级插件；只读 manifest，不拉起进程。"""
    try:
        from plugin_bus.storage import discover_project_plugins
    except Exception:
        return []
    items: list[dict[str, Any]] = []
    for plugin_id, installed in discover_project_plugins(root).items():
        items.append(
            {
                "plugin_id": plugin_id,
                "name": installed.manifest.name,
                "version": installed.version,
                "description": installed.manifest.description,
                "source": "project",
                "enabled": True,
                "path": str(installed.path),
            }
        )
    return sorted(items, key=lambda item: str(item.get("name") or "").casefold())


def render_project_skill_index(skills: list[dict[str, Any]]) -> str:
    """项目级技能索引，供系统提示与命令补全使用。"""
    if not skills:
        return ""
    lines = [
        "## 项目级技能",
        "这些技能只属于当前项目，需要时调用 `read_project_skill(name)` 读取完整说明。",
    ]
    for item in skills:
        description = f"：{item['description']}" if item.get("description") else ""
        lines.append(f"- `{item['name']}`{description}")
    return "\n".join(lines)


__all__ = [
    "HARNESS_DIR",
    "PROJECT_SUBDIRS",
    "SAMPLE_LIMITS_NAME",
    "ensure_project_layout",
    "harness_dir",
    "list_project_plugins",
    "list_project_skills",
    "list_version_docs",
    "load_limits",
    "load_preferences",
    "read_project_skill",
    "render_constraints",
    "render_project_skill_index",
]
