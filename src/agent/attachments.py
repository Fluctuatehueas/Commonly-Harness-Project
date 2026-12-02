"""用户上传上下文附件的只读解析。

上传与写入仍由 ``api.context`` 负责；这里只固化目录约定与校验逻辑，
供 API 层与 Agent 工具（把附件按需送进沙箱）共用同一套读取实现。

目录布局（宿主磁盘）::

    <CONTEXT_ROOT>/<user_id>/<file_id>/<原始文件名>
    <CONTEXT_ROOT>/<user_id>/<file_id>/meta.json
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from agent.config import CONTEXT_ROOT

META_FILENAME = "meta.json"
FILE_ID_PATTERN = re.compile(r"[0-9a-f]{32}")


class AttachmentError(Exception):
    """附件 ID 非法、不存在或已过期。"""


@dataclass(frozen=True)
class Attachment:
    """一次聊天中引用的一条已上传文件。"""

    id: str
    name: str
    ext: str
    kind: Literal["image", "document", "text"]
    size: int
    mime: str
    path: Path


def safe_user(user_id: str) -> str:
    """用户目录名只保留安全字符，避免路径穿越。"""
    cleaned = re.sub(r"[^A-Za-z0-9_.-]", "_", user_id)[:64]
    return cleaned or "anonymous"


def user_dir(user_id: str) -> Path:
    return CONTEXT_ROOT / safe_user(user_id)


def _read_meta(folder: Path) -> dict[str, Any] | None:
    meta_file = folder / META_FILENAME
    if not meta_file.is_file():
        return None
    try:
        return json.loads(meta_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def load_attachment(user_id: str, file_id: str) -> Attachment:
    """按附件 ID 读取元信息与磁盘文件；失败时抛 ``AttachmentError``。"""
    if not FILE_ID_PATTERN.fullmatch(str(file_id or "")):
        raise AttachmentError(f"非法附件 ID: {file_id}")
    folder = user_dir(user_id) / file_id
    meta = _read_meta(folder)
    target = folder / str(meta.get("name", "")) if meta else None
    if meta is None or target is None or not target.is_file():
        raise AttachmentError(f"附件不存在或已过期: {file_id}")
    return Attachment(
        id=file_id,
        name=str(meta.get("name", target.name)),
        ext=str(meta.get("ext", target.suffix)),
        kind=str(meta.get("kind", "text")),  # type: ignore[arg-type]
        size=int(meta.get("size", target.stat().st_size)),
        mime=str(meta.get("mime", "application/octet-stream")),
        path=target,
    )
