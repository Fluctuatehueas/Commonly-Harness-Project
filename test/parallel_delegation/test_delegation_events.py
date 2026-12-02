"""并发委派：实例标识、tasks 流解析与任务流 HITL 规则测试。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from agent.middlewares import subagent_progress as progress  # noqa: E402
from api.chat import (  # noqa: E402
    _get_stream_task,
    _get_subagent_name,
    _stream_instance,
)
from task_flow.injection import build_task_flow_spec  # noqa: E402
from task_flow.models import Step, TaskFlow  # noqa: E402


class RunIdTest(unittest.TestCase):
    def setUp(self) -> None:
        self.original = progress.get_config

    def tearDown(self) -> None:
        progress.get_config = self.original

    def test_run_id_uses_checkpoint_namespace_root(self) -> None:
        progress.get_config = lambda: {
            "configurable": {
                "checkpoint_ns": "tools:abc-123|agent:node-1",
                "thread_id": "t",
            }
        }
        middleware = progress.SubagentProgressMiddleware("web_researcher")
        # 同一实例的不同节点必须拿到同一个 run_id。
        self.assertEqual(middleware._run_id(), "abc-123")
        progress.get_config = lambda: {
            "configurable": {"checkpoint_ns": "tools:abc-123|tools:call-1"}
        }
        self.assertEqual(middleware._run_id(), "abc-123")

    def test_run_id_differs_between_concurrent_instances(self) -> None:
        middleware = progress.SubagentProgressMiddleware("web_researcher")
        progress.get_config = lambda: {
            "configurable": {"checkpoint_ns": "tools:instance-a|model:m1"}
        }
        first = middleware._run_id()
        progress.get_config = lambda: {
            "configurable": {"checkpoint_ns": "tools:instance-b|model:m2"}
        }
        second = middleware._run_id()
        self.assertEqual(first, "instance-a")
        self.assertEqual(second, "instance-b")


class TaskStreamTest(unittest.TestCase):
    def test_task_start_event_carries_tool_call_id(self) -> None:
        chunk = {
            "type": "tasks",
            "ns": (),
            "data": {
                "id": "task-1",
                "name": "tools",
                "input": [
                    {
                        "name": "task",
                        "args": {"description": "x", "subagent_type": "web_researcher"},
                        "id": "call_0",
                        "type": "tool_call",
                    }
                ],
            },
        }
        task = _get_stream_task(chunk)
        self.assertIsNotNone(task)
        self.assertEqual(task["id"], "task-1")

    def test_task_end_event_is_ignored(self) -> None:
        chunk = {"type": "tasks", "data": {"id": "task-1", "result": {}}}
        self.assertIsNone(_get_stream_task(chunk))
        self.assertIsNone(_get_stream_task({"type": "messages"}))

    def test_stream_instance_reads_namespace_root(self) -> None:
        self.assertEqual(_stream_instance({"ns": ("tools:task-1",)}), "tools:task-1")
        self.assertEqual(_stream_instance({"ns": ()}), "")
        self.assertEqual(_stream_instance({}), "")

    def test_subagent_name_from_accumulated_partial_args(self) -> None:
        # 参数分片可能把 key/value 拆开；累计后的部分 JSON 也要能识别。
        fragmented = '{"description": "很长的任务说明", "subagent_type": "web_researcher"'
        self.assertEqual(_get_subagent_name(fragmented), "web_researcher")


class TaskFlowHitlRuleTest(unittest.TestCase):
    def test_conventions_require_hitl_for_questions(self) -> None:
        flow = TaskFlow(
            id="tf_1",
            name="示例流程",
            steps=[Step(id="s1", name="收集需求", instruction="确认范围")],
        )
        spec = build_task_flow_spec(flow)
        self.assertIn("request_additional_info", spec)
        self.assertIn("request_user_choice", spec)
        self.assertIn("禁止只在回答正文里反问", spec)
        self.assertIn("HITL", spec)


if __name__ == "__main__":
    unittest.main()
