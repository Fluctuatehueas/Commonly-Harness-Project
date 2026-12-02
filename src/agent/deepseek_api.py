"""DeepSeek 官方 API 的轻量客户端。

集中封装三类能力，避免 API 层与业务层各自拼请求：

- 获取模型列表（含上下文窗口与 reasoning_effort 档位）；
- 查询账户余额；
- 首轮会话标题（``title: {"enabled": true}``，标题本身不计费）。

所有函数只接受已解析好的端点配置；凭据解析统一走 ``resolve_endpoint``。
"""

from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass
from typing import Any

import httpx

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.deepseek.com"
# 模型目录变化不频繁；余额需要更实时，避免频繁打上游。
MODELS_TTL_SECONDS = 300.0
BALANCE_TTL_SECONDS = 30.0
TITLE_MAX_LENGTH = 60


@dataclass(frozen=True, slots=True)
class DeepSeekEndpoint:
    """一次调用所需的端点信息。"""

    base_url: str
    api_key: str
    model_name: str

    @property
    def cache_key(self) -> str:
        fingerprint = hashlib.sha256(self.api_key.encode("utf-8")).hexdigest()[:10]
        return f"{self.base_url}:{fingerprint}"


_MODEL_CACHE: dict[str, tuple[float, Any]] = {}
_BALANCE_CACHE: dict[str, tuple[float, Any]] = {}


def resolve_endpoint(user_id: str) -> DeepSeekEndpoint | None:
    """读取用户生效的模型配置；未配置 API Key 时返回 None。"""
    from agent.user_data import model_settings

    settings = model_settings(user_id)
    api_key = str(settings.get("api_key") or "").strip()
    if not api_key:
        return None
    base_url = str(settings.get("base_url") or DEFAULT_BASE_URL).strip().rstrip("/")
    return DeepSeekEndpoint(
        base_url=base_url or DEFAULT_BASE_URL,
        api_key=api_key,
        model_name=str(settings.get("model_name") or ""),
    )


def _headers(endpoint: DeepSeekEndpoint) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {endpoint.api_key}",
        "Content-Type": "application/json",
    }


def _cached(
    cache: dict[str, tuple[float, Any]], key: str, ttl: float
) -> Any | None:
    cached = cache.get(key)
    if cached is None:
        return None
    saved_at, value = cached
    if time.monotonic() - saved_at > ttl:
        cache.pop(key, None)
        return None
    return value


def _remember(
    cache: dict[str, tuple[float, Any]], key: str, value: Any
) -> Any:
    cache[key] = (time.monotonic(), value)
    return value


async def fetch_models(
    endpoint: DeepSeekEndpoint, *, timeout: float = 10.0, force: bool = False
) -> list[dict[str, Any]]:
    """返回上游模型列表；5 分钟内复用缓存。"""
    if not force:
        cached = _cached(_MODEL_CACHE, endpoint.cache_key, MODELS_TTL_SECONDS)
        if cached is not None:
            return cached
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.get(
            f"{endpoint.base_url}/models", headers=_headers(endpoint)
        )
        response.raise_for_status()
        payload = response.json()
    models = [item for item in payload.get("data", []) if isinstance(item, dict)]
    return _remember(_MODEL_CACHE, endpoint.cache_key, models)


async def fetch_balance(
    endpoint: DeepSeekEndpoint, *, timeout: float = 10.0, force: bool = False
) -> dict[str, Any]:
    """返回账户余额；30 秒内复用缓存。"""
    if not force:
        cached = _cached(_BALANCE_CACHE, endpoint.cache_key, BALANCE_TTL_SECONDS)
        if cached is not None:
            return cached
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.get(
            f"{endpoint.base_url}/user/balance", headers=_headers(endpoint)
        )
        response.raise_for_status()
        payload = response.json()
    return _remember(
        _BALANCE_CACHE, endpoint.cache_key, payload if isinstance(payload, dict) else {}
    )


def clean_title(raw: Any) -> str:
    """清洗上游标题：去掉包裹符号、压缩空白并限制长度。"""
    text = " ".join(str(raw or "").split())
    text = text.strip("“”\"'`《》【】[]()")
    return text[:TITLE_MAX_LENGTH]


async def generate_title(
    endpoint: DeepSeekEndpoint,
    text: str,
    *,
    timeout: float = 6.0,
) -> str:
    """让模型顺带生成会话标题。

    ``max_tokens=1`` 即可拿到标题（实测），避免为一句话的标题额外生成整段回答；
    标题不计费，响应超时或失败时返回空串，由调用方回退到本地截取。
    """
    content = " ".join(str(text or "").split())[:2000]
    if not content:
        return ""
    payload: dict[str, Any] = {
        "model": endpoint.model_name or "deepseek-flash",
        "messages": [{"role": "user", "content": content}],
        "title": {"enabled": True},
        "reasoning_effort": "none",
        "max_tokens": 1,
        "stream": False,
    }
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                f"{endpoint.base_url}/chat/completions",
                headers=_headers(endpoint),
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
    except Exception:  # noqa: BLE001 - 标题失败不应影响主回答
        logger.debug("生成会话标题失败", exc_info=True)
        return ""
    choices = data.get("choices") if isinstance(data, dict) else None
    message = choices[0].get("message") if choices else None
    return clean_title(message.get("title") if isinstance(message, dict) else "")
