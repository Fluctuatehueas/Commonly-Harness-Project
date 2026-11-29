"""Agent 的加载、用户分组和会话配置管理。

本模块有两层状态：

* ``_user_groups`` 是当前 Python 服务进程的内存缓存，键为 ``user_id``。
  同一用户在当前进程内只创建一个 Agent，减少重复构建图和后端的开销。
* 每个用户分组中的 ``thread_ids`` 是该用户使用过的会话 ID 集合。
  调用 Agent 时传入的 ``thread_id`` 会由 PostgreSQL checkpointer 用来区分会话。

``thread_id`` 是业务会话 ID，不是操作系统进程 ID。
会话写操作的互斥仅在单个服务进程内有效，当前只支持单 worker 部署。
PostgreSQL 提供跨重启持久化；多 worker 部署前必须增加分布式协调。
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator, Awaitable, Callable, Iterable

from fastapi import HTTPException
from langchain_core.messages import AIMessage

from agent.backends.sandbox_manager import SandboxManager
from agent.command_binding import binding_hash, normalize_binding
from agent import config as agent_config
from agent.config import (
    close_async_persistence,
    create_async_persistence,
)
from agent.history_reader import ThreadHistoryReader
from agent.schema import AsyncTaskBinding, UserGroup
from agent.trajectory_store import delete_trajectory, list_trajectory_events
from agent.usage_store import delete_usage, read_usage, set_context_used
from agent.feedback_store import (
    delete_feedback_thread,
    feedback_map_for_thread,
)
from agent.session_artifacts_store import delete_thread_artifacts


logger = logging.getLogger(__name__)


AgentFactory = Callable[..., Awaitable[Any]]
SESSION_NAMESPACE_PREFIX = ("sessions",)
ASYNC_TASK_NAMESPACE_PREFIX = ("async_tasks",)
ASYNC_TASK_THREAD_NAMESPACE_PREFIX = ("async_tasks_by_thread",)
ASYNC_TASK_MESSAGE_PREFIX = "async-task-result:"
SCHEDULER_MESSAGE_PREFIX = "scheduler-result:"


def _pick_state_node(agent: Any) -> str | None:
    """选一个真实节点作为 aupdate_state 的写入方（首次对话无法自动推断时使用）。"""
    nodes = getattr(agent, "nodes", None) or {}
    for preferred in ("model", "agent", "chat"):
        if preferred in nodes:
            return preferred
    for name in nodes:
        if name not in ("__start__", "__end__"):
            return name
    return None


class AgentLoader:
    """管理 Agent 生命周期，并按用户复用当前进程中的 Agent 实例。

    不同 ``user_id`` 会构造不同 Agent，记忆按 ``user_id`` 命名空间隔离。
    同一 ``user_id`` 的不同 ``thread_id`` 共用 Agent，但 checkpoint 相互独立。

    PostgreSQL 负责跨进程、跨重启的持久化；本类只保存当前 Python 进程的缓存，
    不能作为多进程共享状态使用。
    """

    def __init__(
        self,
        *,
        extra_tools_provider: Callable[[str], Iterable[Any]] | None = None,
    ) -> None:
        self._user_groups: dict[str, UserGroup] = {}
        self._lock = asyncio.Lock()
        self._user_locks: dict[str, asyncio.Lock] = {}
        self._active_threads: set[str] = set()
        self._initialized = False
        self._agent_factory: AgentFactory | None = None
        self._store: Any | None = None
        self._checkpointer: Any | None = None
        self._history_reader: ThreadHistoryReader | None = None
        self._sandbox_manager: SandboxManager | None = None
        self._mcp_watch_task: asyncio.Task | None = None
        # 外部工具提供者：gRPC/远程桥接层按 user_id 返回额外工具（如 C# ToolService）。
        self._extra_tools_provider = extra_tools_provider
        # 线程级异步任务索引兼容旧数据的回填标记，避免每次轮询都扫描扁平命名空间。
        self._async_task_backfilled: set[str] = set()

    def _extra_tools(self, user_id: str) -> tuple[Any, ...]:
        """读取外部工具；提供者异常时降级为空，不影响 Agent 构图。"""
        if self._extra_tools_provider is None:
            return ()
        try:
            return tuple(self._extra_tools_provider(user_id) or ())
        except Exception:
            logger.warning("外部工具提供者执行失败，跳过注入", exc_info=True)
            return ()

    async def initialize(self) -> None:
        """初始化持久化资源和 Agent 工厂，并在后台调度沙箱预热。"""
        async with self._lock:
            if self._initialized:
                return
            from agent.main_agent import create_main_agent
            from agent.mcp.runtime import set_mcp_structure_handler

            # MCP 配置按用户隔离：真实运行时就绪由首次请求触发。
            # 这里只登记结构变更回调，工具集变化时清空该用户的 Agent 缓存。
            set_mcp_structure_handler(self._on_mcp_structure_change)

            store, checkpointer = await create_async_persistence()
            manager = None
            try:
                manager = SandboxManager(store)
                await manager.initialize()
                reader = ThreadHistoryReader(checkpointer=checkpointer)
            except BaseException:
                # 构图失败或初始化取消时，不把半初始化资源暴露给其他请求。
                try:
                    if manager is not None:
                        await manager.close()
                finally:
                    await close_async_persistence(store, checkpointer)
                raise
            self._store, self._checkpointer = store, checkpointer
            self._sandbox_manager = manager
            self._agent_factory = create_main_agent
            self._history_reader = reader
            self._initialized = True

    @property
    def store(self) -> Any | None:
        """公开 Store 只读入口，供轨迹/经验/演进 API 使用。"""
        return self._store

    async def _on_mcp_structure_change(self) -> None:
        """MCP 工具名集合增删后，丢弃已缓存的 Agent 图。"""
        logger.info("MCP 工具集结构变化，将按新工具集重建 Agent 图")
        await self.reset_agents()

    @asynccontextmanager
    async def thread_operation(
        self, thread_id: str, *, defer: bool = False,
    ) -> AsyncIterator[bool]:
        """协调单进程内的会话写入；冲突时拒绝请求或让异步投递稍后重试。"""
        # 检查和登记之间没有 await，同一事件循环内不会让两个操作同时进入。
        if thread_id in self._active_threads:
            if defer:
                yield False
                return
            raise HTTPException(status_code=409, detail="会话正在处理中，请稍后重试")
        self._active_threads.add(thread_id)
        try:
            yield True
        finally:
            self._active_threads.discard(thread_id)

    async def require_session(
        self,
        user_id: str,
        thread_id: str,
        *,
        allow_archived: bool = False,
    ) -> dict[str, Any]:
        """在访问已指定的会话前检查归属。

        默认拒绝已归档会话，保证归档后 Agent 不再读取或写入该会话；
        只读查看、恢复、永久删除等管理操作需显式传入 ``allow_archived``。
        """
        session = await self.get_session(user_id, thread_id)
        if session is None:
            raise HTTPException(status_code=404, detail="会话不存在或无权访问")
        if session.get("archived") and not allow_archived:
            raise HTTPException(
                status_code=409,
                detail="会话已归档，请先在「归档会话」中恢复后再继续对话",
            )
        return session

    def create_config(
        self,
        thread_id: str | None = None,
        user_id: str | None = None,
        username: str | None = None,
    ) -> dict[str, dict[str, str]]:
        """创建一次 Agent 调用所需的身份和会话配置。"""
        resolved_user_id = user_id or "anonymous"
        return {
            "configurable": {
                "thread_id": thread_id or str(uuid.uuid4()),
                "user_id": resolved_user_id,
                "username": username or resolved_user_id,
            }
        }

    async def get_agent_for_user(
        self,
        user_id: str,
        username: str,
        thread_id: str,
        agent_id: str = "default",
        group_id: str = "",
        binding: Any = None,
    ) -> Any:
        """获取用户所选 Agent 的图，并登记该用户访问过的会话。

        缓存键包含 ``agent_id`` 与 ``group_id``：同一 Agent 在不同组里拥有
        不同的提示词、模型、成员视图与权限边界，不能复用同一张图。
        """
        await self.initialize()
        assert self._agent_factory is not None
        assert self._store is not None
        assert self._checkpointer is not None
        assert self._sandbox_manager is not None

        # 会话可绑定一个用户自有后端的 MCP；该会话的 Agent 只加载该后端的
        # 集成工具，不加载其他集成后端，避免跨后端误调用业务工具。
        session = await self.get_session(user_id, thread_id)
        integration_server_id = str(
            (session or {}).get("integration_server_id") or ""
        )
        resolved_agent_id = str(agent_id or "default").strip() or "default"
        resolved_group_id = str(group_id or "").strip()
        if not agent_config.AGENT_TEAM_ENABLED:
            # 总开关关闭时忽略组，全部按独立 Agent 运行。
            resolved_group_id = ""
        # 命令绑定只影响本轮：空绑定保持原有缓存行为。
        binding_payload = normalize_binding(binding)
        binding_key = binding_hash(binding_payload)
        # 项目级技能的内容会在构图时拼进系统提示；不同项目必须使用不同的图。
        project_key = ""
        if binding_payload and binding_payload.get("skills") and thread_id:
            try:
                project = await self.resolve_project(user_id, thread_id)
                if project.kind == "project" and project.root is not None:
                    project_key = str(project.id or "")
            except Exception:
                project_key = ""

        # 用户级锁防止重复构建；沙箱探测和构图不会阻塞其他用户。
        async with self._user_locks.setdefault(user_id, asyncio.Lock()):
            group = self._user_groups.get(user_id)
            if group is None:
                group = UserGroup(username=username)
                self._user_groups[user_id] = group
            else:
                group.username = username
            group.thread_ids.add(thread_id)

            # 每次请求都探测已持久化的沙箱；管理器会对失效实例创建替代品，
            # 并通过稳定代理让已缓存的 Agent 自动使用新后端。
            # 未配置沙箱凭据时，Agent 只能读写项目文件，不能执行命令。
            sandbox_backend = None
            if agent_config.OPEN_SANDBOX_API_KEY:
                sandbox_backend = await self._sandbox_manager.get_backend(user_id)
            else:
                logger.info(
                    "用户 %s 未配置沙箱，Agent 仅可读写项目文件（不能执行命令）",
                    user_id,
                )

            cache_key = (
                f"{resolved_agent_id}:{resolved_group_id}:{integration_server_id}"
            )
            if binding_key:
                cache_key = f"{cache_key}:{binding_key}"
            if project_key:
                cache_key = f"{cache_key}:p:{project_key}"
            agent = group.agents.get(cache_key)
            if agent is None:
                from agent.agent_team.factory import (
                    AgentContextFactory,
                    GroupNotFoundError,
                    NotGroupMemberError,
                )

                try:
                    context = await AgentContextFactory(self._store, user_id).build(
                        resolved_agent_id, resolved_group_id or None
                    )
                except GroupNotFoundError as error:
                    raise HTTPException(
                        status_code=404, detail="组不存在或无权访问"
                    ) from error
                except NotGroupMemberError as error:
                    raise HTTPException(
                        status_code=403, detail="该 Agent 不在所选组中"
                    ) from error
                agent = await self._agent_factory(
                    self.create_config(
                        thread_id=thread_id,
                        user_id=user_id,
                        username=username,
                    ),
                    store=self._store,
                    checkpointer=self._checkpointer,
                    sandbox_backend=sandbox_backend,
                    integration_server_id=integration_server_id or None,
                    agent_context=context,
                    command_binding=binding_payload,
                    extra_tools=self._extra_tools(user_id),
                )
                group.agents[cache_key] = agent
                if binding_key:
                    if cache_key in group.bound_keys:
                        group.bound_keys.remove(cache_key)
                    group.bound_keys.append(cache_key)
                    while len(group.bound_keys) > 8:
                        stale = group.bound_keys.pop(0)
                        group.agents.pop(stale, None)
            return agent

    async def reset_agents(self) -> None:
        """清空用户级 Agent 缓存；模型热更新后，下次请求用新模型重建。"""
        async with self._lock:
            self._user_groups.clear()
            self._user_locks.clear()

    async def reset_user_agents(self, user_id: str) -> None:
        """只清空指定用户的 Agent 缓存（MyAgent 档案变更后调用）。"""
        async with self._lock:
            self._user_groups.pop(user_id, None)
            self._user_locks.pop(user_id, None)

    async def reload_sandbox(self) -> None:
        """系统设置保存沙箱配置后重建沙箱管理器与 Agent 图。

        旧管理器会排空正在执行的操作并关闭本地客户端，但不会销毁远端沙箱；
        新配置在下次请求时按需创建/连接。
        """
        await self.initialize()
        async with self._lock:
            previous = self._sandbox_manager
            store = self._store
            self._sandbox_manager = SandboxManager(store) if store is not None else None
            manager = self._sandbox_manager
            self._user_groups.clear()
            self._user_locks.clear()
        if previous is not None:
            await previous.close()
        if manager is not None:
            await manager.initialize()

    def sandbox_status(self) -> dict[str, Any]:
        """返回当前执行环境模式，供前端提示“沙箱 / 本地运行”。"""
        configured = bool(agent_config.OPEN_SANDBOX_API_KEY)
        if configured:
            notice = ""
        else:
            notice = (
                "未配置沙箱服务，当前为项目工作区模式："
                "Agent 只能读写项目文件，不能执行命令。"
            )
        if agent_config.USER_DATA_FALLBACK:
            notice += (
                f" 默认数据目录不可写，配置与索引已改写到 "
                f"{agent_config.USER_DATA_DIR}。"
            )
        return {
            "configured": configured,
            "mode": "sandbox" if configured else "local",
            "notice": notice,
            "workspace_root": str(agent_config.USER_DATA_DIR),
            "user_data_fallback": agent_config.USER_DATA_FALLBACK,
        }

    async def shutdown(self) -> None:
        """释放当前进程内的 Agent 缓存和数据库连接。

        此操作不会删除 PostgreSQL 中任何 checkpoint 或 memories；
        服务下次启动后仍可使用相同的 user_id 和 thread_id 恢复持久化会话。
        """
        async with self._lock:
            watch_task = self._mcp_watch_task
            self._mcp_watch_task = None
            self._user_groups.clear()
            self._agent_factory = None
            self._initialized = False
            store = self._store
            checkpointer = self._checkpointer
            self._store = None
            self._checkpointer = None
            self._history_reader = None
            manager = self._sandbox_manager
            self._sandbox_manager = None
            self._user_locks.clear()
            if watch_task is not None:
                watch_task.cancel()
                try:
                    await watch_task
                except asyncio.CancelledError:
                    pass
            try:
                if manager is not None:
                    await manager.close()
            finally:
                from agent.mcp.runtime import shutdown_mcp_runtimes

                await shutdown_mcp_runtimes()
                if store is not None and checkpointer is not None:
                    await close_async_persistence(store, checkpointer)

    async def save_session(
        self,
        user_id: str,
        thread_id: str,
        title: str,
        *,
        project_id: str | None = None,
        bind_project: bool = False,
        integration_server_id: str | None = None,
        bind_integration: bool = False,
        agent_id: str | None = None,
        bind_agent: bool = False,
        group_id: str | None = None,
        bind_group: bool = False,
    ) -> None:
        """将用户会话索引保存到 PostgreSQL 的 LangGraph Store。

        Store 使用 ``("sessions", user_id)`` 作为命名空间、``thread_id`` 作为 key，
        value 保存标题和创建/更新时间；完整对话消息仍由 PostgreSQL Checkpointer 保存。

        ``bind_project`` / ``bind_integration`` 只在新会话创建时使用：归属在创建时
        确定，之后不可更改。
        """
        await self.initialize()
        assert self._store is not None

        namespace = (*SESSION_NAMESPACE_PREFIX, user_id)
        existing = await self._store.aget(namespace, thread_id)
        now = datetime.now(timezone.utc).isoformat()
        value = dict(existing.value) if existing is not None else {}
        existing_title = value.get("title")
        value.setdefault("pinned", False)
        value.setdefault("archived", False)
        value.setdefault("archived_at", None)
        if bind_project:
            value["project_id"] = project_id or None
        if bind_integration:
            value["integration_server_id"] = integration_server_id or None
        if bind_agent:
            value["agent_id"] = agent_id or "default"
        if bind_group:
            value["group_id"] = group_id or None
        value.update(
            {
                "thread_id": thread_id,
                # 首条用户消息到达后只更新这一次，后续轮次保留标题。
                "title": (
                    title
                    if not existing_title or existing_title == "新会话"
                    else existing_title
                ),
                "created_at": value.get("created_at") or now,
                "updated_at": now,
            }
        )
        await self._store.aput(namespace, thread_id, value, index=False)

    async def list_sessions(
        self, user_id: str, *, archived: bool = False,
    ) -> list[dict[str, Any]]:
        """读取当前用户已登记的会话索引，并按更新时间倒序返回。

        ``archived=False`` 只返回正常会话，``archived=True`` 只返回已归档会话。
        """
        await self.initialize()
        assert self._store is not None
        items = await self._store.asearch(
            (*SESSION_NAMESPACE_PREFIX, user_id),
            limit=1_000,
        )
        sessions = [
            dict(item.value)
            for item in items
            if bool(item.value.get("archived", False)) == archived
        ]
        # 置顶优先；组内按最后消息时间倒序。
        return sorted(
            sessions,
            key=lambda session: (
                bool(session.get("pinned")),
                session.get("updated_at", ""),
            ),
            reverse=True,
        )

    async def update_session(
        self,
        user_id: str,
        thread_id: str,
        *,
        title: str | None = None,
        pinned: bool | None = None,
        archived: bool | None = None,
    ) -> dict[str, Any] | None:
        """更新会话标题 / 置顶 / 归档；只改元数据，不动消息与 updated_at。

        会话的项目归属在创建时固定，不允许后续修改。
        """
        await self.initialize()
        assert self._store is not None
        namespace = (*SESSION_NAMESPACE_PREFIX, user_id)
        item = await self._store.aget(namespace, thread_id)
        if item is None:
            return None
        value = dict(item.value)
        if title is not None:
            value["title"] = title
        if pinned is not None:
            value["pinned"] = bool(pinned)
        if archived is not None:
            value["archived"] = bool(archived)
            value["archived_at"] = (
                datetime.now(timezone.utc).isoformat() if archived else None
            )
        await self._store.aput(namespace, thread_id, value, index=False)
        return value

    async def archive_stale_sessions(self, user_id: str, days: int) -> int:
        """把超过 ``days`` 天没有新记录的会话自动归档，返回本次归档数量。

        置顶会话视为用户明确保留，不参与自动归档；``days <= 0`` 表示关闭。
        """
        if days <= 0:
            return 0
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        archived_count = 0
        for session in await self.list_sessions(user_id, archived=False):
            if session.get("pinned"):
                continue
            try:
                updated_at = datetime.fromisoformat(str(session.get("updated_at", "")))
            except ValueError:
                continue
            # 兼容历史上未带时区的 ISO 字符串。
            if updated_at.tzinfo is None:
                updated_at = updated_at.replace(tzinfo=timezone.utc)
            if updated_at >= cutoff:
                continue
            await self.update_session(user_id, session["thread_id"], archived=True)
            archived_count += 1
        return archived_count

    async def purge_archived_sessions(self, user_id: str, days: int) -> int:
        """清除归档超过 ``days`` 天的会话，返回本次删除数量。

        与自动归档共用同一保留天数：归档后 ``days`` 天内可恢复，逾期连同
        checkpoint、轨迹、用量与反馈一起删除；``days <= 0`` 表示关闭。
        """
        if days <= 0:
            return 0
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        purged = 0
        for session in await self.list_sessions(user_id, archived=True):
            raw = session.get("archived_at")
            if not raw:
                continue
            try:
                archived_at = datetime.fromisoformat(str(raw))
            except ValueError:
                continue
            # 兼容历史上未带时区的 ISO 字符串。
            if archived_at.tzinfo is None:
                archived_at = archived_at.replace(tzinfo=timezone.utc)
            if archived_at > cutoff:
                continue
            try:
                await self.delete_session(user_id, session["thread_id"])
                purged += 1
            except HTTPException:
                continue
            except Exception:
                logger.warning(
                    "自动清除归档会话失败：%s", session.get("thread_id"), exc_info=True
                )
        return purged

    async def get_session(
        self, user_id: str, thread_id: str,
    ) -> dict[str, Any] | None:
        """读取当前用户的一条会话索引，用于常量时间的会话所有权校验。"""
        await self.initialize()
        assert self._store is not None
        item = await self._store.aget((*SESSION_NAMESPACE_PREFIX, user_id), thread_id)
        return dict(item.value) if item is not None else None

    async def get_sandbox_backend(self, user_id: str) -> Any:
        """返回该用户当前可用的沙箱后端，供文件抽屉读取沙箱文件。"""
        await self.initialize()
        if self._sandbox_manager is None:
            raise HTTPException(status_code=503, detail="沙箱管理器未初始化")
        return await self._sandbox_manager.get_backend(user_id)

    async def resolve_project(self, user_id: str, thread_id: str) -> Any:
        """解析会话模式：无项目为自由会话，项目不存在时同样按自由会话运行。"""
        from agent import project_store

        await self.initialize()
        item = await self.get_session(user_id, thread_id)
        project_id = str((item or {}).get("project_id") or "").strip() or None
        return await asyncio.to_thread(project_store.resolve_project, user_id, project_id)

    async def list_artifacts(
        self, user_id: str, project_id: str, limit: int = 200,
    ) -> list[dict[str, Any]]:
        """读取项目产物发布记录，按时间倒序返回。"""
        await self.initialize()
        assert self._store is not None
        items = await self._store.asearch(
            ("artifacts", user_id, project_id),
            limit=max(1, min(limit, 1000)),
        )
        records = [dict(item.value) for item in items]
        records.sort(key=lambda item: str(item.get("created_at") or ""), reverse=True)
        return records

    async def get_thread_messages(self, thread_id: str) -> list[Any]:
        """恢复指定线程的 LangGraph 消息状态。"""
        await self.initialize()
        assert self._history_reader is not None
        return await self._history_reader.get_messages(thread_id)

    async def get_thread_state(self, thread_id: str) -> Any:
        """恢复包含待处理节点和中断的会话快照。"""
        await self.initialize()
        assert self._history_reader is not None
        return await self._history_reader.get_state(thread_id)

    async def reset_thread_checkpoint(self, thread_id: str) -> None:
        """物理删除一个会话的全部 checkpoint 正文，保留会话索引与用量。"""
        await self.initialize()
        assert self._checkpointer is not None
        await self._checkpointer.adelete_thread(thread_id)

    async def append_thread_messages(
        self,
        *,
        user_id: str,
        username: str,
        thread_id: str,
        user_content: str,
        assistant_content: str,
    ) -> bool:
        """把一轮任务流对话写入 checkpoint，保证刷新后历史可回看。

        任务流在 Agent 图之外执行，不会自动产生 checkpoint 消息；这里用
        ``aupdate_state`` 追加一条用户消息与最终回答。若会话处于暂停（HITL
        中断或待执行节点），跳过写入，避免破坏后续恢复调度。
        """
        from langchain_core.messages import AIMessage, HumanMessage

        from agent.time_context import MESSAGE_TIME_KEY, now_iso

        try:
            await self.initialize()
            state = await self.get_thread_state(thread_id)
            if state.next or state.interrupts:
                logger.info("会话 %s 处于暂停状态，跳过任务流消息写入", thread_id)
                return False
            session = await self.get_session(user_id, thread_id)
            agent = await self.get_agent_for_user(
                user_id=user_id,
                username=username,
                thread_id=thread_id,
                agent_id=str((session or {}).get("agent_id") or "default"),
                group_id=str((session or {}).get("group_id") or ""),
            )
            config = self.create_config(
                thread_id=thread_id,
                user_id=user_id,
                username=username,
            )
            values = {
                "messages": [
                    HumanMessage(
                        id=f"tf-user-{uuid.uuid4().hex}",
                        content=user_content,
                        additional_kwargs={MESSAGE_TIME_KEY: now_iso()},
                    ),
                    AIMessage(
                        id=f"tf-ai-{uuid.uuid4().hex}",
                        content=assistant_content,
                        additional_kwargs={
                            "source": "main",
                            MESSAGE_TIME_KEY: now_iso(),
                        },
                    ),
                ]
            }
            try:
                await agent.aupdate_state(config, values)
            except Exception as exc:
                # 极少数情况下（首次对话 + 多节点图）LangGraph 无法推断写入节点；
                # 显式指定一个真实节点，避免退化成「待执行输入」而不进状态。
                if "as_node" not in str(exc):
                    raise
                as_node = _pick_state_node(agent)
                if as_node is None:
                    raise
                await agent.aupdate_state(config, values, as_node=as_node)
            return True
        except Exception:
            logger.exception("任务流对话写入 checkpoint 失败：thread=%s", thread_id)
            return False

    async def list_trajectory(
        self, user_id: str, thread_id: str,
    ) -> list[dict[str, Any]]:
        """读取某个会话的轨迹事件，供 /trajectory 接口聚合。"""
        await self.initialize()
        assert self._store is not None
        return await list_trajectory_events(
            self._store,
            user_id=user_id,
            thread_id=thread_id,
        )

    async def get_thread_usage(self, user_id: str, thread_id: str) -> dict[str, Any]:
        """读取会话 Token 统计：逐轮明细 + 累计值（由 TokenUsageMiddleware 写入）。

        上下文窗口按该会话当前 Agent 的有效模型配置解析，而不是全局窗口：
        同一会话切换 Agent 后，用量接口与圆环必须立即跟随新 Agent。
        """
        await self.initialize()
        assert self._store is not None
        window = await self.session_context_limit(user_id, thread_id)
        return await read_usage(
            self._store,
            user_id=user_id,
            thread_id=thread_id,
            context_window=window,
        )

    async def session_context_limit(self, user_id: str, thread_id: str) -> int:
        """会话当前生效的上下文窗口（Agent → 组 → 用户默认）。"""
        session = await self.get_session(user_id, thread_id) or {}
        agent_id = str(session.get("agent_id") or "default")
        group_id = str(session.get("group_id") or "")
        if not agent_config.AGENT_TEAM_ENABLED:
            group_id = ""
        return await self.effective_context_limit(user_id, agent_id, group_id)

    async def effective_model(
        self,
        user_id: str,
        agent_id: str = "default",
        group_id: str = "",
    ) -> dict[str, Any]:
        """解析 Agent 本轮生效的模型配置，供压缩等图外能力复用。"""
        await self.initialize()
        assert self._store is not None
        from agent.agent_team.factory import AgentContextFactory
        from agent.user_data import model_settings

        context = await AgentContextFactory(self._store, user_id).build(
            str(agent_id or "default"), str(group_id or "") or None
        )
        return context.resolve_model(model_settings(user_id))

    async def effective_context_limit(
        self,
        user_id: str,
        agent_id: str = "default",
        group_id: str = "",
    ) -> int:
        """有效的上下文窗口；解析失败时回退用户默认窗口。"""
        from agent.config import context_limit_for

        try:
            model = await self.effective_model(user_id, agent_id, group_id)
            limit = int(model.get("context_limit") or 0)
        except Exception:
            logger.warning("解析 Agent 模型窗口失败，回退用户默认窗口", exc_info=True)
            limit = 0
        return limit or int(context_limit_for(user_id))

    async def set_thread_context_used(
        self, user_id: str, thread_id: str, used_tokens: int
    ) -> None:
        """人工压缩后同步会话的当前上下文占用。"""
        await self.initialize()
        assert self._store is not None
        await set_context_used(
            self._store,
            user_id=user_id,
            thread_id=thread_id,
            used_tokens=used_tokens,
        )

    async def get_store(self) -> Any:
        """返回已初始化的 Store，供反馈等附属数据直接读写。"""
        await self.initialize()
        assert self._store is not None
        return self._store

    async def get_thread_feedback(
        self, user_id: str, thread_id: str
    ) -> dict[str, str]:
        """读取会话内每条助手消息的最新反馈，供历史回显。"""
        await self.initialize()
        assert self._store is not None
        return await feedback_map_for_thread(
            self._store,
            user_id=user_id,
            thread_id=thread_id,
        )

    async def bind_async_task(
        self,
        task_id: str,
        *,
        user_id: str,
        username: str,
        thread_id: str,
        agent_name: str = "",
    ) -> None:
        """持久化远程任务与主会话的归属关系，并建线程索引供任务栏查询。"""
        await self.initialize()
        assert self._store is not None
        value = {
            "task_id": task_id,
            "user_id": user_id,
            "username": username,
            "thread_id": thread_id,
            "agent_name": agent_name,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "delivered": False,
        }
        await self._store.aput(
            ASYNC_TASK_NAMESPACE_PREFIX,
            task_id,
            value,
            index=False,
        )
        await self._store.aput(
            (*ASYNC_TASK_THREAD_NAMESPACE_PREFIX, user_id, thread_id),
            task_id,
            value,
            index=False,
        )

    async def get_async_task_binding(
        self, task_id: str,
    ) -> AsyncTaskBinding | None:
        """读取远程任务绑定；旧任务未登记时返回空值。"""
        await self.initialize()
        assert self._store is not None
        item = await self._store.aget(ASYNC_TASK_NAMESPACE_PREFIX, task_id)
        if item is None:
            return None
        value = item.value
        return AsyncTaskBinding(
            task_id=task_id,
            user_id=str(value["user_id"]),
            username=str(value["username"]),
            thread_id=str(value["thread_id"]),
        )

    async def list_async_task_bindings(
        self, user_id: str, thread_id: str, limit: int = 20
    ) -> list[dict[str, Any]]:
        """列出会话内的远程异步任务绑定，按创建时间倒序。"""
        await self.initialize()
        assert self._store is not None
        namespace = (*ASYNC_TASK_THREAD_NAMESPACE_PREFIX, user_id, thread_id)
        size = max(1, min(int(limit), 50))
        backfill_key = f"{user_id}:{thread_id}"
        if backfill_key not in self._async_task_backfilled:
            # 兼容早期只写扁平命名空间的绑定：每个线程只在首次查询时扫描一次。
            flat = await self._store.asearch(ASYNC_TASK_NAMESPACE_PREFIX, limit=500)
            for item in flat:
                value = item.value
                if (
                    str(value.get("user_id")) != user_id
                    or str(value.get("thread_id")) != thread_id
                ):
                    continue
                # 线程索引可能已有更完整的投递状态，旧扁平数据不能覆盖它。
                if await self._store.aget(namespace, item.key) is not None:
                    continue
                await self._store.aput(namespace, item.key, value, index=False)
            self._async_task_backfilled.add(backfill_key)
        items = await self._store.asearch(namespace, limit=max(size, 100))
        rows = [dict(item.value) for item in items]
        rows.sort(key=lambda row: str(row.get("created_at") or ""), reverse=True)
        return rows[:size]

    async def mark_async_task_delivered(
        self,
        task_id: str,
        *,
        user_id: str,
        thread_id: str,
        status: str,
    ) -> None:
        """记录终态结果已投递，避免任务栏轮询重复读取远端线程。"""
        await self.initialize()
        assert self._store is not None
        namespace = (*ASYNC_TASK_THREAD_NAMESPACE_PREFIX, user_id, thread_id)
        item = await self._store.aget(namespace, task_id)
        if item is None:
            return
        value = dict(item.value)
        value.update({"delivered": True, "status": status})
        await self._store.aput(namespace, task_id, value, index=False)

    async def publish_async_task_result(
        self,
        task_id: str,
        *,
        content: str,
    ) -> bool:
        """将终态异步任务结果作为主 Agent 消息幂等写入主会话。"""
        binding = await self.get_async_task_binding(task_id)
        if binding is None:
            return False

        async with self.thread_operation(binding.thread_id, defer=True) as acquired:
            if not acquired or await self.get_session(
                binding.user_id, binding.thread_id,
            ) is None:
                return False
            return await self._publish_bound_result(binding, content=content)

    async def _publish_bound_result(
        self,
        binding: AsyncTaskBinding,
        *,
        content: str,
    ) -> bool:
        """在持有会话 guard 后检查幂等性和暂停状态，再写入结果。"""
        task_id = binding.task_id
        message_id = f"{ASYNC_TASK_MESSAGE_PREFIX}{task_id}"
        # 必须经已编译图读取 DeltaChannel 状态，不能直接读取原始 checkpoint。
        state = await self.get_thread_state(binding.thread_id)
        messages = state.values.get("messages", [])
        message_ids = (
            message.get("id", "") if isinstance(message, dict) else getattr(message, "id", "")
            for message in messages
        )
        if message_id in message_ids:
            return True
        # aupdate_state 会改变 checkpoint 的后续调度，不能覆盖暂停中的工具执行。
        if state.next or state.interrupts:
            return False

        session = await self.get_session(binding.user_id, binding.thread_id)
        agent = await self.get_agent_for_user(
            user_id=binding.user_id,
            username=binding.username,
            thread_id=binding.thread_id,
            agent_id=str((session or {}).get("agent_id") or "default"),
            group_id=str((session or {}).get("group_id") or ""),
        )
        # 使用固定消息 ID 配合 messages reducer，避免多次轮询或重试产生重复消息。
        await agent.aupdate_state(
            self.create_config(
                thread_id=binding.thread_id,
                user_id=binding.user_id,
                username=binding.username,
            ),
            {
                "messages": [
                    AIMessage(
                        id=message_id,
                        content=content,
                        additional_kwargs={
                            "source": "main",
                            "async_task_id": task_id,
                        },
                    )
                ]
            },
        )
        await self.save_session(binding.user_id, binding.thread_id, "新会话")
        return True

    async def publish_scheduler_result(
        self,
        run_id: str,
        *,
        user_id: str,
        thread_id: str,
        content: str,
        timeout_sec: float = 600.0,
    ) -> bool:
        """把后台调度的终态幂等写入会话。

        会话正在处理时不是失败，而是等待本轮结束后重试；暂停中的图不写入，
        避免 aupdate_state 改写 checkpoint 的后续调度。
        """
        if not thread_id:
            return False
        message_id = f"{SCHEDULER_MESSAGE_PREFIX}{run_id}"
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(1.0, timeout_sec)
        while True:
            async with self.thread_operation(thread_id, defer=True) as acquired:
                if acquired:
                    if await self.get_session(user_id, thread_id) is None:
                        return False
                    published = await self._publish_scheduler_message(
                        message_id,
                        run_id=run_id,
                        user_id=user_id,
                        thread_id=thread_id,
                        content=content,
                    )
                    if published is not None:
                        return published
            if loop.time() >= deadline:
                return False
            await asyncio.sleep(2)

    async def _publish_scheduler_message(
        self,
        message_id: str,
        *,
        run_id: str,
        user_id: str,
        thread_id: str,
        content: str,
    ) -> bool | None:
        """返回 True/False 表示最终结果，None 表示图暂停中、稍后重试。"""
        state = await self.get_thread_state(thread_id)
        messages = state.values.get("messages", [])
        for message in messages:
            current = (
                message.get("id", "")
                if isinstance(message, dict)
                else getattr(message, "id", "")
            )
            if current == message_id:
                return True
        if state.next or state.interrupts:
            return None

        session = await self.get_session(user_id, thread_id)
        agent = await self.get_agent_for_user(
            user_id=user_id,
            username=user_id,
            thread_id=thread_id,
            agent_id=str((session or {}).get("agent_id") or "default"),
            group_id=str((session or {}).get("group_id") or ""),
        )
        await agent.aupdate_state(
            self.create_config(
                thread_id=thread_id,
                user_id=user_id,
                username=user_id,
            ),
            {
                "messages": [
                    AIMessage(
                        id=message_id,
                        content=content,
                        additional_kwargs={
                            # 历史接口只回放 source=main 的助手消息；
                            # 调度结果必须作为主 Agent 交付出现在会话里。
                            "source": "main",
                            "scheduler_run_id": run_id,
                        },
                    )
                ]
            },
        )
        await self.save_session(user_id, thread_id, "新会话")
        return True

    async def delete_session(self, user_id: str, thread_id: str) -> bool:
        """删除用户会话的 checkpoint 数据和会话索引。"""
        async with self.thread_operation(thread_id):
            # 永久删除需要能清理已归档会话。
            await self.require_session(user_id, thread_id, allow_archived=True)
            return await self._delete_session(user_id, thread_id)

    async def _delete_session(self, user_id: str, thread_id: str) -> bool:
        """在持有会话 guard 时删除正文与索引，阻止延迟结果重建已删除会话。"""
        await self.initialize()
        assert self._store is not None
        assert self._checkpointer is not None
        # 先删除正文 checkpoint，再删除索引，避免侧边栏指向不存在的会话。
        await self._checkpointer.adelete_thread(thread_id)
        await self._store.adelete((*SESSION_NAMESPACE_PREFIX, user_id), thread_id)
        # 轨迹与 checkpoint 同生命周期，会话删除后不再保留过程记录。
        await delete_trajectory(self._store, user_id=user_id, thread_id=thread_id)
        await delete_usage(self._store, user_id=user_id, thread_id=thread_id)
        await delete_feedback_thread(
            self._store, user_id=user_id, thread_id=thread_id
        )
        await delete_thread_artifacts(
            self._store, user_id=user_id, thread_id=thread_id
        )
        group = self._user_groups.get(user_id)
        if group is not None:
            group.thread_ids.discard(thread_id)
        return True


agent_loader = AgentLoader()
