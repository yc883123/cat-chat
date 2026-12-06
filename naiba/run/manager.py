"""Run 执行引擎（原 async_tasks.py，阶段 2 第三步整体搬迁）。

ConversationRunManager：每会话一轮 Run 的调度器与注册表——提交/快照固化（session.py）、
事件流基建（stream.py）、取消/看门狗/插话/工具确认路由与 executor 隔离；
主循环（submit_chat/_run_chat/submit_plan/_run_plan）由 chat.py 的 ConversationRunMixin 提供。
"""

from __future__ import annotations

from naiba.core.contracts import AppContext, RunConfirmationSnapshot

import logging
import re
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from naiba.events import EventBus, status_sync_for
from naiba.run.stream import _RunEventSink
from naiba.run.session import (
    all_tool_names,
    attachments_have_images,
    bake_session_tool_ids,
    enable_conversation_tools,
    generation_options,
    resolve_allowed_tools,
    routing_message,
)

from naiba.run.chat import ConversationRunMixin
from naiba.core.contracts import TERMINAL_RUN_EVENT_TYPES as _TERMINAL_RUN_EVENT_TYPES
from naiba.core.exceptions import ActiveRunError
from naiba.storage.store import (
    ACTIVE_TASK_STATUSES,
    PRIMARY_RUN_KINDS as _PRIMARY_RUN_KINDS,
    TERMINAL_TASK_STATUSES,
)


logger = logging.getLogger("naiba.run.manager")


# 「这条会话在不在回答」只由这些 kind 的**顶层** Run 决定（见 store.create_chat_run）。
# 后台子 Job（子代理 / 视觉 / 批处理）的 kind 不在其中，parent_job_id 也非空。
# 词表定义在 storage（任务面板的 jobs_only 过滤要用同一份），此处只做集合化。
PRIMARY_RUN_KINDS = frozenset(_PRIMARY_RUN_KINDS)


