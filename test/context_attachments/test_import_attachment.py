"""附件按需导入沙箱与附件元信息提示测试。"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from agent import attachments as attachment_store  # noqa: E402
from agent.project_context import (  # noqa: E402
    ProjectContext,
    reset_project_context,
    reset_project_thread,
    set_project_context,
    set_project_thread,
)
from agent.tools.attachment_tools import create_attachment_tools  # noqa: E402


class FakeSandbox:
    """只记录上传与命令的最小沙箱代理。"""

    def __init__(self) -> None:
        self.commands: list[str] = []
        self.uploads: list[tuple[str, bytes]] = []

    def execute(self, command: str, *, timeout: int | None = None) -> SimpleNamespace:
        self.commands.append(command)
        return SimpleNamespace(exit_code=0, output="")

    def upload_files(self, files: list[tuple[str, bytes]]) -> list[SimpleNamespace]:
        self.uploads.extend(files)
        return [SimpleNamespace(path=path, error=None) for path, _ in files]


def _make_attachment(root: Path, user_id: str, name: str, data: bytes) -> str:
    """按生产目录约定写入一个附件，返回附件 ID。"""
    file_id = uuid.uuid4().hex
    folder = root / user_id / file_id
    folder.mkdir(parents=True)
    (folder / name).write_bytes(data)
    (folder / "meta.json").write_text(
        json.dumps(
            {
                "name": name,
                "ext": Path(name).suffix,
                "kind": "image",
                "mime": "image/png",
                "size": len(data),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return file_id


class ImportAttachmentTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.context_root = Path(temporary.name)
        original = attachment_store.CONTEXT_ROOT
        attachment_store.CONTEXT_ROOT = self.context_root
        self.addCleanup(setattr, attachment_store, "CONTEXT_ROOT", original)

        project_token = set_project_context(
            ProjectContext(id="free-1", name="自由会话", root=None, kind="free")
        )
        thread_token = set_project_thread("thread-1")
        self.addCleanup(reset_project_thread, thread_token)
        self.addCleanup(reset_project_context, project_token)

    def _run(self, coroutine):
        return asyncio.run(coroutine)

    def test_import_uploads_to_session_dir(self) -> None:
        file_id = _make_attachment(
            self.context_root, "user1", "shot.png", b"\x89PNG-fake"
        )
        sandbox = FakeSandbox()
        tool = create_attachment_tools(sandbox, user_id="user1")[0]

        payload = json.loads(
            self._run(tool.ainvoke({"attachment_id": file_id}))
        )

        self.assertTrue(payload["ok"])
        self.assertEqual(payload["kind"], "image")
        self.assertEqual(
            payload["sandbox_path"],
            f"/workspace/sessions/thread-1/uploads/{file_id[:8]}_shot.png",
        )
        self.assertEqual(sandbox.uploads[0][1], b"\x89PNG-fake")
        self.assertIn("mkdir -p '/workspace/sessions/thread-1/uploads'", sandbox.commands[0])
        self.assertIn("read_file", payload["hint"])

    def test_project_session_uses_project_workspace(self) -> None:
        file_id = _make_attachment(
            self.context_root, "user1", "shot.png", b"\x89PNG-fake"
        )
        # 项目会话：目标目录按项目隔离，而不是按会话隔离。
        token = set_project_context(
            ProjectContext(
                id="proj-1", name="项目", root=Path("."), kind="project"
            )
        )
        self.addCleanup(reset_project_context, token)
        sandbox = FakeSandbox()
        tool = create_attachment_tools(sandbox, user_id="user1")[0]

        payload = json.loads(self._run(tool.ainvoke({"attachment_id": file_id})))

        self.assertTrue(payload["ok"])
        self.assertEqual(
            payload["sandbox_path"],
            f"/workspace/proj-1/uploads/{file_id[:8]}_shot.png",
        )

    def test_invalid_id_returns_error(self) -> None:
        tool = create_attachment_tools(FakeSandbox(), user_id="user1")[0]
        payload = json.loads(self._run(tool.ainvoke({"attachment_id": "bad-id"})))
        self.assertFalse(payload["ok"])
        self.assertIn("非法附件 ID", payload["error"])

    def test_without_sandbox_returns_error(self) -> None:
        file_id = _make_attachment(
            self.context_root, "user1", "shot.png", b"\x89PNG-fake"
        )
        tool = create_attachment_tools(None, user_id="user1")[0]
        payload = json.loads(self._run(tool.ainvoke({"attachment_id": file_id})))
        self.assertFalse(payload["ok"])
        self.assertIn("未配置沙箱", payload["error"])


class AttachmentNoteTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.context_root = Path(temporary.name)
        original = attachment_store.CONTEXT_ROOT
        attachment_store.CONTEXT_ROOT = self.context_root
        self.addCleanup(setattr, attachment_store, "CONTEXT_ROOT", original)

    def test_note_exposes_attachment_id_and_import_hint(self) -> None:
        from api.context import _build_content

        file_id = _make_attachment(
            self.context_root, "user1", "shot.png", b"\x89PNG-fake"
        )
        blocks = _build_content("user1", "看一下这张图", [file_id])
        self.assertIsInstance(blocks, list)
        note_text = "".join(
            str(block.get("text", ""))
            for block in blocks
            if isinstance(block, dict) and block.get("type") == "text"
        )
        self.assertIn("[附件元信息]", note_text)
        self.assertIn(f'import_attachment(attachment_id="{file_id}")', note_text)


if __name__ == "__main__":
    unittest.main()
