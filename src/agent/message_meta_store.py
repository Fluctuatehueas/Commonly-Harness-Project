"""消息级附加元数据：隐私风险与快捷选项。

这两类数据不是 checkpoint 的一部分（checkpoint 只保存对话内容），
但刷新历史时需要回显，所以单独落在 LangGraph Store：

    ("message_meta", <user_id>) -> key: <message_id>

value::

    {
      "message_id": "...",
      "thread_id": "...",
      "privacy": {...} | None,      # privacy.summarize 的结果
      "quick_options": ["...", ...],
      "updated_at": "iso"
    }

写入失败只记日志，不影响主流程；历史读取失败时按无附加信息处理。
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

MESSAGE_META_NAMESPACE_PREFIX = ("message_meta",)
MAX_LIST_LIMIT = 20_000


def message_meta_namespace(user_id: str) -> tuple[str, ...]:
    """返回某个用户的消息元数据命名空间。"""
    return (*MESSAGE_META_NAMESPACE_PREFIX, user_id)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _record(item: Any) -> dict[str, Any] | None:
    value = getattr(item, "value", None)
    return dict(value) if isinstance(value, dict) else None


async def save_message_meta(
    store: Any,
    *,
    user_id: str,
    thread_id: str,
    message_id: str,
    privacy: dict[str, Any] | None = None,
    quick_options: list[str] | None = None,
) -> dict[str, Any] | None:
    """写入或合并一条消息的附加元数据。"""
    if store is None or not user_id or not thread_id or not message_id:
        return None
    namespace = message_meta_namespace(user_id)
    existing = _record(await store.aget(namespace, message_id)) or {}
    record = {
        **existing,
        "message_id": message_id,
        "thread_id": thread_id,
        "user_id": user_id,
        "privacy": privacy if privacy is not None else existing.get("privacy"),
        "quick_options": (
            quick_options
            if quick_options is not None
            else existing.get("quick_options") or []
        ),
        "updated_at": _now(),
    }
    try:
        await store.aput(namespace, message_id, record, index=False)
    except Exception:
        logger.warning(
            "写入消息元数据失败：user=%s thread=%s message=%s",
            user_id,
            thread_id,
            message_id,
            exc_info=True,
        )
        return None
    return record


async def message_meta_map_for_thread(
    store: Any,
    *,
    user_id: str,
    thread_id: str,
) -> dict[str, dict[str, Any]]:
    """返回某会话内 message_id -> {privacy, quick_options} 的映射。"""
    if store is None or not user_id or not thread_id:
        return {}
    try:
        items = await store.asearch(
            message_meta_namespace(user_id), limit=MAX_LIST_LIMIT
        )
    except Exception:
        logger.warning("读取消息元数据失败：user=%s", user_id, exc_info=True)
        return {}
    result: dict[str, dict[str, Any]] = {}
    for item in items:
        value = _record(item)
        if value is None or str(value.get("thread_id") or "") != thread_id:
            continue
        message_id = str(value.get("message_id") or "")
        if not message_id:
            continue
        result[message_id] = {
            "privacy": value.get("privacy") or None,
            "quick_options": list(value.get("quick_options") or []),
        }
    return result


async def delete_thread_meta(store: Any, *, user_id: str, thread_id: str) -> None:
    """删除某会话的消息元数据，与会话同生命周期。"""
    if store is None or not user_id or not thread_id:
        return
    namespace = message_meta_namespace(user_id)
    try:
        items = await store.asearch(namespace, limit=MAX_LIST_LIMIT)
    except Exception:
        return
    for item in items:
        value = _record(item)
        if value is None or str(value.get("thread_id") or "") != thread_id:
            continue
        try:
            await store.adelete(namespace, str(getattr(item, "key", "")))
        except Exception:
            logger.warning("删除消息元数据失败：user=%s", user_id, exc_info=True)


__all__ = [
    "delete_thread_meta",
    "message_meta_map_for_thread",
    "message_meta_namespace",
    "save_message_meta",
]
