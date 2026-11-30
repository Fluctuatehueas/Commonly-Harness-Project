"""任务流与 Agent 运行时的桥接层。

命中任务流后不再由独立执行器逐步直调模型，而是把流程规范封装成一条
HumanMsg 交给主 Agent 图执行（见 ``task_flow/injection.py``）：

- 步骤进度由 ``task_flow_step_update`` 工具写回图状态并推送前端；
- HITL、工具、沙箱全部复用主 Agent 图的既有能力。

本模块只保留对话入口所需的路由集成：显式 flow_id / 命令系统绑定的校验。

agent 与 api 依赖全部延迟导入：``src/task_flow`` 被独立导入时不拖入
Agent 运行时，保持模块可独立单测。
"""

from __future__ import annotations

import logging
from typing import Optional

from .router import FlowRouter, RouteDecision

logger = logging.getLogger(__name__)


async def _shadow_tier(message: str, user_id: str, decision: Optional[RouteDecision]) -> None:
    """影子评估旁路：任何失败都不影响主流程。"""
    try:
        from scheduler.shadow import shadow_evaluate

        await shadow_evaluate(message, user_id, decision)
    except Exception:
        logger.exception("调度影子评估异常，已忽略")


async def route_task_flow(
    message: str,
    user_id: str,
    *,
    flow_id: Optional[str] = None,
    entry_step: Optional[str] = None,
    user_state: str = "",
) -> Optional[RouteDecision]:
    """对话入口的任务流路由前置查询。

    命中（hit / takeover）返回 RouteDecision；未命中（miss / suggest）返回 None。
    任何路由异常都降级为 None——任务流不可用时不能影响主 Agent 流程。
    """
    try:
        from api.task_flow import get_store

        store = await get_store()
        decision = await FlowRouter(store).route(
            message,
            user_id,
            flow_id=flow_id,
            entry_step=entry_step,
            user_state=user_state,
        )
    except Exception:
        logger.exception("任务流路由失败，降级为通用 Agent 流程")
        await _shadow_tier(message, user_id, None)
        return None
    await _shadow_tier(message, user_id, decision)
    if decision.hit:
        logger.info(
            "任务流命中（显式指定）：flow=%s kind=%s",
            decision.flow.id if decision.flow else "",
            decision.kind,
        )
    return decision if decision.hit else None


__all__ = ["route_task_flow"]