class ConversationRunManager(ConversationRunMixin):
    # 与存储层共用同一份状态定义（见 store.ACTIVE_TASK_STATUSES 注释）：
    # jobs.cancel() 会把子任务置为 stopping，取消判定必须认它，否则一个正在
    # 收尾的子任务会被当成「已结束」。TERMINAL 一并补上 interrupted（重启清理
    # 产生），让 wait_for_events 对中断过的 run 立即返回而不是空等 15 秒。
    ACTIVE = set(ACTIVE_TASK_STATUSES)
    TERMINAL = set(TERMINAL_TASK_STATUSES)
    # 终态**事件**（done/cancelled/error，与终态**状态**是两回事）：HTTP 流据此判断
    # "终态事件是否已送达"，见 naiba/http.py::_stream_run。
    TERMINAL_EVENT_TYPES = frozenset(_TERMINAL_RUN_EVENT_TYPES)

    def __init__(self, app: AppContext):
        self.app = app
        self.bus = getattr(app, "event_bus", None) or EventBus(app)
        self._lock = threading.RLock()
        self._submit_lock = threading.RLock()
        # 每会话一把提交锁：不同会话（例如两个协作成员）可以同时提交 Run，
        # 同一会话仍然串行。_submit_lock 保留给没有会话归属的路径。
        self._submit_locks: dict[str, threading.RLock] = {}
        self._submit_locks_guard = threading.Lock()
        self._events: dict[str, threading.Event] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._executors: dict[str, Any] = {}
        self._sinks: dict[str, _RunEventSink] = {}
        self._sinks_lock = threading.Lock()
        # 已经落过 first_turn 的 run：`_persist_first_turn_context` 在终态前与 finally 兜底
        # 各调一次，第二次是同载荷重复落盘（同一份首轮上下文再序列化再写两处）。
        self._first_turn_done: set[str] = set()
        self._first_turn_lock = threading.Lock()
        self._subagent_validators: dict[str, Any] = {}

    def register_subagent_executor(self, job_id: str, executor: Any, cancel: Any, validate: Any) -> bool:
        """Register a live Job executor only after its persisted owner is checked."""
        if not callable(validate) or not validate():
            return False
        with self._lock:
            if job_id in self._executors:
                return False
            self._executors[job_id] = executor
            self._events[job_id] = cancel
            self._subagent_validators[job_id] = validate
        return True

    def unregister_subagent_executor(self, job_id: str, executor: Any) -> None:
        with self._lock:
            if self._executors.get(job_id) is executor and job_id in self._subagent_validators:
                self._executors.pop(job_id, None)
                self._events.pop(job_id, None)
                self._subagent_validators.pop(job_id, None)

    def subagent_confirmation_snapshot(self, job_id: str) -> list[RunConfirmationSnapshot]:
        with self._lock:
            if job_id not in self._subagent_validators:
                return []
        return self.confirmation_snapshot(job_id)

    @staticmethod
    def _confirmation_parameters(arguments: Any) -> dict[str, str]:
        """Only necessary path/command fields cross the confirmation boundary."""
        if not isinstance(arguments, dict):
            return {}
        from naiba.core.redaction import redact_execution_text
        result = {}
        for key in ("path", "directory", "destination", "command"):
            value = arguments.get(key)
            if not isinstance(value, str):
                continue
            value = redact_execution_text(value)
            result[key] = value[:800] + ("…（已截断）" if len(value) > 800 else "")
        return result

    def conversation_submit_lock(self, conversation_id: str) -> threading.RLock:
        """The submission gate for one conversation.

        Chat runs, plan runs, final-response persistence and compaction markers of
        the *same* conversation must stay serial, but unrelated conversations have
        no reason to wait for each other: a crew needs two members' Runs in flight
        at once. An empty id — or a half-assembled test double without the lock
        registry — falls back to the process-wide lock.
        """
        key = str(conversation_id or "").strip()
        guard = getattr(self, "_submit_locks_guard", None)
        locks = getattr(self, "_submit_locks", None)
        if not key or guard is None or locks is None:
            return self._submit_lock
        with guard:
            return locks.setdefault(key, threading.RLock())

    @contextmanager
    def supervised_submission_guard(self, conversation_id: str):
        """Serialize human input and automatic dispatch through the same gate.

        The per-conversation submission RLock is intentionally reused: final
        response persistence already uses it, and nested internal submit_chat is
        safe. No supervision coordinator lock may be acquired by the human hook.
        """
        if not str(conversation_id or "").strip():
            raise ValueError("conversation_id 不能为空")
        with self.conversation_submit_lock(conversation_id):
            yield

    def _supervised_human_input(self, conversation_id: str) -> None:
        """Persist takeover before recording any new human instruction."""
        domain = getattr(self.app, "super_agent_domain", None)
        runtime = getattr(domain, "runtime", None)
        supervised = getattr(runtime, "supervised", None)
        hook = getattr(supervised, "human_input", None)
        if callable(hook):
            # Fail closed if persistence fails: no new instruction can race a
            # stale automatic decision after a swallowed database error.
            hook(conversation_id)

    def _job_wait_human_input(self, conversation_id: str) -> None:
        """人工输入撤销旧的后台等待（普通等待与监督续办互不覆盖）。

        与监督钩子同一时点：在记录新指令之前撤销。撤销失败保留等待（协调器派发时
        还会在事务内比对人工代次），不会因为这里抛错挡住用户发言。
        """
        coordinator = getattr(self.app, "job_waits", None)
        hook = getattr(coordinator, "human_input", None)
        if not callable(hook):
            return
        try:
            hook(conversation_id)
        except Exception:  # noqa: BLE001 - 撤销等待不得阻断用户消息提交
            logger.exception("撤销后台等待失败：conv=%s", conversation_id)

    def _resolve_allowed_tools(
        self,
        mode: str,
        agent: dict[str, Any],
        web_search_enabled: bool,
        model_key: str = "",
        enabled_tool_ids: list[str] | None = None,
        conv_kind: str = "main",
    ) -> list[str]:
        """Freeze one run's tools（实现见 naiba/run/session.py）。"""
        return resolve_allowed_tools(self.app, mode, agent, web_search_enabled, model_key, enabled_tool_ids, conv_kind)

    def _all_tool_names(self) -> list[str]:
        """全部可用工具 id（实现见 naiba/run/session.py）。"""
        return all_tool_names(self.app)

    def _bake_session_tool_ids(
        self, conversation: dict[str, Any], agent: dict[str, Any]
    ) -> list[str]:
        """固化会话启用工具集（实现见 naiba/run/session.py）。"""
        return bake_session_tool_ids(self.app, conversation, agent)

    def enable_conversation_tools(
        self, conversation_id: str, tool_ids: list[str]
    ) -> dict[str, Any]:
        """追加/保底注入工具（实现见 naiba/run/session.py）。"""
        return enable_conversation_tools(self.app, conversation_id, tool_ids)

    def _condition(self, run_id: str) -> threading.Condition:
        """唤醒条件（实现见 naiba/events.py EventBus.ensure：run/job 共用条件池）。"""
        return self.bus.ensure(run_id)

    @staticmethod
    def _generation_options(config: Any, model_key: str = "") -> dict[str, Any]:
        """Read provider-scoped options（实现见 naiba/run/session.py）。"""
        return generation_options(config, model_key)

    @staticmethod
    def _attachments_have_images(attachments: list[Any]) -> bool:
        """附件是否含图片（实现见 naiba/run/session.py）。"""
        return attachments_have_images(attachments)

    @staticmethod
    def _routing_message(message: str, history: list[dict[str, Any]]) -> str:
        """短跟进消息的保留路由上下文（实现见 naiba/run/session.py）。"""
        return routing_message(message, history)

    @staticmethod
    def _active_error(exc: RuntimeError) -> ActiveRunError | None:
        text = str(exc)
        if text.startswith("ACTIVE_RUN:"):
            return ActiveRunError(text.split(":", 1)[1])
        return None

    def submit(self, body: dict[str, Any]) -> dict[str, Any]:
        return self.submit_chat(body)

    def _start(self, run: dict[str, Any], target: Any) -> None:
        run_id = str(run["id"])
        cancel_event = threading.Event()
        self.executor_for_run(run_id)
        with self._lock:
            self._events[run_id] = cancel_event
            self._condition(run_id)
        snapshot = self.app.storage.get_run_snapshot(run_id) or {}
        self.emit(run_id, {
            "type": "run_started",
            "run_id": run_id,
        })
        thread = threading.Thread(
            target=target,
            args=(run_id, cancel_event),
            name=f"naiba-run-{run_id[:8]}",
            daemon=True,
        )
        with self._lock:
            self._threads[run_id] = thread
        thread.start()

    def emit(self, run_id: str, payload: dict[str, Any], db: Any = None) -> dict[str, Any]:
        """事件发射（实现见 naiba/events.py EventBus）：单点写入 + 唤醒，
        并按策略表同步 background_tasks.status/detail（终态由收尾路径显式维护）。

        ``db``：sink 持有的长连接（见 storage.open_event_connection），只透传给事件落库；
        状态同步的读/写仍走存储层默认连接（它们低频，不值得占这条连接）。"""
        event = self.bus.emit(run_id, payload, db=db)
        sync = status_sync_for(str(payload.get("type") or ""), payload)
        if sync is not None:
            status, detail = sync
            current = self.app.storage.get_background_task(run_id)
            if current and current.get("status") == "cancelling":
                status = None
            self.app.storage.update_background_task(run_id, status=status, detail=detail)
        return event

    def _finish(self, run_id: str) -> None:
        # 队列随 Run 一起收摊：任何终态（完成/失败/取消）之后都不再有消费点，残留插话
        # 一律冻结。这一步是「取回 / 删除」两个用户出口的前置条件——`delete_run_interjection`
        # 只肯删已冻结的 guided 行，不冻结的话用户排进去的字既发不出也删不掉。
        self.app.storage.stop_pending_interjections(run_id)
        condition = self._condition(run_id)
        with condition:
            condition.notify_all()  # 唤醒可能仍在等待的 http 流线程（随后读终态事件退出）
        with self._lock:
            self._events.pop(run_id, None)
            self._threads.pop(run_id, None)
            self._executors.pop(run_id, None)
        self.bus.drop(run_id)
        self._unregister_sink(run_id)

    def list(
        self,
        conversation_id: str = "",
        active_only: bool = False,
        limit: int = 50,
        exclude_kinds: tuple[str, ...] | None = None,
    ) -> list[dict[str, Any]]:
        return self.app.storage.list_background_tasks(
            conversation_id, active_only, limit=limit, exclude_kinds=exclude_kinds
        )

    def list_primary(self, conversation_id: str = "", active_only: bool = False) -> list[dict[str, Any]]:
        """只返回**顶层对话 Run**（后台子 Job 与分离式 Job 都不算）。

        子 Job 不占用会话的运行位，却会被 ``/api/runs`` 的前端消费者当成
        「会话正在回答」，把「分支 / 重新生成 / 新会话」三个救援入口全部挡住
        （2026-09-14 客户机实测：一个卡在 stopping 的子任务让用户只剩重启一条路）。
        与 ``storage.active_run`` 的顶层语义保持一致。

        detached Job（逐帧抽取等，显式 ``detached=1``）同样排除：它的设计目标就是与
        主聊天并行，跑到几十分钟也不该让这条会话显示「正在回答」。
        """
        return [
            item
            for item in self.list(conversation_id, active_only)
            if str(item.get("kind") or "") in PRIMARY_RUN_KINDS
            and not str(item.get("parent_job_id") or "")
            and not bool(item.get("detached"))
        ]

    def get(self, run_id: str) -> dict[str, Any] | None:
        return self.app.storage.get_background_task(run_id)

    def events_after(self, run_id: str, after: int = 0) -> list[dict[str, Any]]:
        return self.app.storage.list_run_events(run_id, after)

    def terminal_event_sequence(self, run_id: str) -> int:
        """该 run 已落库的终态事件 sequence（没有则 0）；HTTP 流关流判据用（见 http._stream_run）。"""
        return self.app.storage.terminal_event_sequence(run_id)

    def wait_for_events(self, run_id: str, after: int = 0, timeout: float = 15.0) -> list[dict[str, Any]]:
        """拉取 after 之后的事件；无则等条件唤醒（15s 超时兜底）。

        run 已不存在或处于终态时不再等待（终态后无新事件，直接返回）。
        等待段实现见 EventBus.wait_for_events。
        """
        events = self.app.storage.list_run_events(run_id, after)
        if events:
            return events
        run = self.get(run_id)
        if not run or run.get("status") in self.TERMINAL:
            return []
        return self.bus.wait_for_events(run_id, after, timeout)

    def cancel(self, run_id: str, *, goal_control: bool = False) -> dict[str, Any] | None:
        run = None
        if not goal_control:
            run = self.get(run_id)
            goals = getattr(self.app, "goals", None)
            if run and goals is not None and goals.pause_run(run_id, str(run.get("conversation_id") or "")):
                return self.get(run_id)
        with self.conversation_submit_lock(str((run or {}).get("conversation_id") or "")):
            run = self.get(run_id)
            if not run:
                return None
            is_active = run.get("status") in self.ACTIVE
            children = [
                job for job in self.app.storage.list_background_tasks("", active_only=True, limit=200)
                if str(job.get("parent_job_id") or "") == run_id
            ]
            with self._lock:
                event = self._events.get(run_id)
                in_flight = run_id in self._threads
            if not is_active and not in_flight and not children:
                return run
            if event:
                event.set()
            if is_active:
                updated = self.app.storage.update_background_task(
                    run_id,
                    status="cancelling",
                    cancel_requested=True,
                    detail={"message": "正在取消任务"},
                )
            else:
                # 父 Run 已是终态（后台任务的常态：回答早已发出、只剩子 Job 在跑）：
                # 它只是子任务的归属锚点，不是本次取消的对象。改写它会把这一轮回答
                # 从"已完成"篡改成"已取消"，历史记录就失真了。只级联停子任务。
                updated = run
            # 取消即冻结插话队列：标记 stopped（保留可见），**绝不自动发送**。
            # 放在这里而不是只靠循环里检查：run 线程可能正卡在模型流上，等它自己
            # 观察到取消信号时已晚，用户此刻点「引导」还会把指令补进一条将死的 run。
            # （`_finish` 还会再冻一次，两处幂等；这里更早、覆盖面更稳。）
            self.app.storage.stop_pending_interjections(run_id)
            conversation_id = str(run.get("conversation_id") or "")
            for child in children:
                child_id = str(child.get("id") or "")
                if str(child.get("kind") or "") in {"chat", "plan_execute"}:
                    self.cancel(child_id)
                else:
                    self.app.jobs.cancel(
                        child_id,
                        owner=conversation_id or None,
                        reason="父任务取消",
                    )
            # Completion may have won the lock immediately before cancellation and
            # created a follow-up.  Marking the terminal parent plus cascading its
            # now-active child closes that race as well.
            if is_active:
                self._schedule_forced_cancel(run_id)
            return updated

    def _schedule_forced_cancel(self, run_id: str) -> None:
        def watchdog() -> None:
            try:
                time.sleep(3.0)
                current = self.get(run_id)
                if current and current.get("status") == "cancelling":
                    # 兜底：即便 run 线程没能及时重建“已中止”消息（模型流卡住/空闲），
                    # 也在这里把已累积的内容持久化，避免中途输出丢失。
                    try:
                        conversation_id = str(current.get("conversation_id") or "")
                        skills = (current.get("detail") or {}).get("skills") or []
                        if conversation_id:
                            # 只落库：消息本体是前端收尾重载会话时的唯一来源，事件不带副本。
                            self._persist_aborted_message(run_id, conversation_id, skills)
                    except Exception:
                        # 重建失败不阻断取消收尾（用户至少能取消掉），但必须留痕。
                        logger.exception("强制取消兜底：重建已中止消息失败 run=%s", run_id)
                    self.app.storage.update_background_task(
                        run_id,
                        status="cancelled",
                        detail={"message": "任务已取消"},
                        finished=True,
                    )
                    # 与主对话取消路径同口径：事件不带完整 `aborted_message`（见 run/chat.py）。
                    # 这里的重建只为把已累积内容落库（上面那句 `_persist_aborted_message`），
                    # 前端收尾会重载会话拿到它。
                    self.emit(run_id, {"type": "cancelled", "message": "任务已取消"})
            except Exception:
                pass

        threading.Thread(target=watchdog, daemon=True).start()

    def _register_sink(self, run_id: str, sink: _RunEventSink) -> None:
        with self._sinks_lock:
            self._sinks[run_id] = sink

    def _unregister_sink(self, run_id: str) -> None:
        with self._sinks_lock:
            sink = self._sinks.pop(run_id, None)
        # 关事件长连接（sink 持有，见 stream.py）：不关会让 WAL 长挂，泄漏随 run 数累积。
        if sink is not None:
            sink.close()
        # 顺带回收本 run 的 first_turn 落盘标记（不清会随会话数无限增长）。
        marker = getattr(self, "_first_turn_done", None)
        if marker is not None:
            with getattr(self, "_first_turn_lock", None) or threading.Lock():
                marker.discard(run_id)

    def first_turn_already_persisted(self, run_id: str) -> bool:
        """本 run 的 first_turn 是否**已经成功落盘**。

        `_persist_first_turn_context` 在「终态前」与「finally 兜底」各被调一次，第二次是
        **同载荷重复落盘**（把同一份首轮上下文再序列化一次并写 run 快照 + 会话列两处）。
        标记只在**写盘成功之后**才置上，所以第一次失败时兜底路径仍会接手重试。

        用 getattr 兜底：`__new__` 构造的实例（只跑某个方法、不走 `__init__` 的测试与
        工具）没有这两个字段，缺了不该让首轮上下文直接落不了盘。
        """
        marker = getattr(self, "_first_turn_done", None)
        if marker is None:
            return False
        with getattr(self, "_first_turn_lock", None) or threading.Lock():
            return run_id in marker

    def mark_first_turn_persisted(self, run_id: str) -> None:
        """记录本 run 的 first_turn 已成功落盘（成功后才调用）。"""
        marker = getattr(self, "_first_turn_done", None)
        if marker is None:
            marker = set()
            self._first_turn_done = marker
        if getattr(self, "_first_turn_lock", None) is None:
            self._first_turn_lock = threading.Lock()
        with self._first_turn_lock:
            marker.add(run_id)

    def _flush_sink(self, run_id: str) -> None:
        """Flush any pending delta buffered in this run's sink (thread-safe)."""
        with self._sinks_lock:
            sink = self._sinks.get(run_id)
        if sink is not None:
            try:
                sink.flush()
            except Exception:
                pass

    def cancel_plan(self, plan_id: str) -> dict[str, Any] | None:
        run = next(
            (item for item in self.list(active_only=True) if str(item.get("plan_id") or "") == plan_id),
            None,
        )
        return self.cancel(str(run["id"])) if run else None

    def confirmation_snapshot(self, run_id: str) -> list[RunConfirmationSnapshot]:
        """Read only this live Run's isolated executor, under its confirmation lock.

        Neither persisted events nor run.detail can establish ownership: parallel
        tools may have multiple confirmations and a restarted run has no authority.
        Arguments, workspace paths and free-form reasons never leave this boundary.
        """
        with self._lock:
            executor = self._executors.get(run_id)
            cancelled = self._events.get(run_id)
            validator = self._subagent_validators.get(run_id)
        lock = getattr(executor, "_confirmation_lock", None)
        if executor is None or lock is None or (cancelled and cancelled.is_set()):
            return []
        # Do not hold the manager lock while waiting on a tool's policy recheck.
        # Rechecks may call back into the manager; the reverse order can deadlock.
        with lock:
            with self._lock:
                if self._executors.get(run_id) is not executor or (cancelled and cancelled.is_set()):
                    return []
            run = self.get(run_id)
            if not run or run.get("status") not in {"queued", "running", "waiting"}:
                return []
            if validator is not None and not validator():
                return []
            conversation_id = str(run.get("conversation_id") or "")
            if not conversation_id:
                return []
            result: list[RunConfirmationSnapshot] = []
            for confirm_id, pending in executor.pending_confirmation.items():
                if not isinstance(pending, dict):
                    continue
                context = pending.get("run_context") or {}
                if not isinstance(context, dict):
                    continue
                if any(context.get(key) and str(context[key]) != value for key, value in (
                    ("run_id", run_id), ("conversation_id", conversation_id),
                )):
                    continue
                tool = str(pending.get("tool") or "")
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.:-]{0,159}", tool):
                    continue
                processing = bool(pending.get("processing"))
                item = {
                    "confirm_id": str(confirm_id), "run_id": run_id,
                    "conversation_id": conversation_id, "tool": tool,
                    "reason": "已确认，工具正在执行" if processing else "此工具操作需要你确认",
                    "status": "processing" if processing else "pending",
                }
                if validator is not None:
                    item.update({"executor_kind": "subagent", "parameters": self._confirmation_parameters(pending.get("arguments")),
                                 "action_source": "fenced" if pending.get("fenced_scope") else "native"})
                result.append(item)
            return result

    def owns_confirmation(self, run_id: str, confirm_id: str) -> bool:
        return any(item["confirm_id"] == confirm_id for item in self.confirmation_snapshot(run_id))

    def executor_for_run(self, run_id: str, snapshot: dict[str, Any] | None = None) -> Any:
        """Return the isolated executor owned by one Run, creating it if needed."""
        with self._lock:
            existing = self._executors.get(run_id)
            if existing is not None:
                return existing
        frozen = snapshot if snapshot is not None else (self.app.storage.get_run_snapshot(run_id) or {})
        mode = str(frozen.get("permission_mode") or "confirm")
        base = self.app.executor
        executor = (
            base.clone_for_permission(mode)
            if callable(getattr(base, "clone_for_permission", None))
            else base
        )
        workspace = str(frozen.get("workspace_dir") or "").strip()
        if not workspace:
            # 快照缺失（老数据/异常）时按"该会话自己的工作区"回退，绝不落回启动期默认工作区
            # ——否则会话在工作区 A、引擎却按启动工作区 B 判定与执行（界内路径被判越界）。
            conversation_id = str(frozen.get("conversation_id") or "").strip()
            if not conversation_id:
                run = self.app.storage.get_background_task(run_id) or {}
                conversation_id = str(run.get("conversation_id") or "").strip()
            conversation = (
                self.app.storage.get_conversation(conversation_id, include_messages=False)
                if conversation_id
                else None
            )
            raw = str((conversation or {}).get("workspace_dir") or "").strip()
            try:
                workspace = str(self.app.config.resolve_workspace_dir(raw or None))
            except (OSError, ValueError):
                workspace = ""
        if workspace and hasattr(executor, "workspace"):
            executor.workspace = Path(workspace).resolve()
        # 诊断标签：权限判定日志据此区分"哪个 executor 判的"（run 级 / app 级）
        if hasattr(executor, "debug_label"):
            executor.debug_label = f"run:{run_id}"
        with self._lock:
            return self._executors.setdefault(run_id, executor)

    def confirm_tool(
        self, run_id: str, confirm_id: str, allow_run: bool | None = None
    ) -> tuple[bool, str] | None:
        if not self.owns_confirmation(run_id, confirm_id):
            return None
        with self._lock:
            executor = self._executors.get(run_id)
        if executor is None:
            return None
        return executor.confirm_execute(confirm_id, allow_run)

    def confirm_tool_async(
        self, run_id: str, confirm_id: str, allow_run: bool | None = None
    ) -> tuple[bool, str] | None:
        if not self.owns_confirmation(run_id, confirm_id):
            return None
        with self._lock:
            executor = self._executors.get(run_id)
        if executor is None:
            return None
        starter = getattr(executor, "confirm_execute_async", None)
        return starter(confirm_id, allow_run) if callable(starter) else executor.confirm_execute(confirm_id, allow_run)

    def reject_tool(self, run_id: str, confirm_id: str) -> tuple[bool, str] | None:
        if not self.owns_confirmation(run_id, confirm_id):
            return None
        with self._lock:
            executor = self._executors.get(run_id)
        if executor is None:
            return None
        return executor.reject_execute(confirm_id)

    # ---- 插话（interjection）：运行中的第二输入通道 ----
    # 时间窗与「选择」面板天然互斥：插话只在 run 运行中入队，选择面板只在 run 结束后
    # 收集答案。两条通道都**不做自动串联**——插话队列里的东西只有用户显式点「引导」
    # 才会进 agent 的下一步；run 结束时残留的插话只提示、不自动开新 run（否则一旦终态
    # 带选择题，刚弹出的选择面板会被自动 follow-up 锁死，用户的两种意图互相打架）。

    def interject(self, body: dict[str, Any]) -> dict[str, Any]:
        conversation_id = str(body.get("conversation_id") or "").strip()
        run_id = str(body.get("run_id") or "").strip()
        message = str(body.get("message") or "").strip()
        attachments = body.get("attachments") or []
        if not conversation_id or not run_id or not message:
            raise ValueError("conversation_id、run_id 和 message 不能为空")
        if not isinstance(attachments, list):
            raise ValueError("attachments 必须是数组")
        with self.supervised_submission_guard(conversation_id):
            saved = self.app.storage.add_run_interjection(
                conversation_id, run_id, message, attachments
            )
            self._supervised_human_input(conversation_id)
            self._job_wait_human_input(conversation_id)
        return {"message": saved, "run_id": run_id}

    def guide_interjection(self, body: dict[str, Any]) -> dict[str, Any]:
        conversation_id = str(body.get("conversation_id") or "").strip()
        run_id = str(body.get("run_id") or "").strip()
        message_id = str(body.get("message_id") or "").strip()
        if not conversation_id or not run_id or not message_id:
            raise ValueError("conversation_id、run_id 和 message_id 不能为空")
        with self.supervised_submission_guard(conversation_id):
            saved = self.app.storage.guide_run_interjection(conversation_id, run_id, message_id)
            self._supervised_human_input(conversation_id)
            self._job_wait_human_input(conversation_id)
        with self._lock:
            executor = self._executors.get(run_id)
        # 待确认的工具调用属于旧轨迹：先拒掉，agent 下一步才能看见新指令
        # （否则它会一直停在那张确认卡上等用户点，插话排在后面永远轮不到）。
        if executor is not None:
            pending = list(getattr(executor, "pending_confirmation", {}).keys())
            for confirm_id in pending:
                executor.reject_execute(confirm_id)
        self.emit(run_id, {
            "type": "user_guidance",
            "message_id": message_id,
            "message": str(saved.get("content") or ""),
        })
        return {"message": saved, "run_id": run_id}

    def edit_interjection(self, body: dict[str, Any]) -> dict[str, Any]:
        conversation_id = str(body.get("conversation_id") or "").strip()
        run_id = str(body.get("run_id") or "").strip()
        message_id = str(body.get("message_id") or "").strip()
        message = str(body.get("message") or "").strip()
        if not conversation_id or not run_id or not message_id or not message:
            raise ValueError("conversation_id、run_id、message_id 和 message 不能为空")
        with self.supervised_submission_guard(conversation_id):
            saved = self.app.storage.edit_run_interjection(conversation_id, run_id, message_id, message)
            self._supervised_human_input(conversation_id)
            self._job_wait_human_input(conversation_id)
        return {"message": saved, "run_id": run_id}

    def delete_interjection(self, body: dict[str, Any]) -> dict[str, Any]:
        """删除一条插话。

        **刻意不检查「Run 是否还活着」**：本版没有自动 follow-up，Run 一结束队列就冻结，
        残留的插话只能靠用户手动清理（面板上的「取回输入框」就是「写回输入框 + 调本接口」）。
        若在这里要求活动 Run，run 结束后用户既引导不了也删不掉，排进去的字就只能烂在面板里。
        真正的闸门在存储层：已消费的不给删，已引导且未冻结的也不给删（见 delete_run_interjection）。
        """
        conversation_id = str(body.get("conversation_id") or "").strip()
        run_id = str(body.get("run_id") or "").strip()
        message_id = str(body.get("message_id") or "").strip()
        if not conversation_id or not run_id or not message_id:
            raise ValueError("conversation_id、run_id 和 message_id 不能为空")
        deleted = self.app.storage.delete_run_interjection(conversation_id, run_id, message_id)
        if not deleted:
            raise LookupError("插话不存在、已被处理或正在被当前任务取用")
        return {"ok": True, "message_id": message_id}

    def shutdown(self, timeout: float = 10.0) -> None:
        with self._lock:
            events = list(self._events.values())
            threads = list(self._threads.values())
        for event in events:
            event.set()
        deadline = time.monotonic() + max(0.0, timeout)
        for thread in threads:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            thread.join(remaining)


# Compatibility for imports used by earlier builds and tests.
BackgroundTaskManager = ConversationRunManager
