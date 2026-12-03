"""上下文预算计算。

窗口口径只认 ``HARNESS_MODEL_CONTEXT_LIMIT``，不再使用模型 profile 的
1,000,000 窗口。这样压缩触发点与前端展示、监控告警保持一致。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import agent.config as config


@dataclass(frozen=True)
class ContextBudget:
    """一次会话的上下文预算分解。"""

    window: int
    reserve: int
    usable: int
    soft: int
    hard: int
    keep: int

    @property
    def soft_pct(self) -> float:
        return round(self.soft / self.window, 4) if self.window else 0.0

    @property
    def hard_pct(self) -> float:
        return round(self.hard / self.window, 4) if self.window else 0.0

    def as_dict(self) -> dict[str, int | float]:
        """给前端事件与轨迹回执使用的扁平结构。"""
        return {
            "window": self.window,
            "reserve": self.reserve,
            "usable": self.usable,
            "soft": self.soft,
            "hard": self.hard,
            "keep": self.keep,
            "soft_pct": self.soft_pct,
            "hard_pct": self.hard_pct,
        }


def _ratio(value: float, fallback: float) -> float:
    """比例配置必须落在 (0, 1]，异常值回退默认。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    return number if 0 < number <= 1 else fallback


def load_context_config(user_id: str | None = None) -> dict[str, Any]:
    """读取该用户生效的上下文压缩配置；配置不可用时返回空字典。

    构图与手动压缩都要用到这份快照：只有读同一份配置，设置页的开关才会
    真正影响运行中的中间件，而不是停留在“存了但没用”。
    """
    try:
        from agent.identity import current_user_id
        from agent.user_data import context_settings

        return context_settings(user_id or current_user_id())
    except Exception:  # noqa: BLE001 - 配置不可用时退回部署默认值
        return {}


@dataclass(frozen=True)
class CompactionSettings:
    """一次构图内固定下来的压缩运行参数（来源：用户配置 > 部署默认）。"""

    enabled: bool
    min_rounds: int
    cooldown: int
    max_defer: int
    timeout_seconds: int
    eval_enabled: bool
    eval_judge: bool
    heartbeat_seconds: int


def build_compaction_settings(
    user_context: dict[str, Any] | None = None,
) -> CompactionSettings:
    """把用户配置快照转成运行参数，非法值回退部署默认。"""
    data = load_context_config() if user_context is None else user_context

    def pick(key: str, default: Any) -> Any:
        value = data.get(key)
        return default if value is None else value

    return CompactionSettings(
        enabled=bool(pick("enabled", config.CONTEXT_COMPACT_ENABLED)),
        min_rounds=max(int(pick("min_rounds", config.CONTEXT_COMPACT_MIN_ROUNDS)), 0),
        cooldown=max(int(pick("cooldown", config.CONTEXT_COMPACT_COOLDOWN)), 0),
        max_defer=max(int(pick("max_defer", config.CONTEXT_COMPACT_MAX_DEFER)), 0),
        timeout_seconds=max(
            int(pick("timeout_seconds", config.CONTEXT_COMPACT_TIMEOUT)), 1
        ),
        eval_enabled=bool(pick("eval_enabled", config.CONTEXT_COMPACT_EVAL_ENABLED)),
        eval_judge=bool(pick("eval_judge", config.CONTEXT_COMPACT_EVAL_JUDGE)),
        heartbeat_seconds=max(
            int(pick("heartbeat_seconds", config.CONTEXT_COMPACT_HEARTBEAT)), 1
        ),
    )


def build_budget(
    window: int | None = None,
    *,
    user_context: dict[str, Any] | None = None,
) -> ContextBudget:
    """按窗口推导软/硬水位与保留预算。

    输出预留 ``R = max(8000, 0.12 * window)``，剩余为可用预算 ``B``；
    soft/hard/keep 均是相对 ``B`` 的比例。比例非法时回退文档默认值。
    """
    # 预算跟随当前用户的模型窗口与压缩阈值，避免不同用户互相影响。
    if user_context is None:
        user_context = load_context_config()
    try:
        from agent.identity import current_user_id
        from agent.user_data import model_settings

        user_window = model_settings(current_user_id())["context_limit"]
    except Exception:  # noqa: BLE001 - 配置不可用时退回部署默认值
        user_window = config.MODEL_CONTEXT_LIMIT
    limit = max(int(window or user_window or config.MODEL_CONTEXT_LIMIT), 1)
    reserve = max(8000, int(limit * 0.12))
    usable = max(limit - reserve, 1)

    trigger = _ratio(user_context.get("trigger", config.CONTEXT_COMPACT_TRIGGER), 0.70)
    hard = _ratio(user_context.get("hard", config.CONTEXT_COMPACT_HARD), 0.88)
    keep = _ratio(user_context.get("keep", config.CONTEXT_COMPACT_KEEP), 0.25)
    # 保证 keep < trigger < hard，否则压缩后仍可能超预算。
    if not keep < trigger:
        keep = 0.25
    if not trigger < hard:
        hard = 0.88
        trigger = 0.70

    return ContextBudget(
        window=limit,
        reserve=reserve,
        usable=usable,
        soft=max(int(usable * trigger), 1),
        hard=max(int(usable * hard), 1),
        keep=max(int(usable * keep), 1),
    )
