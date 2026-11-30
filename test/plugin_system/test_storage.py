"""插件存储与包解压安全测试。"""

from __future__ import annotations

import io
import stat
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from plugin_bus import storage  # noqa: E402
from plugin_bus.errors import PluginPackageInvalid  # noqa: E402


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buffer.getvalue()


class StorageTest(unittest.TestCase):
    def test_reject_path_traversal(self):
        data = _zip_bytes({"../evil.txt": b"x"})
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(PluginPackageInvalid):
                storage.safe_extract_zip(data, Path(temporary), max_bytes=1024)

    def test_reject_symlink(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            info = zipfile.ZipInfo("link")
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, "target")
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(PluginPackageInvalid):
                storage.safe_extract_zip(
                    buffer.getvalue(), Path(temporary), max_bytes=1024
                )

    def test_find_single_wrapped_package_root(self):
        data = _zip_bytes(
            {
                "demo/manifest.json": b"{}",
                "demo/main.py": b"print(1)",
            }
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = storage.safe_extract_zip(
                data, Path(temporary) / "extracted", max_bytes=1024
            )
            self.assertEqual(root.name, "demo")

    def test_reject_package_without_manifest(self):
        data = _zip_bytes({"demo/main.py": b"print(1)"})
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(PluginPackageInvalid):
                storage.safe_extract_zip(
                    data, Path(temporary) / "extracted", max_bytes=1024
                )

    def test_resolve_ui_file_blocks_traversal(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "ui").mkdir()
            (root / "ui" / "index.html").write_text("ok", encoding="utf-8")
            self.assertIsNotNone(storage.resolve_ui_file(root, "ui/index.html"))
            self.assertIsNone(storage.resolve_ui_file(root, "../secret.txt"))
            self.assertIsNone(storage.resolve_ui_file(root, "/etc/passwd"))

    def test_current_json_atomic(self):
        import agent.config as agent_config

        with tempfile.TemporaryDirectory() as temporary:
            original = agent_config.PLUGIN_USERS_ROOT
            agent_config.PLUGIN_USERS_ROOT = Path(temporary)
            try:
                storage.write_current("u1", "demo", "1.0.0")
                self.assertEqual(storage.read_current("u1", "demo"), "1.0.0")
                storage.write_current("u1", "demo", "1.1.0")
                self.assertEqual(storage.read_current("u1", "demo"), "1.1.0")
            finally:
                agent_config.PLUGIN_USERS_ROOT = original

    def _make_user_plugin(self, root: Path, version: str = "1.0.0") -> None:
        # 传入的 root 就是 PLUGIN_USERS_ROOT，目录直接以 user_id 开头。
        directory = root / "u1" / "demo" / "versions" / version
        directory.mkdir(parents=True)
        (directory / "manifest.json").write_text(
            '{"plugin_id": "demo", "name": "演示", "version": "%s", '
            '"protocolVersion": "1.0", "author": {"name": "tester"}, '
            '"capabilities": ["tool"], '
            '"runtime": {"kind": "subprocess", "command": "python"}, '
            '"transport": {"kind": "stdio"}, "permissions": [], '
            '"harnessVersion": {"min": "1.1.0", "max": "1.x"}}' % version,
            encoding="utf-8",
        )
        (root / "u1" / "demo" / "current.json").write_text(
            '{"version": "%s"}' % version, encoding="utf-8"
        )

    def test_disable_moves_versions_and_restores(self):
        import agent.config as agent_config

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            original = agent_config.PLUGIN_USERS_ROOT
            agent_config.PLUGIN_USERS_ROOT = root
            try:
                self._make_user_plugin(root)
                self.assertEqual(
                    storage.move_plugin_versions("u1", "demo", disabled=True), 1
                )
                self.assertFalse(storage.version_dir("u1", "demo", "1.0.0").exists())
                self.assertTrue(
                    (
                        storage.disabled_plugin_dir("u1", "demo") / "1.0.0"
                    ).is_dir()
                )
                self.assertEqual(storage.list_versions("u1", "demo"), ["1.0.0"])
                found = storage.discover_user_plugins("u1")
                self.assertEqual(found["demo"].version, "1.0.0")
                self.assertEqual(
                    storage.move_plugin_versions("u1", "demo", disabled=False), 1
                )
                self.assertTrue(storage.version_dir("u1", "demo", "1.0.0").is_dir())
                self.assertFalse(
                    (storage.disabled_plugin_dir("u1", "demo") / "1.0.0").exists()
                )
            finally:
                agent_config.PLUGIN_USERS_ROOT = original

    def test_ensure_builtin_plugins_versions_layout(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "builtin"
            storage.ensure_builtin_plugins(root)
            self.assertTrue((root / ".builtin-version").is_file())
            self.assertTrue((root / "text-toolkit" / "1.0.0" / "manifest.json").is_file())
            self.assertFalse((root / "text-toolkit" / "manifest.json").exists())


if __name__ == "__main__":
    unittest.main()
