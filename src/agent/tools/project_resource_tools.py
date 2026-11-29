"""项目级资源工具：项目技能读取与项目插件调用。

项目级技能/插件只属于当前项目，不进入全局技能库与插件市场：

- 技能：``.commonharness/skills/<name>/SKILL.md``，按需读取全文；
- 插件：``.commonharness/plugins/<plugin_id>``，只在沙箱内一次性拉起。

工具在运行期读取当前项目上下文，不把项目路径固化进 Agent 图。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from langchain_core.tools import tool

from agent.project_context import current_project_optional
from agent.project_files import (
    list_project_plugins,
    list_project_skills,
    read_project_skill,
)

logger = logging.getLogger(__name__)

MAX_TOOL_RESULT_CHARS = 20000


def _project_root() -> Path | None:
    project = current_project_optional()
    if project is None or project.kind != "project" or project.root is None:
        return None
    return project.root


def create_project_resource_tools(*, user_id: str) -> list[Any]:
    """创建项目级资源工具；自由会话调用时返回明确提示。"""
    runners: dict[str, Any] = {}

    @tool
    def read_project_skill_by_name(name: str) -> str:
        """读取当前项目的项目级技能全文。

        Args:
            name: ``.commonharness/skills`` 下的技能目录名。
        """
        root = _project_root()
        if root is None:
            return "当前会话没有绑定本机项目，无法读取项目级技能。"
        content = read_project_skill(root, name)
        if content is None:
            available = ", ".join(item["name"] for item in list_project_skills(root))
            return f"项目级技能不存在：{name}。可用技能：{available or '（无）'}"
        return content[:MAX_TOOL_RESULT_CHARS]

    @tool
    def project_plugin_list() -> str:
        """列出当前项目 ``.commonharness/plugins`` 下的项目级插件。"""
        root = _project_root()
        if root is None:
            return "当前会话没有绑定本机项目，没有项目级插件。"
        items = list_project_plugins(root)
        return json.dumps({"plugins": items, "count": len(items)}, ensure_ascii=False)

    @tool
    async def project_plugin_call(
        plugin_id: str,
        tool_name: str,
        arguments_json: str = "{}",
    ) -> str:
        """调用当前项目里的项目级插件工具（插件只在沙箱内运行）。

        Args:
            plugin_id: 插件 ID，来自 ``project_plugin_list``。
            tool_name: 插件内声明的工具名。
            arguments_json: 工具参数 JSON 字符串。
        """
        root = _project_root()
        if root is None:
            return "当前会话没有绑定本机项目，无法调用项目级插件。"
        try:
            arguments = json.loads(arguments_json or "{}")
        except json.JSONDecodeError as error:
            return f"参数解析失败：{error}"
        if not isinstance(arguments, dict):
            return "参数必须是 JSON 对象"
        known = {item["plugin_id"] for item in list_project_plugins(root)}
        if plugin_id not in known:
            return (
                f"项目级插件不存在：{plugin_id}。"
                f"可用插件：{', '.join(sorted(known)) or '（无）'}"
            )
        key = str(root)
        runner = runners.get(key)
        if runner is None:
            try:
                from plugin_bus.runtime import get_plugin_runtime

                runner = get_plugin_runtime(user_id).project_runner(root)
            except Exception as error:  # noqa: BLE001 - 工具层返回文本
                logger.warning("创建项目插件运行器失败", exc_info=True)
                return f"项目级插件运行器不可用：{error}"
            runners[key] = runner
        try:
            return await runner.call_tool(plugin_id, tool_name, arguments)
        except Exception as error:  # noqa: BLE001 - 工具层返回文本
            logger.warning("项目级插件调用失败：%s", plugin_id, exc_info=True)
            return f"项目级插件调用失败：{error}"

    return [read_project_skill_by_name, project_plugin_list, project_plugin_call]


__all__ = ["create_project_resource_tools"]
