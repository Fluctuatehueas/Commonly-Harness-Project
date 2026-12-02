"""把用户上传的附件按需送入沙箱。

宿主侧附件只存在于 ``CONTEXT_ROOT``，沙箱看不到宿主路径；当 Agent 需要用
代码（OpenCV / Pillow / OCR / 脚本）处理附件时，通过本工具把文件上传到当前
会话或项目在沙箱内的工作目录，并返回沙箱内绝对路径。

图片仍会作为多模态内容随消息提供，本工具只解决"需要按文件处理"的部分，
因此不在每轮对话开始前预上传，避免为纯看图对话创建沙箱。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import PurePosixPath
from typing import Annotated, Any

from langchain_core.tools import tool

from agent.attachments import AttachmentError, load_attachment
from agent.project_context import (
    ProjectContextError,
    current_project,
    current_thread_id,
    sandbox_project_dir,
    sandbox_session_dir,
)

# 附件上传时已限制 20MB（HARNESS_CONTEXT_MAX_MB），这里再兜一层，避免异常目录绕过。
MAX_ATTACHMENT_BYTES = 50 * 1024 * 1024
UPLOAD_DIRNAME = "uploads"


def _workspace_dir() -> str:
    """当前会话在沙箱内的工作目录：自由会话按会话隔离，项目会话按项目隔离。"""
    project = current_project()
    if project.kind == "free":
        return sandbox_session_dir(current_thread_id())
    return sandbox_project_dir(project.id)


def _sandbox_path(workspace: str, attachment_id: str, name: str) -> str:
    """保留原始文件名，同时用附件 ID 前缀避免同名覆盖。"""
    safe_name = PurePosixPath(str(name or "file")).name
    return f"{workspace}/{UPLOAD_DIRNAME}/{attachment_id[:8]}_{safe_name}"


def _hint(kind: str, ext: str) -> str:
    """按文件类型给出后续处理方式，避免模型对二进制文件调用 read_file。"""
    if kind == "image":
        return (
            "图片是二进制文件，不要用 read_file 读取；"
            "请用 execute 运行 Python（OpenCV/Pillow）处理，"
            "或调用 analyze_image 做语义分析。"
        )
    if ext == ".docx":
        return "Word 已上传到沙箱，可用 execute 解析；也可用 host_path 调用 read_word_document。"
    if ext == ".pdf":
        return "PDF 已上传到沙箱，可用 execute 运行 pypdf 等库解析。"
    if kind == "document":
        return "文档已上传到沙箱，可用 execute 解析。"
    return "文本文件已上传到沙箱，可用 read_file 读取，也可用 execute 处理。"


def _error(message: str) -> str:
    return json.dumps({"ok": False, "error": message}, ensure_ascii=False)


def create_attachment_tools(
    sandbox_backend: Any | None, *, user_id: str
) -> list[Any]:
    """创建附件导入工具；没有沙箱时工具仍注册，但调用会返回明确错误。"""

    @tool
    async def import_attachment(attachment_id: str) -> str:
        """把用户上传的附件上传到沙箱当前工作目录，返回沙箱内绝对路径。

        只有需要按文件处理附件（图像处理、脚本、OCR、格式转换等）时才调用；
        先看消息末尾的 [附件元信息] 获取 attachment_id。

        Args:
            attachment_id: 附件元信息里给出的 32 位附件 ID。

        Returns:
            JSON 字符串：{ok, attachment_id, name, kind, size, sandbox_path, hint}
        """
        if sandbox_backend is None:
            return _error("当前未配置沙箱，无法导入附件；请先在系统设置中配置沙箱服务")
        try:
            attachment = load_attachment(user_id, str(attachment_id or "").strip())
        except AttachmentError as error:
            return _error(str(error))
        if attachment.size > MAX_ATTACHMENT_BYTES:
            return _error(f"附件超过 {MAX_ATTACHMENT_BYTES // 1024 // 1024}MB，拒绝导入沙箱")

        try:
            workspace = _workspace_dir()
        except ProjectContextError as error:
            return _error(str(error))
        target = _sandbox_path(workspace, attachment.id, attachment.name)

        try:
            data = await asyncio.to_thread(attachment.path.read_bytes)
            # 先建目录，再上传，避免远端 upload 因父目录不存在而失败。
            await asyncio.to_thread(
                sandbox_backend.execute,
                f"mkdir -p '{workspace}/{UPLOAD_DIRNAME}'",
                timeout=30,
            )
            responses = await asyncio.to_thread(
                sandbox_backend.upload_files, [(target, data)]
            )
        except Exception as error:  # noqa: BLE001 - 工具边界统一转为可读错误
            return _error(f"上传附件到沙箱失败：{error}")

        failed = [
            item for item in responses or [] if getattr(item, "error", None)
        ]
        if failed:
            return _error(f"上传附件到沙箱失败：{getattr(failed[0], 'error', '未知错误')}")
        return json.dumps(
            {
                "ok": True,
                "attachment_id": attachment.id,
                "name": attachment.name,
                "kind": attachment.kind,
                "size": len(data),
                "sandbox_path": target,
                "hint": _hint(attachment.kind, attachment.ext),
            },
            ensure_ascii=False,
        )

    return [import_attachment]
