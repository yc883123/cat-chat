"""Studio 任务持久化：data_dir/studio/tasks/<task_id>.json + <task_id>.events.jsonl。

- `*.json`：任务记录（状态/输入摘要/结果/用量/交接指针），同目录临时文件 + 原子替换
  （`core.fsutil`，替换撞上被占用的目标时短暂重试）。
- `*.events.jsonl`：逐行事件流（结构见 contracts.STUDIO_TASK_EVENT_TYPES），追加写。
  行末可能因断电半截——读取端逐行容错，坏行跳过不回滚。
- 任务文件不进 SQLite：Studio 生成的结果/事件不打消息库的任何主意。
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from naiba.core.contracts import (
    STUDIO_TERMINAL_TASK_EVENT_TYPES,
    STUDIO_TASK_EVENT_TYPES,
    STUDIO_TASK_STATUSES,
    STUDIO_THREAD_ID_KEY, STUDIO_PARENT_TASK_ID_KEY, STUDIO_TRACE_MESSAGES_KEY,
    STUDIO_SKILL_SNAPSHOT_KEY,
    STUDIO_OUTPUT_CONTRACT_VERSION_KEY, STUDIO_OUTPUT_CONTRACT_VERSION,
    STUDIO_RESULT_ARTIFACT_KEY, STUDIO_LOGICAL_GENERATION_ID_KEY, STUDIO_RESULT_ISSUE_KEY,
    STUDIO_RESUMED_FROM_KEY, STUDIO_RESUMED_INTO_KEY,
    STUDIO_AUTO_RETRY_KEY, STUDIO_RESULT_FAILURE_KEY, WORK_USED_EFFORTS_KEY,
)
from naiba.core.fsutil import atomic_write_json


class StudioStoreError(ValueError):
    """任务数据非法。"""


class StudioConflictError(StudioStoreError):
    """A running thread or idempotency receipt conflicts with this submission."""


def now_ms() -> int:
    return int(time.time() * 1000)


# Multiple service/store instances in one process share the receipt creation lock.
_STORE_LOCKS: dict[str, Any] = {}
_STORE_LOCKS_GUARD = threading.Lock()


def _store_lock(directory: Path) -> Any:
    key = os.path.normcase(os.path.abspath(directory))
    with _STORE_LOCKS_GUARD:
        return _STORE_LOCKS.setdefault(key, threading.RLock())


class StudioStore:
    """线程安全（锁内追加重放）；文件布局见模块注释。"""

    def __init__(self, data_dir: Path):
        self._dir = Path(data_dir) / "studio" / "tasks"
        self._lock = _store_lock(self._dir)
        from naiba.studio.artifacts import ResultArtifacts
        self.artifacts = ResultArtifacts(Path(data_dir), self._lock)
        # 引用保护缓存：(单调时间, 路径键集合)。清理器对每个候选文件都会问一次
        # 「这个文件还被 Studio 任务引用吗」，不能每次都重读全部任务 JSON。
        self._ref_cache: tuple[float, set[str]] | None = None

    # ---- 路径 ----

    @staticmethod
    def _validate_id(task_id: str) -> str:
        if not isinstance(task_id, str) or not task_id or not all(c.isascii() and (c.isalnum() or c in "-_") for c in task_id):
            raise StudioStoreError("任务 ID 非法")
        return task_id

    def _record_path(self, task_id: str) -> Path:
        return self._dir / f"{self._validate_id(task_id)}.json"

    def _events_path(self, task_id: str) -> Path:
        return self._dir / f"{self._validate_id(task_id)}.events.jsonl"

    def new_task_id(self) -> str:
        return f"st-{time.strftime('%Y%m%d')}-{uuid.uuid4().hex[:12]}"

    def _write_json(self, path: Path, payload: dict) -> None:
        # Store the full Skill system once; callers continue seeing input.system.
        from naiba.studio.content import ContentSnapshots
        data = payload.get("input") or {}
        snapshot = data.get(STUDIO_SKILL_SNAPSHOT_KEY)
        if isinstance(snapshot, dict) and "system" in data:
            snapshots = ContentSnapshots(self._dir.parent.parent)
            digest = snapshots.save_system(data["system"])
            if digest != snapshot.get("system_hash"):
                raise StudioStoreError("Skill 系统提示词快照不匹配")
            payload = {**payload, "input": {k: v for k, v in data.items() if k != "system"}}
        atomic_write_json(path, payload)

    def _hydrate(self, payload: dict[str, Any]) -> dict[str, Any]:
        from naiba.studio.content import ContentSnapshots
        data = payload.get("input")
        snapshot = data.get(STUDIO_SKILL_SNAPSHOT_KEY) if isinstance(data, dict) else None
        if isinstance(snapshot, dict) and "system" not in data:
            # Missing/corrupt snapshots stay listable and deletable; execution
            # validates the reference and fails explicitly rather than falling back.
            try:
                data["system"] = ContentSnapshots(self._dir.parent.parent).read_system(snapshot.get("system_hash"))
            except ValueError:
                pass
        return payload

    # ---- 任务记录 ----

    def lookup_request(self, request_key: str, *, owner_id: str = "") -> dict[str, Any] | None:
        if not request_key:
            return None
        with self._lock:
            for path in self._dir.glob("st-*.json"):
                task = self.get_task(path.stem)
                if task and task.get("request_key") == request_key and task.get("owner_id", "") == owner_id:
                    return task
        return None

    def create_task(self, input_data: dict[str, Any], *, request_key: str = "",
                    owner_id: str = "", source_task_id: str = "",
                    submission_policy: dict[str, Any] | None = None,
                    thread_id: str = "", parent_task_id: str = "") -> dict[str, Any]:
        # The receipt and native execution fact have one atomic persistence point.
        frozen = json.loads(json.dumps(input_data, ensure_ascii=False, allow_nan=False))
        if frozen.get("module") in {"novel", "writer"}:
            frozen[STUDIO_OUTPUT_CONTRACT_VERSION_KEY] = STUDIO_OUTPUT_CONTRACT_VERSION
        policy = json.loads(json.dumps(submission_policy or {}, allow_nan=False))
        fingerprint = {"input": frozen, "source_task_id": source_task_id, "submission_policy": policy}
        if thread_id or parent_task_id:
            fingerprint.update({STUDIO_THREAD_ID_KEY: thread_id, STUDIO_PARENT_TASK_ID_KEY: parent_task_id})
        digest = hashlib.sha256(json.dumps(
            fingerprint, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")).hexdigest()
        with self._lock:
            existing = self.lookup_request(request_key, owner_id=owner_id)
            if existing:
                if existing.get("payload_hash") != digest:
                    raise StudioConflictError("request_key 已绑定不同的生成输入")
                return existing
            if thread_id:
                self._validate_id(thread_id)
                for path in self._dir.glob("st-*.json"):
                    other = self.get_task(path.stem)
                    if other and str(other.get(STUDIO_THREAD_ID_KEY) or other["id"]) == thread_id and other.get("status") in {"queued", "running"}:
                        raise StudioConflictError("此对话链已有任务运行中，请等待结束后再追问或重试")
            if parent_task_id:
                parent = self.get_task(parent_task_id)
                if parent is None:
                    # A retry already carries its complete frozen history; the
                    # original parent may have been deleted in the meantime.
                    if not source_task_id:
                        raise LookupError("源任务不存在")
                elif not source_task_id and parent.get("status") != "done":
                    raise StudioConflictError("源任务尚未完成")
            return self._create_task(frozen, request_key=request_key, payload_hash=digest,
                                     owner_id=owner_id, source_task_id=source_task_id,
                                     submission_policy=policy, thread_id=thread_id, parent_task_id=parent_task_id)

    def _create_task(self, input_data: dict[str, Any], **receipt: Any) -> dict[str, Any]:
        """登记 queued 任务（输入实在落盘，避免服务器重启后无法重试）。"""
        task_id = self.new_task_id()
        record = {
            **receipt,
            "id": task_id,
            STUDIO_THREAD_ID_KEY: receipt.get(STUDIO_THREAD_ID_KEY) or task_id,
            STUDIO_PARENT_TASK_ID_KEY: receipt.get(STUDIO_PARENT_TASK_ID_KEY) or "",
            STUDIO_TRACE_MESSAGES_KEY: [],
            "status": "queued",
            "detail": "",
            "input": input_data,
            "result": "",
            "result_partial": "",
            "reasoning": [],
            "error": "",
            "usage": {},
            "performance": {},
            "finish_reason": "",
            "handoff": None,
            "created_at": now_ms(),
            "updated_at": now_ms(),
            "started_at": None,
            "finished_at": None,
        }
        with self._lock:
            if input_data.get(STUDIO_OUTPUT_CONTRACT_VERSION_KEY):
                record[STUDIO_OUTPUT_CONTRACT_VERSION_KEY] = STUDIO_OUTPUT_CONTRACT_VERSION
                record[STUDIO_LOGICAL_GENERATION_ID_KEY] = task_id
                record[STUDIO_RESULT_ARTIFACT_KEY] = {"schema_version": 1, "status": "partial", "chars": 0, "segments": 0}
                self.artifacts.create(record)
                record[STUDIO_RESULT_ARTIFACT_KEY] = self.artifacts.read(record, require_final=False)[1]
            self._dir.mkdir(parents=True, exist_ok=True)
            self._write_json(self._record_path(task_id), record)
            self._events_path(task_id).touch(exist_ok=True)
            self._ref_cache = None
        return record

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        try:
            with self._lock:
                payload = json.loads(self._record_path(task_id).read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError):
            return None
        if not isinstance(payload, dict):
            return None
        return self._hydrate(self._sanitize(payload))

    def claim_task(self, task_id: str) -> bool:
        """Atomically move queued to running; a queued cancellation wins the race."""
        with self._lock:
            current = self.get_task(task_id)
            if current is None or current.get("status") != "queued":
                return False
            self.update_task(task_id, status="running", started_at=now_ms(), detail="")
            return True

    def update_task(self, task_id: str, **fields: Any) -> dict[str, Any] | None:
        with self._lock:
            current = self.get_task(task_id)
            if current is None:
                return None
            for key in ("status", "detail", "result", "result_partial", "reasoning", "error",
                        "usage", "performance", "finish_reason", "handoff", "started_at", "finished_at",
                        STUDIO_TRACE_MESSAGES_KEY, STUDIO_RESULT_ISSUE_KEY,
                        STUDIO_AUTO_RETRY_KEY, STUDIO_RESULT_FAILURE_KEY, WORK_USED_EFFORTS_KEY):
                if key in fields:
                    current[key] = fields[key]
            for key in (STUDIO_RESULT_ARTIFACT_KEY, STUDIO_LOGICAL_GENERATION_ID_KEY,
                        STUDIO_RESUMED_FROM_KEY, STUDIO_RESUMED_INTO_KEY):
                if key in fields:
                    current[key] = fields[key]
            current["updated_at"] = now_ms()
            self._write_json(self._record_path(task_id), current)
        return current

    @staticmethod
    def _sanitize(payload: dict[str, Any]) -> dict[str, Any]:
        """坏状态收敛：未知 status 视为 interrupted（可重试）。"""
        if payload.get("status") not in STUDIO_TASK_STATUSES:
            payload["status"] = "interrupted"
        return payload

    def delete_task(self, task_id: str) -> bool:
        """删除一条任务记录与它的事件流。

        只删**记录**：结果正文、已生成文件与参考图可能被别的任务或聊天引用，
        由各自的清理器按引用判定回收，这里不猜也不连带删除。
        task_id 走字符白名单，杜绝「../」把删除带出任务目录。
        """
        task_id = str(task_id or "").strip()
        if not task_id or not all(ch.isalnum() or ch in "-_" for ch in task_id):
            return False
        with self._lock:
            removed = False
            for path in (self._record_path(task_id), self._events_path(task_id)):
                try:
                    path.unlink()
                    removed = True
                except FileNotFoundError:
                    continue
            if removed:
                # 引用保护缓存记录「任务还引用哪些文件」，记录没了必须重算。
                self._ref_cache = None
            return removed

    # ---- 事件流 ----

    def append_event(self, task_id: str, payload: dict[str, Any]) -> int:
        """追加事件（分配单调 seq）。终态事件类型按契约校验，非法直接拒。"""
        kind = str(payload.get("type") or "")
        if kind not in STUDIO_TASK_EVENT_TYPES:
            raise StudioStoreError(f"未知 Studio 事件类型：{kind}")
        with self._lock:
            seq, _ = self._last_seq(task_id)
            row = {
                "seq": seq + 1,
                "created_at": now_ms(),
                **payload,
            }
            path = self._events_path(task_id)
            self._dir.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        return seq + 1

    def read_events(self, task_id: str, after: int = 0, limit: int = 500) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        path = self._events_path(task_id)
        if not path.exists():
            return rows
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue  # 断电半行：跳过，不回滚
                if int(row.get("seq") or 0) > int(after or 0):
                    rows.append(row)
                if len(rows) >= limit:
                    break
        return rows

    def _last_seq(self, task_id: str) -> tuple[int, bool]:
        """(已写最大 seq, 是否有终态事件)。"""

        path = self._events_path(task_id)
        if not path.exists():
            return 0, False
        last = 0
        has_terminal = False
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                last = max(last, int(row.get("seq") or 0))
                if str(row.get("type") or "") in STUDIO_TERMINAL_TASK_EVENT_TYPES:
                    has_terminal = True
        return last, has_terminal

    def terminal_event_seq(self, task_id: str) -> int:
        with self._lock:
            seq, _ = self._last_seq(task_id)
        return seq

    def has_terminal_event(self, task_id: str) -> bool:
        with self._lock:
            _, has = self._last_seq(task_id)
        return has

    # ---- 列表与恢复 ----

    def list_tasks(self, active_only: bool = False, limit: int = 60,
                   module: str = "", exclude_module: str = "",
                   exclude_modules: str = "") -> list[dict[str, Any]]:
        """任务列表（按更新时间倒序）。

        `module` / `exclude_module` / `exclude_modules` 按任务 `input.module` 分区：
        **先过滤再 limit**，这样每个分区各 60 条、互不挤占。不传参保持原有全量行为
        （老调用方不受影响）。`exclude_modules` 是向后兼容的复数形式（逗号分隔多个
        模块，如 `novel,writer`），与单数参数同时生效。
        """
        wanted = str(module or "").strip()
        excluded = str(exclude_module or "").strip()
        excluded_many = {
            part.strip() for part in str(exclude_modules or "").split(",") if part.strip()
        }
        rows: list[dict[str, Any]] = []
        # 读也进锁：写侧的原子替换撞上「正被打开的目标」是毫秒级占用（WinError 5），
        # 锁内读写互斥让本服务自己永远不再撞自己；外部占用由 fsutil 的重试兜底。
        with self._lock:
            if self._dir.exists():
                for path in sorted(self._dir.glob("st-*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
                    try:
                        payload = json.loads(path.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        continue
                    if not isinstance(payload, dict) or not str(payload.get("id") or "").startswith("st-"):
                        continue
                    payload = self._hydrate(self._sanitize(payload))
                    if active_only and payload["status"] not in {"queued", "running"}:
                        continue
                    if wanted or excluded or excluded_many:
                        # module 只写在 input 里（记录顶层从来没有这一列），分区一律按 input 判。
                        input_data = payload.get("input")
                        row_module = ""
                        if isinstance(input_data, dict):
                            row_module = str(input_data.get("module") or "").strip()
                        if wanted and row_module != wanted:
                            continue
                        if excluded and row_module == excluded:
                            continue
                        if excluded_many and row_module in excluded_many:
                            continue
                    rows.append(payload)
                    if len(rows) >= limit:
                        break
        return rows

    def partial_from_events(self, task_id: str) -> str:
        """从事件流重建已产出的正文（重启恢复/重试展示用）。"""
        text_chunks: list[str] = []
        for row in self.read_events(task_id, after=0, limit=100000):
            if str(row.get("type") or "") == "delta" and row.get("content"):
                text_chunks.append(str(row["content"]))
            elif str(row.get("type") or "") == "done":
                break
        return "".join(text_chunks)

    # ---- 引用保护（缓存清理） ----

    def referenced_upload_paths(self, ttl: float = 2.0) -> set[str]:
        """任务里引用的上传图片路径键（主图 + 缩略图）。

        任务仍可查看/重试期间，图片不能被通用缓存清理误删；调用方（app 的
        ``_upload_path_in_use`` / ``_referenced_cache_keys``）只读本方法。
        """
        from naiba.studio.images import referenced_upload_paths

        now = time.monotonic()
        with self._lock:
            cached = self._ref_cache
            if cached and now - cached[0] < ttl:
                return set(cached[1])
        records: list[dict[str, Any]] = []
        # 全量扫描也进锁，与写侧原子替换互斥（同 list_tasks）。
        with self._lock:
            if self._dir.exists():
                for path in sorted(self._dir.glob("st-*.json")):
                    try:
                        payload = json.loads(path.read_text(encoding="utf-8"))
                    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                        continue
                    if isinstance(payload, dict):
                        records.append(payload)
            keys = referenced_upload_paths(records)
            # Publish under the same lock as the scan. A new task must either
            # be included here or invalidate this cache after publication.
            self._ref_cache = (now, set(keys))
            return set(keys)

    def invalidate_reference_cache(self) -> None:
        """任务新增/改写后立刻失效（创建任务时调用，避免刚提交的图被旧缓存误判）。"""
        with self._lock:
            self._ref_cache = None
