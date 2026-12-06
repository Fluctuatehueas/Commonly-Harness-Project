"""Harness Agent API 启动入口。

用法：
    .\\.venv\\Scripts\\python.exe main.py

环境变量：
    HARNESS_API_HOST  默认 127.0.0.1
    HARNESS_API_PORT  默认 8000
    HARNESS_LOG_DIR   默认 ./logs；HARNESS_LOG_LEVEL 默认 INFO
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

# psycopg 的异步连接不支持 Windows 默认的 ProactorEventLoop。
# 必须在导入 api.chat 之前切换事件循环策略。
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import uvicorn  # noqa: E402

from api.chat import app  # noqa: E402
from utils.integrity import integrity_hint, process_integrity  # noqa: E402
from utils.logging_setup import configure_logging, stop_logging  # noqa: E402


def _start_parent_watchdog() -> None:
    """父进程（Electron）消失时立即退出，避免残留进程继续占用端口。

    仅 Windows 启用。Electron 被强制结束、崩溃或关机流程中断时，Python 子
    进程不会自动退出，会继续监听 8000；而此时它的 stdout 管道读端已消失，
    写日志还会阻塞，最终变成“端口在监听但请求不通”的僵死进程。
    """
    raw = os.getenv("HARNESS_PARENT_PID", "").strip()
    if sys.platform != "win32" or not raw.isdigit():
        return
    parent_pid = int(raw)
    if parent_pid <= 0:
        return

    import ctypes
    from ctypes import wintypes

    synchronize = 0x00100000
    infinite = 0xFFFFFFFF
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD

    handle = kernel32.OpenProcess(synchronize, False, parent_pid)
    if not handle:
        # 父进程在启动瞬间已消失，没有继续运行的意义。
        os._exit(0)

    def _wait() -> None:
        kernel32.WaitForSingleObject(handle, infinite)
        # 用 _exit 跳过解释器清理，确保 socket 立刻释放、不留监听。
        os._exit(0)

    threading.Thread(target=_wait, name="parent-watchdog", daemon=True).start()


def main() -> None:
    """以单进程模式启动 FastAPI 服务。"""
    # 先挂看门狗：即使后续初始化失败或父进程立刻消失，也不会留下监听端口。
    _start_parent_watchdog()
    # 结构化日志：控制台人类可读 + 文件 JSON Lines + 异步队列（不阻塞事件循环）。
    listener = configure_logging()
    host = os.getenv("HARNESS_API_HOST", "127.0.0.1")
    port = int(os.getenv("HARNESS_API_PORT", "8000"))
    log = logging.getLogger(__name__)
    try:
        level = process_integrity()
        hint = integrity_hint()
        if hint:
            log.warning("进程完整性=%s；%s", level, hint)
        else:
            log.info("进程完整性=%s", level)
        # loop="none" 表示沿用上面已设置的 Selector 事件循环策略。
        uvicorn.run(app, host=host, port=port, loop="none")
    finally:
        # 等队列监听把缓冲写完再退出，否则崩溃前的最后几条日志会丢。
        stop_logging(listener)


if __name__ == "__main__":
    main()
