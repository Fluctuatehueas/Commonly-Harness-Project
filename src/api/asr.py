"""阿里云 DashScope 实时语音识别代理。

前端用 AudioWorklet 采集 16k / 16bit / 单声道 PCM，通过 WebSocket 发到本接口；
后端把音频帧转发给 DashScope ``paraformer-realtime-v2``，再把中间结果与终稿
回推给前端。

设计约束：
- 未配置 ``DASHSCOPE_API_KEY`` 时直接拒绝，避免前端误以为可用；
- DashScope SDK 的回调在独立线程，通过 ``call_soon_threadsafe`` 回到事件循环；
- 识别通道只做转写，不落盘、不进对话历史、不记录音频内容。
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

import agent.config as agent_config

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/asr", tags=["asr"])


@router.get("/status")
async def asr_status() -> dict[str, Any]:
    """返回语音识别可用状态与前端需要知道的参数。"""
    configured = bool(agent_config.DASHSCOPE_API_KEY)
    return {
        "enabled": bool(agent_config.ASR_ENABLED and configured),
        "provider": "dashscope",
        "model": agent_config.ASR_MODEL,
        "sample_rate": agent_config.ASR_SAMPLE_RATE,
        "max_seconds": agent_config.ASR_MAX_SECONDS,
        "notice": (
            "" if configured else "未配置 DASHSCOPE_API_KEY，语音识别不可用"
        ),
    }


class _RecognitionBridge:
    """把 DashScope 同步回调转成 asyncio 队列事件。"""

    def __init__(self, loop: asyncio.AbstractEventLoop, queue: asyncio.Queue) -> None:
        self._loop = loop
        self._queue = queue
        self.final_text = ""
        self.partial_text = ""
        self._closed = False

    def _put(self, event: dict[str, Any]) -> None:
        if self._closed:
            return
        try:
            self._loop.call_soon_threadsafe(self._queue.put_nowait, event)
        except RuntimeError:
            # 事件循环已关闭（客户端提前断开），忽略即可。
            self._closed = True

    def on_open(self) -> None:  # pragma: no cover - SDK 回调
        self._put({"type": "ready"})

    def on_event(self, result: Any) -> None:  # pragma: no cover - SDK 回调
        sentence = result.get_sentence() if hasattr(result, "get_sentence") else {}
        if not isinstance(sentence, dict):
            sentence = {}
        text = str(sentence.get("text") or "")
        if sentence.get("sentence_end"):
            self.final_text += text
            self.partial_text = ""
            self._put({"type": "final", "text": self.final_text})
        else:
            self.partial_text = text
            self._put(
                {
                    "type": "partial",
                    "text": f"{self.final_text}{self.partial_text}",
                }
            )

    def on_complete(self) -> None:  # pragma: no cover - SDK 回调
        self._put({"type": "done", "text": self.final_text})

    def on_error(self, result: Any) -> None:  # pragma: no cover - SDK 回调
        detail = getattr(result, "message", None) or str(result)
        self._put({"type": "error", "message": f"语音识别失败：{detail}"})

    def on_close(self) -> None:  # pragma: no cover - SDK 回调
        self._put({"type": "closed"})

    def close(self) -> None:
        self._closed = True


@router.websocket("/stream")
async def asr_stream(websocket: WebSocket) -> None:
    """接收 PCM 音频帧并回推识别结果。"""
    await websocket.accept()
    if not agent_config.ASR_ENABLED:
        await websocket.send_json({"type": "error", "message": "语音识别已在服务端关闭"})
        await websocket.close(code=1013)
        return
    if not agent_config.DASHSCOPE_API_KEY:
        await websocket.send_json(
            {"type": "error", "message": "未配置 DASHSCOPE_API_KEY，语音识别不可用"}
        )
        await websocket.close(code=1011)
        return
    try:
        import dashscope  # noqa: F401 - 旧版 Recognition 通过全局 api_key 读取凭据
        from dashscope.audio.asr import Recognition, RecognitionCallback

        # 旧版 SDK 没有构造参数 api_key，必须写全局；同一服务端只有一个部署级密钥。
        dashscope.api_key = agent_config.DASHSCOPE_API_KEY
    except Exception:
        logger.warning("dashscope SDK 未安装，语音识别不可用", exc_info=True)
        await websocket.send_json(
            {"type": "error", "message": "服务端缺少 dashscope 依赖，无法使用语音识别"}
        )
        await websocket.close(code=1011)
        return

    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    bridge = _RecognitionBridge(loop, queue)

    class _Callback(RecognitionCallback):  # type: ignore[misc, valid-type]
        """转发 SDK 回调；异常只记录，不向 SDK 抛。"""

        def on_open(self) -> None:
            bridge.on_open()

        def on_event(self, result: Any) -> None:
            try:
                bridge.on_event(result)
            except Exception:
                logger.debug("转发语音识别事件失败", exc_info=True)

        def on_complete(self) -> None:
            bridge.on_complete()

        def on_error(self, result: Any) -> None:
            bridge.on_error(result)

        def on_close(self) -> None:
            bridge.on_close()

    try:
        recognition = Recognition(
            model=agent_config.ASR_MODEL,
            format="pcm",
            sample_rate=agent_config.ASR_SAMPLE_RATE,
            callback=_Callback(),
        )
        # start() 内部建立 WebSocket 连接，放到线程避免阻塞事件循环。
        await asyncio.to_thread(recognition.start)
    except Exception as error:
        logger.warning("启动 DashScope 语音识别失败", exc_info=True)
        await websocket.send_json(
            {"type": "error", "message": f"启动语音识别失败：{error}"}
        )
        await websocket.close(code=1011)
        return

    async def _pump() -> None:
        """把 SDK 回调事件转发给前端，直到 done/closed。"""
        while True:
            event = await queue.get()
            try:
                await websocket.send_json(event)
            except Exception:
                return
            if event.get("type") in {"done", "closed", "error"}:
                return

    pump_task = asyncio.create_task(_pump())
    stopped = False

    def _stop() -> None:
        try:
            recognition.stop()
        except Exception:
            logger.debug("停止语音识别失败", exc_info=True)

    try:
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break
            chunk = message.get("bytes")
            if chunk:
                try:
                    recognition.send_audio_frame(chunk)
                except Exception:
                    logger.debug("发送音频帧失败", exc_info=True)
                continue
            text = message.get("text")
            if not text:
                continue
            try:
                payload = json.loads(text)
            except json.JSONDecodeError:
                continue
            action = str(payload.get("type") or "")
            if action == "stop":
                await asyncio.to_thread(_stop)
                stopped = True
                # 等待终稿事件；超时后主动补一条 done，避免前端一直等待。
                try:
                    await asyncio.wait_for(asyncio.shield(pump_task), timeout=3.0)
                except Exception:
                    pass
                await websocket.send_json(
                    {"type": "done", "text": bridge.final_text}
                )
                break
            if action == "cancel":
                await asyncio.to_thread(_stop)
                stopped = True
                break
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.debug("语音识别连接异常", exc_info=True)
    finally:
        if not stopped:
            await asyncio.to_thread(_stop)
        bridge.close()
        pump_task.cancel()
        try:
            await pump_task
        except Exception:
            pass
        try:
            await websocket.close()
        except Exception:
            pass


__all__ = ["router"]
