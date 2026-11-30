"""任务流路由：自动命中关闭后只接受显式绑定。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from task_flow.router import FlowRouter  # noqa: E402


class RouterTest(unittest.IsolatedAsyncioTestCase):
    async def test_plain_message_never_auto_hits(self):
        store = AsyncMock()
        router = FlowRouter(store)
        decision = await router.route("帮我写一个报告", "u1")
        self.assertEqual(decision.kind, "miss")
        self.assertFalse(decision.hit)
        # 不再做召回：普通消息不应访问任务流存储。
        store.get_flow.assert_not_awaited()

    async def test_explicit_flow_hits(self):
        router = FlowRouter(AsyncMock())
        with patch.object(
            FlowRouter, "_load", new=AsyncMock(return_value=(object(), object()))
        ):
            decision = await router.route("随便说点什么", "u1", flow_id="f1")
        self.assertEqual(decision.kind, "hit")
        self.assertTrue(decision.hit)

    async def test_explicit_entry_step_is_takeover(self):
        router = FlowRouter(AsyncMock())
        with patch.object(
            FlowRouter, "_load", new=AsyncMock(return_value=(object(), object()))
        ):
            decision = await router.route(
                "我已经写完前两步", "u1", flow_id="f1", entry_step="s3"
            )
        self.assertEqual(decision.kind, "takeover")
        self.assertEqual(decision.entry_step, "s3")

    async def test_missing_or_disabled_flow_is_miss(self):
        router = FlowRouter(AsyncMock())
        with patch.object(FlowRouter, "_load", new=AsyncMock(return_value=None)):
            decision = await router.route("x", "u1", flow_id="f1")
        self.assertEqual(decision.kind, "miss")


if __name__ == "__main__":
    unittest.main()
