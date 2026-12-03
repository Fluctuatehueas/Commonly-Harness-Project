"""上下文压缩单元自检（无需 pytest）。

运行：python test/context_eval/test_units.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from langchain_core.messages import AIMessage, HumanMessage  # noqa: E402

from agent.context.anchors import extract_anchors, anchor_fidelity, render_anchor_block  # noqa: E402
from agent.context.budget import build_budget, build_compaction_settings  # noqa: E402
from agent.context.evaluator import derive_consumption_from_trajectory, evaluate_compaction  # noqa: E402
from agent.context.autotune import recommend  # noqa: E402
from agent.middlewares.context_compaction import (  # noqa: E402
    HarnessContextCompactionMiddleware,
    _ThreadState,
    _consumption_verdict,
    _event_integrity,
)
from agent.schema import HarnessContext  # noqa: E402


def test_budget_numbers() -> None:
    # 显式给配置，避免受本机 .env / 用户设置影响。
    budget = build_budget(
        128000,
        user_context={"trigger": 0.70, "hard": 0.88, "keep": 0.25},
    )
    assert budget.window == 128000
    assert budget.reserve == 15360
    assert budget.usable == 112640
    assert budget.soft == 78848
    assert budget.hard == 99123
    assert budget.keep == 28160


def test_budget_small_window() -> None:
    budget = build_budget(32000, user_context={})
    assert budget.usable > 0
    assert budget.soft < budget.hard
    assert budget.keep < budget.soft


def test_anchor_extraction_and_fidelity() -> None:
    messages = [
        HumanMessage(content="第一轮：先看日志 /workspace/logs/app.log"),
        AIMessage(content="已经确认结论：需要先检查 E500。task_id=abc123"),
        HumanMessage(content="继续：按上面的结论，把这份报告改成分段排查，不要动数据库。"),
    ]
    anchors = extract_anchors(messages)
    kinds = {anchor.kind for anchor in anchors}
    assert "goal" in kinds
    assert any("app.log" in anchor.value for anchor in anchors)
    assert any(anchor.kind == "identifier" for anchor in anchors)

    block = render_anchor_block(anchors)
    assert "锁定事实" in block
    kept, total = anchor_fidelity(block, anchors)
    assert total > 0 and kept == total


def test_evaluator_timing() -> None:
    anchors = extract_anchors([HumanMessage(content="目标：整理 /workspace/report.md")])
    summary = render_anchor_block(anchors)
    result = evaluate_compaction(
        anchors=anchors,
        summary=summary,
        before_tokens=81234,
        after_tokens=34210,
        summary_tokens=968,
        trigger_type="hard",
        deferred=0,
        duration_ms=11000,
    )
    assert result["status"] == "done"
    assert result["timing"] == "forced"
    assert result["saved_tokens"] == 47024
    assert result["fidelity"] == 1.0


def _policy(*, humans: int = 8, hitl: str = "", busy: bool = False):
    """构造一个只包含 _decide 所需字段的假请求。"""
    from types import SimpleNamespace

    messages = [HumanMessage(content=f"第 {index} 轮任务输入") for index in range(humans)]
    if busy:
        messages.append(
            AIMessage(
                content="",
                tool_calls=[{"name": "read_file", "args": {}, "id": "t"}],
            )
        )

    middleware = HarnessContextCompactionMiddleware.__new__(HarnessContextCompactionMiddleware)
    middleware._budget = build_budget(128000, user_context={})
    middleware._settings = build_compaction_settings({})
    request = SimpleNamespace(
        runtime=SimpleNamespace(
            context=HarnessContext(user_id="u", username="u", thread_id="t", hitl_status=hitl)
        )
    )
    return middleware, request, messages, _ThreadState(calls=10)


def test_policy_levels() -> None:
    middleware, request, messages, state = _policy()
    assert not middleware._decide(request=request, messages=messages, total=50000, state=state).compact

    middleware, request, messages, state = _policy()
    decision = middleware._decide(request=request, messages=messages, total=80000, state=state)
    assert decision.compact and decision.reason == "soft_watermark"

    middleware, request, messages, state = _policy()
    decision = middleware._decide(request=request, messages=messages, total=100000, state=state)
    assert decision.compact and decision.forced


def test_policy_defers_when_busy() -> None:
    middleware, request, messages, state = _policy(busy=True)
    decision = middleware._decide(request=request, messages=messages, total=80000, state=state)
    assert not decision.compact and decision.deferred

    state.defer_count = 3
    decision = middleware._decide(request=request, messages=messages, total=80000, state=state)
    assert decision.compact and decision.forced


def test_policy_blocks_hitl_and_cooldown() -> None:
    middleware, request, messages, state = _policy(hitl="pending")
    assert not middleware._decide(request=request, messages=messages, total=80000, state=state).compact

    middleware, request, messages, state = _policy()
    state.last_compact_call = 9
    assert not middleware._decide(request=request, messages=messages, total=80000, state=state).compact


def test_autotune_recommend() -> None:
    by_id, reason = recommend(
        {"trigger": 0.70, "hard": 0.88, "keep": 0.25},
        {"samples": 20, "early": 10, "forced": 12, "avg_fidelity": 0.82},
    )
    assert by_id, reason
    assert by_id["keep"] > 0.25
    assert by_id["trigger"] <= 0.70
    assert by_id["keep"] < by_id["trigger"] < by_id["hard"] <= 1


def test_integrity_ignores_mutable_evaluation() -> None:
    event = {
        "compaction_id": "cp-1",
        "trigger": {"type": "soft", "used_tokens": 80000},
        "scope": {"messages_before": 8, "messages_after": 2},
        "compaction_result": {"before_tokens": 80000, "after_tokens": 30000},
        "start": "2026-11-05T00:00:00Z",
        "end": "2026-11-05T00:00:05Z",
        "evaluation": {"timing": "good"},
    }
    first = _event_integrity(event)
    event["evaluation"] = {"timing": "early"}
    second = _event_integrity(event)
    assert first["hash"] == second["hash"]
    assert first["algo"] == "sha256"


def test_non_compact_path_applies_summary_event() -> None:
    """未触发压缩时也必须下发摘要视图，否则压缩只生效一次。"""
    import asyncio
    from types import SimpleNamespace

    from deepagents.backends import StateBackend
    from deepagents.middleware.summarization import SUMMARIZATION_EVENT_KEY

    messages = [HumanMessage(content=f"第 {index} 轮任务输入") for index in range(8)]
    summary = HumanMessage(content="这是上一次压缩生成的摘要")
    event = {"cutoff_index": 2, "summary_message": summary, "file_path": None}

    class _FakeRequest:
        def __init__(self) -> None:
            self.messages = list(messages)
            self.state = {SUMMARIZATION_EVENT_KEY: event}
            self.system_message = None
            self.tools = None
            self.runtime = SimpleNamespace(
                context=HarnessContext(user_id="u", username="u", thread_id="t"),
                stream_writer=None,
            )

        def override(self, **kwargs):
            clone = _FakeRequest()
            clone.messages = list(kwargs.get("messages", self.messages))
            return clone

    class _DummyModel:
        """只满足构造期 ``with_retry`` 的占位模型；本用例不会真正摘要。"""

        profile = None
        _llm_type = "dummy-chat"
        _identifying_params = {}

        def with_retry(self, *args, **kwargs):
            return self

    middleware = HarnessContextCompactionMiddleware(
        _DummyModel(),
        StateBackend(),
        budget=build_budget(128000, user_context={}),
        settings=build_compaction_settings({}),
    )
    seen: list[list] = []

    async def handler(request):
        seen.append(list(request.messages))
        return SimpleNamespace(result=[])

    asyncio.run(middleware.awrap_model_call(_FakeRequest(), handler))

    assert seen, "handler 未被调用"
    assert seen[0][0] is summary, "摘要消息未下发"
    assert len(seen[0]) == len(messages) - 2 + 1


def test_consumption_verdict() -> None:
    """用事故数据校准：压缩后回到全量历史必须判为未消费。"""
    bypass = _consumption_verdict(
        estimate_before=163850,
        estimate_after=114778,
        real_before=185761,
        real_after=190584,
    )
    assert bypass["checked"] and bypass["consumed"] is False
    assert bypass["expected_ceiling"] == 136689

    ok = _consumption_verdict(
        estimate_before=163850,
        estimate_after=114778,
        real_before=185761,
        real_after=135000,
    )
    assert ok["consumed"] is True

    unknown = _consumption_verdict(
        estimate_before=163850,
        estimate_after=114778,
        real_before=185761,
        real_after=0,
    )
    assert unknown["checked"] is False and unknown["consumed"] is None


def test_consumption_writeback() -> None:
    """消费性校验结果应异步补写进回执，且不覆盖已有评估字段。"""
    import asyncio

    class _FakeStore:
        def __init__(self) -> None:
            self.items: dict[str, dict] = {}

        async def aput(self, namespace, key, value, index=False) -> None:
            self.items[key] = value

    middleware = HarnessContextCompactionMiddleware.__new__(
        HarnessContextCompactionMiddleware
    )
    store = _FakeStore()
    recorded = {
        "id": "cp-1:evt",
        "run_id": "run-1",
        "start": "2026-12-03T00:00:00+00:00",
        "evaluation": {"timing": "good"},
        "_store": store,
        "_user_id": "u",
        "_thread_id": "t",
    }
    state = _ThreadState(
        pending_verify={
            "compaction_id": "cp-1",
            "recorded": recorded,
            "estimate_before": 163850,
            "estimate_after": 114778,
            "real_before": 185761,
            "attempts": 0,
        }
    )

    async def run() -> None:
        middleware._resolve_pending_verify(state, 190584)
        await asyncio.sleep(0)

    asyncio.run(run())

    assert state.pending_verify is None
    assert len(store.items) == 1
    event = next(iter(store.items.values()))
    assert event["evaluation"]["timing"] == "good"
    assert event["evaluation"]["consumption"]["consumed"] is False


def test_manual_consumption_from_trajectory() -> None:
    """手动压缩：压缩后第二次调用的真实回执才是消费后的值。"""
    def model(used: int) -> dict:
        return {"type": "model", "context": {"used_tokens": used}}

    events = [
        {"type": "compaction", "trigger": {"type": "manual"}},
        model(185761),
        model(133681),
    ]
    verdict = derive_consumption_from_trajectory(events, 0)
    assert verdict["checked"] and verdict["consumed"] is True
    assert verdict["observed_tokens"] == 133681

    bypass = [
        {"type": "compaction", "trigger": {"type": "manual"}},
        model(185761),
        model(190584),
    ]
    assert derive_consumption_from_trajectory(bypass, 0)["consumed"] is False

    pending = [{"type": "compaction", "trigger": {"type": "manual"}}, model(185761)]
    assert derive_consumption_from_trajectory(pending, 0)["checked"] is False

    auto = [{"type": "compaction", "trigger": {"type": "soft_watermark"}}, model(1), model(2)]
    assert derive_consumption_from_trajectory(auto, 0) is None


def test_settings_snapshot_applied() -> None:
    """设置页写入的用户级配置必须被 _decide 使用，而不是只看全局常量。"""
    middleware, request, messages, state = _policy()
    middleware._settings = build_compaction_settings({"enabled": False})
    decision = middleware._decide(
        request=request, messages=messages, total=100000, state=state
    )
    assert not decision.compact and decision.reason == "disabled"

    middleware, request, messages, state = _policy()
    middleware._settings = build_compaction_settings({"cooldown": 100})
    state.last_compact_call = 9
    decision = middleware._decide(
        request=request, messages=messages, total=80000, state=state
    )
    assert not decision.compact and decision.reason == "cooldown"


def main() -> int:
    tests = [
        test_budget_numbers,
        test_budget_small_window,
        test_anchor_extraction_and_fidelity,
        test_evaluator_timing,
        test_policy_levels,
        test_policy_defers_when_busy,
        test_policy_blocks_hitl_and_cooldown,
        test_non_compact_path_applies_summary_event,
        test_consumption_verdict,
        test_consumption_writeback,
        test_manual_consumption_from_trajectory,
        test_settings_snapshot_applied,
        test_autotune_recommend,
        test_integrity_ignores_mutable_evaluation,
    ]
    for test in tests:
        test()
        print(f"{test.__name__}: ok", flush=True)
    print("all unit checks passed", flush=True)
    # 该环境的部分依赖注册了非守护线程，正常退出会卡住；测试脚本强制退出。
    os._exit(0)


if __name__ == "__main__":
    raise SystemExit(main())
