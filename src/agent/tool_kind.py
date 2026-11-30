"""工具来源分类：普通工具 / 技能 / MCP / 插件 / 委派 / 人工介入。

聊天 SSE 与轨迹中间件共用这一份判断，保证「调用 SKILL 或 MCP 时」两处
展示一致。工具名前缀约定：

- MCP：``<server_id>__<tool_name>``（langchain-mcp-adapters 的 prefix 模式）
- 插件：``plugin__<plugin_id>__<tool_name>``
- 技能管理：内置技能工具；普通 ``read_file`` 读取 ``/skills/`` 也归为技能使用
"""

from __future__ import annotations

import re
from typing import Any

MCP_SEPARATOR = "__"
PLUGIN_PREFIX = "plugin__"

SKILL_TOOL_NAMES = {
    "download_skill",
    "assign_skill",
    "list_subagent_skills",
    "delete_subagent_skill",
    "update_subagent_skill",
    "read_project_skill_by_name",
}
DELEGATION_TOOL_NAMES = {"task", "start_async_task"}
HITL_TOOL_NAMES = {"request_additional_info", "request_user_choice"}


def _args_text(args: Any) -> str:
    """把工具参数拼成可搜索文本，用于识别技能文件路径。"""
    if isinstance(args, dict):
        return " ".join(str(value) for value in args.values())
    return str(args or "")


def extract_skill_path(args: Any) -> str:
    """从 read_file 等工具参数中提取技能文件路径。

    兼容 ``/skills/main/...``、``/skills-builtin/main/...`` 与
    ``/skills/subagents/{agent}/...``，也兼容参数是半截 JSON 的情况。
    """
    text = _args_text(args).replace("\\", "/")
    match = re.search(r"/(?:skills|skills-builtin)/[^\s\"',}]+", text)
    return match.group(0) if match else ""


def _skill_name_from_path(path: str) -> str:
    """从技能文件路径里取出技能目录名。"""
    parts = [part for part in path.replace("\\", "/").split("/") if part]
    if "skills-builtin" in parts:
        index = parts.index("skills-builtin")
    elif "skills" in parts:
        index = parts.index("skills")
    else:
        return ""
    rest = parts[index + 1 :]
    if not rest:
        return ""
    if rest[0] == "main":
        return rest[1] if len(rest) > 1 else ""
    if rest[0] == "subagents":
        return rest[2] if len(rest) > 2 else ""
    return rest[0]


def classify_tool(tool_name: str, args: Any = None) -> dict[str, str]:
    """返回工具分类：``kind`` / ``label`` / ``server_id`` / ``resource``。"""
    name = str(tool_name or "tool")
    if name.startswith(PLUGIN_PREFIX):
        rest = name[len(PLUGIN_PREFIX) :]
        plugin_id, _, remote = rest.partition(MCP_SEPARATOR)
        return {
            "kind": "plugin",
            "label": f"插件 {plugin_id}",
            "plugin_id": plugin_id,
            "resource": remote or name,
        }
    if name in SKILL_TOOL_NAMES:
        return {"kind": "skill", "label": f"技能 {name}", "resource": name}
    if name in {"read_file", "read_multiple_files", "ls", "glob"}:
        skill_path = extract_skill_path(args)
        if skill_path:
            skill_name = _skill_name_from_path(skill_path)
            return {
                "kind": "skill",
                "label": "技能文件",
                "resource": skill_name or skill_path,
            }
    if name in DELEGATION_TOOL_NAMES:
        return {"kind": "delegation", "label": "委派", "resource": name}
    if name in HITL_TOOL_NAMES:
        return {"kind": "hitl", "label": "人工介入", "resource": name}
    if MCP_SEPARATOR in name:
        server_id, _, remote = name.partition(MCP_SEPARATOR)
        return {
            "kind": "mcp",
            "label": f"MCP {server_id}",
            "server_id": server_id,
            "resource": remote or name,
        }
    return {"kind": "tool", "label": name, "resource": name}


__all__ = [
    "DELEGATION_TOOL_NAMES",
    "HITL_TOOL_NAMES",
    "PLUGIN_PREFIX",
    "SKILL_TOOL_NAMES",
    "classify_tool",
    "extract_skill_path",
]
