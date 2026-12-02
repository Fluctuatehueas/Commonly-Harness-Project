"""DeepSeek 官方能力代理：模型列表 / 账户余额。

API Key 只保留在后端；前端通过本模块获取展示数据。
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Query

from agent import deepseek_api
from api.identity import effective_user_id

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/deepseek", tags=["deepseek"])


def _endpoint_or_503(user_id: str) -> deepseek_api.DeepSeekEndpoint:
    endpoint = deepseek_api.resolve_endpoint(user_id)
    if endpoint is None:
        raise HTTPException(
            status_code=503,
            detail="未配置 DEEPSEEK_API_KEY，无法访问 DeepSeek 账户能力",
        )
    return endpoint


def _upstream_error(action: str, error: Exception) -> HTTPException:
    """把上游异常转成可读的 502，避免把内部堆栈抛给前端。"""
    logger.warning("DeepSeek %s 失败：%s", action, error)
    if isinstance(error, httpx.HTTPStatusError):
        response = error.response
        status = response.status_code if response is not None else "未知"
        detail = response.text[:200].strip() if response is not None else ""
        return HTTPException(
            status_code=502,
            detail=f"DeepSeek {action}失败：HTTP {status} {detail}".strip(),
        )
    return HTTPException(status_code=502, detail=f"DeepSeek {action}失败：{error}")


def _normalize_model(item: dict[str, Any]) -> dict[str, Any]:
    """只暴露前端需要的字段，保持稳定契约。"""
    effort = item.get("effort") if isinstance(item.get("effort"), dict) else {}
    return {
        "id": str(item.get("id") or ""),
        "name": str(item.get("name") or item.get("id") or ""),
        "owned_by": str(item.get("owned_by") or "deepseek"),
        "context_window": int(item.get("context_window") or 0),
        "max_output_tokens": int(item.get("max_output_tokens") or 0),
        "input_modalities": list(item.get("input_modalities") or ["text"]),
        "output_modalities": list(item.get("output_modalities") or ["text"]),
        "effort_levels": list(effort.get("supported_levels") or []),
        "default_effort": str(effort.get("default_level") or ""),
    }


@router.get("/models")
async def list_models(
    user_id: str = Query("", max_length=64),
    force: bool = Query(False, description="忽略缓存，强制刷新"),
) -> dict[str, Any]:
    """返回当前账户可用的模型及推理强度档位。"""
    endpoint = _endpoint_or_503(effective_user_id(user_id))
    try:
        models = await deepseek_api.fetch_models(endpoint, force=force)
    except Exception as error:  # noqa: BLE001 - 统一转成 502
        raise _upstream_error("模型列表", error) from error
    return {
        "models": [_normalize_model(item) for item in models],
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/balance")
async def get_balance(
    user_id: str = Query("", max_length=64),
    force: bool = Query(False, description="忽略缓存，强制刷新"),
) -> dict[str, Any]:
    """返回账户余额（含赠金与充值明细）。"""
    endpoint = _endpoint_or_503(effective_user_id(user_id))
    try:
        payload = await deepseek_api.fetch_balance(endpoint, force=force)
    except Exception as error:  # noqa: BLE001 - 统一转成 502
        raise _upstream_error("余额查询", error) from error
    infos = payload.get("balance_infos") if isinstance(payload, dict) else None
    return {
        "is_available": bool(payload.get("is_available")) if isinstance(payload, dict) else False,
        "balance_infos": [
            {
                "currency": str(item.get("currency") or ""),
                "total_balance": str(item.get("total_balance") or "0"),
                "granted_balance": str(item.get("granted_balance") or "0"),
                "topped_up_balance": str(item.get("topped_up_balance") or "0"),
            }
            for item in (infos or [])
            if isinstance(item, dict)
        ],
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }
