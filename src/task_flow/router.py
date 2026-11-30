"""⑤ 流程路由器：显式指定任务流时才输出执行计划。

自动命中已停用：简单问题曾因关键词重合被复杂流程接管，既耗时又耗 Token。
现在任务流只能由命令系统 ``/taskflow`` 绑定或请求显式传入 ``flow_id`` 触发；
禁用状态仍在 ``_load`` 中校验，停用流不会被执行。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Optional

from .models import ExecutionPlan, TaskFlow
from .store import TaskFlowStore

logger = logging.getLogger(__name__)


@dataclass
class RouteDecision:
    """路由结果。kind: hit / takeover / miss。"""

    kind: str
    flow: Optional[TaskFlow] = None
    plan: Optional[ExecutionPlan] = None
    entry_step: Optional[str] = None  # 中途接管入口步骤
    user_state: str = ""  # 用户已完成部分的产出描述
    candidates: list[dict] = field(default_factory=list)  # 预留：候选流

    @property
    def hit(self) -> bool:
        return self.kind in ("hit", "takeover")


# 中途接管意图信号：用户表示已做了一部分
_TAKEOVER_HINTS = re.compile(
    r"(已经|已)做[了完]|我做[了完]|已完成|写[了好一]?(部分|半)|从第?\s*[0-9一二三四五六七八九十]+\s*步|接着|继续(做|往下)",
)


def _detect_takeover(message: str) -> bool:
    return bool(_TAKEOVER_HINTS.search(message))


class FlowRouter:
    """流程路由器：只处理显式绑定，不再做关键词召回。"""

    def __init__(self, store: TaskFlowStore) -> None:
        self._store = store

    async def route(
        self,
        message: str,
        user_id: str,
        *,
        flow_id: Optional[str] = None,
        entry_step: Optional[str] = None,
        user_state: str = "",
    ) -> RouteDecision:
        if not flow_id:
            # 自动命中关闭：普通消息一律走通用 Agent，任务流由命令系统置顶触发。
            return RouteDecision("miss")
        decided = await self._load(flow_id, user_id)
        if decided is None:
            logger.warning("显式指定的任务流不存在、未发布或已停用：%s", flow_id)
            return RouteDecision("miss")
        flow, plan = decided
        if _detect_takeover(message) or entry_step:
            return RouteDecision("takeover", flow, plan, entry_step, user_state or message)
        return RouteDecision("hit", flow, plan)

    async def _load(
        self, flow_id: str, user_id: str
    ) -> Optional[tuple[TaskFlow, ExecutionPlan]]:
        row = await self._store.get_flow(flow_id)
        if not row or row.get("status") != "published" or not row.get("plan"):
            return None
        # 停用只影响命中，不改发布状态；显式指定同样遵守停用。
        if not await self._store.is_flow_enabled(flow_id, user_id):
            return None
        return TaskFlow.model_validate(row["schema"]), ExecutionPlan.model_validate(row["plan"])
