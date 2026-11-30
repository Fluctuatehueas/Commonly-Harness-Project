"""工具来源分类：技能文件路径、MCP 与插件前缀。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from agent.tool_kind import classify_tool, extract_skill_path  # noqa: E402


class ToolKindTest(unittest.TestCase):
    def test_read_user_skill(self) -> None:
        info = classify_tool(
            "read_file", {"file_path": "/skills/main/ocr-reader/SKILL.md"}
        )
        self.assertEqual(info["kind"], "skill")
        self.assertEqual(info["resource"], "ocr-reader")

    def test_read_builtin_skill_partial_json(self) -> None:
        args = '{"file_path": "/skills-builtin/main/docx/SKILL.md", "limit": 20}'
        self.assertEqual(
            extract_skill_path(args), "/skills-builtin/main/docx/SKILL.md"
        )
        info = classify_tool("read_file", args)
        self.assertEqual(info["kind"], "skill")
        self.assertEqual(info["resource"], "docx")

    def test_read_subagent_skill(self) -> None:
        info = classify_tool(
            "read_file", "/skills/subagents/executor/pdf/SKILL.md"
        )
        self.assertEqual(info["kind"], "skill")
        self.assertEqual(info["resource"], "pdf")

    def test_regular_file_stays_tool(self) -> None:
        info = classify_tool("read_file", {"file_path": "/notes.md"})
        self.assertEqual(info["kind"], "tool")

    def test_mcp_and_plugin_prefix(self) -> None:
        mcp = classify_tool("github__search_issues")
        self.assertEqual(mcp["kind"], "mcp")
        self.assertEqual(mcp["server_id"], "github")
        plugin = classify_tool("plugin__text-toolkit__upper")
        self.assertEqual(plugin["kind"], "plugin")
        self.assertEqual(plugin["plugin_id"], "text-toolkit")


if __name__ == "__main__":
    unittest.main()
