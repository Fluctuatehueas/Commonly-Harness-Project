r"""独立启动 gRPC ChatService（方案 B：C# ToolService ↔ Python ChatService）。

用法：
    .\.venv\Scripts\python.exe sdk\csharp\scripts\serve.py
    .\.venv\Scripts\python.exe sdk\csharp\scripts\serve.py --port 50051 --tool-address 127.0.0.1:50052

说明：
- 启动前会等待 C# ToolService 的 ListTools 就绪（默认 60 秒）。
- 只启动 gRPC，不启动 FastAPI；两者可同时运行在不同进程。
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

_BASE = Path(__file__).resolve().parent
_REPO_ROOT = next(
    (parent for parent in _BASE.parents if (parent / "src" / "agent").is_dir()),
    _BASE.parents[2],
)
for _path in (str(_BASE), str(_REPO_ROOT / "src"), str(_REPO_ROOT)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from chat_server import start_grpc_chat_service  # noqa: E402


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="启动 Harness gRPC ChatService")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址")
    parser.add_argument("--port", type=int, default=50051, help="ChatService 端口")
    parser.add_argument(
        "--tool-address",
        default="127.0.0.1:50052",
        help="C# ToolService 地址",
    )
    parser.add_argument(
        "--wait-timeout",
        type=float,
        default=60.0,
        help="等待 C# ToolService 就绪的秒数",
    )
    parser.add_argument("--log-level", default="INFO", help="日志级别")
    return parser.parse_args()


async def _serve(args: argparse.Namespace) -> None:
    runtime = await start_grpc_chat_service(
        host=args.host,
        port=args.port,
        tool_address=args.tool_address,
        wait_timeout=args.wait_timeout,
    )
    try:
        await runtime.server.wait_for_termination()
    finally:
        await runtime.stop()


def main() -> None:
    args = _parse_args()
    logging.basicConfig(
        level=getattr(logging, str(args.log_level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    asyncio.run(_serve(args))


if __name__ == "__main__":
    main()
