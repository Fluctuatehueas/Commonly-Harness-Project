"""第二章 / 第三章后端确定性测试：隐私、快捷选项、项目目录。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from agent import privacy  # noqa: E402
from agent.project_files import (  # noqa: E402
    ensure_project_layout,
    list_project_plugins,
    list_project_skills,
    list_version_docs,
    load_limits,
    load_preferences,
    read_project_skill,
    render_constraints,
)
from agent.quick_options import (  # noqa: E402
    END_MARKER,
    START_MARKER,
    QuickOptionsStreamFilter,
    normalize_options,
    strip_marker_block,
    version_option,
)


class PrivacyTest(unittest.TestCase):
    def test_detect_and_mask(self) -> None:
        text = (
            "身份证 11010519491231002X，密码：abc12345，"
            "key sk-abcdefghijklmnop123456，手机 13800138000"
        )
        findings = privacy.scan_text(text)
        categories = {item.category for item in findings}
        self.assertIn("id_card", categories)
        self.assertIn("password", categories)
        self.assertIn("api_key", categories)
        self.assertIn("phone", categories)
        summary = privacy.summarize(findings)
        self.assertTrue(summary["risk"])
        # 提示只能出现脱敏值，不能回显完整敏感信息。
        rendered = str(summary)
        self.assertNotIn("11010519491231002X", rendered)
        self.assertNotIn("13800138000", rendered)

    def test_clean_text(self) -> None:
        self.assertEqual(privacy.scan_text("今天天气不错"), [])


class QuickOptionsTest(unittest.TestCase):
    def test_stream_filter_strips_block(self) -> None:
        stream = QuickOptionsStreamFilter()
        chunks = [
            "先给结论。",
            START_MARKER,
            '["继续完成',
            '剩余步骤", "换一种方案"]',
            END_MARKER,
        ]
        visible = "".join(stream.feed(chunk) for chunk in chunks)
        tail, options = stream.finish()
        visible += tail
        self.assertNotIn("QUICK_OPTIONS", visible)
        self.assertEqual(visible.strip(), "先给结论。")
        self.assertEqual(options, ["继续完成剩余步骤", "换一种方案"])

    def test_unterminated_block_is_dropped(self) -> None:
        stream = QuickOptionsStreamFilter()
        visible = stream.feed(f"答案{START_MARKER}[\"半截选项\"")
        tail, options = stream.finish()
        self.assertNotIn("半截选项", visible + tail)
        self.assertEqual(options, ["半截选项"])

    def test_strip_and_normalize(self) -> None:
        text = f"答案\n{START_MARKER}[\"a\",\"b\"]{END_MARKER}"
        self.assertEqual(strip_marker_block(text), "答案")
        self.assertEqual(
            normalize_options("1. 继续\n2. 换方案\n3. 解释细节"),
            ["继续", "换方案", "解释细节"],
        )

    def test_version_option_uses_abstract(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ensure_project_layout(root)
            version_dir = root / ".commonharness" / "version"
            (version_dir / "v1.1.md").write_text(
                "# V1.1 版本文档\n\n- Abstract: 对话隐私与快捷选项\n",
                encoding="utf-8",
            )
            option = version_option(root, "继续做快捷选项和隐私提示")
            self.assertIsNotNone(option)
            self.assertIn("v1.1", option.lower())


class ProjectFilesTest(unittest.TestCase):
    def test_layout_and_documents(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ensure_project_layout(root)
            base = root / ".commonharness"
            for name in ("limits", "preferences", "version", "skills", "plugins"):
                self.assertTrue((base / name).is_dir(), name)

            limits = load_limits(root)
            self.assertEqual(len(limits), 1)
            self.assertTrue(limits[0]["abstract"])
            self.assertIn("项目约束表", render_constraints(limits))

            preference = base / "preferences" / "prefs.md"
            preference.write_text("偏好：注释写中文", encoding="utf-8")
            self.assertEqual(load_preferences(root)["name"], "prefs.md")

            version = base / "version" / "v1.1.md"
            version.write_text("# V1.1 版本文档\n\n- Abstract: 测试\n", encoding="utf-8")
            docs = list_version_docs(root)
            self.assertEqual(docs[0]["version"].lower(), "v1.1")

            skill = base / "skills" / "demo"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text("# demo\n项目技能", encoding="utf-8")
            items = list_project_skills(root)
            self.assertEqual([item["name"] for item in items], ["demo"])
            self.assertTrue(read_project_skill(root, "demo").startswith("# demo"))

            self.assertEqual(list_project_plugins(root), [])


if __name__ == "__main__":
    unittest.main()
