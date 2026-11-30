"""模型客户端：并行工具调用参数只出现一次且默认开启。"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from agent.config import MODEL_PARALLEL_TOOL_CALLS, _model_kwargs, build_model  # noqa: E402


class ParallelToolCallsTest(unittest.TestCase):
    def test_default_enabled(self):
        raw = os.getenv("HARNESS_MODEL_PARALLEL_TOOL_CALLS")
        if raw is None or not raw.strip():
            self.assertTrue(MODEL_PARALLEL_TOOL_CALLS)
        self.assertEqual(
            _model_kwargs(), {"parallel_tool_calls": MODEL_PARALLEL_TOOL_CALLS}
        )

    def test_build_model_has_no_duplicate_kwarg(self):
        # 曾经同时在顶层和 model_kwargs 传入导致 ChatDeepSeek 校验失败。
        client = build_model(
            {
                "model_name": "deepseek-v4-flash",
                "base_url": "https://api.deepseek.com",
                "api_key": "sk-test",
                "thinking_enabled": False,
            },
            role="main",
            user_id="parallel-test",
        )
        self.assertEqual(client.model_kwargs, {"parallel_tool_calls": True})


if __name__ == "__main__":
    unittest.main()
