# -*- coding: utf-8 -*-
"""组装根：NaibaChatApp（层级 3/4，唯一允许组装全部子模块的对象）。

自 server.py 整类迁入（2026-09-06，3.4.2-②）；路径经 PathContext 注入，
本模块不 import server（哲学② DAG 红线）。
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import shutil
import sqlite3
import stat
import sys
import tempfile
import threading
import time
import webbrowser
import zipfile
from concurrent.futures import Future
from http import HTTPStatus
from pathlib import Path
from typing import Any, Iterable

import naiba.net as net_io
from naiba.capability import CapabilityRuntime
from naiba.config import (
    ConfigStore, VALID_MODEL_KINDS, _infer_kind_for_request_format, apply_model_override,
    built_in_agent_ids, built_in_agents, onebot_public, validate_skills_dir,
)
from naiba.core.cards import parse_sillytavern_card
from naiba.core.migration import (
    _copy_legacy_data, _database_has_conversations, _merge_data_tree,
    _sync_bundled_skills, migrate_legacy_data,
)
from naiba.core.media_types import MEDIA_EXTS, media_exts_payload
from naiba.core.network import network_access_status
from naiba.core.conv_files import (
    FolderConfirmRequired,
    _conv_file_target,
    _conv_workspace_root,
    browse_workspace_tree,
    folder_index,
)
from naiba.core.paths import normalized_path_key, path_within, resolved_path_key
from naiba.core.usage_stats import compaction_billing, cost_for, event_billing, tokens_from_summary, usage_model_key
from naiba.jobs import JobRegistry
from naiba.kvmem import KVMemError, KVMemClient, last_start_path, read_last_run, write_last_run
from naiba.llm.provider_presets import apply_preset_values, provider_preset_key_url, provider_presets_payload
from naiba.llm.runtime import ModelRuntime, ModelServiceUnreachable
from naiba.mcp import MCPRegistry
from naiba.paths import PathContext, default_path_context
from naiba.core.contracts import (
    BOOTSTRAP_DEFERRED,
    CACHE_CLEAN_FAILED, CACHE_CLEAN_INCLUDE_HISTORY, CACHE_CLEAN_MODE, CACHE_CLEAN_UNUSED,
    CHAT_MODE_FIELD, CHAT_MODE_PRO, CHAT_MODE_SMART, CHAT_MODES, SMART_CHAT_AGENT_ID, SMART_MCP_TOOLS_FIELD,
    CONVERSATION_BATCH_ACTIONS,
    CONVERSATION_BATCH_MAX_IDS,
    LOCAL_COMPACTION_GENERATOR,
    MESSAGE_EDIT_PATHS,
    NEW_CONVERSATION_DEFAULT_FIELDS,
    USAGE_BY_KIND, USAGE_COMPACTION_KIND, USAGE_COUNTER_KEYS, UsageObservation,
)
from naiba.core.diagnostics import startup_step
from naiba.core.exceptions import ActiveRunError
from naiba.core.shell_open import open_folder
from naiba.plans import PlanManager
from naiba.run.manager import ConversationRunManager
from naiba.run.session import smart_session_tools
from naiba.search import WebSearchRuntime
from naiba.skills.catalog import SkillCatalog, _frontmatter_value
from naiba.skills.install import (
    _unique_dir, _zip_has_skill_md, clear_skill_recycle, delete_skill, list_skill_recycle,
    remove_skill_references, restore_skill_recycle_entry,
)
from naiba.skills.overrides import SkillOverrides
from naiba.storage.backgrounds import ensure_background_presets, is_backgrounds_path
from naiba.storage.goals import GoalConflict
from naiba.storage.media import (
    CACHE_SCOPES, SCOPE_GENERATED, SCOPE_UPLOADS,
    _clean_uploads_cache, _process_uploaded_image,
    cache_scope_bytes, cache_scope_dir, is_uploads_path, missing_cache_attachment,
    remove_uploaded_file, rotate_uploaded_image, store_uploaded_file,
)
from naiba.storage.app_icon import (
    clear_app_icon, has_custom_app_icon, read_app_icon_png, store_app_icon,
)
from naiba.storage.avatars import read_agent_avatar, store_agent_avatar
from naiba.storage.media_collect import MediaCollector
from naiba.storage.job_media import JobMediaWriter
from naiba.storage.store import ChatStorage
from naiba.subagent import run_subagent_agent
from naiba.system_resources import SystemResources
from naiba.tools.executor import ToolExecutor
from naiba.tools.registry import build_tool_registry
from naiba.updater import UpdateManager
from naiba.vision.runtime import VisionRouter

logger = logging.getLogger("naiba.app")

# 当前应用只有共享访问口令，没有登录用户/session 身份；任务总管的 HTTP
# 读取因此使用服务端固定 owner。客户端不能通过 query/body 选择 owner。
SUPER_AGENT_HTTP_OWNER = "local"


def _super_agent_text(value: Any, limit: int = 500) -> str:
    text = str(value or "")
    return text if len(text) <= limit else f"{text[:limit]}…"


def _super_agent_thread_payload(thread: Any, *, detail: bool = False) -> dict[str, Any]:
    payload = {
        "thread_id": thread.thread_id,
        "title": _super_agent_text(thread.title, 160),
        "goal": _super_agent_text(thread.goal, 1000),
        "status": thread.status,
        "summary": _super_agent_text(thread.summary, 1000),
        "chain_version": int(getattr(thread, "chain_version", 0) or 0),
        "current_node_id": thread.current_node_id,
        "current_stage_key": str(getattr(thread, "current_stage_key", "") or ""),
        "linked_conversation_ids": list(thread.linked_conversation_ids or []),
        "linked_book_refs": [
            {"domain": parts[0], "book_id": parts[1]}
            for ref in (thread.linked_domain_task_ids or [])
            if len(parts := str(ref).split(":")) >= 2 and parts[0] in {"writer", "novel"}
        ],
        "version": thread.version,
        "last_event_at": thread.last_event_at,
        "created_at": thread.created_at,
        "updated_at": thread.updated_at,
    }
    if detail:
        payload.update({
            "linked_conversation_ids": list(thread.linked_conversation_ids or []),
            "linked_run_ids": list(thread.linked_run_ids or []),
            "linked_job_ids": list(thread.linked_job_ids or []),
            "linked_domain_task_ids": list(thread.linked_domain_task_ids or []),
            "execution_snapshot": {
                key: value for key, value in (thread.execution_snapshot or {}).items()
                if key in {"agent_id", "provider_id", "model_key", "permission_mode", "enabled_tool_ids", "skill_policy", "vision_capabilities", "cost_policy"}
            },
        })
    return payload


def _super_agent_node_payload(node: Any, capabilities: dict[str, bool] | None = None) -> dict[str, Any]:
    checkpoint = node.checkpoint if isinstance(node.checkpoint, dict) else {}
    ref = checkpoint.get("domain_ref") if isinstance(checkpoint.get("domain_ref"), dict) else None
    domain_ref = None
    if ref:
        domain_ref = {
            "domain": _super_agent_text(ref.get("domain"), 40),
            "book_id": _super_agent_text(ref.get("book_id"), 160),
            "stage": _super_agent_text(ref.get("stage"), 80),
            "domain_task_id": _super_agent_text(ref.get("domain_task_id"), 160),
            "domain_revision": int(ref.get("domain_revision") or 0),
        }
    return {
        "node_id": node.node_id,
        "thread_id": node.thread_id,
        "kind": _super_agent_text(node.kind, 160),
        "status": node.status,
        "stage_key": _super_agent_text(getattr(node, "stage_key", ""), 160),
        "sequence": int(getattr(node, "sequence", 0) or 0),
        "promote_to": _super_agent_text(getattr(node, "promote_to", ""), 160),
        "promotion_policy": dict(getattr(node, "promotion_policy", {}) or {}),
        "chain_instance_id": _super_agent_text(getattr(node, "chain_instance_id", ""), 160),
        "parent_id": node.parent_id,
        "dependencies": list(node.dependencies or []),
        "executor_type": _super_agent_text(node.executor_type, 80),
        "executor_id": _super_agent_text(node.executor_id, 160),
        "capabilities": {key: bool((capabilities or {}).get(key)) for key in ("start", "cancel", "retry", "resume")},
        "attempt": node.attempt,
        "approval_required": bool(node.approval_required),
        "output_refs": list(node.output_refs or []),
        "domain_ref": domain_ref,
        "error": _super_agent_text(node.error, 500),
        "created_at": node.created_at,
        "updated_at": node.updated_at,
    }


def _super_agent_action_payload(result: Any) -> dict[str, Any]:
    """Public action result: stable execution summary, never checkpoint/raw."""
    checkpoint = result.checkpoint if isinstance(getattr(result, "checkpoint", None), dict) else {}
    ref = checkpoint.get("domain_ref") if isinstance(checkpoint.get("domain_ref"), dict) else None
    domain_ref = None
    if ref:
        domain_ref = {
            "domain": _super_agent_text(ref.get("domain"), 40),
            "book_id": _super_agent_text(ref.get("book_id"), 160),
            "stage": _super_agent_text(ref.get("stage"), 80),
            "domain_task_id": _super_agent_text(ref.get("domain_task_id"), 160),
            "domain_revision": int(ref.get("domain_revision") or 0),
        }
    return {
        "executor_type": _super_agent_text(getattr(result, "executor_type", ""), 80),
        "executor_id": _super_agent_text(getattr(result, "executor_id", ""), 160),
        "status": _super_agent_text(getattr(result, "status", ""), 80),
        "attempt": int(getattr(result, "attempt", 0) or 0),
        "node_status": _super_agent_text(getattr(result, "node_status", ""), 80),
        "output_refs": list(getattr(result, "output_refs", None) or []),
        "artifact_refs": list(getattr(result, "artifact_refs", None) or []),
        "domain_ref": domain_ref,
        "approval_id": _super_agent_text(checkpoint.get("approval_id"), 160),
    }


def _super_agent_event_payload(event: Any) -> dict[str, Any]:

    raw = event.payload if isinstance(event.payload, dict) else {}
    summary_keys = {
        "message", "step", "status", "action", "approval_id", "error", "output_refs",
        "from_node_id", "from_stage", "to_node_id", "to_stage", "chain_instance_id",
    }
    summary = {}
    for key in summary_keys:
        if key in raw:
            value = raw[key]
            summary[key] = _super_agent_text(value, 500) if isinstance(value, (str, int, float, bool)) else value
    return {
        "event_id": event.event_id,
        "thread_id": event.thread_id,
        "node_id": event.node_id,
        "source": _super_agent_text(event.source, 80),
        "event_type": event.event_type,
        "summary": summary,
        "attempt": event.attempt,
        "sequence": event.sequence,
        "created_at": event.created_at,
    }


def _super_agent_artifact_payload(artifact: Any) -> dict[str, Any]:
    return {
        "artifact_id": artifact.artifact_id,
        "thread_id": artifact.thread_id,
        "node_id": artifact.node_id,
        "kind": _super_agent_text(artifact.kind, 80),
        "path_or_ref": _super_agent_text(artifact.path_or_ref, 1000),
        "title": _super_agent_text(artifact.title, 160),
        "summary": _super_agent_text(artifact.summary, 500),
        "version": artifact.version,
        "created_at": artifact.created_at,
    }


def _super_agent_approval_payload(approval: Any) -> dict[str, Any]:
    return {
        "approval_id": approval.approval_id,
        "thread_id": approval.thread_id,
        "node_id": approval.node_id,
        "action": _super_agent_text(approval.action, 160),
        "description": _super_agent_text(approval.description, 1000),
        "risk_level": approval.risk_level,
        "status": approval.status,
        "requested_at": approval.requested_at,
        "resolved_at": approval.resolved_at,
        "resolved_by": _super_agent_text(approval.resolved_by, 160),
    }

# 缓存清理的**进程内**互斥：同一时刻只允许一个清理在扫 messages 表
# （自动清理 / 手动按钮 / 两个 scope 之间都串行）。后台清理持锁跑完整轮次
# （含补跑登记过的触发），手动清理拿不到锁就如实回「正在清理，请稍后再试」。
# 注意：模块级锁只保证**单进程**互斥；打包版有 server.lock 单实例锁，
# 源码模式若同时起两个实例，跨进程的并发扫表不在本锁覆盖范围内。
_CACHE_CLEAN_LOCK = threading.Lock()


def _query_first(params: dict[str, Any], name: str) -> str:
    """取 query string 里的首个值（``parse_qs`` 的原生形态是 dict[str, list[str]]）。

    放模块级而非 app 方法：它是纯函数，且测试可以用轻量 stub app 直接跑路由层。
    """
    value = params.get(name)
    if isinstance(value, list):
        return str(value[0]) if value else ""
    return str(value or "")


class NaibaChatApp:
    def __init__(self, paths: PathContext | None = None):
        self._paths = paths or default_path_context()
        # 公开访问别名（同对象引用：rebind_data_dir 会就地更新字段）
        self.paths = self._paths
        self._startup_lock = threading.Lock()
        self._startup_reads: dict[str, Future] = {}
        self.system_resources = SystemResources()
        # 冻结版首次启动：从 EXE 相邻旧目录迁移配置与数据到 %LOCALAPPDATA%\NaibaChat。
        initial_data_dir = self._paths.data_dir.resolve()
        self.data_migration = migrate_legacy_data(self._paths)
        self.config = ConfigStore(self._paths.config_path, paths=self._paths)
        # 统一网络代理策略：优先用 config 的 proxy 字段；旧配置未含该字段时
        # 保持历史兼容行为（跟随系统代理），直到用户在运行设置中显式保存。
        net_io.configure(self.config.data.get("proxy"))
        self.listener_host = str(self.config.data.get("host", "0.0.0.0"))
        # 会话级「允许读取工作区外文件夹」的确认记录（口径二，见 core.conv_files.FolderConfirmRequired）。
        # 只存内存：它表达的是"这一次对话里用户点过同意"，进程重启后重新问一次没有损失。
        self._confirmed_folders: dict[str, set[str]] = {}
        # 设置页只记本实例最近一次本机选目录和迁移备份的成功结果，不持久化。
        self._picked_data_dir: Path | None = None
        self._migration_backup_dir: Path | None = None
        # ConfigStore may reveal a custom data directory after the legacy
        # bootstrap migration has already run. Rebind all runtime globals and
        # carry over the bootstrap directory so the same process reads the
        # directory the user configured.
        configured_data_dir = self.config.resolve_data_dir().resolve()
        if configured_data_dir != initial_data_dir:
            try:
                if (
                    initial_data_dir.is_dir()
                    and not path_within(configured_data_dir, initial_data_dir)
                    and not path_within(initial_data_dir, configured_data_dir)
                ):
                    self.data_migration["data"] = (
                        _merge_data_tree(initial_data_dir, configured_data_dir)
                        or bool(self.data_migration.get("data"))
                    )
            except OSError as exc:
                print(f"Data directory switch migration failed: {exc}")
            self._paths.rebind_data_dir(configured_data_dir)
        self._paths.data_dir.mkdir(parents=True, exist_ok=True)
        self.storage = ChatStorage(self._paths.data_dir / "chat.db")
        # KVMem 后台控制程序管理对象与按控制地址隔离的操作锁（组合根持有）。
        from naiba.kvmem import ConsoleLauncher
        self.kvmem_launcher = ConsoleLauncher()
        from naiba.basalt import BasaltManager
        self.basalt = BasaltManager(state_dir=self._paths.data_dir / "basalt")
        self._basalt_op_lock = threading.RLock()
        from naiba.strata import StrataManager
        self.strata = StrataManager()
        self._strata_op_lock = threading.RLock()
        self._kvmem_locks: dict[str, threading.RLock] = {}
        self._kvmem_locks_guard = threading.Lock()
        # Super-agent P0 只装配独立任务域和假 Worker；不接管现有 Chat/Job/Studio 流程。
        from naiba.super_agent import SuperAgentService

        self.super_agent = SuperAgentService(self.storage)
        try:
            self.super_agent.recover_all()
        except Exception:  # noqa: BLE001 - 任务恢复失败不阻断旧应用启动
            logger.exception("Super-agent 任务恢复失败")
        # ---- 缓存清理的运行时状态（uploads / generated 各一套）----
        # `_cache_clean_pending`：占锁期间新来的触发按 scope 登记待清理 + 必须无条件保留的
        #   路径（刚落盘的附件），当前轮跑完后复查并补跑——**不能丢弃最后一次触发**。
        # `_cache_clean_reports`：每个 scope 最近一次清理的如实回报（成功/失败/不可达），
        #   经 /api/imaging/stats 透出给设置页（不新增协议常量、不新增推送通道）。
        self._cache_clean_state_lock = threading.Lock()
        self._cache_clean_pending: dict[str, set[str]] = {}
        self._cache_clean_reports: dict[str, dict[str, Any]] = {}
        # 媒体采集器（工具产出点按声明提取 + 托管缓存）：data_dir/imaging 每次调用实时解析。
        # on_cached：产物落进 data/generated 后触发**该目录自己的**后台清理
        # （此前 generated 只能蹭"上传"便车，只生成不上传时再大也永不清）。
        self.media_collector = MediaCollector(
            self.config, self._paths, on_cached=self._on_generated_cached
        )
        # 异步 Job 产物写回（终态时挂回发起它的助手消息；用同一采集器）。
        self.job_media_writer = JobMediaWriter(self.storage, self.config, self._paths, self.media_collector)
        # 统一事件总线：run/job 共用单点「写事件 + 唤醒」，装配根出口（阶段 2）。
        from naiba.events import EventBus

        self.event_bus = EventBus(self)
        repaired_bindings = self.storage.synchronize_workspace_bindings(
            self.config.workspace_bindings()
        )
        if repaired_bindings:
            print(f"Repaired {repaired_bindings} conversation workspace binding(s)")
        from naiba.crew.service import CrewService
        self.models = ModelRuntime()
        self.crews = CrewService(self, enable_runtime=True)
        # Keep packaged Skills in the persistent managed directory as well.
        # A one-file executable extracts bundled assets to a temporary folder;
        # without this copy, replacing the executable can make a Skill that
        # existed in the previous build disappear from the user's catalog.
        bundled_skills = (self._paths.resource_dir / "skills").resolve()
        # 托管 Skills 目录位于数据目录内（self._paths.data_dir/skills），不再固定于 C 盘 self._paths.app_dir。
        managed_skills = self.config.resolve_managed_skills_dir()
        # 启动幂等合并：把旧版「数据目录同级 skills」与旧版「self._paths.app_dir/skills」中的
        # 用户自定义 Skill 合并进新托管目录（目标已有文件优先，不删除旧目录）。
        # 内置 Skills 由下方 _sync_bundled_skills 单独同步，这里跳过以免覆盖打包版本。
        for legacy_src in (
            (self._paths.data_dir.parent / "skills").resolve(),
            (self._paths.app_dir / "skills").resolve(),
        ):
            if legacy_src.is_dir() and legacy_src != managed_skills:
                try:
                    _merge_data_tree(legacy_src, managed_skills, self._hidden_relative_roots(legacy_src))
                except OSError as exc:
                    print(f"Merging legacy Skills failed: {exc}")
        if bundled_skills.is_dir() and bundled_skills != managed_skills:
            try:
                _sync_bundled_skills(
                    bundled_skills, managed_skills, self._hidden_relative_roots(bundled_skills)
                )
            except OSError as exc:
                print(f"Persisting bundled Skills failed: {exc}")
        # 兼容旧版单文件导入：它把 SKILL.md 直接写在托管目录根下，导致该 Skill 的
        # root 等于整个托管目录。启动时将定义迁入自己的目录，并同步稳定 ID 的配置引用。
        self._migrate_bare_managed_skill(managed_skills)

        skills_dirs: list[str] = []
        skills_sources: list[str] = []
        if bundled_skills.is_dir():
            skills_dirs.append(str(bundled_skills))
            skills_sources.append("builtin")
        if managed_skills.is_dir() and managed_skills != bundled_skills:
            skills_dirs.append(str(managed_skills))
            skills_sources.append("managed")
        # 旧配置默认 `skills_dirs: ["skills"]` 解析为 self._paths.app_dir/skills；重定向到新托管目录，
        # 保证旧配置/旧 Skill 不丢且不再写回 C 盘。
        legacy_managed = (self._paths.app_dir / "skills").resolve()
        for raw in self.config.data.get("skills_dirs", []):
            try:
                resolved = self.config._resolve_dir(str(raw))
                if resolved == legacy_managed:
                    resolved = managed_skills
                validate_skills_dir(resolved, app_dir=self._paths.app_dir, public_dir=self._paths.public_dir, data_dir=self._paths.data_dir)
                if str(resolved) not in skills_dirs:
                    skills_dirs.append(str(resolved))
                    skills_sources.append("external")
            except ValueError:
                logger.warning("已忽略不安全的 Skill 目录：%s", raw)
        # 用户覆盖层（别名/备注）：落盘数据目录 skill-overrides.json，scan 合并后直出。
        # 只改展示名，不碰 id/ref/frontmatter —— 见 overrides.py 模块注释。
        self.skill_overrides = SkillOverrides(self._paths.data_dir / "skill-overrides.json")
        self.catalog = SkillCatalog(
            [Path(path) for path in skills_dirs],
            base_dir=self._paths.app_dir,
            hidden_ids=self.config.get_hidden_skill_ids(),
            package_dir=bundled_skills,
            sources=skills_sources,
            override_merger=self.skill_overrides.apply_to_entries,
        )
        self.mcp = MCPRegistry(self.config.data.get("mcp_servers", []))
        self.executor = ToolExecutor(
            self.config.resolve_workspace_dir(),
            sys.executable,
            int(self.config.data.get("command_timeout", 120)),
            self.mcp,
            permission_mode=self.config.data.get("permission_mode", "confirm"),
            mcp_register=self.register_mcp_server,
        )
        self.plans = PlanManager(self)
        self.runs = ConversationRunManager(self)
        self.tasks = self.runs
        # Harness 级统一工具系统与 Job Registry
        from naiba.tools.registry import build_tool_registry
        from naiba.jobs import JobRegistry

        self.tool_registry = build_tool_registry()
        self.tool_registry.bind_executor(self.executor)
        self.tool_registry.bind_mcp(self.mcp)
        # 权限同源（Phase 2）：引擎从注册表解析 def 级 policy/元数据；别名经查询层归一
        self.executor.set_def_resolver(self.tool_registry.get)
        self.executor.set_alias_resolver(self.tool_registry.resolve)
        # core 域 Provider（Phase 3 双轨）：def 绑定新实现函数；引擎仍走旧 _tool_* 方法，行为不变
        from naiba.tools.providers.core import CoreToolProvider, ToolContext

        core_tool_context = ToolContext(
            workspace=self.config.resolve_workspace_dir(),
            python_executable=sys.executable,
            command_timeout=int(self.config.data.get("command_timeout", 120)),
            mcp_registry=self.mcp,
            mcp_register=self.register_mcp_server,
            # 宿主数据目录（动态）：uploads/generated 作为读取可信根（用户上传附件免确认）。
            data_dir_getter=lambda: self._paths.data_dir,
            # 本会话「用户已点过允许」的工作区外目录（动态）：读取类工具免确认的追加根。
            # 同源即 folder_index 的确认记录（用户级授权只有一个事实）；写策略不读它。
            confirmed_read_roots_getter=self.confirmed_read_roots,
            # reset_context 需要把「当前还在跑的后台任务」快照进分割线（种子消息里提醒模型）。
            extra={"active_background_tasks": self._active_background_tasks},
        )
        self.core_tools = CoreToolProvider(core_tool_context)
        self.tool_registry.register_provider(self.core_tools)
        # documents 域 Provider（PDF 工具）：read_pdf/pdf_render_pages/pdf_zoom_region
        # 单一定义；缓存目录按当前数据目录动态获取（防 rebind 漂移）。
        from naiba.tools.providers.documents import DocumentToolProvider

        self.tool_registry.register_provider(
            DocumentToolProvider(core_tool_context, lambda: self._paths.data_dir)
        )
        # 拆书匠 Provider（TXT 小说按章拆分）：novel_outline / novel_chunks /
        # novel_split_text。算法在 core/novel_split.py（纯字符串），本层只做读盘、
        # 编码嗅探、缓存与预算。
        from naiba.tools.providers.novel import NovelToolProvider

        self.tool_registry.register_provider(NovelToolProvider())
        # video 域 Provider（视频抽帧）：probe_video/extract_frames 单一定义；
        # 帧图缓存走 uploads/video_frames（被 /api/imaging/clean 与统计自动覆盖）。
        from naiba.tools.providers.video import VideoToolProvider

        self.tool_registry.register_provider(
            VideoToolProvider(core_tool_context, lambda: self._paths.data_dir)
        )
        self.jobs = JobRegistry(self)
        # 普通等待协调器：登记的后台等待在服务存活期间自动回复一次；重启一律暂停。
        from naiba.run.job_waits import JobWaitCoordinator

        self.job_waits = JobWaitCoordinator(self)
        # MCP 生命周期：工具发现后注册到统一工具表，断开/注销时清理
        self.mcp.on_tools_discovered = self.tool_registry.register_mcp_tools
        self.mcp.on_tools_deregistered = self.tool_registry.deregister_mcp_tools
        self.mcp.register_tools_into(self.tool_registry)
        # MCP uses demand-driven lifecycle.  Configured services stay stopped
        # until a run explicitly needs them or calls an MCP tool.
        from naiba.subagent import (
            run_subagent_agent,
        )
        self.jobs.agent_runner = lambda jid, spec, cancel, emit: run_subagent_agent(
            self, jid, spec, cancel, emit
        )
        # job/subagent 域 Provider（Phase 4）：8 个任务工具单一定义（def.execute + system）
        from naiba.tools.providers.jobs import JobToolProvider

        self.tool_registry.register_provider(JobToolProvider(self))
        # comfyui 域 Provider（Phase 4）：工作流检查/批量作业单一定义
        from naiba.tools.providers.comfyui import ComfyUIProvider

        self.tool_registry.register_provider(ComfyUIProvider(self))
        from naiba.capability import CapabilityRuntime

        self.capabilities = CapabilityRuntime(self)
        # capability 域 Provider（Phase 4）：Skill 安装/解压/定位工具单一定义
        from naiba.tools.providers.capability import CapabilityToolProvider

        self.tool_registry.register_provider(CapabilityToolProvider(self.capabilities))
        # 视觉运行时：注册 2 个视觉工具处理器。文本大脑发图只留路径占位，由模型按需调用 vision_analyze。
        from naiba.vision.runtime import VisionRouter

        self.vision = VisionRouter(self)
        # vision 域 Provider（Phase 4）：8 个视觉工具单一定义
        from naiba.tools.providers.vision import VisionToolProvider

        self.tool_registry.register_provider(VisionToolProvider(self.vision))
        # 联网搜索运行时（PLAN4 §联网搜索）：搜索开关开启且 provider 可用时才被加入 allowed_tools。
        from naiba.search import WebSearchRuntime

        self.web_search = WebSearchRuntime(self)
        # search/recall 域 Provider（Phase 4）：web_search/recall_history 单一定义
        from naiba.tools.providers.search import SearchRecallProvider

        self.tool_registry.register_provider(SearchRecallProvider(self.web_search, self.storage))
        # Storage marks in-flight runs as interrupted on startup. Deterministic
        # jobs that explicitly opted into resume are safely re-created from
        # their durable checkpoint and persisted parameters.
        self.jobs.resume_interrupted()
        # 普通等待不随服务重启恢复自动派发：保留记录与目标，交给用户点「继续查看结果」。
        try:
            paused = self.storage.pause_job_waits_after_restart()
            if paused:
                logger.info("已暂停 %s 条后台等待（服务重启）", paused)
        except Exception:  # noqa: BLE001 - 等待恢复失败不影响启动
            logger.exception("后台等待恢复失败")
        # 协调器线程按需启动（第一次登记等待时），没有等待的实例不留后台空转。
        # 重启清理只把 in-flight 的对话 Run 标成 interrupted；已经流式输出过的正文只存在
        # 事件流里，不重建就会表现为「那条回复凭空消失，刷新/重启都不回来」。这里把它
        # 落库成一条带「未完成」标记的 partial 消息（失败不影响启动）。
        try:
            self.runs.recover_interrupted_runs()
        except Exception:  # noqa: BLE001
            logger.exception("中断轮次恢复失败")
        # 辅助对话不做长期留存：启动时按 updated_at 清扫超过 7 天的 aux 会话（计划 §3.1）。
        try:
            self.storage.delete_expired_aux_conversations(ttl_days=7)
        except Exception:  # noqa: BLE001
            logger.exception("辅助对话过期清扫失败")
        # 工作台（Studio，_studio_plan_v2.md）：独立生成域，只依赖 shared config/llm；
        # 组装根在此注入两个交接回调（唯一跨进聊天域的路径，见 naiba/studio/handoff.py）。
        from naiba.studio.service import StudioService

        self.studio = StudioService(
            self,
            self._studio_create_conversation,
            lambda body: self.runs.submit_chat(body),
        )
        try:
            self.studio.recover()
        except Exception:  # noqa: BLE001 - Studio 启动恢复失败不阻断启动
            logger.exception("Studio 任务启动恢复失败")
        # 打标器（docs/plans/2026-10-23-打标器接入工作台计划.md）：工作台的第二个功能页，
        # 独立标注库（data/labeler/labeler.db）+ 独立任务目录；只依赖 shared config/llm。
        from naiba.labeler.service import LabelerService

        self.labeler = LabelerService(self)
        try:
            self.labeler.recover()
        except Exception:  # noqa: BLE001 - 打标器恢复失败不阻断启动
            logger.exception("打标器任务启动恢复失败")
        # 造梦机（docs/plans/2026-10-23-ComfyUI自动化工作台模块计划.md）：工作台第三个
        # 功能页；独立工作流库（data/comfyui/）+ 串行 runner，不触碰聊天域 jobs.py。
        from naiba.comfyui.service import ComfyUIService

        self.comfyui = ComfyUIService(self)
        try:
            self.comfyui.recover()
        except Exception:  # noqa: BLE001 - 造梦机恢复失败不阻断启动
            logger.exception("造梦机任务启动恢复失败")
        # 创作场（小说改编，2026-10-25 总计划）：工作台第四个功能页。阶段一是文件处理
        # 工具（导入/拆章/勾选/编辑/导出），**不创建 Studio 任务**；作品数据在
        # data/studio/novel/，业务逻辑独立在 naiba/novel/。
        from naiba.novel.service import NovelService

        self.novel = NovelService(self)
        try:
            self.novel.recover()
        except Exception:  # noqa: BLE001 - 导入暂存清理失败不阻断启动
            logger.exception("创作场导入暂存清理失败")
        # 织书台（原创写作，docs/plans/2026-10-30-写书匠（原创写作）接入实施计划.md）：
        # 工作台第五个功能页。作品数据在 data/studio/writer/，业务逻辑独立在 naiba/writer/；
        # 模型调用复用 Studio 任务队列，不另建模型 API。
        from naiba.writer.service import WriterService

        from naiba.writing.service import WritingService

        self.writer = WriterService(self)
        self.writing = WritingService(self.writer, self.novel, self.studio.jobs)
        self.studio.jobs.runner.on_writing_finished = self.writing.finished
        try:
            writer_recovery = self.writer.recover()
            self.writer.start()
        except Exception:  # noqa: BLE001 - 织书台恢复失败不阻断启动
            logger.exception("织书台流水线启动恢复失败")
            writer_recovery = None
        _ = writer_recovery
        from naiba.super_agent.domain import DomainCoordinator

        self.super_agent_domain = DomainCoordinator(self)
        self.super_agent.domain_router = self.super_agent_domain
        self.super_agent_domain.runtime.start()
        self.updater = UpdateManager(self._paths.app_dir, self._paths.data_dir)
        # 「更新代理」独立于全局 proxy：启动时注入一次，设置保存后再注入更新。
        self.updater.configure_proxy(self.config.data.get("update_proxy"))
        self.update_restart_callback = None
        # 后台自动连接所有已启用 MCP 服务；对启动时未连上的做周期重试，
        # 保证 MCP 工具在会话固化工具集之前就绪（否则新会话烘焙不到它们）。
        self._start_mcp_background()
        # QQ 渠道（NapCatQQ / OneBot v11 反向 WebSocket）：默认关闭，只有配置
        # enabled=true 且校验通过才真正监听。渠道故障只在状态里报告，不阻断网页启动。
        from naiba.channels import OneBotChannelService

        self.onebot = OneBotChannelService(self)
        try:
            self.onebot.start()
        except Exception:  # noqa: BLE001 - 渠道启动失败不阻断应用
            logger.exception("QQ 渠道启动失败")

        from naiba.run.goals import GoalService

        self.goals = GoalService(self)
        if self.goals.store.pending():
            self.goals.start()
        with self.storage._connect() as db:
            pending_direct = db.execute("SELECT 1 FROM crew_member_queue WHERE kind='direct' AND status='queued' LIMIT 1").fetchone()
        if pending_direct:
            self.crews.runtime.direct_drain.kick()

    def stop(self) -> None:
        goals = getattr(self, "goals", None)
        if goals is not None:
            goals.stop()
        try:
            self.onebot.stop()
        except Exception:  # noqa: BLE001 - 收尾不互相阻断
            logger.exception("QQ 渠道收尾失败")
        # 先停等待协调器并等它的检查线程退出，再收 Run/Job：协调器不再派发新 Run。
        try:
            coordinator = getattr(self, "job_waits", None)
            if coordinator is not None:
                coordinator.stop()
        except Exception:  # noqa: BLE001 - 收尾不互相阻断
            logger.exception("等待协调器收尾失败")
        crew_runtime = getattr(getattr(self, 'crews', None), 'runtime', None)
        if crew_runtime is not None:
            crew_runtime.shutdown()
        self.super_agent_domain.runtime.shutdown()
        self.runs.shutdown()
        self.plans.shutdown()
        self.jobs.shutdown()
        try:
            self.super_agent.shutdown()
        except Exception:  # noqa: BLE001 - 收尾不互相阻断
            logger.exception("Super-agent 收尾失败")
        try:
            self.writer.shutdown()
        except Exception:  # noqa: BLE001 - 收尾不互相阻断
            logger.exception("织书台收尾失败")
        try:
            self.studio.shutdown()
        except Exception:  # noqa: BLE001 - 收尾不互相阻断
            logger.exception("Studio 收尾失败")
        try:
            self.labeler.shutdown()
        except Exception:  # noqa: BLE001 - 收尾不互相阻断
            logger.exception("打标器收尾失败")
        try:
            self.comfyui.shutdown()
        except Exception:  # noqa: BLE001 - 收尾不互相阻断
            logger.exception("造梦机收尾失败")
        self.mcp.stop()

    def _studio_create_conversation(self, body: dict[str, Any]) -> dict[str, Any]:
        """工作台交接的普通会话创建回调：复用标准会话创建入口，出错向前传中文原因。"""
        payload, status = self.api_create_conversation(body)
        if status >= 400:
            raise ValueError(str(payload.get("error") or f"创建会话失败（HTTP {status}）"))
        return payload

    def register_mcp_server(self, values: dict[str, Any]) -> dict[str, Any]:
        server_id = str(values.get("id") or "").strip()
        with self.mcp.server_operation(server_id):
            previous_connection = self.mcp.connection(server_id)
            with self.config.lock:
                previous_config = next((dict(item) for item in self.config.data.get("mcp_servers", [])
                                        if item.get("id") == server_id), None)
            config = self.config.upsert_mcp_server(values)
            try:
                state = self.mcp.upsert(config)
            except Exception:
                # A failed stop leaves the old connection authoritative. Restore
                # only this ID; unrelated server saves may have finished meanwhile.
                if previous_connection is not None and self.mcp.connection(server_id) is previous_connection:
                    if previous_config is None:
                        self.config.delete_mcp_server(server_id)
                    else:
                        self.config.upsert_mcp_server(previous_config)
                raise
            return {"saved": True, "server": state}

    def remove_mcp_server(self, server_id: str) -> dict[str, Any]:
        """Persistently delete a registered MCP server and its live connection."""
        # 停止尚未完成时保留配置和管理入口，不能把活连接变成无法再操作的孤儿。
        with self.mcp.server_operation(server_id):
            self.mcp.remove(server_id)
            self.config.delete_mcp_server(server_id)
        return {"removed": True, "server_id": server_id}

    def pick_workspace_directory(self, initial: str = "") -> dict[str, Any]:
        """Open a Windows native folder picker; return an empty path if cancelled."""
        initial_path = str(initial or self.config.resolve_workspace_dir())
        try:
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            selected = filedialog.askdirectory(
                parent=root,
                initialdir=initial_path if Path(initial_path).is_dir() else str(self._paths.exe_dir),
                title="选择 Cat Chat 工作区目录", mustexist=False,
            )
            root.destroy()
        except Exception as exc:
            raise RuntimeError(f"无法打开 Windows 原生目录选择器：{exc}") from exc
        selected = str(selected or "").strip()
        if not selected:
            return {"cancelled": True, "path": ""}
        resolved = self.config.resolve_workspace_dir(selected)
        self.config.ensure_workspace_writable(resolved)
        return {"cancelled": False, "path": selected, "resolved": str(resolved)}

    def pick_filesystem_path(
        self, mode: str = "dir", initial: str = "", title: str = "", *, local_request: bool = False,
    ) -> dict[str, Any]:
        """本机原生对话框选目录或选文件；取消返回空串。

        只对跑服务的这台机器有意义（窗口弹在它的屏幕上）：手机/局域网访问时前端
        会把这个入口隐藏，否则点了只会以为卡住。
        文件对话框不按扩展名过滤——本地模型有 .gguf，也有 .ninfer / .safetensors 分片，
        白名单只会把用户挡在门外。
        """
        kind = "file" if str(mode or "").strip().lower() == "file" else "dir"
        dialog_title = str(title or "").strip()[:80] or ("选择模型文件" if kind == "file" else "选择文件夹")
        start = str(initial or "").strip()
        initial_path = Path(self._paths.exe_dir)
        if start:
            probe = Path(start).expanduser()
            try:
                if probe.is_dir():
                    initial_path = probe
                elif probe.parent.is_dir():
                    initial_path = probe.parent
            except OSError:
                pass
        try:
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            if kind == "file":
                selected = filedialog.askopenfilename(
                    parent=root, initialdir=str(initial_path), title=dialog_title,
                    filetypes=[("所有文件", "*.*")],
                )
            else:
                selected = filedialog.askdirectory(
                    parent=root, initialdir=str(initial_path), title=dialog_title, mustexist=True,
                )
            root.destroy()
        except Exception as exc:
            raise RuntimeError(f"无法打开 Windows 原生选择器：{exc}") from exc
        selected = str(selected or "").strip()
        if not selected:
            return {"cancelled": True, "path": ""}
        # 用 Windows 原生反斜杠形式返回：界面上看到的和资源管理器地址栏里的一致，
        # 填完能直接截图对照；下游 Path/http JSON 两种分隔符都吃。
        picked = Path(selected).expanduser()
        if local_request and kind == "dir":
            self._picked_data_dir = picked
        return {"cancelled": False, "path": str(picked), "mode": kind}

    def browse_workspace(self, raw: str = "", conversation_id: str = "") -> dict[str, Any]:
        """Return a shallow, read-only project tree limited to a workspace root.

        传入 ``conversation_id`` 时以该会话的工作区为根（输入框 @ 引用文件/目录），
        并隐藏点号条目；不传时为全局默认工作区（设置页目录树，保持原行为）。
        """
        conversation: dict[str, Any] | None = None
        if str(conversation_id or "").strip():
            conversation = self.storage.get_conversation(
                str(conversation_id).strip(), include_messages=False
            )
            if not conversation:
                raise LookupError("对话不存在")
        root = _conv_workspace_root(conversation, self.config)
        if root is None:
            raise ValueError("工作区不可用")
        self.config.ensure_workspace_writable(root)
        return browse_workspace_tree(root, raw, hide_dotfiles=conversation is not None)

    # ---- 拖入文件夹的路径索引（"让模型知道这个目录里有什么"，不传内容） ----
    @staticmethod
    def _folder_key(path: Path) -> str:
        """确认记录的归一键：分隔符统一 + 去尾斜杠 + 忽略大小写（Windows 语义）。"""
        return str(path).replace("\\", "/").rstrip("/").lower()

    def _confirmed_folder_paths(self, conversation_id: str) -> set[str]:
        return self._confirmed_folders.get(str(conversation_id or ""), set())

    def confirmed_read_roots(self, conversation_id: str) -> list[Path]:
        """本会话用户已点过「允许」的工作区外目录（读取类工具的免确认根）。

        与 ``folder_index`` 的确认记录**同一个集合**：判定与执行同源，不为读取再存一份
        （否则同一事实两处记录必然漂移）。空会话 id 一律返回空——确认记录按会话隔离，
        没有会话就没有可继承的授权。

        仅供读取类权限策略消费（``core.ToolContext.confirmed_read_roots_getter``）；
        **写策略不读它**，写工作区外仍照旧逐次确认。
        """
        roots: list[Path] = []
        for key in self._confirmed_folder_paths(conversation_id):
            try:
                roots.append(Path(key))
            except (OSError, ValueError):
                continue
        return roots

    def folder_index(self, raw_path: Any, conversation_id: str = "", allow_outside: bool = False) -> dict[str, Any]:
        """扫一个文件夹的索引（只读、不读文件内容）。

        路径口径（计划 B.5 口径二）：会话工作区内的路径直接放行；工作区外的路径**必须**
        先在本会话里确认过一次（``allow_outside=True`` 表示"用户已在界面上点过同意"，
        确认按会话记住）。这样"拖个素材目录进来"不用拷进工作区，但也不会在用户没表态时
        静默扫描工作区外的任意目录。拒绝时抛 ``FolderConfirmRequired``（HTTP 层转成可操作的 403）。
        """
        conversation: dict[str, Any] | None = None
        if str(conversation_id or "").strip():
            conversation = self.storage.get_conversation(
                str(conversation_id).strip(), include_messages=False
            )
            if not conversation:
                raise LookupError("对话不存在")
        root = _conv_workspace_root(conversation, self.config)
        target = _conv_file_target(raw_path, root)
        if target is None:
            raise ValueError("文件夹路径无效")
        if not target.exists() or not target.is_dir():
            raise ValueError("目录不存在或已被移动")
        if not (root and path_within(target, root)):
            key = self._folder_key(target)
            if key not in self._confirmed_folder_paths(conversation_id):
                if not allow_outside:
                    raise FolderConfirmRequired(str(target))
                self._confirmed_folders.setdefault(str(conversation_id or ""), set()).add(key)
        return folder_index(target)

    def folder_indexes_for_send(self, conversation_id: str, folders: list[Any]) -> list[dict[str, Any]]:
        """**发送那一刻**生成索引快照（`submit_chat` 用）。

        刻意不在发送时复用前端手上的旧索引：用户在拖进来之后可能又往目录里放了图，
        快照以"真正送进模型的那一刻"为准，之后目录再变也不刷新（不做监听）。
        """
        result: list[dict[str, Any]] = []
        for item in folders or []:
            raw = str(item.get("path") if isinstance(item, dict) else item or "").strip()
            if not raw:
                continue
            try:
                result.append(self.folder_index(raw, conversation_id))
            except FolderConfirmRequired as exc:
                raise ValueError(
                    f"文件夹不在会话工作区内，且本会话尚未确认允许读取：{exc.path}"
                ) from exc
        return result

    def _start_mcp_background(self) -> None:
        """应用启动后在后台连接所有已启用 MCP 服务，并保持到退出。

        在独立线程里做（不阻塞启动），并对启动时未连上的服务周期重试，
        让"naiba-chat 先启动、MCP/ComfyUI 稍后才上线"的场景也能自动补连。
        """
        def _worker() -> None:
            try:
                self.mcp.start()  # 置 _persistent=True 并启动所有连接
            except Exception as exc:  # 单个服务启动失败不应中断其他服务
                logger.warning("MCP 后台启动部分失败：%s", exc)
            self.mcp.retry_unconnected_until_stopped()
        threading.Thread(target=_worker, name="naiba-mcp-background", daemon=True).start()

    def test_mcp_server(self, server_id: str) -> dict[str, Any]:
        """返回指定 MCP 的 stdio 状态，并对 ComfyUI 额外探测 HTTP 可达性。"""
        connection = self.mcp.connection(server_id)
        if not connection:
            raise ValueError(f"未注册的 MCP 服务：{server_id}")
        state = connection.state()
        if server_id == "comfy-mcp":
            address = (connection.env or {}).get("COMFYUI_SERVER_ADDRESS") or "http://127.0.0.1:8188"
            try:
                import urllib.request

                req = urllib.request.Request(f"{address.rstrip('/')}/", method="HEAD")
                with net_io.open(req, timeout=3) as resp:
                    state["comfyui_reachable"] = 200 <= resp.status < 500
            except Exception as exc:
                state["comfyui_reachable"] = False
                state["comfyui_error"] = str(exc)
        return state

    def reconnect_mcp_server(self, server_id: str) -> dict[str, Any]:
        """强制重连指定 MCP 服务：先停止再启动，返回最新状态。"""
        return self.mcp.reconnect(server_id)

    def import_legacy_data(self, source: Path) -> dict[str, Any]:
        """从用户指定的旧数据目录导入 config.json、data/ 与 Skills（保留目标已存在数据）。"""
        source = Path(source)
        legacy_config = source / "config.json"
        legacy_data = source / "data"
        if not legacy_config.is_file() and not legacy_data.is_dir():
            raise ValueError("旧数据目录中没有 config.json 或 data/")
        report = _copy_legacy_data(source, self._paths)
        if report["config"]:
            # 重新加载配置，使导入的模型/MCP 立即生效。
            self.config = ConfigStore(self._paths.config_path, paths=self._paths)
        return report

    def shared_startup_read(self, name: str, read):
        """重试、多个窗口只共享同一时刻的只读操作。完成即丢弃，不跨配置变更缓存。"""
        with self._startup_lock:
            pending = self._startup_reads.get(name)
            if pending is None:
                current = self._startup_reads[name] = Future()
        if pending is not None:
            with startup_step("shared_wait"):
                return pending.result()
        try:
            result = read()
            current.set_result(result)
            return result
        except BaseException as exc:
            current.set_exception(exc)
            raise
        finally:
            with self._startup_lock:
                del self._startup_reads[name]

    def bootstrap_network(self) -> dict[str, Any]:
        with startup_step("lan_probe"):
            return network_access_status(self.listener_host, int(self.config.data["port"]))

    def bootstrap(self) -> dict[str, Any]:
        # 这里不打开 SQLite、不遍历文件树、不做 DNS。资料检查只在设置页或迁移后执行。
        with startup_step("config"):
            settings = self.config.public()
        with startup_step("models"):
            providers = self.config.public_providers()
            profiles = self.config.model_profiles()
            default_key = self.config.default_model_key()
        with startup_step("mcp_state"):
            servers = self.mcp.states()
        with startup_step("update_state"):
            update = self.updater.status()
        with startup_step("agents"):
            agents = self.config.public_agents()
            defaults = built_in_agents()
        return {
            "settings": settings,
            "providers": providers,
            "model_profiles": profiles,
            "default_model_key": default_key,
            BOOTSTRAP_DEFERRED: ["skills", "network"],
            "skills": [],
            "mcp_servers": servers,
            "agents": agents,
            "default_agent_id": self.config.default_agent_id(),
            "agent_defaults": {
                agent["id"]: {
                    "system_prompt": agent["system_prompt"], "skill_ids": agent["skill_ids"],
                    "tool_scope": agent["tool_scope"], "tool_opt_ins": agent.get("tool_opt_ins", []),
                }
                for agent in defaults
            },
            "tool_sets": self.config.get_tool_sets(),
            "workspaces": self.config.data.get("workspaces", []),
            "image_cache_bytes": None,
            "uploads_cache_bytes": None,
            "generated_cache_bytes": None,
            # 媒体扩展名与分桶上限的唯一来源（core/media_types.py）：前端不再各写
            # 一份正则，消除"前后端名单漂移"导致的产物静默消失/破图。
            "media_exts": media_exts_payload(),
            "local_url": f"http://127.0.0.1:{int(self.config.data['port'])}",
            "lan_enabled": False, "lan_url": "", "lan_reason": "正在获取地址",
            "lan_restart_required": str(self.config.data.get("host", "0.0.0.0")) != self.listener_host,
            "update": update,
            "data_location": {
                "is_frozen": bool(getattr(sys, "frozen", False)),
                "data_dir": str(self._paths.data_dir),
                "config_path": str(self._paths.config_path),
                "exe_dir": str(self._paths.exe_dir),
                "migration": self.data_migration,
            },
            "data_migration": {
                "healthy": None, "data_dir": str(self._paths.data_dir),
                "configured_data_dir": settings["resolved_data_dir"],
                "restart_required": settings["resolved_data_dir"] != str(self._paths.data_dir),
            },
            "resolved_workspace_dir": settings["resolved_workspace_dir"],
            "proxy_state": net_io.proxy_state(),
        }

    def _active_background_tasks(self, conversation_id: str) -> list[dict[str, Any]]:
        """某会话仍在跑的后台任务（reset_context 写分割线时快照，种子消息里提醒模型）。"""
        try:
            return self.storage.list_background_tasks(conversation_id, active_only=True) or []
        except Exception:  # noqa: BLE001 - 快照失败不能阻断重置
            logger.exception("读取后台任务失败（reset_context 快照忽略）")
            return []

    def list_skill_dirs(self) -> dict[str, Any]:
        configured = self.config.get_skills_dirs()
        managed = self.config.resolve_managed_skills_dir()
        legacy_managed = (self._paths.app_dir / "skills").resolve()
        resolved = []
        for raw in configured:
            path = Path(raw).expanduser()
            if not path.is_absolute():
                path = (self._paths.app_dir / path).resolve()
            path = path.resolve()
            # 旧默认 `skills` 解析为 self._paths.app_dir/skills，重定向到新的托管目录。
            if path == legacy_managed:
                path = managed
            resolved.append(str(path))
        # 托管目录始终作为唯一持久化入口，即便未显式配置也纳入返回。
        if str(managed) not in resolved:
            resolved.insert(0, str(managed))
        return {"configured": configured, "resolved": resolved}

    # ---- 数据与迁移（PLAN7 §数据与迁移） ----
    def api_system_resources(self) -> dict[str, Any]:
        return self.system_resources.get()

    def migration_health(self) -> dict[str, Any]:
        """返回数据库版本、健康状态、已应用迁移与备份位置。"""
        with startup_step("integrity_check"):
            integrity = self.storage.check_integrity()
        version = self.storage.get_user_version()
        return {
            "db_version": version,
            "data_dir": str(self.storage.data_dir),
            "configured_data_dir": str(self.config.resolve_data_dir()),
            "restart_required": self.config.resolve_data_dir() != self.storage.data_dir.resolve(),
            "healthy": bool(integrity.get("ok")),
            "integrity_details": integrity.get("details", []),
            "applied_versions": [version],
            "backup_location": str(self._paths.data_dir / "backups"),
            "resolved_skills_dirs": [str(path) for path in self.config.skills_dirs_resolved()],
        }

    @staticmethod
    def _check_settings_directory(target: Path) -> None:
        if sys.platform == "win32":
            from ctypes import windll
            # 盘符也可能映射到共享目录，只接受本机的可移动盘、固定盘、光盘和内存盘。
            if windll.kernel32.GetDriveTypeW(target.anchor) not in (2, 3, 5, 6):
                raise PermissionError("只能打开本机目录")
        # 从盘根逐级检查，不能先跟随父目录联接再检查末级。
        for part in (*reversed(target.parents), target):
            info = part.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise PermissionError("目录指向其他位置")
            if not stat.S_ISDIR(info.st_mode):
                raise NotADirectoryError

    def _settings_folder_target(self, scope: str, requested: Path) -> Path | None:
        """按当前服务端状态找目录；请求路径仅用来匹配，不据此构造打开目标。"""
        data = self._paths.data_dir
        if scope == "data":
            return data
        if scope == "configured_data":
            return self.config.resolve_data_dir()
        if scope == "picked_data":
            return self._picked_data_dir
        if scope == "skills":
            return next((p for p in self.config.skills_dirs_resolved() if p == requested), None)
        if scope == "backups":
            return data / "backups"
        if scope == "backup":
            backup = self._migration_backup_dir
            return backup if backup and backup.parent == data / "backups" else None
        if scope == "updates":
            return self.updater._update_dir()  # 与更新产物的 artifacts.directory 同源，不创建目录。
        if scope == "recycled":
            if requested.parent != data / "skills_recycle":
                return None
            # 回收列表会读取 SKILL.md，先拦截被联接替换的根或条目。
            self._check_settings_directory(requested)
            for item in self._recycled_skill_entries():
                folder = Path(item["path"])
                if folder == requested:
                    return folder
            return None
        raise ValueError("未知的设置目录类型")

    def api_open_settings_folder(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """只打开设置页已知且仍存在的本机目录，不创建目录或跟随联接。"""
        if (set(body) != {"scope", "path"} or not isinstance(body["scope"], str)
                or not isinstance(body["path"], str)):
            return {"error": "请指定目录类型和完整路径"}, HTTPStatus.BAD_REQUEST
        raw = body["path"]
        requested = Path(raw)
        if (not requested.is_absolute() or raw.replace("\\", "/").startswith("//")
                or ".." in requested.parts or "\x00" in raw or raw != raw.strip()):
            return {"error": "请使用本机目录的绝对路径"}, HTTPStatus.BAD_REQUEST
        try:
            target = self._settings_folder_target(body["scope"], requested)
            if target != requested:
                return {"error": "目录与当前设置不符，请刷新或重新选择"}, HTTPStatus.FORBIDDEN
            self._check_settings_directory(target)
        except (ValueError, RuntimeError) as exc:
            return {"error": str(exc)}, HTTPStatus.BAD_REQUEST
        except (FileNotFoundError, NotADirectoryError):
            return {"error": "文件夹不存在或已移动"}, HTTPStatus.NOT_FOUND
        except OSError as exc:
            return {"error": f"无法访问文件夹：{exc}"}, HTTPStatus.FORBIDDEN
        try:
            open_folder(target)
        except OSError as exc:
            return {"error": f"无法打开文件夹：{exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR
        return {"ok": True}, HTTPStatus.OK

    def migration_backup(self) -> dict[str, Any]:
        """迁移前备份数据库及其 WAL/SHM  siblings。"""
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup_dir = self._paths.data_dir / "backups" / f"migration-{stamp}"
        result = self.storage.backup_for_migration(backup_dir)
        self._migration_backup_dir = (
            backup_dir if not result["error"] and result["files"] and result["backup_dir"] == str(backup_dir) else None
        )
        return result

    def migration_run(self) -> dict[str, Any]:
        """执行待应用的数据迁移；执行前禁止存在活动 Run。"""
        if self.storage.list_background_tasks(active_only=True):
            return {"ok": False, "error": "存在活动的 Run，请先等待其完成或取消后再执行迁移"}
        try:
            self.storage.apply_pending_migrations()
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"迁移失败：{exc}", **self.migration_health()}
        return {"ok": True, **self.migration_health()}

    def migration_move_data(self, body: dict[str, Any]) -> dict[str, Any]:
        """Copy the current data directory to a new location and switch on restart."""
        if self.storage.list_background_tasks(active_only=True):
            return {"ok": False, "error": "存在活动任务，请先等待完成或取消后再迁移数据"}
        target = self.config.resolve_data_dir(str(body.get("data_dir") or "data"))
        self.config.ensure_data_dir_writable(target)
        source = self.storage.data_dir.resolve()
        if target == source:
            return {"ok": True, "message": "数据目录未改变", **self.migration_health()}
        if path_within(target, source) or path_within(source, target):
            return {"ok": False, "error": "目标数据目录不能是当前数据目录的父目录或子目录"}
        existing_db = target / "chat.db"
        if existing_db.exists() and _database_has_conversations(existing_db):
            return {"ok": False, "error": f"目标目录已有对话数据：{target}"}
        # Skill 托管目录跟随数据目录：源为当前实际运行数据目录（storage.data_dir）
        # 内的 skills（或旧版同级 skills、旧版 C 盘 self._paths.app_dir/skills），目标为目标 data_dir 内 skills。
        old_managed = (source / "skills").resolve()
        old_sibling_managed = (source.parent / "skills").resolve()
        new_managed = (target / "skills").resolve()
        legacy_managed = (self._paths.app_dir / "skills").resolve()
        try:
            with self.storage._connect() as db:
                db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            # 结构迁移：先确保当前库为最新 schema，复制后新目录即携带最新结构。
            self.storage.apply_pending_migrations()
            target.mkdir(parents=True, exist_ok=True)
            for item in source.iterdir():
                if item.name in {"server.lock", "backups"}:
                    continue
                if item.is_dir():
                    _merge_data_tree(item, target / item.name)
                elif not (target / item.name).exists():
                    shutil.copy2(item, target / item.name)
            # 搬迁托管 Skills 目录（旧 managed / 旧同级 managed / 旧 self._paths.app_dir/skills → 新 managed）。
            old_managed_sources = []
            for candidate in (old_managed, old_sibling_managed, legacy_managed):
                if candidate.is_dir() and candidate not in old_managed_sources:
                    old_managed_sources.append(candidate)
            if old_managed_sources and new_managed != old_managed:
                new_managed.mkdir(parents=True, exist_ok=True)
                for old_src in old_managed_sources:
                    if old_src.is_dir():
                        _merge_data_tree(old_src, new_managed)
            # 改写 skills_dirs：把指向旧 managed / 旧同级 managed / 旧 self._paths.app_dir/skills 的项改写为新绝对路径。
            old_refs = {str(old_managed), str(old_sibling_managed), str(legacy_managed)}
            with self.config.lock:
                dirs = self.config.data.setdefault("skills_dirs", [])
                rewritten = []
                for item in list(dirs):
                    resolved = str(self.config._resolve_dir(str(item)))
                    if resolved in old_refs:
                        if str(new_managed) not in rewritten:
                            rewritten.append(str(new_managed))
                    else:
                        rewritten.append(item)
                self.config.data["skills_dirs"] = rewritten
                # 若新托管目录不在 skills_dirs 中，追加以保证重启后被扫描/可安装。
                if str(new_managed) not in rewritten:
                    rewritten.append(str(new_managed))
                    self.config.data["skills_dirs"] = rewritten
                self.config.save()
            self.config.update_settings({"data_dir": str(target)})
        except (OSError, sqlite3.Error, ValueError) as exc:
            return {"ok": False, "error": f"迁移数据失败：{exc}"}
        return {
            "ok": True,
            "message": "数据与 Skills 已复制到新目录，请重启后生效",
            "target_data_dir": str(target),
            "target_skills_dir": str(new_managed),
            "restart_required": True,
            **self.migration_health(),
        }

    def migration_merge(self, body: dict[str, Any]) -> dict[str, Any]:
        """手动迁移：从用户指定的旧数据目录合并配置与对话（当前数据优先）。"""
        source = Path(str(body.get("source") or "").strip()).expanduser().resolve()
        if not source.is_dir():
            return {"ok": False, "error": "旧数据目录不存在"}
        try:
            report = self.import_legacy_data(source)
            self.storage.apply_pending_migrations()
        except (OSError, ValueError) as exc:
            return {"ok": False, "error": str(exc), **self.migration_health()}
        return {"ok": True, "report": report, **self.migration_health()}

    def api_crew(self, method, parts, body, query):
        return self.crews.api(method, parts, body, query)

    def api_crew_upload(self, crew_id, spool_path, name):
        try:
            self.crews.store.get_crew(crew_id)
        except LookupError:
            Path(spool_path).unlink(missing_ok=True)
            return {"error": "协作对话不存在"}, HTTPStatus.NOT_FOUND
        info, status = self._upload_spooled(spool_path, name)
        if status != HTTPStatus.OK:
            return info, status
        return {"attachment": self.crews.store.record_upload(crew_id, {**info, 'name': name})}, status

    # ---- Super-agent 只读任务总管 API（P2 第一切片） ----

    @staticmethod
    def _super_agent_owner() -> str:
        return SUPER_AGENT_HTTP_OWNER

    def api_super_agent_threads(self, include_archived: bool = False) -> tuple[dict[str, Any], int]:
        threads = self.super_agent.list_threads(self._super_agent_owner(), include_archived=include_archived)
        return {"threads": [_super_agent_thread_payload(thread) for thread in threads]}, HTTPStatus.OK

    def api_super_agent_archive_thread(self, thread_id: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        try:
            thread = self.super_agent.archive_thread(
                self._super_agent_owner(), thread_id, request_id=str((body or {}).get("request_id") or ""),
                expected_version=(body or {}).get("expected_version"))
            return {"thread": _super_agent_thread_payload(thread)}, HTTPStatus.OK
        except LookupError as exc:
            return {"error": str(exc)}, HTTPStatus.NOT_FOUND
        except (ValueError, RuntimeError) as exc:
            return {"error": str(exc)}, HTTPStatus.BAD_REQUEST

    def api_super_agent_restore_thread(self, thread_id: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        try:
            thread = self.super_agent.restore_thread(
                self._super_agent_owner(), thread_id, request_id=str((body or {}).get("request_id") or ""))
            return {"thread": _super_agent_thread_payload(thread)}, HTTPStatus.OK
        except LookupError as exc:
            return {"error": str(exc)}, HTTPStatus.NOT_FOUND
        except (ValueError, RuntimeError) as exc:
            return {"error": str(exc)}, HTTPStatus.BAD_REQUEST

    def api_super_agent_create_thread(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        try:
            thread, node = self.super_agent_domain.create_thread(self._super_agent_owner(), body)
            nodes = self.super_agent.list_nodes(self._super_agent_owner(), thread.thread_id)
            thread_payload = _super_agent_thread_payload(thread, detail=True)
            thread_payload["current_stage_key"] = str(getattr(node, "stage_key", "") or "")
            return {
                "thread": thread_payload,
                "node": _super_agent_node_payload(node, self.super_agent_domain.runtime.node_capabilities(node)),
                "nodes": [_super_agent_node_payload(item, self.super_agent_domain.runtime.node_capabilities(item)) for item in nodes],
            }, HTTPStatus.CREATED
        except LookupError as exc:
            return {"error": str(exc)}, HTTPStatus.NOT_FOUND
        except (ValueError, RuntimeError) as exc:
            return {"error": str(exc)}, HTTPStatus.BAD_REQUEST

    def api_super_agent_action(self, thread_id: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        from naiba.super_agent.baseline import PreflightRejected
        try:
            result = self.super_agent_domain.action(self._super_agent_owner(), thread_id, body)
            return {"result": _super_agent_action_payload(result)}, HTTPStatus.OK
        except LookupError as exc:
            return {"error": str(exc)}, HTTPStatus.NOT_FOUND
        except PreflightRejected as exc:
            return {"error": str(exc), "submission": "not_submitted"}, HTTPStatus.BAD_REQUEST
        except (ValueError, RuntimeError) as exc:
            return {"error": str(exc)}, HTTPStatus.BAD_REQUEST

    def api_super_agent_resolve_approval(self, thread_id: str, approval_id: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        try:
            approval = self.super_agent_domain.resolve_approval(
                self._super_agent_owner(), thread_id, approval_id, body,
            )
            return {"approval": _super_agent_approval_payload(approval)}, HTTPStatus.OK
        except LookupError as exc:
            return {"error": str(exc)}, HTTPStatus.NOT_FOUND
        except (ValueError, RuntimeError) as exc:
            return {"error": str(exc)}, HTTPStatus.BAD_REQUEST

    def api_super_agent_thread(self, thread_id: str) -> tuple[dict[str, Any], int]:
        try:
            thread = self.super_agent.get_thread(self._super_agent_owner(), thread_id)
        except LookupError:
            return {"error": "Thread 不存在或无权访问"}, HTTPStatus.NOT_FOUND
        payload = _super_agent_thread_payload(thread, detail=True)
        from naiba.core.contracts import SUPER_AGENT_CHAT_CONFIRMATIONS_KEY
        payload[SUPER_AGENT_CHAT_CONFIRMATIONS_KEY] = self.super_agent_domain.chat_confirmations(
            self._super_agent_owner(), thread_id,
        )
        from naiba.core.contracts import SUPER_AGENT_SUPERVISION_KEY
        supervision = self.super_agent_domain.runtime.supervised.detail(self._super_agent_owner(), thread_id)
        if supervision is not None:
            payload[SUPER_AGENT_SUPERVISION_KEY] = supervision
        if thread.current_node_id:
            current = self.super_agent.get_node(self._super_agent_owner(), thread.current_node_id)
            payload["current_stage_key"] = str(getattr(current, "stage_key", "") or "")
        else:
            payload["current_stage_key"] = ""
        return {"thread": payload}, HTTPStatus.OK

    def api_super_agent_nodes(self, thread_id: str) -> tuple[dict[str, Any], int]:
        try:
            nodes = self.super_agent.list_nodes(self._super_agent_owner(), thread_id)
        except LookupError:
            return {"error": "Thread 不存在或无权访问"}, HTTPStatus.NOT_FOUND
        return {"nodes": [_super_agent_node_payload(node, self.super_agent_domain.runtime.node_capabilities(node)) for node in nodes]}, HTTPStatus.OK

    def api_super_agent_results(self, thread_id: str, node_id: str) -> tuple[dict[str, Any], int]:
        if not node_id:
            return {"error": "缺少 node_id"}, HTTPStatus.BAD_REQUEST
        try:
            results = self.super_agent_domain.results.list_results(self._super_agent_owner(), thread_id, node_id)
            return {"results": results}, HTTPStatus.OK
        except LookupError as exc:
            return {"error": str(exc)}, HTTPStatus.NOT_FOUND
        except (ValueError, RuntimeError) as exc:
            return {"error": str(exc)}, HTTPStatus.BAD_REQUEST

    def api_super_agent_events(self, thread_id: str, after: int = 0) -> tuple[dict[str, Any], int]:
        try:
            events = self.super_agent.events(self._super_agent_owner(), thread_id, after=after)
        except LookupError:
            return {"error": "Thread 不存在或无权访问"}, HTTPStatus.NOT_FOUND
        return {
            "events": [_super_agent_event_payload(event) for event in events],
            "after": after,
            "last_sequence": events[-1].sequence if events else after,
        }, HTTPStatus.OK

    def api_super_agent_artifacts(self, thread_id: str) -> tuple[dict[str, Any], int]:
        try:
            artifacts = self.super_agent.artifacts(self._super_agent_owner(), thread_id)
        except LookupError:
            return {"error": "Thread 不存在或无权访问"}, HTTPStatus.NOT_FOUND
        return {"artifacts": [_super_agent_artifact_payload(item) for item in artifacts]}, HTTPStatus.OK

    def api_super_agent_approvals(self, thread_id: str) -> tuple[dict[str, Any], int]:
        try:
            approvals = self.super_agent.approvals(self._super_agent_owner(), thread_id)
        except LookupError:
            return {"error": "Thread 不存在或无权访问"}, HTTPStatus.NOT_FOUND
        return {"approvals": [_super_agent_approval_payload(item) for item in approvals]}, HTTPStatus.OK

    # ---- 3.4.3 内联业务下沉：HTTP 分支体迁入（返回 (payload, status) 供传输层直发） ----

    def api_create_conversation(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        title = str(body.get("title") or "新对话")
        provider_id = str(body.get("provider_id") or self.config.data.get("provider_id") or "")
        model_key = str(body.get("model_key") or "")
        model_name = body.get("model_name", "")
        chat_mode = body.get(CHAT_MODE_FIELD, CHAT_MODE_PRO)
        if not isinstance(chat_mode, str) or chat_mode not in CHAT_MODES:
            return {"error": "chat_mode 必须是 smart 或 pro"}, HTTPStatus.BAD_REQUEST
        enabled_tool_ids = smart_mcp_tools = None
        if chat_mode == CHAT_MODE_SMART:
            # 身份、常规工具和 MCP 授权在创建时一起固化，不接受客户端传入的覆盖值。
            agent_id = SMART_CHAT_AGENT_ID
            enabled_tool_ids, smart_mcp_tools = smart_session_tools(self)
        else:
            raw_agent_id = body.get("agent_id")
            agent_id = str(raw_agent_id or self.config.default_agent_id())
            if raw_agent_id is not None and not self.config.get_agent(agent_id):
                # 前端沿用的上一个 Agent 可能已被删除，回退到默认 Agent。
                agent_id = self.config.default_agent_id()
        permission_mode = str(body.get("permission_mode") or "auto")
        web_search_enabled = body.get("web_search_enabled", False)
        deep_reasoning_enabled = body.get("deep_reasoning_enabled", False)
        reasoning_effort = body.get("reasoning_effort")
        workspace_dir = body.get("workspace_dir")
        workspace_group = body.get("workspace_group")
        if permission_mode not in ("confirm", "auto", "full"):
            return {"error": "permission_mode 必须是 confirm / auto / full"}, HTTPStatus.BAD_REQUEST
        if not isinstance(web_search_enabled, bool):
            return {"error": "web_search_enabled 必须是布尔值"}, HTTPStatus.BAD_REQUEST
        if not isinstance(deep_reasoning_enabled, bool):
            return {"error": "deep_reasoning_enabled 必须是布尔值"}, HTTPStatus.BAD_REQUEST
        if reasoning_effort is not None and str(reasoning_effort).lower() not in {"off", "low", "medium", "high", "xhigh", "max", "auto"}:
            return {"error": "reasoning_effort 无效"}, HTTPStatus.BAD_REQUEST
        if workspace_dir is not None and not isinstance(workspace_dir, str):
            return {"error": "workspace_dir 必须是文本"}, HTTPStatus.BAD_REQUEST
        if workspace_group is not None and not isinstance(workspace_group, str):
            return {"error": "workspace_group 必须是文本"}, HTTPStatus.BAD_REQUEST
        if not isinstance(model_name, str):
            return {"error": "model_name 必须是文本"}, HTTPStatus.BAD_REQUEST
        if len(model_name.strip()) > 256:
            return {"error": "模型名称不能超过 256 个字符"}, HTTPStatus.BAD_REQUEST
        if reasoning_effort is not None and str(reasoning_effort).lower() in {"xhigh", "max"}:
            try:
                profile = apply_model_override(self.config.profile(model_key), str(model_name or ""))
                from naiba.llm.thinking import supports_expanded_effort
                supported = supports_expanded_effort(profile, reasoning_effort)
            except (LookupError, ValueError):
                supported = False
            if not supported:
                return {"error": "当前模型未声明支持该思考强度"}, HTTPStatus.BAD_REQUEST
        workspace_group = str(workspace_group or "").strip()
        try:
            if workspace_group:
                # Registered workspace bindings are authoritative.
                workspace_dir = self.config.workspace_dir_for_group(workspace_group)
            if workspace_dir and workspace_dir.strip():
                resolved_workspace = self.config.resolve_workspace_dir(workspace_dir)
                self.config.ensure_workspace_writable(resolved_workspace)
        except (OSError, ValueError) as exc:
            return {"error": str(exc)}, HTTPStatus.BAD_REQUEST
        return (
            self.storage.create_conversation(
                title=title, provider_id=provider_id, agent_id=agent_id,
                chat_mode=chat_mode, enabled_tool_ids=enabled_tool_ids, smart_mcp_tools=smart_mcp_tools,
                interaction_mode="craft", model_key=model_key, model_name=model_name,
                permission_mode=permission_mode,
                web_search_enabled=web_search_enabled,
                deep_reasoning_enabled=deep_reasoning_enabled,
                reasoning_effort=str(reasoning_effort or ("medium" if deep_reasoning_enabled else "auto")),
                workspace_dir=str(workspace_dir or ""),
                workspace_group=workspace_group,
            ),
            HTTPStatus.CREATED,
        )

    def api_create_aux_chat(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """创建辅助对话（标题自动「辅助对话 N」）。

        与主对话的差异全在产品壳上：不进侧栏/搜索/统计（storage 层排除）、
        只读锁死（工具决议按 conv_kind 收口）、不做长期留存（7 天清扫 + 关标签即删）。
        权限档/工作区等入参一概忽略——后端唯一判定，不给前端留切换口（计划 §3.3）。
        """
        existing = self.storage.list_aux_conversations()
        taken: set[int] = set()
        for item in existing:
            match = re.match(r"^辅助对话\s*(\d+)$", str(item.get("title") or ""))
            if match:
                taken.add(int(match.group(1)))
        number = 1
        while number in taken:
            number += 1
        title = f"辅助对话 {number}"
        agent_id = str(body.get("agent_id") or self.config.default_agent_id())
        if not self.config.get_agent(agent_id):
            agent_id = self.config.default_agent_id()
        provider_id = str(body.get("provider_id") or "")
        model_key = str(body.get("model_key") or "")
        model_name = body.get("model_name", "")
        if not isinstance(model_name, str):
            return {"error": "model_name 必须是文本"}, HTTPStatus.BAD_REQUEST
        # 跟随的主对话：只接受存在且为 main 的会话；指向 aux 或不存在一律忽略置空。
        # 这是显示与切换联动的锚点，不改变上下文隔离。
        parent_id = str(body.get("parent_id") or "").strip()
        if parent_id:
            parent = self.storage.get_conversation(parent_id, include_messages=False)
            if not parent or str(parent.get("conv_kind") or "main") != "main":
                parent_id = ""
        return (
            self.storage.create_conversation(
                title=title,
                provider_id=provider_id,
                agent_id=agent_id,
                interaction_mode="craft",
                model_key=model_key,
                model_name=model_name.strip()[:256],
                # 权限档强制 confirm（只读语义档）：入参不参与。
                permission_mode="confirm",
                conv_kind="aux",
                parent_id=parent_id,
            ),
            HTTPStatus.CREATED,
        )

    def api_list_aux_chats(self) -> tuple[dict[str, Any], int]:
        return {"conversations": self.storage.list_aux_conversations()}, HTTPStatus.OK

    def api_update_conversation_settings(self, conversation_id: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        member_policy_keys = ('permission_mode', 'reasoning_effort', 'deep_reasoning_enabled')
        smart_keys = ('agent_id', 'enabled_tool_ids', SMART_MCP_TOOLS_FIELD)
        if any(key in body for key in (CHAT_MODE_FIELD, *smart_keys, 'provider_id', 'model_key', 'model_name',
                                       'workspace_dir', 'workspace_group', *member_policy_keys)):
            current = self.storage.get_conversation(conversation_id, include_messages=False) or {}
            if current and CHAT_MODE_FIELD in body and body[CHAT_MODE_FIELD] != current.get(CHAT_MODE_FIELD, CHAT_MODE_PRO):
                return {"error": "对话模式在创建时确定，请新建对话切换模式"}, HTTPStatus.CONFLICT
            if current.get(CHAT_MODE_FIELD) == CHAT_MODE_SMART and any(
                key in body and body[key] != current.get(key) for key in smart_keys
            ):
                return {"error": "智能对话的 Agent 和工具已固定，请新建专业对话自定义"}, HTTPStatus.CONFLICT
            if current.get('conv_kind') == 'crew_member' and any(key in body for key in member_policy_keys):
                return {'error':'请在「成员与 API」中修改成员权限和思考强度'}, HTTPStatus.CONFLICT
            if current.get('conv_kind') == 'crew_member' and ('workspace_dir' in body or 'workspace_group' in body):
                return {'error':'协作对话统一使用默认工作区'}, HTTPStatus.CONFLICT
            if current.get('conv_kind') == 'crew_member' and any(
                key in body and body[key] != current.get(key) for key in ('agent_id', 'provider_id', 'model_key', 'model_name')
            ):
                return {'error':'请在组队配置中修改成员 Agent 和模型'}, HTTPStatus.CONFLICT
        title = body.get("title")
        system_prompt = body.get("system_prompt")
        stream_enabled = body.get("stream_enabled")
        provider_id = body.get("provider_id")
        agent_id = body.get("agent_id")
        model_key = body.get("model_key")
        model_name = body.get("model_name")
        if title is not None and not isinstance(title, str):
            return {"error": "title 必须是文本"}, HTTPStatus.BAD_REQUEST
        if title is not None and len(title.strip()) > 120:
            return {"error": "对话名称不能超过 120 个字符"}, HTTPStatus.BAD_REQUEST
        if system_prompt is not None and not isinstance(system_prompt, str):
            return {"error": "system_prompt 必须是文本"}, HTTPStatus.BAD_REQUEST
        if stream_enabled is not None and not isinstance(stream_enabled, bool):
            return {"error": "stream_enabled 必须是布尔值"}, HTTPStatus.BAD_REQUEST
        if provider_id is not None and not isinstance(provider_id, str):
            return {"error": "provider_id 必须是文本"}, HTTPStatus.BAD_REQUEST
        if agent_id is not None and not isinstance(agent_id, str):
            return {"error": "agent_id 必须是文本"}, HTTPStatus.BAD_REQUEST
        if agent_id is not None and not self.config.get_agent(str(agent_id)):
            return {"error": "Agent 不存在"}, HTTPStatus.BAD_REQUEST
        # 主对话已固化启用工具集后不允许会话内切换 Agent，否则工具集变化破坏前缀缓存。
        # 辅助对话例外：它的工具集永远收口到只读白名单，切换 Agent 不可能扩权；
        # 切换后按新 Agent 重建固化集即可（见 update 之后的处理）。
        conv_row = None
        current_agent_id = ""
        conv_kind = "main"
        if agent_id is not None:
            try:
                conv_row = self.storage.get_conversation(conversation_id, include_messages=False)
            except Exception:  # noqa: BLE001 - 读取失败不应中断整个请求
                conv_row = None
            current_agent_id = str((conv_row or {}).get("agent_id") or "")
            conv_kind = "aux" if str((conv_row or {}).get("conv_kind") or "") == "aux" else "main"
            if (
                agent_id != current_agent_id
                and (conv_row or {}).get("enabled_tool_ids")
                and conv_kind != "aux"
            ):
                return (
                    {"error": "该会话已固化启用工具集，暂不支持会话内切换 Agent；请新开对话后再切换"},
                    HTTPStatus.CONFLICT,
                )
        if model_key is not None and not isinstance(model_key, str):
            return {"error": "model_key 必须是文本"}, HTTPStatus.BAD_REQUEST
        if model_name is not None and not isinstance(model_name, str):
            return {"error": "model_name 必须是文本"}, HTTPStatus.BAD_REQUEST
        if isinstance(model_name, str) and len(model_name.strip()) > 256:
            return {"error": "模型名称不能超过 256 个字符"}, HTTPStatus.BAD_REQUEST
        interaction_mode = body.get("interaction_mode")
        if interaction_mode is not None:
            if not isinstance(interaction_mode, str):
                return {"error": "interaction_mode 必须是文本"}, HTTPStatus.BAD_REQUEST
            normalized_interaction_mode = interaction_mode.strip().lower()
            if normalized_interaction_mode not in {"plan", "craft", "ask"}:
                return {"error": "interaction_mode 必须是 plan 或普通模式"}, HTTPStatus.BAD_REQUEST
            interaction_mode = "craft"
        permission_mode = body.get("permission_mode")
        if permission_mode is not None:
            if not isinstance(permission_mode, str) or permission_mode not in ("confirm", "auto", "full"):
                return {"error": "permission_mode 必须是 confirm / auto / full"}, HTTPStatus.BAD_REQUEST
        web_search_enabled = body.get("web_search_enabled")
        if web_search_enabled is not None and not isinstance(web_search_enabled, bool):
            return {"error": "web_search_enabled 必须是布尔值"}, HTTPStatus.BAD_REQUEST
        deep_reasoning_enabled = body.get("deep_reasoning_enabled")
        reasoning_effort = body.get("reasoning_effort")
        workspace_dir = body.get("workspace_dir")
        workspace_group = body.get("workspace_group")
        if deep_reasoning_enabled is not None and not isinstance(deep_reasoning_enabled, bool):
            return {"error": "deep_reasoning_enabled 必须是布尔值"}, HTTPStatus.BAD_REQUEST
        if reasoning_effort is not None and str(reasoning_effort).lower() in {"xhigh", "max"}:
            current = self.storage.get_conversation(conversation_id, include_messages=False) or {}
            try:
                profile = self.config.profile(str(current.get("model_key") or ""))
                profile = apply_model_override(profile, str(current.get("model_name") or ""))
                from naiba.llm.thinking import supports_expanded_effort
                supported = supports_expanded_effort(profile, reasoning_effort)
            except (LookupError, ValueError):
                supported = False
            if not supported:
                return {"error": "当前模型未声明支持该思考强度"}, HTTPStatus.BAD_REQUEST
        if reasoning_effort is not None and str(reasoning_effort).lower() not in {"off", "low", "medium", "high", "xhigh", "max", "auto"}:
            return {"error": "reasoning_effort 无效"}, HTTPStatus.BAD_REQUEST
        if workspace_dir is not None and not isinstance(workspace_dir, str):
            return {"error": "workspace_dir 必须是文本"}, HTTPStatus.BAD_REQUEST
        if workspace_group is not None and not isinstance(workspace_group, str):
            return {"error": "workspace_group 必须是文本"}, HTTPStatus.BAD_REQUEST
        favorite = body.get("favorite")
        if favorite is not None and not isinstance(favorite, bool):
            return {"error": "favorite 必须是布尔值"}, HTTPStatus.BAD_REQUEST
        archived = body.get("archived")
        if archived is not None and not isinstance(archived, bool):
            return {"error": "archived 必须是布尔值"}, HTTPStatus.BAD_REQUEST
        if workspace_group is not None:
            workspace_group = str(workspace_group).strip()
            if workspace_group:
                try:
                    # Switching a group also switches its filesystem root.
                    workspace_dir = self.config.workspace_dir_for_group(workspace_group)
                    resolved_workspace = self.config.resolve_workspace_dir(workspace_dir)
                    self.config.ensure_workspace_writable(resolved_workspace)
                except (OSError, ValueError) as exc:
                    return {"error": str(exc)}, HTTPStatus.BAD_REQUEST
            else:
                # "Ungrouped" changes only sidebar classification and
                # deliberately preserves the conversation's directory.
                workspace_dir = None
        elif workspace_dir is not None:
            # 兼容旧客户端只改 workspace_dir：若会话已在注册分组内，保持分组绑定。
            current = self.storage.get_conversation(conversation_id, include_messages=False)
            current_group = str((current or {}).get("workspace_group") or "").strip()
            if current_group:
                try:
                    workspace_dir = self.config.workspace_dir_for_group(current_group)
                    resolved_workspace = self.config.resolve_workspace_dir(workspace_dir)
                    self.config.ensure_workspace_writable(resolved_workspace)
                except (OSError, ValueError):
                    pass
        updated = self.storage.update_conversation_settings(
            conversation_id,
            title=title, system_prompt=system_prompt, stream_enabled=stream_enabled,
            provider_id=provider_id, agent_id=agent_id, interaction_mode=interaction_mode,
            model_key=model_key, model_name=model_name, permission_mode=permission_mode,
            web_search_enabled=web_search_enabled, deep_reasoning_enabled=deep_reasoning_enabled,
            reasoning_effort=reasoning_effort, workspace_dir=workspace_dir,
            workspace_group=workspace_group,
        )
        if updated and agent_id is not None and conv_kind == "aux" and agent_id != current_agent_id:
            # 辅助对话切换 Agent：按新 Agent 的 tool_scope 重建固化集（再过一遍只读交集），
            # 让下一条消息的工具清单与新的系统提示词同步。旧工具集是上一个 Agent 的，
            # 留着会让「换了个 Agent」只换人设不换工具。
            rebuilt_tools = self.runs._resolve_allowed_tools(
                "craft",
                self.config.get_agent(agent_id) or {},
                bool(updated.get("web_search_enabled") or 0),
                str(updated.get("model_key") or ""),
                None,
                "aux",
            )
            self.storage.set_enabled_tool_ids(conversation_id, rebuilt_tools)
            updated = {**updated, "enabled_tool_ids": rebuilt_tools}
        if favorite is not None:
            # 收藏单独落库：只改标记、不推进 updated_at（否则侧栏顺序被重排）。
            # 会话不存在时 update_conversation_settings 已返回 None，这里保持一致语义。
            favorited = self.storage.set_conversation_favorite(conversation_id, favorite)
            if favorited is None:
                return {"error": "对话不存在"}, HTTPStatus.NOT_FOUND
            updated = favorited if updated is None else {**updated, **favorited}
        if archived is not None:
            # 归档单独落库：同收藏，只改可见性标记、不推进 updated_at。
            archived_result = self.storage.set_conversation_archived(conversation_id, archived)
            if archived_result is None:
                return {"error": "对话不存在"}, HTTPStatus.NOT_FOUND
            updated = archived_result if updated is None else {**updated, **archived_result}
        return updated or {"error": "对话不存在"}, HTTPStatus.OK if updated else HTTPStatus.NOT_FOUND

    def api_local_compaction(self, conversation_id: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """仅从本地历史生成预览。确认时重算，绝不把客户端提供的正文写进模型历史。"""
        from naiba.core.compaction import build_local_compaction

        preview = body.get("preview")
        if preview is not True and (preview is not False or not body.get("preview_id")):
            return {"error": "请先预览本地精简内容"}, HTTPStatus.BAD_REQUEST
        conversation = self.storage.get_conversation(conversation_id)
        if not conversation:
            return {"error": "对话不存在"}, HTTPStatus.NOT_FOUND
        if self.storage.active_run(conversation_id):
            return {"error": "请等当前回复完成或停止后再精简"}, HTTPStatus.CONFLICT
        rows = conversation.get("messages") or []
        limit = 0
        for row in reversed(rows):
            meta = row.get("metadata") or {}
            if row.get("role") == "session" or meta.get("session_start"):
                break
            usage = meta.get("usage")
            if isinstance(usage, dict) and isinstance(usage.get("context_limit"), int):
                limit = max(0, usage["context_limit"])
                break
        result = build_local_compaction(rows, limit=limit)
        if not result.get("summary"):
            reason = result.get("reason")
            error = ("本地摘录无法进一步缩短当前内容。可以从最近的消息开始新会话。"
                     if reason == "freed_too_small" else "没有可精简的新内容。原聊天记录已保留。")
            return {"error": error, "reason": reason}, HTTPStatus.CONFLICT
        tail = rows[-1]["id"]
        marker_id = result["marker_row_id"]
        updated_at = conversation["updated_at"]
        # 预览指纹同时校验消息位置、对话版本与完整摘录。写入事务还会复核版本和活动任务。
        identity = json.dumps([conversation_id, tail, updated_at, result], sort_keys=True, ensure_ascii=False)
        preview_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()
        if preview:
            return {"preview_id": preview_id, **result}, HTTPStatus.OK
        if body.get("preview_id") != preview_id:
            return {"error": "对话内容已变化，请重新预览后再精简"}, HTTPStatus.CONFLICT
        marker = {
            "at": int(time.time() * 1000), "source": "manual", "generator": LOCAL_COMPACTION_GENERATOR,
            "summary": result["summary"], "region_messages": result["region_messages"],
            "freed_est": result["freed_est"], "context_tokens_after": result["context_tokens_after"],
        }
        try:
            saved = self.storage.apply_local_compaction(
                conversation_id, marker_id, marker, expected_updated_at=updated_at, expected_tail_id=tail,
            )
        except ValueError as exc:
            return {"error": str(exc)}, HTTPStatus.CONFLICT
        if not saved:
            return {"error": "对话内容已变化，请重新预览后再精简"}, HTTPStatus.CONFLICT
        return {"ok": True, "compacted": True, "marker_message_id": marker_id, **marker}, HTTPStatus.CREATED

    def api_delete_conversation(self, conversation_id: str) -> tuple[dict[str, Any], int]:
        """删除一个会话，并在服务端事务内保护主会话的活动任务。"""
        conversation_id = str(conversation_id or "").strip()
        if not conversation_id:
            return {"error": "conversation_id 不能为空"}, HTTPStatus.BAD_REQUEST
        try:
            deleted = self.storage.delete_conversation(conversation_id)
        except RuntimeError as exc:
            if str(exc) == "CONVERSATION_BUSY":
                return {
                    "error": "还有任务在运行，请先停止",
                    "code": "busy",
                }, HTTPStatus.CONFLICT
            raise
        if not deleted:
            # 删除接口幂等：迟到的前端请求不应把已经消失的会话显示成失败。
            getattr(self, "_confirmed_folders", {}).pop(conversation_id, None)
            return {"ok": False, "missing": True}, HTTPStatus.OK
        getattr(self, "_confirmed_folders", {}).pop(conversation_id, None)
        return {"ok": True}, HTTPStatus.OK

    def api_reorder_conversations(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """手动排序落库：按前端给定的全量顺序写 1..N。

        请求体 ``order`` 必须是会话 id 字符串数组（前端把当前可见顺序 + 拖拽结果
        一起提交）；服务端不校验每个 id 都存在——期间被删的会话自然跳过，
        新建的会话保持 sort_order=0（手动模式下排在最前）。
        """
        order = body.get("order")
        if not isinstance(order, list) or any(not isinstance(item, str) for item in order):
            return {"error": "order 必须是会话 id 字符串数组"}, HTTPStatus.BAD_REQUEST
        written = self.storage.set_conversation_sort_order(order)
        return {"written": written}, HTTPStatus.OK

    def api_batch_conversations(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """侧栏批量管理：一次归档 / 取消归档 / 删除多个对话。

        ``ids`` 去重后 1..``CONVERSATION_BATCH_MAX_IDS`` 个，动作只认契约登记的三个。
        只处理主对话：辅助对话记 ``not_main``（它由辅助标签页自己管，批量入口不该替它收尾）。
        部分失败仍回 200，逐项说明（与拆书匠批量删除同一形状，界面保留失败选择）。
        删除对已经不存在的 id 算成功——重发不会报一堆错，也不会把「已删」重复计入失败。
        """
        action = body.get("action")
        if action not in CONVERSATION_BATCH_ACTIONS:
            return {"error": "action 必须是 archive、unarchive 或 delete"}, HTTPStatus.BAD_REQUEST
        raw_ids = body.get("ids")
        if not isinstance(raw_ids, list) or any(not isinstance(item, str) for item in raw_ids):
            return {"error": "ids 必须是对话 id 字符串数组"}, HTTPStatus.BAD_REQUEST
        ids: list[str] = []
        seen: set[str] = set()
        for item in raw_ids:
            conversation_id = item.strip()
            if conversation_id and conversation_id not in seen:
                seen.add(conversation_id)
                ids.append(conversation_id)
        if not ids:
            return {"error": "ids 不能为空"}, HTTPStatus.BAD_REQUEST
        if len(ids) > CONVERSATION_BATCH_MAX_IDS:
            return {
                "error": f"一次最多处理 {CONVERSATION_BATCH_MAX_IDS} 个对话",
            }, HTTPStatus.BAD_REQUEST

        succeeded: list[str] = []
        failed: list[dict[str, str]] = []
        if action == "delete":
            for conversation_id in ids:
                code = self.storage.delete_conversation_if_idle(conversation_id)
                if code in ("deleted", "missing"):
                    getattr(self, "_confirmed_folders", {}).pop(conversation_id, None)
                    succeeded.append(conversation_id)
                elif code == "busy":
                    failed.append({
                        "id": conversation_id,
                        "code": "busy",
                        "error": "还在回复或有任务在跑",
                    })
                else:
                    failed.append({
                        "id": conversation_id,
                        "code": "not_main",
                        "error": "辅助对话不参与批量删除",
                    })
            return {"action": action, "succeeded": succeeded, "failed": failed}, HTTPStatus.OK

        changed = set(self.storage.set_conversations_archived(ids, action == "archive"))
        for conversation_id in ids:
            if conversation_id in changed:
                succeeded.append(conversation_id)
                continue
            conversation = self.storage.get_conversation(
                conversation_id, include_messages=False, include_trace=False
            )
            if conversation is None:
                failed.append({"id": conversation_id, "code": "missing", "error": "对话不存在"})
            else:
                failed.append({
                    "id": conversation_id,
                    "code": "not_main",
                    "error": "辅助对话不参与批量归档",
                })
        return {"action": action, "succeeded": succeeded, "failed": failed}, HTTPStatus.OK

    def api_provider_presets(self) -> dict[str, Any]:
        """供应商预设表（设置弹层与首启引导共用，名单唯一来源在 llm/provider_presets.py）。"""
        return {"presets": provider_presets_payload()}

    # ---- QQ 渠道（NapCatQQ / OneBot v11）----

    def api_onebot_status(self) -> dict[str, Any]:
        """QQ 渠道可观察状态 + 本机绑定清单（不含口令与消息内容）。"""
        return {
            "status": self.onebot.status(),
            "bindings": self.onebot.bindings(),
            "config": onebot_public(self.config.data.get("onebot")),
        }

    def api_onebot_bind(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """把 QQ 号绑到会话；只接受本机调用（路由层已限制），不接受任意远端身份。

        ``mode=new`` 时先按 ``onebot.default_*`` 建一个专用会话再绑定；缺模型就 400，
        由前端提示用户去选默认模型（计划 §3.4）。
        """
        mode = str(body.get("mode") or "existing").strip().lower()
        try:
            if mode == "new":
                conversation = self.onebot.bind_new_conversation(
                    qq_user_id=str(body.get("qq_user_id") or ""),
                    qq_group_id=str(body.get("qq_group_id") or ""),
                    scope=str(body.get("scope") or "private"),
                    account_id=str(body.get("account_id") or ""),
                    title=str(body.get("title") or ""),
                )
                conversation_id = str(conversation.get("id") or "")
                binding = self.onebot.bindings()
                binding = next(
                    (
                        item for item in binding
                        if str(item.get("conversation_id") or "") == conversation_id
                    ),
                    {},
                )
            else:
                binding = self.onebot.bind_conversation(
                    qq_user_id=str(body.get("qq_user_id") or ""),
                    conversation_id=str(body.get("conversation_id") or ""),
                    qq_group_id=str(body.get("qq_group_id") or ""),
                    scope=str(body.get("scope") or "private"),
                    account_id=str(body.get("account_id") or ""),
                )
                conversation_id = str(binding.get("conversation_id") or "")
        except ValueError as exc:
            return {"error": str(exc)}, HTTPStatus.BAD_REQUEST
        return {"binding": binding, "conversation_id": conversation_id}, HTTPStatus.OK

    def api_onebot_unbind(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        removed = self.onebot.unbind(
            qq_user_id=str(body.get("qq_user_id") or ""),
            qq_group_id=str(body.get("qq_group_id") or ""),
            scope=str(body.get("scope") or "private"),
            account_id=str(body.get("account_id") or ""),
        )
        return {"removed": removed}, HTTPStatus.OK

    def api_open_provider_key_url(self, preset_id: str) -> tuple[dict[str, Any], int]:
        """用系统默认浏览器打开预设的 Key 申请入口（弹层与向导的「打开注册页」按钮）。

        地址只从预设表白名单里按 ``preset_id`` 取，**不接受调用方传入任意 URL**，
        因此这个端点不会变成「打开任意网址」的通道；自定义 / 本地预设没有入口，
        直接 400。引导文案里的远端网址必须能点，否则用户只能手抄（见 provider_presets）。
        """
        url = provider_preset_key_url(preset_id)
        if not url:
            return {"error": "该供应商模板没有注册页，请直接访问其官网"}, HTTPStatus.BAD_REQUEST
        try:
            opened = webbrowser.open(url)
        except Exception as exc:  # pragma: no cover - 取决于桌面环境
            return {"error": f"打开浏览器失败：{exc}"}, HTTPStatus.BAD_GATEWAY
        if not opened:
            return {"error": f"没能调起浏览器，请手动访问 {url}"}, HTTPStatus.BAD_GATEWAY
        return {"ok": True, "url": url}, HTTPStatus.OK

    def api_upsert_model_profile(self, body: dict[str, Any]) -> dict[str, Any]:
        """保存 API / 本地模型连接配置。

        ``provider.model`` 只属于供应商设置和连接测试；普通会话最终使用的模型始终来自
        会话模型下拉框，因此修改这里不会改写任何已有会话的模型选择。
        携带 ``preset_id`` 时先按预设表回填连接字段（用户显式提交的非空值优先），
        未知预设抛 ValueError（HTTP 层转 400）。
        """
        return self.config.upsert_provider(apply_preset_values(body))

    def _basalt_provider(self, provider_id: str, body: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
        provider_id = str(provider_id or "").strip()
        draft = (body or {}).get("basalt_config")
        if isinstance(draft, dict):
            # 设置表单里还没保存的配置：填好安装目录和模型文件就能直接启停，不必先保存供应商。
            # 校验口径与保存时完全相同（绝对路径、端口范围、附加参数黑名单、必须有 bin/basalt.exe）。
            from naiba.basalt import normalize_config
            return {"id": provider_id}, normalize_config(draft)
        if not provider_id:
            raise ValueError("provider_id 不能为空")
        profile = self.config.profile(f"local:{provider_id}")
        if str(profile.get("service_manager") or "").lower() != "basalt":
            raise ValueError("该供应商不是 Basalt 管理配置")
        config = profile.get("basalt_config")
        if not isinstance(config, dict):
            raise ValueError("Basalt 配置缺失，请在设置里填写安装目录和模型文件")
        return profile, config

    def api_local_deploy(self) -> dict[str, Any]:
        return {"deploy": self.config.get_local_deploy()}

    def api_local_deploy_save(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        try:
            return {"deploy": self.config.update_local_deploy(body)}, HTTPStatus.OK
        except ValueError as exc:
            return {"error": str(exc)}, HTTPStatus.BAD_REQUEST

    def api_basalt_status(self, provider_id: str, body: dict[str, Any] | None = None) -> tuple[dict[str, Any], int]:
        try:
            profile, config = self._basalt_provider(provider_id, body)
            status = self.basalt.status(config)
            status["provider_id"] = str(profile.get("id") or provider_id)
            return status, HTTPStatus.OK
        except Exception as exc:  # noqa: BLE001 - 只返回脱敏文本
            return {"ok": False, "status": "error", "error": str(exc)}, HTTPStatus.BAD_REQUEST

    def api_basalt_start(self, provider_id: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        if body.get("confirm") is not True:
            return {"error": "启动 Basalt 服务需要用户确认"}, HTTPStatus.CONFLICT
        from naiba.basalt import BasaltError
        try:
            profile, config = self._basalt_provider(provider_id, body)
            with self._basalt_op_lock:
                freed = ""
                if config.get("stop_comfyui", False):
                    # 只让 ComfyUI 卸载模型释放显存，不杀它的进程；失败不阻止启动，只在提示里说明。
                    try:
                        _result, code = self.comfyui.api_free_models()
                        freed = "已让 ComfyUI 释放显存；" if int(code) < 400 else ""
                    except Exception:  # noqa: BLE001
                        freed = ""
                log_path = Path(self.paths.data_dir) / "basalt" / "logs" / f"basalt-{config.get('port', 8080)}.log"
                result = self.basalt.start(config, log_path=log_path)
            result["message"] = f"{freed}{result.get('message', '')}"
            return result, HTTPStatus.OK
        except (BasaltError, ValueError) as exc:
            return {"ok": False, "status": "failed", "error": str(exc)}, HTTPStatus.BAD_REQUEST
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "status": "failed", "error": f"启动 Basalt 失败：{exc}"}, HTTPStatus.BAD_REQUEST

    def api_basalt_stop(self, provider_id: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        if body.get("confirm") is not True:
            return {"error": "停止 Basalt 服务需要用户确认"}, HTTPStatus.CONFLICT
        from naiba.basalt import BasaltError
        try:
            profile, config = self._basalt_provider(provider_id, body)
            from naiba.basalt import inference_url
            with self._basalt_op_lock:
                active = (self._local_service_active_usage(inference_url(config.get("port") or 8080), loopback=True)
                          if isinstance(body.get("basalt_config"), dict)
                          else self._kvmem_active_usage(str(profile.get("id") or provider_id)))
                if active:
                    return {"ok": False, "status": "blocked", "error": "当前仍有任务使用该 Basalt 配置，请先等待或取消任务",
                            "active_task_ids": active[:20]}, HTTPStatus.CONFLICT
                result = self.basalt.stop(config)
            result["status"] = "stopped"
            return result, HTTPStatus.OK
        except (BasaltError, ValueError) as exc:
            return {"ok": False, "status": "failed", "error": str(exc)}, HTTPStatus.BAD_REQUEST
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "status": "failed", "error": f"停止 Basalt 失败：{exc}"}, HTTPStatus.BAD_REQUEST

    def _strata_config(self, body: dict[str, Any] | None) -> dict[str, Any]:
        # 「本地模型」页里的配置直接带在请求体里（body.strata_config），不依赖任何已保存的供应商。
        draft = (body or {}).get("strata_config")
        if not isinstance(draft, dict):
            raise ValueError("Strata 配置缺失，请先在「设置 → 本地模型」里填写安装目录和模型")
        from naiba.strata import normalize_config
        return normalize_config(draft)

    def api_strata_status(self, body: dict[str, Any] | None = None) -> tuple[dict[str, Any], int]:
        try:
            return self.strata.status(self._strata_config(body)), HTTPStatus.OK
        except Exception as exc:  # noqa: BLE001 - 只返回脱敏文本
            return {"ok": False, "status": "error", "error": str(exc)}, HTTPStatus.BAD_REQUEST

    def api_strata_start(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        if body.get("confirm") is not True:
            return {"error": "启动 Strata 服务需要用户确认"}, HTTPStatus.CONFLICT
        from naiba.strata import StrataError
        try:
            config = self._strata_config(body)
            with self._strata_op_lock:
                freed = ""
                if config.get("stop_comfyui", False):
                    # 只让 ComfyUI 卸载模型释放显存，不杀它的进程；失败不阻止启动，只在提示里说明。
                    try:
                        _result, code = self.comfyui.api_free_models()
                        freed = "已让 ComfyUI 释放显存；" if int(code) < 400 else ""
                    except Exception:  # noqa: BLE001
                        freed = ""
                log_path = Path(self.paths.data_dir) / "strata" / "logs" / f"strata-{config.get('port', 8080)}.log"
                result = self.strata.start(config, log_path=log_path)
            result["message"] = f"{freed}{result.get('message', '')}"
            return result, HTTPStatus.OK
        except (StrataError, ValueError) as exc:
            return {"ok": False, "status": "failed", "error": str(exc)}, HTTPStatus.BAD_REQUEST
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "status": "failed", "error": f"启动 Strata 失败：{exc}"}, HTTPStatus.BAD_REQUEST

    def api_strata_stop(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        if body.get("confirm") is not True:
            return {"error": "停止 Strata 服务需要用户确认"}, HTTPStatus.CONFLICT
        from naiba.strata import StrataError, inference_url
        try:
            config = self._strata_config(body)
            active = self._local_service_active_usage(inference_url(config.get("port") or 8080))
            if active:
                return {"ok": False, "status": "blocked", "error": "当前仍有任务使用该 Strata 配置，请先等待或取消任务",
                        "active_task_ids": active[:20]}, HTTPStatus.CONFLICT
            with self._strata_op_lock:
                result = self.strata.stop(config)
            result["status"] = "stopped"
            return result, HTTPStatus.OK
        except (StrataError, ValueError) as exc:
            return {"ok": False, "status": "failed", "error": str(exc)}, HTTPStatus.BAD_REQUEST
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "status": "failed", "error": f"停止 Strata 失败：{exc}"}, HTTPStatus.BAD_REQUEST

    def _kvmem_provider(self, provider_id: str, body: dict[str, Any] | None = None) -> tuple[dict[str, Any], str]:
        provider_id = str(provider_id or "").strip()
        draft = (body or {}).get("kvmem_deploy")
        if isinstance(draft, dict):
            # 「本地模型」页里的 KVMem 配置（不要求已保存）：拼一份内存里的临时档案走同一套启停逻辑，
            # 校验口径与保存时一致；API Key 留空（本机免 Key），记录最近一次启动参数时也用固定的 id。
            deploy = self.config.normalize_kvmem_deploy(draft)
            profile: dict[str, Any] = {
                "id": "local-deploy-kvmem", "kind": "local", "base_url": deploy["base_url"], "model": "",
                "api_key": "", "service_manager": "kvmem", "service_manager_url": deploy["manager_url"],
                "kvmem_install_dir": deploy["install_dir"],
            }
            if deploy.get("launch_config"):
                profile["kvmem_launch_config"] = deploy["launch_config"]
            return profile, deploy["manager_url"]
        if not provider_id:
            raise ValueError("provider_id 不能为空")
        profile = self.config.profile(f"local:{provider_id}")
        if str(profile.get("service_manager") or "").lower() != "kvmem":
            raise ValueError("该供应商不是 KVMem 管理配置")
        manager_url = str(profile.get("service_manager_url") or "")
        if not manager_url:
            raise ValueError("KVMem 控制台地址未配置")
        return profile, manager_url

    def _kvmem_client(self, provider_id: str, body: dict[str, Any] | None = None):
        from naiba.kvmem import KVMemClient
        profile, manager_url = self._kvmem_provider(provider_id, body)
        return profile, KVMemClient(manager_url, str(profile.get("base_url") or ""),
                                    install_dir=str(profile.get("kvmem_install_dir") or ""))

    def _kvmem_manager_lock(self, manager_url: str) -> threading.RLock:
        with self._kvmem_locks_guard:
            lock = self._kvmem_locks.get(manager_url)
            if lock is None:
                lock = self._kvmem_locks[manager_url] = threading.RLock()
            return lock

    @staticmethod
    def _kvmem_backend_defaults(params: dict[str, Any], client) -> dict[str, Any]:
        """缺省键按所选后端从控制程序草稿补默认值（Vision/Context 等）。

        控制程序只在新草稿上套 ENGINE 默认值，/api/launcher/start 不会补——最小保存
        配置直接启动会丢视觉等模块。草稿后端与配置后端一致才合并；显式保存的键一律
        优先，另一后端的参数绝不混入。
        """
        # 仅使用本次状态校验过的控制台快照；离线摘要不重复请求控制台。
        info = client.console_info
        draft = info.get("draft") if isinstance(info.get("draft"), dict) else {}
        draft_params = draft.get("parameters") if isinstance(draft.get("parameters"), dict) else {}
        if str(draft_params.get("Backend") or "").strip().casefold() != str(params.get("Backend") or "").strip().casefold():
            return dict(params)
        merged = dict(draft_params)
        # 草稿中的旧端口不能覆盖本次推理地址；显式保存的 Port 仍需在启动前核对。
        merged.pop("Port", None)
        merged.update(params)
        merged.pop("ApiKey", None)
        return merged

    def _kvmem_start_config(self, profile: dict[str, Any], manager_url: str, client) -> tuple[dict[str, Any], str]:
        """启动配置取用顺序：供应商明确保存 → 自动记录的最近运行配置 → 控制程序有效草稿。

        完整参数按类型原样使用；旧四项缓存只作有限迁移来源（端口/监听地址由推理
        地址推断，其余交给控制程序默认值）。不拿另一后端的默认值补缺。
        """
        from naiba.kvmem import KVMemError, _port_from_url, read_last_run
        saved = profile.get("kvmem_launch_config")
        if isinstance(saved, dict) and saved.get("schema_version") == 1:
            params = saved.get("parameters")
            if isinstance(params, dict) and str(params.get("Model") or "").strip():
                return {"schema_version": 1, "parameters": self._kvmem_backend_defaults(dict(params), client)}, "provider"
        provider_id = str(profile.get("id") or "")
        record = read_last_run(last_start_path(self.paths.data_dir), provider_id, manager_url)
        if record:
            params = dict(record["config"].get("parameters") or {})
            if record["source"] == "legacy":
                params.setdefault("ListenHost", "127.0.0.1")
                port = _port_from_url(str(profile.get("base_url") or ""))
                if port:
                    params.setdefault("Port", port)
            if str(params.get("Model") or "").strip():
                return {"schema_version": 1, "parameters": params}, record["source"]
        info = client.console_info
        if info:
            draft = info.get("draft") if isinstance(info.get("draft"), dict) else {}
            params = draft.get("parameters") if isinstance(draft.get("parameters"), dict) else {}
            backends = info.get("backends") if isinstance(info.get("backends"), list) else []
            if (isinstance(params, dict) and str(params.get("Model") or "").strip()
                    and str(params.get("Backend") or "") in backends):
                return {"schema_version": 1, "parameters": dict(params)}, "draft"
        raise KVMemError("没有可用的 KVMem 启动配置：请在 Cat Chat 设置里填写 KVMem 安装目录和模型文件路径，"
                         "或通过「读取当前运行配置」导入一次")

    def _kvmem_ensure_console(self, profile: dict[str, Any], manager_url: str, client) -> None:
        """控制地址明确不可达时后台拉起 KVMem 控制程序（不打开窗口）。"""
        from naiba.kvmem import KVMemReadOnly, _nested, _port_from_url, wait_for_console
        install_dir = str(profile.get("kvmem_install_dir") or "").strip()
        if self.kvmem_launcher.owned_running(manager_url):
            handle = self.kvmem_launcher.handle(manager_url) or {}
            install_dir = install_dir or str(handle.get("install") or "")
            info = wait_for_console(client, handle.get("process"), log_path=handle.get("log_path"))
        else:
            if not install_dir:
                raise KVMemError("KVMem 控制程序未运行，且本供应商没有配置安装目录；"
                                 "请在 Cat Chat 设置中填写 KVMem 安装目录后重试")
            port = _port_from_url(manager_url) or 18199
            state_dir = Path(self.paths.data_dir) / "kvmem" / "console-state" / str(port)
            log_path = Path(self.paths.data_dir) / "kvmem" / "console-logs" / f"console-{port}.log"
            process = self.kvmem_launcher.launch(install_dir, manager_url, state_dir=state_dir, log_path=log_path)
            info = wait_for_console(client, process, log_path=log_path)
        backend_root = str(_nested(info if isinstance(info, dict) else {}, "backend_root") or "")
        try:
            match = bool(backend_root) and Path(backend_root).resolve() == Path(install_dir).expanduser().resolve()
        except OSError:
            match = False
        if not match:
            raise KVMemReadOnly("拉起的 KVMem 控制程序与配置的安装目录不一致，请检查设置中的安装目录")

    def api_kvmem_status(self, provider_id: str, body: dict[str, Any] | None = None) -> tuple[dict[str, Any], int]:
        try:
            from naiba.kvmem import KVMemError, KVMemUnreachable
            profile, client = self._kvmem_client(provider_id, body)
            manager_url = client.manager_url
            try:
                status = client.readiness(str(profile.get("model") or ""),
                                          auth_token=str(profile.get("api_key") or ""))
            except KVMemUnreachable:
                # 本机推理口有监听时适配层已返回只读状态，只有未发现监听才允许重新启动。
                status = {"ok": True, "status": "stopped", "raw_status": "console_down", "console_running": False,
                          "backend": "", "model": "", "manager_url": manager_url,
                          "inference_url": client.inference_url}
            status["provider_id"] = str(profile.get("id") or provider_id)
            if status.get("status") in {"ready", "running"}:
                # 就绪后自动记录完整运行参数（不含 ApiKey）；失败不影响状态返回。
                write_last_run(last_start_path(self.paths.data_dir), str(profile.get("id") or ""),
                               manager_url, client.last_active_parameters)
            elif status.get("status") == "stopped" and not status.get("model"):
                # 停止态摘要可使用本供应商保存的配置，顶栏不至于一片空白。
                try:
                    config, _source = self._kvmem_start_config(profile, manager_url, client)
                    params = config.get("parameters") or {}
                    status["backend"] = str(params.get("Backend") or "")[:100]
                    status["model"] = str(params.get("Model") or "")[:300]
                except KVMemError:
                    pass
            return status, HTTPStatus.OK
        except Exception as exc:  # noqa: BLE001 - adapter returns only safe text
            return {"ok": False, "status": "error", "error": str(exc)}, HTTPStatus.BAD_REQUEST

    def _local_service_active_usage(self, base_url: str, *, loopback: bool = False) -> list[str]:
        """检查进行中的任务；本机引擎不能因供应商用了 localhost 别名而被误停。"""
        def endpoint(value: str) -> str:
            url = str(value or "").strip().rstrip("/")
            if loopback:
                local = re.fullmatch(r"(https?)://(?:127\.0\.0\.1|localhost|\[::1\]):(\d+)(?:/v1)?", url, re.I)
                if local:
                    return f"{local[1].lower()}://127.0.0.1:{local[2]}"
            return url

        target = endpoint(base_url)
        if not target:
            return []
        urls = {str(item.get("model_key") or ""): endpoint(item.get("base_url"))
                for item in self.config.model_profiles("local")}
        active: list[str] = []
        for task in self.storage.list_background_tasks(active_only=True, limit=200):
            conversation_id = str(task.get("conversation_id") or "")
            if not conversation_id:
                continue
            conversation = self.storage.get_conversation(conversation_id, include_messages=False) or {}
            if urls.get(str(conversation.get("model_key") or "")) == target:
                active.append(str(task.get("id") or conversation_id))
        return active

    def _kvmem_active_usage(self, provider_id: str) -> list[str]:
        model_key = f"local:{provider_id}"
        active: list[str] = []
        for task in self.storage.list_background_tasks(active_only=True, limit=200):
            conversation_id = str(task.get("conversation_id") or "")
            if not conversation_id:
                continue
            conversation = self.storage.get_conversation(conversation_id, include_messages=False) or {}
            if str(conversation.get("model_key") or "") == model_key:
                active.append(str(task.get("id") or conversation_id))
        return active

    def api_kvmem_start(self, provider_id: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        if body.get("confirm") is not True:
            return {"error": "启动 KVMem 服务需要用户确认"}, HTTPStatus.CONFLICT
        from naiba.kvmem import KVMemReadOnly
        try:
            profile, client = self._kvmem_client(provider_id, body)
            with self._kvmem_manager_lock(client.manager_url):
                return self._kvmem_start_locked(profile, client.manager_url, client)
        except KVMemReadOnly as exc:
            return exc.payload, HTTPStatus.BAD_REQUEST
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "status": "error", "error": str(exc)}, HTTPStatus.BAD_REQUEST

    @staticmethod
    def _kvmem_console_gpus(client) -> list[dict[str, Any]]:
        """控制程序报告的 GPU 清单（uuid/name/显存）；不可达时为空。"""
        info = client.console_info if isinstance(client.console_info, dict) and client.console_info else None
        if info is None:
            try:
                info = client.info()
            except KVMemError:
                return []
        gpus = info.get("gpus") if isinstance(info, dict) and isinstance(info.get("gpus"), list) else []
        return [item for item in gpus if isinstance(item, dict) and str(item.get("uuid") or "").strip()]

    def _kvmem_autofill_gpu(self, params: dict[str, Any], client) -> None:
        """配置没写 Gpu 时自动检测：单卡直接填，多卡/无卡给出能落地的指引。"""
        if str(params.get("Gpu") or "").strip():
            return
        gpus = self._kvmem_console_gpus(client)
        if len(gpus) == 1:
            params["Gpu"] = str(gpus[0].get("uuid") or "")
            return
        if len(gpus) > 1:
            names = "、".join(str(item.get("name") or item.get("uuid") or "")[:40] for item in gpus[:4])
            raise KVMemError(f"检测到 {len(gpus)} 块 GPU（{names}），请在设置里选择一块"
                             "——「读取当前运行配置」会带出候选")
        raise KVMemError("未检测到可用 GPU；请确认显卡驱动与 KVMem 安装目录后重试")

    def _kvmem_start_locked(self, profile: dict[str, Any], manager_url: str, client):
        from naiba.kvmem import KVMemReadOnly, KVMemUnreachable
        try:
            current = client.control_status()
        except KVMemUnreachable:
            self._kvmem_ensure_console(profile, manager_url, client)
            current = client.control_status()
        if current.get("status") in {"ready", "running"}:
            return {**current, "accepted": False, "message": "KVMem 模型已在运行"}, HTTPStatus.OK
        if current.get("status") == "starting":
            # 有序锁只串行本进程；控制程序自己加载中时不能重复提交第二个模型进程。
            return {**current, "accepted": False, "status": "starting",
                    "message": "KVMem 模型正在加载，请等待当前启动完成"}, HTTPStatus.OK
        config, source = self._kvmem_start_config(profile, manager_url, client)
        params = dict(config.get("parameters") or {})
        port = params.setdefault("Port", client.inference_port)
        if str(port).strip() != str(client.inference_port):
            raise KVMemReadOnly("KVMem 启动参数中的端口与推理地址不一致，请核对后重试", status="port_mismatch")
        self._kvmem_autofill_gpu(params, client)
        api_key = str(profile.get("api_key") or "")
        if api_key and not str(params.get("ApiKey") or "").strip():
            params["ApiKey"] = api_key
        client.start({"schema_version": 1, "parameters": params})
        # 自动记录本次完整参数（不含 ApiKey）；失败不阻断已受理的启动。
        write_last_run(last_start_path(self.paths.data_dir), str(profile.get("id") or ""),
                       manager_url, params)
        return {"ok": True, "accepted": True, "status": "starting",
                "message": "已请求启动 KVMem 模型，等待就绪",
                "summary": {
                    "backend": str(params.get("Backend") or "")[:100] or current.get("backend"),
                    "model": str(params.get("Model") or "")[:300] or current.get("model"),
                    "actual_port": params.get("Port") or current.get("actual_port"),
                    "config_source": source,
                }}, HTTPStatus.ACCEPTED

    def api_kvmem_stop(self, provider_id: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        if body.get("confirm") is not True:
            return {"error": "停止 KVMem 服务需要用户确认"}, HTTPStatus.CONFLICT
        from naiba.kvmem import KVMemReadOnly
        try:
            profile, client = self._kvmem_client(provider_id, body)
            with self._kvmem_manager_lock(client.manager_url):
                # 排队等锁期间也可能开始新任务，拿到锁后再按原来的地址或供应商口径检查。
                active = (self._local_service_active_usage(str(profile.get("base_url") or ""), loopback=True)
                          if isinstance(body.get("kvmem_deploy"), dict) else self._kvmem_active_usage(provider_id))
                if active:
                    return {"ok": False, "status": "blocked", "error": "当前仍有任务使用该 KVMem 配置，请先等待或取消任务",
                            "active_task_ids": active[:20]}, HTTPStatus.CONFLICT
                return self._kvmem_stop_locked(profile, client.manager_url, client)
        except KVMemReadOnly as exc:
            return exc.payload, HTTPStatus.BAD_REQUEST
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "status": "error", "error": str(exc)}, HTTPStatus.BAD_REQUEST

    def _kvmem_has_remembered_config(self, profile: dict[str, Any], manager_url: str, model: str) -> bool:
        """当前模型参数是否已有其他可靠来源（明确保存的配置或既有的完整记录）。"""
        saved = profile.get("kvmem_launch_config")
        if isinstance(saved, dict) and isinstance(saved.get("parameters"), dict):
            if str(saved["parameters"].get("Model") or "").strip() == model:
                return True
        record = read_last_run(last_start_path(self.paths.data_dir), str(profile.get("id") or ""), manager_url)
        if record and str(record["config"].get("parameters", {}).get("Model") or "").strip() == model:
            return True
        return False

    def _kvmem_stop_locked(self, profile: dict[str, Any], manager_url: str, client):
        current = client.control_status()
        if current.get("status") in {"stopped", "failed"}:
            return {**current, "accepted": False, "message": "KVMem 模型已经停止"}, HTTPStatus.OK
        if current.get("status") == "starting":
            return {"ok": False, "status": "busy",
                    "error": "KVMem 模型正在加载，请等待启动完成或失败后再停止"}, HTTPStatus.CONFLICT
        # 停止前保存当前完整运行配置；保存不成功且没有其他已记住的完整参数时，
        # 明确拒绝停止，避免静默丢掉可恢复参数。
        params = client.last_active_parameters
        warning = ""
        if params and str(params.get("Model") or "").strip():
            model = str(params.get("Model") or "").strip()
            if not write_last_run(last_start_path(self.paths.data_dir), str(profile.get("id") or ""),
                                  manager_url, params):
                if self._kvmem_has_remembered_config(profile, manager_url, model):
                    warning = "停止前保存运行配置失败，恢复时将使用已保存的配置"
                else:
                    raise KVMemError("停止前无法保存当前运行配置（写入失败），为避免丢失参数未执行停止；"
                                     "请检查数据目录磁盘后重试，或改用 KVMem 控制台停止")
        result = client.stop()
        if result.get("state") != "stopped":
            # 控制程序没有确认模型进程退出，不能报成功。
            return {"ok": False, "status": "stopping",
                    "error": "KVMem 未确认模型已退出，请稍后刷新状态确认"}, HTTPStatus.BAD_REQUEST
        payload = {"ok": True, "status": "stopped", "accepted": True,
                   "message": "已停止 KVMem 托管模型并释放其显存"}
        if warning:
            payload["warning"] = warning
        return payload, HTTPStatus.ACCEPTED

    def api_kvmem_capture(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """读取控制程序当前运行配置或默认参数，回填设置表单；不启动模型。"""
        from naiba.kvmem import KVMemClient, KVMemReadOnly, validate_manager_url
        try:
            manager_url = validate_manager_url(str(body.get("manager_url") or ""))
            install_dir = str(body.get("install_dir") or "").strip()
            client = KVMemClient(manager_url, str(body.get("base_url") or ""), install_dir=install_dir)
            with self._kvmem_manager_lock(manager_url):
                probe = client.probe()
                if probe.get("kind") == "foreign":
                    raise KVMemReadOnly(probe.get("error") or "控制地址被其他程序占用")
                if probe.get("kind") == "unreachable":
                    if body.get("base_url") or (body.get("confirm") is True and install_dir):
                        client.check_unreachable()
                    if body.get("confirm") is not True:
                        return {"ok": False, "needs_confirm": True,
                                "error": "KVMem 控制程序未运行。需要后台拉起它来读取默认参数（不会启动模型）"}, HTTPStatus.CONFLICT
                    if not install_dir:
                        raise KVMemError("控制程序未运行，且没有填写安装目录；请先填写安装目录再读取")
                    self._kvmem_ensure_console({"kvmem_install_dir": install_dir}, manager_url, client)
                capture = client.capture()
        except KVMemReadOnly as exc:
            return exc.payload, HTTPStatus.BAD_REQUEST
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST
        return {"ok": True, **capture}, HTTPStatus.OK

    def api_update_provider_pricing(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """只改一张卡片的三档单价（用量统计页「费用单价」弹层）。

        与 ``api_upsert_model_profile`` 分开：定价弹层只提交 ``id`` / ``kind`` /
        ``pricing``，**不接受**其它连接字段——否则「改价」这条路径会顺带覆盖
        base_url / api_key（前端手里根本没有真 Key）。三档全空 = 清除定价。
        """
        try:
            result = self.config.set_provider_pricing(
                str(body.get("id") or ""),
                str(body.get("kind") or "online"),
                body.get("pricing"),
            )
        except LookupError as exc:
            return {"error": str(exc)}, HTTPStatus.NOT_FOUND
        except (ValueError, TypeError) as exc:
            return {"error": str(exc)}, HTTPStatus.BAD_REQUEST
        return result, HTTPStatus.OK

    def api_reasoning_efforts(self, model_key: str, model_name: str = "") -> tuple[dict[str, Any], int]:
        """Return the selectable reasoning options resolved for one exact model profile."""
        from naiba.llm.thinking import resolve_thinking

        key = str(model_key or "").strip()
        name = str(model_name or "").strip()
        if not key:
            return {"options": ["auto", "off", "low", "medium", "high"], "source": "legacy"}, HTTPStatus.OK
        try:
            profile = self.config.profile(key)
            if name:
                profile = apply_model_override(profile, name)
            else:
                default_name = str(profile.get("model") or "").strip()
                if default_name:
                    profile = apply_model_override(profile, default_name)
                    name = default_name
        except (LookupError, ValueError) as exc:
            return {"error": str(exc)}, HTTPStatus.NOT_FOUND
        from naiba.llm.work_effort import selectable_efforts
        preset = resolve_thinking(profile)
        return {
            "options": selectable_efforts(preset),
            "source": str(preset.get("source") or "none"),
            "preset": str(preset.get("id") or "unknown"),
            "model": str(profile.get("model") or name),
        }, HTTPStatus.OK

    def api_update_provider_model_override(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """只改一张供应商卡片下单个模型的独立参数（上下文、最大输出、温度、思考等级、视觉能力）。"""
        try:
            result = self.config.set_provider_model_override(
                str(body.get("id") or ""),
                str(body.get("kind") or "online"),
                str(body.get("model_name") or ""),
                body.get("override"),
            )
        except LookupError as exc:
            return {"error": str(exc)}, HTTPStatus.NOT_FOUND
        except (ValueError, TypeError) as exc:
            return {"error": str(exc)}, HTTPStatus.BAD_REQUEST
        return result, HTTPStatus.OK

    def api_upsert_workspace(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        name = str(body.get("name") or "").strip()
        raw_dir = str(body.get("dir") or "").strip()
        if not name:
            return {"error": "工作区名称不能为空"}, HTTPStatus.BAD_REQUEST
        if not raw_dir:
            return {"error": "工作区目录不能为空"}, HTTPStatus.BAD_REQUEST
        try:
            resolved_dir = self.config.resolve_workspace_dir(raw_dir)
            self.config.ensure_workspace_writable(resolved_dir)
        except (OSError, ValueError) as exc:
            return {"error": str(exc)}, HTTPStatus.BAD_REQUEST
        workspaces = list(self.config.data.get("workspaces", []))
        if any(str(ws.get("name") or "").strip() == name for ws in workspaces):
            return {"error": "工作区名称已存在"}, HTTPStatus.BAD_REQUEST
        workspaces.append({"name": name, "dir": raw_dir})
        try:
            self.config.update_settings({"workspaces": workspaces})
        except (ValueError, TypeError) as exc:
            return {"error": str(exc)}, HTTPStatus.BAD_REQUEST
        return {"workspaces": self.config.data.get("workspaces", [])}, HTTPStatus.OK

    def api_delete_workspace(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        name = str(body.get("name") or "").strip()
        raw_dir = str(body.get("dir") or "").strip()
        workspaces = list(self.config.data.get("workspaces", []))
        new_list = [
            ws for ws in workspaces
            if not (
                str(ws.get("name") or "").strip() == name
                or (raw_dir and str(ws.get("dir") or "").strip() == raw_dir)
            )
        ]
        removed_names = [
            str(ws.get("name") or "").strip()
            for ws in workspaces
            if ws not in new_list
        ]
        if not removed_names:
            # 注册表中没有匹配项：若调用方仍给了名称，允许归档该名称下的对话（处理遗留分组）。
            if not name:
                return {"error": "工作区不存在"}, HTTPStatus.NOT_FOUND
            removed_names = [name]
        self.config.update_settings({"workspaces": new_list})
        # 已删除工作区下的对话归档到「未分组」，避免残留分组。
        for ws_name in removed_names:
            if ws_name:
                self.storage.clear_workspace_group(ws_name)
        return {"workspaces": self.config.data.get("workspaces", [])}, HTTPStatus.OK

    def api_update_runtime_settings(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        if "data_dir" in body:
            requested = self.config.resolve_data_dir(str(body.get("data_dir") or "data"))
            if requested != self.paths.data_dir.resolve() and self.storage.list_background_tasks(active_only=True):
                return {"error": "存在活动任务，请先等待完成或取消后再切换数据目录"}, HTTPStatus.CONFLICT
        settings = self.config.update_settings(body)
        # 代理设置变更即时生效：重建统一网络入口的 opener，无需重启。
        net_io.configure(self.config.data.get("proxy"))
        # 「更新代理」是独立的 scoped 覆盖项：单独注入，不覆盖全局策略。
        self.updater.configure_proxy(self.config.data.get("update_proxy"))
        model_key = str(body.get("model_key") or body.get("default_model_key") or "").strip()
        if model_key and not any(key in body for key in NEW_CONVERSATION_DEFAULT_FIELDS):
            self.config.set_default_model_key(model_key)
            settings = self.config.public()
        self.executor.command_timeout = int(self.config.data.get("command_timeout", 120))
        self.executor.set_permission_mode(str(self.config.data.get("permission_mode", "confirm")))
        # 工作区变更：仅影响新任务；已运行后台任务继续使用其启动时的快照路径。
        if "workspace_dir" in body:
            self.executor.workspace = self.config.resolve_workspace_dir()
        # QQ 渠道配置变更即时生效：开关/端口/口令/白名单都按新配置重建监听，
        # 否则用户「保存了但没反应」，只能靠重启才发现。
        if "onebot" in body:
            try:
                self.onebot.restart()
            except Exception:  # noqa: BLE001 - 渠道重启失败只记状态，不改设置保存结果
                logger.exception("QQ 渠道重启失败")
            settings["onebot"] = onebot_public(self.config.data.get("onebot"))
            settings["onebot_status"] = self.onebot.status()
        return (
            {
                "settings": settings,
                "default_model_key": self.config.default_model_key(),
                "resolved_workspace_dir": str(self.config.resolve_workspace_dir()),
                "resolved_data_dir": str(self.config.resolve_data_dir()),
                **self._cache_bytes_payload(),
                "restart_required": (
                    ("data_dir" in body and self.config.resolve_data_dir() != self.paths.data_dir.resolve())
                    or ("host" in body and str(self.config.data.get("host")) != self.listener_host)
                ),
                "network_access": network_access_status(
                    self.listener_host,
                    int(self.config.data.get("port", 8765)),
                ),
                "proxy_state": net_io.proxy_state(),
            },
            HTTPStatus.OK,
        )

    def _reply(self, payload: Any, status: int = HTTPStatus.OK) -> tuple[dict[str, Any], int]:
        """传输层应答约定：返回 (payload, status) 供 http 层直发（3.4.3 下沉约定）。"""
        return payload, status

    def _confirm_tool(self, body: dict[str, Any]) -> None:
        confirm_id = str(body.get("confirm_id") or "").strip()
        run_id = str(body.get("run_id") or "").strip()
        if not confirm_id or not run_id:
            return self._reply({"error": "run_id 和 confirm_id 不能为空"}, HTTPStatus.BAD_REQUEST)
            return
        # 计划 2026-10-01 §3.4：allow_run=False 表示「只允许这一次」；缺省（含旧前端）
        # 对围栏来源确认按「允许本轮继续执行后续操作」处理（否则连续任务会退化成反复点确认）。
        # 计划 §2.3：只接受 JSON true/false。字符串 "false"、0/1、数组、对象一律 400——
        # 它们经 bool() 转换后可能变成 True，把 Run 级授权**静默放大**到整轮。
        allow_run = body.get("allow_run")
        if allow_run is not None and not isinstance(allow_run, bool):
            return self._reply(
                {"error": "allow_run 必须是布尔值（true/false）"}, HTTPStatus.BAD_REQUEST
            )
            return
        # Do not hold the browser's approval request open while a generation,
        # command or MCP action runs for minutes. The owning Run keeps waiting
        # for the real result through the confirmation condition.
        result_pair = self.runs.confirm_tool_async(run_id, confirm_id, allow_run)
        if result_pair is None:
            return self._reply({"error": "确认请求不属于该运行或已失效"}, HTTPStatus.CONFLICT)
            return
        success, result = result_pair
        return self._reply({"success": success, "result": result})

    def _delete_skill(self, body: dict[str, Any]) -> None:
        skill_id = str(body.get("skill_id") or "").strip()
        if not skill_id:
            return self._reply({"error": "skill_id 不能为空"}, HTTPStatus.BAD_REQUEST)
        mode = str(body.get("mode") or "recycle").strip().lower()
        if mode not in {"recycle", "permanent"}:
            return self._reply({"error": "删除方式无效"}, HTTPStatus.BAD_REQUEST)
        return self._delete_skill_by_id(skill_id, permanently=mode == "permanent")

    def _skill_delete_must_hide(self, skill: dict[str, Any]) -> bool:
        """同一 Skill 是否由多个目录（或打包内置目录）同时提供。

        这种 Skill 不能只搬走其中一个副本：另一个副本会让它在列表里立刻"复活"，
        表现为「点了删除却没删掉」。此时统一按 id 隐藏（可在「已隐藏」里恢复），
        一次点击即从列表消失，且重启后不会回来。
        """
        if skill.get("duplicate_dirs"):
            return True
        return str(skill.get("id") or "") in self.catalog.bundled_skill_ids()

    def _remove_bundled_managed_copy(self, skill_id: str, permanently: bool) -> dict[str, Any] | None:
        """Remove the managed copy of a bundled Skill while leaving the package source intact."""
        managed_dir = self.config.resolve_managed_skills_dir()
        managed_catalog = SkillCatalog([managed_dir], sources=["managed"])
        managed_skill = managed_catalog.by_id().get(skill_id)
        if not managed_skill:
            return None
        return delete_skill(
            skill_id,
            str(self.paths.data_dir / "skills_recycle"),
            [],
            str(managed_dir),
            skills_by_id={skill_id: managed_skill},
            permanently=permanently,
        )

    def _delete_skill_by_id(self, skill_id: str, permanently: bool = False) -> None:
        """Delete a managed Skill, or persistently hide a bundled/external/shared Skill.

        Physical deletion is restricted to application-managed files. Bundled and external
        sources remain hidden by id; bundled Skills also discard their managed copy.
        """
        skills = self.catalog.by_id()
        skill = skills.get(skill_id)
        if not skill:
            return self._reply({"error": "Skill 不存在"}, HTTPStatus.NOT_FOUND)
        root = Path(str(skill.get("root") or skill.get("path") or "")).expanduser().resolve()
        if not root.exists():
            return self._reply({"error": "Skill 目录不存在"}, HTTPStatus.NOT_FOUND)
        agents = self.config.public_agents()
        must_hide = skill.get("source") != "managed" or self._skill_delete_must_hide(skill)
        if must_hide:
            managed_copy = None
            if skill_id in self.catalog.bundled_skill_ids():
                try:
                    managed_copy = self._remove_bundled_managed_copy(skill_id, permanently)
                except Exception as exc:  # noqa: BLE001
                    return self._reply({"error": f"处理内置 Skill 的托管副本失败：{exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR)
                if managed_copy and not managed_copy.get("success"):
                    return self._reply({"error": managed_copy.get("error", "处理托管副本失败")}, HTTPStatus.BAD_REQUEST)
            self.config.hide_skill(skill_id)
            self.catalog.hidden_ids.add(skill_id)
            result = {
                "success": True,
                "skill_id": skill_id,
                "name": str(skill.get("name") or ""),
                "hidden": True,
                "recycled_to": managed_copy.get("recycled_to") if managed_copy else None,
                "permanently_deleted": bool(managed_copy and managed_copy.get("permanently_deleted")),
                "managed_copy_removed": bool(managed_copy),
                "cleaned_agent_refs": [
                    str(agent.get("id"))
                    for agent in agents
                    if skill_id in agent.get("skill_ids", [])
                ],
            }
        else:
            # 传真实托管目录（而非 root.parent）：托管 Skill 的 root 应位于其下；若 root 恰等于
            # 托管目录本身（历史遗留的散装 SKILL.md），底层会退化为只回收定义文件，绝不整目录搬走。
            managed_dir = self.config.resolve_managed_skills_dir()
            recycle_dir = self.paths.data_dir / "skills_recycle"
            try:
                result = delete_skill(
                    skill_id,
                    str(recycle_dir),
                    agents,
                    str(managed_dir),
                    skills_by_id=skills,
                    permanently=permanently,
                )
            except Exception as exc:  # noqa: BLE001
                return self._reply({"error": f"删除失败：{exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR)
            if not result.get("success"):
                return self._reply({"error": result.get("error", "删除失败")}, HTTPStatus.BAD_REQUEST)
            if result.get("hidden"):
                self.config.hide_skill(skill_id)
                self.catalog.hidden_ids.add(skill_id)
        updated_agents = remove_skill_references(skill_id, agents)
        for agent in updated_agents:
            if agent.get("id") in built_in_agent_ids():
                continue
            try:
                self.config.upsert_agent(agent)
            except Exception:  # noqa: BLE001
                pass
        # 彻底删除后覆盖层条目已无主：立即清掉（回收/隐藏的保留，恢复后别名备注还在）。
        if result.get("permanently_deleted"):
            try:
                self.skill_overrides.remove(skill_id)
            except Exception:  # noqa: BLE001 - 清理失败不影响删除结果
                logger.exception("清理已删除 Skill 的覆盖层失败")
        return self._reply(
            {
                "ok": True,
                "recycled_to": result.get("recycled_to"),
                "hidden": bool(result.get("hidden")),
                "permanently_deleted": bool(result.get("permanently_deleted")),
                "managed_copy_removed": bool(result.get("managed_copy_removed")),
                "cleaned_agent_refs": result.get("cleaned_agent_refs", []),
                "skills": self.catalog.scan(),
                "agents": self.config.public_agents(),
                "hidden_skills": self._hidden_skill_entries(),
                "recycled_skills": self._recycled_skill_entries(),
            }
        )

    def _clear_skill_recycle(self, _body: dict[str, Any]) -> None:
        result = clear_skill_recycle(self.paths.data_dir / "skills_recycle")
        if not result.get("success"):
            return self._reply({"error": result.get("error", "清空回收目录失败")}, HTTPStatus.BAD_REQUEST)
        return self._reply({"ok": True, "deleted": result.get("deleted", 0)})

    def _recycled_skill_entries(self) -> list[dict[str, str]]:
        return list_skill_recycle(self.paths.data_dir / "skills_recycle")

    def _restore_skill_recycle(self, body: dict[str, Any]) -> None:
        result = restore_skill_recycle_entry(
            str(body.get("entry") or ""),
            self.paths.data_dir / "skills_recycle",
            self.config.resolve_managed_skills_dir(),
        )
        if not result.get("success"):
            return self._reply({"error": result.get("error", "恢复 Skill 失败")}, HTTPStatus.BAD_REQUEST)
        restored = Path(str(result["restored_to"])).resolve()
        for skill in SkillCatalog([restored], sources=["managed"]).scan():
            skill_id = str(skill.get("id") or "")
            if skill_id:
                self.config.unhide_skill(skill_id)
                self.catalog.hidden_ids.discard(skill_id)
        return self._reply({
            "ok": True,
            "skills": self.catalog.scan(),
            "hidden_skills": self._hidden_skill_entries(),
            "recycled_skills": self._recycled_skill_entries(),
        })

    def _edit_message(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """删除指定消息及其之后所有消息，供"从该处重新编辑对话"使用。

        前端随后会携带新内容调用 /api/chat 重发一轮，因此这里只负责截断。
        """
        conversation_id = str(body.get("conversation_id") or "")
        message_id = str(body.get("message_id") or "")
        if not conversation_id or not message_id:
            return self._reply({"error": "conversation_id 和 message_id 不能为空"}, HTTPStatus.BAD_REQUEST)
        # 重发会先截断再提交。仅校验编辑后仍需的附件，允许用户移除或替换失效文件。
        if MESSAGE_EDIT_PATHS in body:
            check, status = self.api_check_uploads(body)
            if status != HTTPStatus.OK:
                return check, status
            if check["missing"]:
                return self._reply({"error": "附件已清理或不可用，原对话已保留。请移除附件或重新上传。"},
                                   HTTPStatus.CONFLICT)
        try:
            removed, metadata = self.storage.truncate_from_user_message(conversation_id, message_id)
        except ActiveRunError as exc:
            return self._reply({"error": str(exc), "active_run_id": exc.run_id}, HTTPStatus.CONFLICT)
        except GoalConflict as exc:
            return self._reply({"error": str(exc)}, HTTPStatus.CONFLICT)
        except LookupError as exc:
            return self._reply({"error": str(exc)}, HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            return self._reply({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
        return self._reply({
            "ok": True,
            "removed": removed,
            **({"append_revision": True, "revision_of_message_id": message_id} if metadata.get('append_revision') else {}),
            "attachments": metadata.get("attachments") or [],
            # 文件夹索引与附件同源：编辑后重发要把它们一起还给输入区（见 04-messages.js）。
            "folder_indexes": metadata.get("folder_indexes") or [],
        })

    # ---- 侧栏「全文搜索」/「分支导航」/「删除单条消息」的 UI 直读接口 ----
    # 三个都返回 ``(payload, status)``，由 http.py 直接 ``self._json(*...)`` 透传：
    # 与 api_create_conversation / api_update_conversation_settings 同一形态。
    def api_search_messages(self, params: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """全文搜索（只读，不进模型上下文）。

        ``limit`` 默认 30、上限 50，越界即夹紧而不报错——它是 UI 的展示意图，不是契约；
        ``q`` 为空是 400（空查询会白扫一遍全库且结果毫无意义）；
        ``conversation_id`` 给了但不存在是 404，避免前端把「搜不到」误读成「这个会话没命中」。
        """
        query = _query_first(params, "q").strip()
        if not query:
            return {"error": "q 不能为空"}, HTTPStatus.BAD_REQUEST
        raw_limit = _query_first(params, "limit").strip()
        try:
            limit = int(raw_limit) if raw_limit else 30
        except ValueError:
            return {"error": "limit 必须是整数"}, HTTPStatus.BAD_REQUEST
        conversation_id = _query_first(params, "conversation_id").strip()
        try:
            return (
                self.storage.search_messages(query, conversation_id=conversation_id, limit=limit),
                HTTPStatus.OK,
            )
        except LookupError as exc:
            return {"error": str(exc)}, HTTPStatus.NOT_FOUND

    def api_branch_chain(self, conversation_id: str) -> tuple[dict[str, Any], int]:
        """该会话所属的分支链（源 + 兄弟分支，或自己的全部分支）。只读。"""
        if not conversation_id:
            return {"error": "conversation_id 不能为空"}, HTTPStatus.BAD_REQUEST
        try:
            return self.storage.branch_chain(conversation_id), HTTPStatus.OK
        except LookupError as exc:
            return {"error": str(exc)}, HTTPStatus.NOT_FOUND

    def api_delete_message(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """删除一条消息（``mode="single"``）或一整轮（``mode="turn"``），回传撤销快照。"""
        conversation_id = str(body.get("conversation_id") or "")
        message_id = str(body.get("message_id") or "")
        if not conversation_id or not message_id:
            return {"error": "conversation_id 和 message_id 不能为空"}, HTTPStatus.BAD_REQUEST
        mode = str(body.get("mode") or "single")
        try:
            return self.storage.delete_message(conversation_id, message_id, mode), HTTPStatus.OK
        except LookupError as exc:
            return {"error": str(exc)}, HTTPStatus.NOT_FOUND
        except ValueError as exc:
            return {"error": str(exc)}, HTTPStatus.BAD_REQUEST

    def api_restore_messages(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """撤销删除：按快照把消息原样插回（``messages`` 为 ``/api/messages/delete`` 的 ``removed``）。"""
        conversation_id = str(body.get("conversation_id") or "")
        if not conversation_id:
            return {"error": "conversation_id 不能为空"}, HTTPStatus.BAD_REQUEST
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            return {"error": "messages 必须是非空数组"}, HTTPStatus.BAD_REQUEST
        try:
            return self.storage.restore_messages(conversation_id, messages), HTTPStatus.OK
        except LookupError as exc:
            return {"error": str(exc)}, HTTPStatus.NOT_FOUND
        except ValueError as exc:
            return {"error": str(exc)}, HTTPStatus.BAD_REQUEST

    def _hidden_skill_entries(self) -> list[dict[str, Any]]:
        """返回当前被隐藏（命中 hidden_skill_ids，但不带隐藏过滤扫描得到）的 Skill 条目。"""
        hidden_ids = set(self.config.get_hidden_skill_ids())
        if not hidden_ids:
            return []
        try:
            all_skills = SkillCatalog(
                list(self.catalog.directories),
                hidden_ids=[],
                package_dir=self.catalog.package_dir,
                sources=list(self.catalog.sources or []),
                override_merger=self.skill_overrides.apply_to_entries,
            ).scan()
        except Exception:  # noqa: BLE001 - 隐藏列表只是展示信息，不应让扫描失败
            return []
        return [
            {**item, "hidden": True}
            for item in all_skills
            if str(item.get("id") or "") in hidden_ids
        ]

    # ---- Skill 用户覆盖层（别名/备注，Skills 管理页改版 §1.2）----

    def api_skill_override(self, skill_id: str, body: dict[str, Any]) -> tuple[dict[str, Any], HTTPStatus]:
        """PATCH /api/skills/{skill_id}/override：设置/清除单条别名与备注。

        别名与备注只改展示层：不进注入 prompt、不改 id/ref（守门见
        tests/test_skill_overrides.py）。未知 skill_id 返回 404。
        """
        skill_id = str(skill_id or "").strip()
        skill = self.catalog.by_id().get(skill_id) if skill_id else None
        if not skill:
            return {"error": "Skill 不存在"}, HTTPStatus.NOT_FOUND
        try:
            entry = self.skill_overrides.set_override(
                skill_id,
                alias=body.get("alias"),
                note=body.get("note"),
            )
        except ValueError as exc:
            return {"error": str(exc)}, HTTPStatus.BAD_REQUEST
        except OSError as exc:
            return {"error": f"保存覆盖层失败：{exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR
        return {"ok": True, "skill_id": skill_id, "override": entry}, HTTPStatus.OK

    def _prune_skill_overrides(self, skills: list[dict[str, Any]]) -> None:
        """扫描后清理已不存在的 skill_id 残留条目（失败不阻断）。"""
        prune = getattr(self.skill_overrides, "prune_missing", None)
        if not callable(prune):
            return
        try:
            prune({str(item.get("id") or "") for item in skills})
        except Exception:  # noqa: BLE001 - 残留清理是尽力而为
            logger.exception("清理 Skill 覆盖层残留失败")

    def _skills_payload(self) -> list[dict[str, Any]]:
        """scan + 残留覆盖层清理（bootstrap 时机调用一次，不在每轮 chat 扫描上挂钩）。"""
        with startup_step("skills_scan"):
            skills = self.catalog.scan()
        with startup_step("skills_prune"):
            self._prune_skill_overrides(skills)
        return skills

    def _install_dir(self, body: dict[str, Any]) -> None:
        raw = str(body.get("dir") or "").strip()
        try:
            resolved = self.config.add_skills_dir(raw)
        except ValueError as exc:
            return self._reply({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        self.catalog.add_directory(raw)
        skills = self.catalog.scan()
        return self._reply({"dir": str(resolved), "configured": self.config.get_skills_dirs(), "skills": skills})

    def _parse_character_card(self, body: dict[str, Any]) -> None:
        """解析 SillyTavern 角色卡 PNG，返回归一化的人设 system_prompt 文本。"""
        encoded = str(body.get("data") or "")
        if "," in encoded and encoded.startswith("data:"):
            encoded = encoded.split(",", 1)[1]
        try:
            data = base64.b64decode(encoded, validate=True)
        except ValueError:
            return self._reply({"error": "文件内容不是有效 Base64"}, HTTPStatus.BAD_REQUEST)
            return
        if len(data) > 80 * 1024 * 1024:
            return self._reply({"error": "角色卡文件不能超过 80 MB"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            return
        try:
            result = parse_sillytavern_card(data)
        except ValueError as exc:
            return self._reply({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        # Every successful character-card parse is also preserved as an
        # independent reusable prompt.  This does not touch any conversation;
        # callers may still decide whether to copy the returned text into the
        # currently open settings draft.
        filename = Path(str(body.get("name") or "")).name
        fallback_title = Path(filename).stem.strip()
        title = str((result.get("meta") or {}).get("name") or "").strip() or fallback_title or "未命名角色"
        try:
            result["preset"] = self.config.add_conversation_prompt_preset(
                title, str(result.get("system_prompt") or ""), "character_card"
            )
        except ValueError:
            # A card without a usable normalized prompt remains a successful
            # parse response for old clients, but must not create an entry.
            pass
        return self._reply(result)

    def _provider_models(self, body: dict[str, Any]) -> None:
        try:
            provider = self._resolve_model_profile(body)
            try:
                return self._reply({"models": self.models.list_online_models(provider)})
            except ModelServiceUnreachable:
                # 由 KVMem / Basalt 托管的本地服务没启动是正常状态：返回空目录并标明服务离线，
                # 前端据此静默处理，不再每次弹「无法连接」。其他供应商仍按真实错误上报。
                manager = str(provider.get("service_manager") or "").strip().lower()
                if not manager:
                    raise
                return self._reply({"models": [], "service_offline": True, "service_manager": manager})
        except Exception as exc:
            proxy_note = (net_io.proxy_state().get("note") or "").strip()
            suffix = f"（外部请求：{proxy_note}）" if proxy_note else ""
            return self._reply({"error": f"{exc}{suffix}"}, HTTPStatus.BAD_REQUEST)

    def _provider_profile(self, body: dict[str, Any]) -> dict[str, Any]:
        provider = dict(body)
        if provider.get("id") and not provider.get("api_key"):
            stored = next(
                (item for item in self.config.data.get("providers", []) if item.get("id") == provider["id"]),
                None,
            )
            if stored:
                provider = {
                    **stored,
                    **{
                        key: value for key, value in provider.items()
                        if key != "api_key" or bool(value)
                    },
                }
        request_format = str(provider.get("request_format") or "openai_chat").strip().lower()
        provider["kind"] = (
            str(provider.get("kind") or "").strip().lower()
            if str(provider.get("kind") or "").strip().lower() in VALID_MODEL_KINDS
            else _infer_kind_for_request_format(request_format)
        )
        explicit_images = provider.get("supports_images")
        provider["supports_images_explicit"] = (
            explicit_images if isinstance(explicit_images, bool) else None
        )
        return provider

    def _first_turn_info(self, conversation_id: str) -> dict[str, Any] | None:
        """会话首轮「第一轮发送上下文」（系统提示词原文 + 工具集 + 模型/技能信息）。

        数据来源：会话级 `conversations.first_turn` 列（分支对话会继承、清空已结束任务不丢）；
        v16 之前的老会话该列为空，回退读最早 chat run 快照里的 first_turn 键。
        都没有时返回 None，前端不显示折叠卡；旧版落盘结构（prompt 字段而非 system）
        在此归一兼容——前端仅认 system。
        """
        info = self.storage.conversation_first_turn(conversation_id)
        if info is None:
            snapshot = self.storage.first_chat_run_snapshot(conversation_id)
            legacy = snapshot.get("first_turn") if isinstance(snapshot, dict) else None
            info = legacy if isinstance(legacy, dict) and legacy else None
        if not isinstance(info, dict) or not info:
            return None
        if not info.get("system") and info.get("prompt"):
            info = {**info, "system": str(info.get("prompt") or "")}
        return info

    def _reject_tool(self, body: dict[str, Any]) -> None:
        confirm_id = str(body.get("confirm_id") or "").strip()
        run_id = str(body.get("run_id") or "").strip()
        if not confirm_id or not run_id:
            return self._reply({"error": "run_id 和 confirm_id 不能为空"}, HTTPStatus.BAD_REQUEST)
            return
        result_pair = self.runs.reject_tool(run_id, confirm_id)
        if result_pair is None:
            return self._reply({"error": "确认请求不属于该运行或已失效"}, HTTPStatus.CONFLICT)
            return
        success, result = result_pair
        return self._reply({"success": success, "result": result})

    def _remove_install_dir(self, body: dict[str, Any]) -> None:
        raw = str(body.get("dir") or "").strip()
        if not raw:
            return self._reply({"error": "目录路径不能为空"}, HTTPStatus.BAD_REQUEST)
            return
        configured = self.config.remove_skills_dir(raw)
        self.catalog.remove_directory(raw)
        return self._reply({"configured": configured, "skills": self.catalog.scan()})

    def _resolve_model_profile(self, body: dict[str, Any]) -> dict[str, Any]:
        """优先用 model_key 解析，缺失时回退到内联 provider（兼容旧调用）。"""
        model_key = str(body.get("model_key") or "").strip()
        if model_key:
            return self.config.profile(model_key)
        return self._provider_profile(body)

    def _test_provider(self, body: dict[str, Any]) -> None:
        try:
            provider = self._resolve_model_profile(body)
            result = self.models.complete(
                provider,
                [
                    {"role": "system", "content": "你是连接测试助手。直接回答，不要调用工具。"},
                    {"role": "user", "content": "只回复 OK"},
                ],
                {"temperature": 0, "max_tokens": 128, "stream": False, "connection_test": True, "lock_label": "连接测试"},
            )
            capability_resolver = getattr(self.vision, "brain_image_capability", None)
            capability = (
                capability_resolver(provider, probe_if_unknown=True)
                if callable(capability_resolver)
                else {
                    "supported": bool(self.vision.brain_supports_images(provider)),
                    "confirmed": False,
                    "source": "model_name",
                }
            )
            return self._reply({
                "ok": True,
                "response": result,
                "supports_images": bool(capability.get("supported")),
                "capability_confirmed": bool(capability.get("confirmed")),
                "capability_source": str(capability.get("source") or "model_name"),
                "proxy_state": net_io.proxy_state(),
            })
        except Exception as exc:
            proxy_note = (net_io.proxy_state().get("note") or "").strip()
            suffix = f"（外部请求：{proxy_note}）" if proxy_note else ""
            return self._reply({"ok": False, "error": f"{exc}{suffix}"}, HTTPStatus.BAD_REQUEST)

    def _unhide_skill(self, body: dict[str, Any]) -> None:
        skill_id = str(body.get("skill_id") or "").strip()
        if not skill_id:
            return self._reply({"error": "skill_id 不能为空"}, HTTPStatus.BAD_REQUEST)
            return
        self.config.unhide_skill(skill_id)
        self.catalog.hidden_ids.discard(skill_id)
        return self._reply({
            "ok": True,
            "skills": self.catalog.scan(),
            "hidden_skills": self._hidden_skill_entries(),
        })

    def _unload_provider(self, body: dict[str, Any]) -> None:
        try:
            model_key = str(body.get("model_key") or "").strip()
            provider = self.config.profile(model_key)
            result = self.models.unload_local_model(provider)
            return self._reply({"ok": True, **result})
        except Exception as exc:
            return self._reply({"error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def _upload(self, body: dict[str, Any]) -> None:
        # 兼容回退：旧 JSON(base64) 格式不再接受，统一走 multipart 流式
        # （http.py _upload_request → _upload_spooled）。
        return self._reply({"error": "上传接口已升级为 multipart 流式，请刷新页面后重试"}, HTTPStatus.BAD_REQUEST)

    def api_set_agent_avatar(
        self, agent_id: str, raw: bytes
    ) -> tuple[dict[str, Any], int]:
        """设置 Agent 自定义头像：中心裁切正方形 → WebP 落盘 → 写回 agents[].avatar。

        头像是 Agent 级资源（用该 Agent 的会话统一显示），与 uploads 缓存分离存放，
        不受"未被引用即清理"的影响；换图会删掉上一份文件。
        """
        agent = self.config.get_agent(str(agent_id or "").strip())
        if not agent:
            return {"error": "Agent 不存在"}, HTTPStatus.NOT_FOUND
        try:
            name = store_agent_avatar(
                self._paths.data_dir,
                str(agent.get("id") or ""),
                raw,
                previous=str(agent.get("avatar") or ""),
            )
            saved = self.config.upsert_agent({**agent, "avatar": name})
        except ValueError as exc:
            return {"error": str(exc)}, HTTPStatus.BAD_REQUEST
        return {"ok": True, "agent": saved}, HTTPStatus.OK

    def api_read_agent_avatar(self, name: str) -> tuple[bytes, int] | tuple[dict[str, Any], int]:
        """读取头像文件字节（http.py 直接写响应体）。"""
        data = read_agent_avatar(self._paths.data_dir, name)
        if data is None:
            return {"error": "头像不存在"}, HTTPStatus.NOT_FOUND
        return data, HTTPStatus.OK

    # ---- 应用图标（托盘 + 桌面窗口）：落 app_dir，重启生效（见 storage/app_icon.py） ----
    def api_set_app_icon(self, raw: bytes) -> tuple[dict[str, Any], int]:
        """上传并启用自定义应用图标；图片不合法/落盘失败一律 400 + 中文文案。"""
        try:
            store_app_icon(self._paths.app_dir, raw)
        except ValueError as exc:
            return self._reply({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
        return self._reply({"ok": True, "custom": True})

    def api_clear_app_icon(self) -> tuple[dict[str, Any], int]:
        """恢复默认图标（只删 `custom-icon.*`，内置 `icon.ico` 不动）。"""
        try:
            clear_app_icon(self._paths.app_dir)
        except ValueError as exc:
            return self._reply({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
        return self._reply({"ok": True, "custom": False})

    def app_icon_status(self) -> dict[str, Any]:
        """图标状态：自定义是否生效（前端据此决定「恢复默认」是否可点）。"""
        return {"custom": has_custom_app_icon(self._paths.app_dir)}

    def api_read_app_icon(self) -> tuple[bytes, int] | tuple[dict[str, Any], int]:
        """当前生效图标的 PNG 字节（自定义优先，否则内置 icon.ico 转出），供弹窗预览。"""
        data = read_app_icon_png(self._paths.app_dir, self._paths.resource_dir)
        if not data:
            return {"error": "图标不可用"}, HTTPStatus.NOT_FOUND
        return data, HTTPStatus.OK

    def _upload_spooled(self, spool_path: str, original_name: str) -> tuple[dict[str, Any], int]:
        """multipart 流式上传的落库入口：http.py 完成协议解析后调用。

        spool_path 为传输层临时文件（.part），本方法负责读入 → 内容级去重 →
        分日目录落盘 → 图片压缩/缩略图 → 清理 spool。
        """
        spool = Path(spool_path)
        try:
            data = spool.read_bytes()
        except OSError as exc:
            spool.unlink(missing_ok=True)
            return {"error": f"上传临时文件读取失败：{exc}"}, HTTPStatus.BAD_REQUEST
        finally:
            spool.unlink(missing_ok=True)
        if len(data) > 80 * 1024 * 1024:
            return {"error": "单个文件不能超过 80 MB"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE
        imaging = dict(self.config.data.get("imaging") or {}) if getattr(self, "config", None) else {}
        result = store_uploaded_file(data, original_name, self._paths.data_dir, imaging)
        # 上传后触发 uploads 的**后台**清理（A：异步，不再同步挂在响应里）。
        # 此前这一步同步跑完才回响应：缓存超限时一轮判定要几十秒（509 组 × 2 条 LIKE
        # 全表扫 118MB metadata），用户看到的是"上传 78 秒"。响应里的 `clean_pending`
        # 只表示"本轮启动了/登记了后台清理"，**不是**"这次上传变慢是清理造成的"。
        # 阈值只按 uploads 判定；generated 有自己的阈值与触发点（产物落盘时）。
        clean_pending = self._trigger_cache_clean(
            SCOPE_UPLOADS,
            # 本次刚落盘的附件无条件保留：它此刻还没落库（引用保护对它无效），
            # 只有保护窗口 + 这条显式保护能拦住"上传即被清理"。
            protect_paths=[p for p in (result.get("path"), result.get("thumb_path")) if p],
        )
        return {**result, "clean_pending": clean_pending}, HTTPStatus.OK

    def _upload_comfyui_spooled(self, spool_path: str, original_name: str) -> tuple[dict[str, Any], int]:
        """造梦机输入媒体落库（计划 §5.3）：字节保真进 uploads + 后台清理触发。

        与通用上传的差别：ComfyUI 输入媒体要**原样**进工作流（重编码会改变生成
        结果），imaging 传「保留原图」配置——主文件字节不动，缩略图照常生成供
        参数表单预览。只收图片/视频/音频扩展名，其他类型直接拒绝。
        """
        spool = Path(spool_path)
        try:
            data = spool.read_bytes()
        except OSError as exc:
            spool.unlink(missing_ok=True)
            return {"error": f"上传临时文件读取失败：{exc}"}, HTTPStatus.BAD_REQUEST
        finally:
            spool.unlink(missing_ok=True)
        if len(data) > 80 * 1024 * 1024:
            return {"error": "单个文件不能超过 80 MB"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE
        suffix = Path(original_name or "").suffix.lower()
        if suffix not in MEDIA_EXTS:
            return {"error": "只支持图片、视频或音频文件"}, HTTPStatus.BAD_REQUEST
        result = store_uploaded_file(data, original_name, self._paths.data_dir,
                                     {"image_upload_original": True})
        clean_pending = self._trigger_cache_clean(
            SCOPE_UPLOADS,
            # 本次刚落盘的文件无条件保留：还没被任务引用，引用保护对它无效。
            protect_paths=[p for p in (result.get("path"), result.get("thumb_path")) if p],
        )
        return {**result, "clean_pending": clean_pending}, HTTPStatus.OK

    def _upload_labeler_spooled(self, spool_path: str, original_name: str) -> tuple[dict[str, Any], int]:
        """打标器专用 multipart 落库：原图留存 + 不去重缓存副本（labeler.api_upload）。

        与通用上传的唯一差别在落库语义；uploads 的后台清理触发完全一致——
        打标缓存副本同样占 uploads 额度，落盘后同样要保护刚写入的文件。
        """
        payload, status = self.labeler.api_upload(spool_path, original_name)
        if status == HTTPStatus.OK and isinstance(payload, dict):
            clean_pending = self._trigger_cache_clean(
                SCOPE_UPLOADS,
                protect_paths=[p for p in (payload.get("path"), payload.get("thumb_path")) if p],
            )
            payload["clean_pending"] = clean_pending
        return payload, status

    # ---- 缓存清理（uploads / generated 分开；自动路径异步、手动路径同步） ----

    def _cache_bytes_payload(self) -> dict[str, int]:
        """缓存字节数（分目录 + 合计），仅供设置和显式统计使用。"""
        data_dir = self._paths.data_dir
        with startup_step("uploads"):
            uploads_bytes = cache_scope_bytes(data_dir, SCOPE_UPLOADS)
        with startup_step("generated"):
            generated_bytes = cache_scope_bytes(data_dir, SCOPE_GENERATED)
        return {
            "image_cache_bytes": uploads_bytes + generated_bytes,
            "uploads_cache_bytes": uploads_bytes,
            "generated_cache_bytes": generated_bytes,
        }

    def cache_clean_limit_mb(self, scope: str) -> int:
        """该 scope 的自动清理阈值（MB）：0 = 关闭该目录的自动清理（两个目录各自独立）。"""
        imaging = dict(self.config.data.get("imaging") or {}) if getattr(self, "config", None) else {}
        key, default = (
            ("auto_clean_limit_mb", 256)
            if scope == SCOPE_UPLOADS
            else ("generated_clean_limit_mb", 512)
        )
        try:
            value = int(imaging.get(key, default))
        except (TypeError, ValueError):
            value = default
        return max(0, value)

    def cache_clean_limit_bytes(self, scope: str) -> int:
        return self.cache_clean_limit_mb(scope) * 1024 * 1024

    def api_imaging_stats(self) -> dict[str, Any]:
        """缓存统计（设置页 / 前端轮询）：分目录字节数 + 每个 scope 最近一次清理的如实回报。

        `cache_clean[scope]` 里可能出现 `unreachable` / `referenced_bytes` / `error`：
        前两者用于解释"为什么清理腾不出空间"，后者是失败状态（**不伪装成清理完成**）。
        只在真跑过清理之后才有——不做"打开设置页就全表扫一遍"的昂贵动作。
        """
        with self._cache_clean_state_lock:
            reports = {key: dict(value) for key, value in self._cache_clean_reports.items()}
        return {**self._cache_bytes_payload(), "cache_clean": reports}

    def _latest_run_usage(self, run_id: str) -> dict[str, Any] | None:
        latest = getattr(self.storage, "latest_run_usage", None)
        if callable(latest):
            return latest(run_id)
        # 旧存储适配器只有正向事件接口。每次只保留最近的有效汇总，绝不叠加快照。
        result = None
        after = 0
        batch = self.storage.list_run_events(run_id)
        while batch:
            for event in reversed(batch):
                summary = event_billing(event)
                if summary:
                    result = summary
                    break
            cursor = int(batch[-1].get("sequence") or 0)
            if cursor <= after:
                break
            after = cursor
            try:
                batch = self.storage.list_run_events(run_id, after=after)
            except TypeError as exc:
                if "after" not in str(exc):
                    raise
                break  # 更早的适配器只接受 run_id，一次返回全部事件。
        return result

    def record_compaction_usage(
        self, *, conversation_id: str, profile: dict[str, Any], attempts: list[UsageObservation],
        run_id: str = "", operation_id: str = "", generator: str = "summary",
    ) -> None:
        """一次整理单独入账；同一操作重传累计 attempts 不覆盖主 run，也不新增对话轮次。"""
        from uuid import uuid4

        billing = compaction_billing(attempts)
        if not billing:
            return
        detail = billing["detail"]
        status = "failed" if detail["failed_requests"] == billing["requests"] else "completed"
        if attempts[-1].get("reason") == "cancelled":
            status = "cancelled"
        detail.update(generator=generator, source_run_id=run_id, status=status)
        model_key = usage_model_key(profile)
        identity = f"{conversation_id}:{run_id}:{operation_id or uuid4().hex}"
        self.storage.record_usage({
            "run_id": f"compaction:{hashlib.sha256(identity.encode()).hexdigest()}",
            "kind": USAGE_COMPACTION_KIND, "conversation_id": conversation_id,
            "model_key": model_key, "model_name": profile.get("model") or profile.get("model_name") or "",
            **billing,
        })

    def record_run_usage(
        self,
        run_id: str,
        usage: dict[str, Any] | None = None,
        message_id: str = "",
        model_key: str = "",
        model_name: str = "",
    ) -> None:
        """把一次 run/job 的用量汇总落进 usage_records 台账（``record_usage``）。

        ``usage`` 未传时反查本 run 最后一条有效累计快照。新版 billing 还含未回报和
        失败发送；旧 usage 使用逐次明细求和，不能把多个累计事件再相加。

        维度字段：conversation_id/kind/agent_id 从 background_tasks 行取；model_key/
        model_name 优先用调用方传值（subagent 有现成 profile），否则从 run 快照取
        （chat/plan_execute 的快照里有）。**任何异常只记日志、不阻断收尾**——用量
        记录是统计旁路，和 `_write_back_media` 同容错语义，绝不影响回答本身。
        """
        try:
            summary = usage if isinstance(usage, dict) else self._latest_run_usage(run_id)
            if not isinstance(summary, dict) or not summary:
                return
            tokens = tokens_from_summary(summary)
            if not (tokens.get("requests") or tokens.get("input_tokens") or tokens.get("output_tokens")):
                # 一次请求都没发出去（首请求前即取消/失败）：不落空行。
                return
            key = str(model_key or summary.get("model_key") or "").strip()
            name = str(model_name or summary.get("model_name") or "").strip()
            snapshot: dict[str, Any] = {}
            if not key or not name:
                try:
                    snapshot = self.storage.get_run_snapshot(run_id) or {}
                except Exception:  # noqa: BLE001 - 快照读不到时维度字段留空即可
                    snapshot = {}
                key = key or str(snapshot.get("model_key") or "")
                if not key and snapshot.get("provider_id"):
                    key = f"online:{snapshot['provider_id']}"
                if not name:
                    name = str(snapshot.get("model_name") or "").strip()
            task = self.storage.get_background_task(run_id) or {}
            if not key:
                # 会话回退：subagent 等 Job 的快照是 job_spec（没有 model 字段），
                # 它们用的就是会话当前模型——从会话行取（chat run 在上一步已命中快照）。
                try:
                    conversation = self.storage.get_conversation(
                        str(task.get("conversation_id") or ""), include_messages=False
                    ) or {}
                except Exception:  # noqa: BLE001 - 同上，维度字段拿不到就留空
                    conversation = {}
                key = str(conversation.get("model_key") or "")
                if not key and conversation.get("provider_id"):
                    key = f"online:{conversation['provider_id']}"
                if not name:
                    name = str(conversation.get("model_name") or "").strip()
            record: dict[str, Any] = {
                "run_id": run_id,
                "conversation_id": str(task.get("conversation_id") or ""),
                "message_id": str(message_id or ""),
                "kind": str(task.get("kind") or "chat"),
                "model_key": key,
                "model_name": name,
                "agent_id": str(task.get("agent_id") or ""),
                "detail": {**(summary.get("detail") or {}), "status": task.get("status")},
                **tokens,
                "created_at": int(time.time() * 1000),
            }
            self.storage.record_usage(record)
        except Exception:  # noqa: BLE001 - 用量记录失败绝不能打断 run 收尾
            logger.exception("用量记录失败（不阻断收尾）：run=%s", run_id)

    def _provider_pricing_for_key(self, model_key: str) -> dict[str, Any] | None:
        """按 model_key 找供应商的三档单价（只取 pricing，绝不外泄 api_key 等私有字段）。"""
        kind, _, provider_id = str(model_key or "").partition(":")
        if not provider_id:
            return None
        for provider in self.config.public_providers():
            if str(provider.get("id") or "") == provider_id and (str(provider.get("kind") or "") or "online") == kind:
                pricing = provider.get("pricing")
                return pricing if isinstance(pricing, dict) else None
        return None

    def _provider_name_for_key(self, model_key: str) -> str:
        """model_key（kind:provider_id）→ 供应商显示名；查不到返回空串（孤儿，前端归「已删除的 API」）。"""
        kind, _, provider_id = str(model_key or "").partition(":")
        if not provider_id:
            return ""
        for provider in self.config.public_providers():
            if str(provider.get("id") or "") == provider_id and (str(provider.get("kind") or "") or "online") == kind:
                return str(provider.get("name") or "")
        return ""

    @staticmethod
    def _usage_cost_rows(rows: list[dict[str, Any]], pricing_of: Any) -> tuple[list[dict[str, Any]], int]:
        """给一组用量行（by_model / by_day 粒度）算费用与未定价轮次。

        返回 (costs 多币种合计, unpriced_turns)。多币种**不混加**：同一数组里
        按币种分行；未定价（供应商没设单价）的轮次如实计数，前端提示
        「N 轮未设单价，未计入费用」。显式把单价设为 0 视为已定价（免费）。
        """
        costs: dict[str, float] = {}
        unpriced_turns = 0
        for row in rows:
            cost = cost_for(row, pricing_of(str(row.get("model_key") or "")))
            if cost:
                costs[cost["currency"]] = costs.get(cost["currency"], 0.0) + float(cost["amount"])
            else:
                unpriced_turns += max(0, int(row.get("turns") or 0))
        return (
            [{"currency": name, "amount": round(amount, 6)} for name, amount in sorted(costs.items())],
            unpriced_turns,
        )

    @staticmethod
    def _merge_usage_counts(bucket: dict[str, Any], row: dict[str, Any]) -> None:
        for name in ("turns", "requests", "input_tokens", "cached_tokens", "output_tokens",
                     "total_tokens", "uncached_tokens", *USAGE_COUNTER_KEYS):
            if row.get(name) is not None:
                bucket[name] = bucket.get(name, 0) + max(0, int(row[name]))

    def _fold_usage_bucket_rows(
        self, rows: list[dict[str, Any]], pricing_of
    ) -> list[dict[str, Any]]:
        """把「桶×模型」粒度行折叠成桶级单行（计价后再折，多币种不混加）。

        目前只服务 by_day（天级明细表）。桶键统一放在 ``day`` 字段。费用按
        当前单价逐行计算后按币种累加；未定价模型只计用量不计费。
        """
        folded: dict[str, dict[str, Any]] = {}
        for row in rows:
            key = str(row.get("day") or "")
            bucket = folded.setdefault(key, {
                "day": key, "turns": 0, "requests": 0, "input_tokens": 0, "cached_tokens": 0,
                "output_tokens": 0, "total_tokens": 0, "uncached_tokens": 0, "costs": {},
            })
            self._merge_usage_counts(bucket, row)
            cost = cost_for(row, pricing_of(str(row.get("model_key") or "")))
            if cost:
                bucket["costs"][cost["currency"]] = bucket["costs"].get(cost["currency"], 0.0) + float(cost["amount"])
        folded_rows = []
        for key in sorted(folded, reverse=True):
            bucket = folded[key]
            bucket["costs"] = [
                {"currency": name, "amount": round(amount, 6)}
                for name, amount in sorted(bucket["costs"].items())
            ]
            folded_rows.append(bucket)
        return folded_rows

    def api_usage_stats(self, params: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """用量与费用统计（只读）。``days`` 默认 30、夹紧 [1,365]——它是 UI 的
        展示意图，越界夹紧不报错（同搜索 limit 口径）；``model_key`` 可选，给了
        就只统计该模型。``bucket`` 是分桶粒度（``day`` 默认 | ``hour``，非法值
        显式报错）；``since``/``until``（毫秒）都给时覆盖 days 窗口（自定义范围），
        必须成对出现且 since < until。响应恒带 ``by_model``（一行一模型）、
        ``by_provider``（一行一 API 供应商，前端切换视图共用一次请求）与
        ``by_bucket``（**桶×模型**行，逐行带 cost/priced/provider_name——前端
        分析视图按维度自行拆系列；``by_day`` 恒为折叠后的天级单行、保持旧版
        兼容）。费用恒按**当前单价**重算（不落价格快照，§五.12）。
        """
        raw_days = _query_first(params, "days").strip()
        try:
            days = int(raw_days) if raw_days else 30
        except ValueError:
            return {"error": "days 必须是整数"}, HTTPStatus.BAD_REQUEST
        days = max(1, min(days, 365))
        bucket = _query_first(params, "bucket").strip().lower() or "day"
        if bucket not in {"day", "hour"}:
            return {"error": "bucket 必须是 day 或 hour"}, HTTPStatus.BAD_REQUEST
        raw_since = _query_first(params, "since").strip()
        raw_until = _query_first(params, "until").strip()
        custom_window: tuple[int, int] | None = None
        if raw_since or raw_until:
            try:
                since_val = int(raw_since) if raw_since else 0
                until_val = int(raw_until) if raw_until else 0
            except ValueError:
                return {"error": "since/until 必须是毫秒整数"}, HTTPStatus.BAD_REQUEST
            if since_val <= 0 or until_val <= 0 or since_val >= until_val:
                return {"error": "since/until 必须成对出现且 since < until"}, HTTPStatus.BAD_REQUEST
            custom_window = (since_val, until_val)
        model_key = _query_first(params, "model_key").strip()
        now_ms = int(time.time() * 1000)
        if custom_window is not None:
            since, until = custom_window
        else:
            since = now_ms - days * 86_400_000
            until = 0
        stats = self.storage.usage_stats(since, until_ms=until, model_key=model_key, bucket=bucket)
        pricing_of = self._provider_pricing_for_key
        totals_costs, totals_unpriced = self._usage_cost_rows(stats["by_model"], pricing_of)
        by_model = []
        for row in stats["by_model"]:
            pricing = pricing_of(str(row.get("model_key") or ""))
            by_model.append(
                {
                    **row,
                    "cost": cost_for(row, pricing),
                    "priced": isinstance(pricing, dict) and any(
                        field in pricing for field in ("input_per_million", "cached_input_per_million", "output_per_million")
                    ),
                }
            )
        # by_day / by_bucket 都是「桶×模型」粒度：逐行计价后折叠成桶级单行
        # （多币种不混加）。折叠是同一份逻辑，两个粒度共用。
        by_day = self._fold_usage_bucket_rows(stats["by_day"], pricing_of)
        # by_bucket 例外：**不折叠**，保持「桶×模型」行透传（逐行按当前单价算
        # cost/priced、补 provider_name）。分析视图的前端要按「模型 | 供应商」
        # 两个维度自行拆系列，折叠成桶级单行就拆不动了；天级明细表继续用折叠
        # 后的 by_day。行数 = 有数据的桶×模型组合，小时粒度下通常远小于满矩阵。
        by_bucket = []
        for row in stats["by_bucket"]:
            key = str(row.get("model_key") or "")
            pricing = pricing_of(key)
            by_bucket.append(
                {
                    **row,
                    "cost": cost_for(row, pricing),
                    "priced": isinstance(pricing, dict) and any(
                        field in pricing for field in ("input_per_million", "cached_input_per_million", "output_per_million")
                    ),
                    "provider_name": self._provider_name_for_key(key) or "已删除的 API",
                }
            )
        # by_provider：按「API 供应商」聚合（前端「模型 | API 供应商」切换的数据源，
        # 恒带、切换不二次请求）。model_key 的 kind:provider_id 前缀即供应商身份；
        # 同一供应商的多条模型行合并（费用按币种累加、不混加），供应商已删/改 id 的
        # 孤儿行归入「已删除的 API」，台账不丢数。
        by_provider_rows: dict[tuple[str, str], dict[str, Any]] = {}
        for row in by_model:
            key = str(row.get("model_key") or "")
            kind, _, provider_id = key.partition(":")
            ident = (kind or "online", provider_id or key or "?")
            prow = by_provider_rows.setdefault(ident, {
                "provider_id": provider_id or key,
                "provider_name": self._provider_name_for_key(key) or "已删除的 API",
                "turns": 0, "requests": 0, "input_tokens": 0, "cached_tokens": 0,
                "output_tokens": 0, "total_tokens": 0, "uncached_tokens": 0,
                "costs": {}, "priced": False,
            })
            self._merge_usage_counts(prow, row)
            cost = row.get("cost")
            if isinstance(cost, dict):
                prow["costs"][cost["currency"]] = prow["costs"].get(cost["currency"], 0.0) + float(cost["amount"])
            if row.get("priced"):
                prow["priced"] = True
        by_provider = []
        for ident in sorted(by_provider_rows, key=lambda k: -int(by_provider_rows[k]["total_tokens"])):
            prow = by_provider_rows[ident]
            prow["costs"] = [
                {"currency": name, "amount": round(amount, 6)}
                for name, amount in sorted(prow["costs"].items())
            ]
            by_provider.append(prow)
        local = time.localtime()
        today_start = int(time.mktime((local.tm_year, local.tm_mon, local.tm_mday, 0, 0, 0, 0, 0, -1)) * 1000)
        today_stats = self.storage.usage_stats(today_start, model_key=model_key)
        today_costs, today_unpriced = self._usage_cost_rows(today_stats["by_model"], pricing_of)
        return self._reply(
            {
                "days": days,
                "since": since,
                "until": until,
                "bucket": bucket,
                "totals": {
                    **stats["totals"],
                    "costs": totals_costs,
                    "unpriced_turns": totals_unpriced,
                },
                "today": {
                    **today_stats["totals"],
                    "costs": today_costs,
                    "unpriced_turns": today_unpriced,
                },
                USAGE_BY_KIND: stats.get(USAGE_BY_KIND, []),
                "by_model": by_model,
                "by_provider": by_provider,
                "by_day": by_day,
                "by_bucket": by_bucket,
                "first_record_at": stats["first_record_at"],
            }
        )

    def _on_generated_cached(self) -> None:
        """产物落进 data/generated 后的回调（MediaCollector 写盘成功后调用）。

        generated 此前没有自己的触发点（自动清理唯一入口是"上传"），只生成不上传时
        再大也永不清；这里补上它自己的触发。
        """
        try:
            self._trigger_cache_clean(SCOPE_GENERATED)
        except Exception as exc:  # noqa: BLE001 - 采集链路的副作用绝不打断工具执行
            logger.warning("generated 缓存清理触发失败：%s", exc)

    def _referenced_cache_keys(self, scopes: Iterable[str], *, include_history: bool = False) -> set[str]:
        """批量保护范围与删除前的 _upload_path_in_use 一致。"""
        try:
            self.storage.prune_orphan_message_traces()
        except Exception:  # noqa: BLE001 - 回收失败不得阻断普通缓存统计
            logger.exception("回收孤儿 message trace 失败，按保守策略继续扫描")
        roots = [cache_scope_dir(self._paths.data_dir, item) for item in scopes]
        keys = self.storage.referenced_cache_paths(roots, active_only=include_history)
        crews = getattr(self, 'crews', None)
        if crews is not None:
            keys.update(crews.store.referenced_upload_paths())
        studio = getattr(self, "studio", None)
        if studio is not None:
            try:
                # 工作台任务引用的图片同样受保护；批量集合漏判时还有
                # `_upload_path_in_use` 的单文件复核兜住（方向只会是"多留"）。
                keys.update(studio.referenced_upload_paths())
            except (OSError, ValueError):
                pass
        labeler = getattr(self, "labeler", None)
        if labeler is not None:
            try:
                # 打标器活跃/可继续任务引用的图片（同一条引用保护口径）。
                keys.update(labeler.referenced_upload_paths())
            except (OSError, ValueError):
                pass
        comfyui = getattr(self, "comfyui", None)
        if comfyui is not None:
            try:
                # 造梦机任务仍引用的输入媒体（排队/执行/可重试都保护）。
                keys.update(comfyui.referenced_upload_paths())
            except (OSError, ValueError):
                pass
        background = str(((self.config.data.get("chat_background") or {}).get("image") or "")).strip()
        if background:
            key = normalized_path_key(background)
            if key:
                # 背景图路径只写在 config.json 里（不是消息附件），批量集合与单文件
                # LIKE 复核都查不到它，必须在这里显式补进来。
                keys.add(key)
        return keys

    def _trigger_cache_clean(
        self, scope: str, protect_paths: Iterable[str] = ()
    ) -> bool:
        """按 scope 判定阈值并**异步**启动清理；返回是否启动/登记了本轮清理。"""
        limit = self.cache_clean_limit_bytes(scope)
        if limit <= 0:
            return False
        try:
            if cache_scope_bytes(self._paths.data_dir, scope) <= limit:
                return False
        except OSError:
            return False
        return self._start_cache_clean(scope, protect_paths=protect_paths)

    def _start_cache_clean(
        self, scope: str, protect_paths: Iterable[str] = (), trigger: str = "auto"
    ) -> bool:
        """登记并（如当前无人在跑）启动后台清理。

        占锁期间的新触发**按 scope 登记**（连同必须保留的路径），由当前轮跑完后复查补跑；
        直接丢弃最后一次触发会让"刚上传的那批"永远等不到清理。
        """
        with self._cache_clean_state_lock:
            bucket = self._cache_clean_pending.setdefault(scope, set())
            bucket.update(str(item) for item in protect_paths if str(item or "").strip())
        if _CACHE_CLEAN_LOCK.acquire(blocking=False):
            threading.Thread(
                target=self._cache_clean_worker,
                args=(scope, trigger),
                name="naiba-cache-clean",
                daemon=True,
            ).start()
        return True

    def _cache_clean_worker(self, scope: str, trigger: str) -> None:
        """后台清理主循环：跑完当前 scope 后复查待清理登记并补跑，最后释放进程内锁。"""
        holding = True
        current, current_trigger = scope, trigger
        try:
            while True:
                with self._cache_clean_state_lock:
                    protect = sorted(self._cache_clean_pending.pop(current, set()))
                report = self._run_cache_clean_once(current, protect, current_trigger)
                if report is not None:
                    with self._cache_clean_state_lock:
                        self._cache_clean_reports[current] = report
                # 先放锁再复查：否则"放锁 → 新触发登记 → 拿不到锁"这一小段会丢掉触发。
                _CACHE_CLEAN_LOCK.release()
                holding = False
                with self._cache_clean_state_lock:
                    nxt = next(
                        (item for item in CACHE_SCOPES if item in self._cache_clean_pending), ""
                    )
                if not nxt:
                    return
                if not _CACHE_CLEAN_LOCK.acquire(blocking=False):
                    # 有别人（手动清理）接手：登记项留给它之后的轮次或下一次触发。
                    return
                holding = True
                current, current_trigger = nxt, "auto"
        except Exception as exc:  # noqa: BLE001 - 后台清理绝不能让线程静默死掉
            logger.warning("后台缓存清理异常：scope=%s error=%s", current, exc)
        finally:
            if holding:
                try:
                    _CACHE_CLEAN_LOCK.release()
                except RuntimeError:
                    pass

    def _run_cache_clean_once(
        self, scope: str, protect_paths: Iterable[str], trigger: str
    ) -> dict[str, Any] | None:
        """跑一轮某个 scope 的清理；未超阈值时返回 None（不产生"清理结果"）。"""
        limit = self.cache_clean_limit_bytes(scope)
        report: dict[str, Any] = {
            "scope": scope,
            "trigger": trigger,
            "ts": int(time.time()),
            "limit_mb": limit // (1024 * 1024),
        }
        if limit <= 0:
            report["skipped"] = "disabled"
            return report
        try:
            if cache_scope_bytes(self._paths.data_dir, scope) <= limit:
                return None
            cleaned = _clean_uploads_cache(
                limit=limit,
                data_dir=self._paths.data_dir,
                referenced_checker=self._upload_path_in_use,
                protect_paths=protect_paths,
                scope=scope,
                referenced_keys=self._referenced_cache_keys([scope]),
            )
        except (OSError, ValueError) as exc:
            # 失败必须留下可查询的状态，不能伪装成"清理完成"。
            logger.warning("缓存清理失败：scope=%s error=%s", scope, exc)
            report["error"] = str(exc)
            return report
        report.update(cleaned)
        return report

    def _upload_path_in_use(self, target: Path, *, include_history: bool = False) -> bool:
        """删除前复核。仅在明确清理历史时跳过非活动会话，背景图、协作和工作台始终受保护。"""
        try:
            if self.storage.upload_path_referenced(target, active_only=include_history):
                return True
            crews = getattr(self, 'crews', None)
            if crews is not None and crews.store.upload_in_use(target):
                return True
        except (OSError, ValueError):
            return True  # 判定不了时宁可保留（与清理侧同向）
        # 工作台任务（带图生成 / 图片反推）仍引用的图片同样不许删：Studio 任务记录在
        # data_dir/studio/tasks，不在消息库里，storage 的引用判定看不到它们。
        studio = getattr(self, "studio", None)
        if studio is not None:
            try:
                # Studio 的键走真实路径：记录里的图片写入时已 resolve()，扫描到的 target 可能是
                # 8.3 短名，词法键会让同一文件两种写法对不上（与 naiba/studio/images.py 同口径）。
                if resolved_path_key(target) in studio.referenced_upload_paths():
                    return True
            except (OSError, ValueError):
                return True  # 判定不了时宁可保留
        labeler = getattr(self, "labeler", None)
        if labeler is not None:
            try:
                if normalized_path_key(target) in labeler.referenced_upload_paths():
                    return True
            except (OSError, ValueError):
                return True  # 判定不了时宁可保留
        comfyui = getattr(self, "comfyui", None)
        if comfyui is not None:
            try:
                if normalized_path_key(target) in comfyui.referenced_upload_paths():
                    return True
            except (OSError, ValueError):
                return True  # 判定不了时宁可保留
        background = self.config.data.get("chat_background") or {}
        image = str(background.get("image") or "").strip()
        if not image:
            return False
        try:
            return Path(image).expanduser().resolve() == target.resolve()
        except (OSError, ValueError):
            return True

    def api_open_cache_folder(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """只打开当前实例的固定缓存目录，不接受客户端路径或目录联接。"""
        scope = body.get("scope")
        if set(body) != {"scope"} or scope not in CACHE_SCOPES:
            return {"error": "请选择上传缓存或产物缓存"}, HTTPStatus.BAD_REQUEST
        try:
            target = self._paths.data_dir.resolve() / scope
            target.mkdir(exist_ok=True)
            if target.resolve(strict=True) != target:
                return {"error": "缓存目录指向其他位置，无法打开"}, HTTPStatus.FORBIDDEN
            open_folder(target)
        except OSError as exc:
            return {"error": f"无法打开缓存文件夹：{exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR
        return {"ok": True}, HTTPStatus.OK

    def api_clean_image_cache(self, scope: str = "", *, mode: str = "") -> tuple[dict[str, Any], int]:
        """显式清理指定目录，不受自动阈值限制。旧请求无 mode，仍按阈值清理未引用文件。"""
        scope = str(scope or "").strip()
        if scope and scope not in CACHE_SCOPES:
            return {"error": f"未知的缓存范围：{scope}"}, HTTPStatus.BAD_REQUEST
        if mode not in ("", CACHE_CLEAN_UNUSED, CACHE_CLEAN_INCLUDE_HISTORY) or (mode and not scope):
            return {"error": "请指定有效的清理方式和缓存目录"}, HTTPStatus.BAD_REQUEST
        include_history = mode == CACHE_CLEAN_INCLUDE_HISTORY
        if not _CACHE_CLEAN_LOCK.acquire(blocking=False):
            return {"busy": True, "message": "正在清理，请稍后再试"}, HTTPStatus.OK
        try:
            targets = [scope] if scope else list(CACHE_SCOPES)
            results: dict[str, dict[str, Any]] = {}
            for item in targets:
                default_mb = 256 if item == SCOPE_UPLOADS else 512
                limit = 0 if mode else (self.cache_clean_limit_bytes(item) or default_mb * 1024 * 1024)
                try:
                    protected = self._referenced_cache_keys([item], include_history=include_history)
                    # 已发到历史的文件可立即清理，刚上传待发或尚未写回的产物仍受保护。
                    history = self.storage.referenced_cache_paths(
                        [cache_scope_dir(self._paths.data_dir, item)]
                    ) if include_history else None
                    cleaned = _clean_uploads_cache(
                        limit=limit,
                        data_dir=self._paths.data_dir,
                        referenced_checker=lambda path: self._upload_path_in_use(path, include_history=include_history),
                        scope=item,
                        referenced_keys=protected,
                        grace_exempt_keys=history,
                    )
                except (OSError, ValueError, sqlite3.Error) as exc:
                    return {"error": str(exc)}, HTTPStatus.BAD_REQUEST
                cleaned = {**cleaned, "trigger": "manual", "ts": int(time.time())}
                if mode:
                    cleaned[CACHE_CLEAN_MODE] = mode
                results[item] = cleaned
                with self._cache_clean_state_lock:
                    self._cache_clean_reports[item] = cleaned
            merged: dict[str, Any] = {
                "trigger": "manual",
                "ts": int(time.time()),
                "scopes": results,
                "unreachable": bool(results) and all(item["unreachable"] for item in results.values()),
            }
            for key in (
                "removed", "freed", "size", CACHE_CLEAN_FAILED,
                "skipped_recent", "skipped_protected", "skipped_referenced", "referenced_bytes",
            ):
                merged[key] = sum(int(item.get(key) or 0) for item in results.values())
            return merged, HTTPStatus.OK
        finally:
            _CACHE_CLEAN_LOCK.release()

    def _delete_upload(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """删除未被引用的上传文件（前端移除 chip 时调用；有引用则拒绝）。"""
        raw_path = str(body.get("path") or "")
        data_dir = self._paths.data_dir
        if not is_uploads_path(data_dir, raw_path):
            return {"error": "只允许删除宿主 uploads 缓存目录内的文件"}, HTTPStatus.FORBIDDEN
        if self._upload_path_in_use(Path(raw_path).expanduser().resolve()):
            return {"error": "该文件已被消息或聊天背景引用，不可删除"}, HTTPStatus.CONFLICT
        try:
            removed = remove_uploaded_file(data_dir, raw_path)
        except (OSError, ValueError) as exc:
            return {"error": str(exc)}, HTTPStatus.BAD_REQUEST
        return {"ok": True, "removed": bool(removed)}, HTTPStatus.OK

    def api_rotate_upload(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """把一张（背景）图顺时针旋转 90° 并另存为新文件；前端随后把它写进背景设置。

        只接受 uploads / 内置 backgrounds 内的文件——这两个目录是"我们自己放图的地方"，
        别的路径（工作区任意文件）不该被这个接口读出来再另存一份。
        旋转结果走 ``store_uploaded_file``：分日目录 + 内容去重 + 缩略图，与普通上传同源。
        """
        raw = str(body.get("path") or "")
        data_dir = self._paths.data_dir
        try:
            turns = int(body.get("turns") or 1)
        except (TypeError, ValueError):
            return {"error": "turns 必须是整数（1 = 顺时针 90°）"}, HTTPStatus.BAD_REQUEST
        if not (is_uploads_path(data_dir, raw) or is_backgrounds_path(data_dir, raw)):
            return {"error": "只允许旋转宿主数据目录（uploads / backgrounds）内的图片"}, HTTPStatus.FORBIDDEN
        imaging = dict(self.config.data.get("imaging") or {}) if getattr(self, "config", None) else {}
        try:
            result = rotate_uploaded_image(Path(raw), data_dir, imaging, turns=turns)
        except (OSError, ValueError) as exc:
            return {"error": str(exc)}, HTTPStatus.BAD_REQUEST
        return {"ok": True, **result}, HTTPStatus.OK

    def background_presets(self) -> dict[str, Any]:
        """内置背景图清单（设置面板那一排缩略图用；首次访问时幂等生成）。

        生成失败/目录不可写时返回空清单——前端那排就整体隐藏，不影响自定义上传与其它设置。
        """
        return {"presets": ensure_background_presets(self._paths.data_dir)}

    def api_check_uploads(self, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """发送前附件存在性校验（前端在提交前调用，避免丢草稿才发现附件没了）。

        判定口径与 ``submit_chat`` 完全一致（``missing_cache_attachment``）：只查宿主
        缓存树（uploads/generated）内已丢失的文件，URL 与外部路径不判缺失。
        返回 {"missing": [丢失的原始路径, ...]}。
        """
        raw_paths = body.get("paths")
        if not isinstance(raw_paths, list):
            return {"error": "paths 必须是数组"}, HTTPStatus.BAD_REQUEST
        data_dir = self._paths.data_dir
        missing = [
            str(raw) for raw in raw_paths
            if missing_cache_attachment(data_dir, str(raw))
        ]
        return {"missing": missing}, HTTPStatus.OK


    def _finish_install(self, dest_raw: str, dest: Path, extra: dict[str, Any] | None = None) -> None:
        self.config.add_skills_dir(dest_raw)
        self.catalog.add_directory(dest_raw)
        # "导入即启用"：若本次安装目录里的 Skill 命中过 hidden_skill_ids（此前被隐藏/删除），
        # 自动取消隐藏，避免 scan() 静默过滤导致 UI 导入成功却不显示。
        installed_ids = {str(item.get("id") or "") for item in SkillCatalog([dest]).scan()}
        hidden_ids = set(self.config.get_hidden_skill_ids())
        unhidden: list[str] = [sid for sid in installed_ids if sid in hidden_ids]
        for sid in unhidden:
            self.config.unhide_skill(sid)
            self.catalog.hidden_ids.discard(sid)
        payload: dict[str, Any] = {
            "dir": str(dest),
            "configured": self.config.get_skills_dirs(),
            "skills": self.catalog.scan(),
            "hidden_skills": self._hidden_skill_entries(),
            "recycled_skills": self._recycled_skill_entries(),
            "unhidden": unhidden,
        }
        if extra:
            payload.update(extra)
        return self._reply(payload)

    def _install_folder(self, body: dict[str, Any]) -> None:
        files = body.get("files")
        if not isinstance(files, list) or not files:
            return self._reply({"error": "没有收到文件夹内容"}, HTTPStatus.BAD_REQUEST)
            return
        if len(files) > 2000:
            return self._reply({"error": "文件夹内文件数量过多（超过 2000）"}, HTTPStatus.BAD_REQUEST)
            return
        dest_resolved, dest_err = self._resolve_skill_dest(body)
        if dest_err is not None:
            return dest_err
        dest_raw, dest = dest_resolved
        # 文件夹总大小上限跟随「Skill 大小上限」设置（0 = 内置默认 300MB）。
        folder_limit_mb = self.config.skill_size_limits()["folder_mb"]
        entries: list[tuple[list[str], bytes]] = []
        total = 0
        for item in files:
            if not isinstance(item, dict):
                return self._reply({"error": "文件条目格式不正确"}, HTTPStatus.BAD_REQUEST)
                return
            parts = self._skill_relative_parts(item.get("path"))
            if not parts or any(part == ".." or ":" in part for part in parts):
                return self._reply(
                    {"error": f"文件夹包含非法路径：{item.get('path')}"},
                    HTTPStatus.BAD_REQUEST,
                )
                return
            encoded = str(item.get("data") or "")
            if "," in encoded and encoded.startswith("data:"):
                encoded = encoded.split(",", 1)[1]
            try:
                data = base64.b64decode(encoded, validate=True)
            except ValueError:
                return self._reply({"error": f"文件内容不是有效 Base64：{'/'.join(parts)}"}, HTTPStatus.BAD_REQUEST)
                return
            total += len(data)
            if total > folder_limit_mb * 1024 * 1024:
                return self._reply(
                    {
                        "error": (
                            f"文件夹总大小超过当前上限（{folder_limit_mb} MB）。"
                            "可在 设置 → Skills 管理 调大「Skill 大小上限」后重试"
                        )
                    },
                    HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                )
                return
            entries.append((parts, data))
        if not any(parts[-1] == "SKILL.md" and len(parts) <= 2 for parts, _ in entries):
            return self._reply(
                {"error": "文件夹必须包含 SKILL.md（需位于顶层或下一级目录）"},
                HTTPStatus.BAD_REQUEST,
            )
        # 单个裸 SKILL.md 也允许导入：补齐最小 frontmatter，避免它只能显示为笼统的“skill”。
        if len(entries) == 1 and entries[0][0] == ["SKILL.md"]:
            try:
                text = entries[0][1].decode("utf-8")
            except UnicodeDecodeError:
                text = ""
            if text and not (_frontmatter_value(text, "name") and _frontmatter_value(text, "description")):
                lines = [line.strip() for line in text.splitlines() if line.strip()]
                heading_index = next((index for index, line in enumerate(lines) if line.startswith("#")), -1)
                heading = (
                    re.sub(r"^#{1,6}\s*", "", lines[heading_index]).strip()
                    if heading_index >= 0 else ""
                )
                derived_name = heading or str(body.get("name") or "skill")
                description_lines = lines[heading_index + 1:] if heading_index >= 0 else lines
                derived_desc = next(
                    (
                        line.lstrip("#>*- ").strip()
                        for line in description_lines
                        if line not in {"---", "..."}
                        and not re.match(r"^(name|description):\s*", line, re.I)
                        and not line.startswith("#")
                    ),
                    "未提供描述",
                )
                derived_name = derived_name.replace("\n", " ").strip()[:120] or "skill"
                derived_desc = derived_desc.replace("\n", " ").strip()[:240] or "未提供描述"
                text = f"---\nname: {derived_name}\ndescription: {derived_desc}\n---\n\n{text.lstrip()}"
                entries[0] = (entries[0][0], text.encode("utf-8"))
        prefix = self._skill_subdir_prefix(
            [parts for parts, _ in entries],
            dest,
            self._preferred_skill_dir_name(entries, str(body.get("name") or "").strip()),
        )
        dest.mkdir(parents=True, exist_ok=True)
        for parts, data in entries:
            target = (dest / Path(*prefix, *parts)).resolve()
            if not path_within(target, dest):
                return self._reply({"error": f"文件夹包含越界路径：{'/'.join(parts)}"}, HTTPStatus.BAD_REQUEST)
                return
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        return self._finish_install(dest_raw, dest, {"files": len(entries)})

    def _install_skill(self, body: dict[str, Any]) -> None:
        name = Path(str(body.get("name") or "skill.zip")).name
        encoded = str(body.get("data") or "")
        if "," in encoded and encoded.startswith("data:"):
            encoded = encoded.split(",", 1)[1]
        try:
            data = base64.b64decode(encoded, validate=True)
        except ValueError:
            return self._reply({"error": "文件内容不是有效 Base64"}, HTTPStatus.BAD_REQUEST)
            return
        # 压缩包本体/解压后上限跟随「Skill 大小上限」设置
        # （0 = 内置默认 80MB / 500MB，与引入该设置前逐字一致）。
        limits = self.config.skill_size_limits()
        zip_limit_mb = limits["zip_mb"]
        unpacked_limit_mb = limits["unpacked_mb"]
        oversize_hint = "可在 设置 → Skills 管理 调大「Skill 大小上限」后重试"
        if len(data) > zip_limit_mb * 1024 * 1024:
            return self._reply(
                {
                    "error": (
                        f"Skill 压缩包超过当前上限（{zip_limit_mb} MB）。{oversize_hint}"
                    )
                },
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
            )
            return
        dest_resolved, dest_err = self._resolve_skill_dest(body)
        if dest_err is not None:
            return dest_err
        dest_raw, dest = dest_resolved
        tmp_dir = Path(tempfile.mkdtemp(prefix="naiba_skill_"))
        try:
            zip_path = tmp_dir / name
            zip_path.write_bytes(data)
            with zipfile.ZipFile(zip_path) as archive:
                bad = archive.testzip()
                if bad is not None:
                    return self._reply({"error": f"压缩包损坏：{bad}"}, HTTPStatus.BAD_REQUEST)
                    return
                if not _zip_has_skill_md(archive):
                    return self._reply(
                        {"error": "压缩包必须包含 SKILL.md（位于压缩包顶层或其下一级目录）"},
                        HTTPStatus.BAD_REQUEST,
                    )
                    return
                members = archive.infolist()
                if len(members) > 5000:
                    return self._reply({"error": "压缩包内文件数量过多（超过 5000）"}, HTTPStatus.BAD_REQUEST)
                    return
                if sum(member.file_size for member in members) > unpacked_limit_mb * 1024 * 1024:
                    return self._reply(
                        {
                            "error": (
                                f"压缩包解压后体积超过当前上限（{unpacked_limit_mb} MB）。"
                                f"{oversize_hint}"
                            )
                        },
                        HTTPStatus.BAD_REQUEST,
                    )
                    return
                # 顶层直接散放 SKILL.md 的压缩包同样必须先收进独立子目录，否则该 Skill 的
                # root 就等于托管目录本身，删除时会连带移走整个目录下的所有 Skill。
                prefix = self._skill_subdir_prefix(
                    [Path(member.filename).parts for member in members if not member.is_dir()],
                    dest,
                    self._zip_skill_dir_name(archive, members, Path(name).stem),
                )
                extract_root = dest / Path(*prefix) if prefix else dest
                extract_root.mkdir(parents=True, exist_ok=True)
                for member in members:
                    target = (extract_root / member.filename).resolve()
                    if target != extract_root and not path_within(target, extract_root):
                        return self._reply(
                            {"error": f"压缩包包含越界路径：{member.filename}"},
                            HTTPStatus.BAD_REQUEST,
                        )
                        return
                archive.extractall(extract_root)
            return self._finish_install(dest_raw, dest)
        except zipfile.BadZipFile:
            return self._reply({"error": "不是有效的 zip 压缩包"}, HTTPStatus.BAD_REQUEST)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def _resolve_skill_dest(self, body: dict[str, Any]) -> tuple[tuple[str, Path] | None, tuple[dict[str, Any], int] | None]:
        """解析 Skill 安装目标目录：未指定时默认安装到托管 Skills 目录。

        托管 Skills 目录位于数据目录内（self.paths.data_dir/skills）；旧 ``self.paths.app_dir/skills``
        与旧数据目录同级 skills 会重定向/合并到托管目录，保证旧配置不丢且默认落点离开 C 盘。
        """
        configured = self.config.get_skills_dirs()
        managed = self.config.resolve_managed_skills_dir()
        if str(body.get("dir") or "").strip():
            dest_raw = str(body.get("dir") or "").strip()
        elif configured and configured[0] != "skills":
            dest_raw = configured[0]
        else:
            dest_raw = str(managed)
        dest = self.config._resolve_dir(dest_raw)
        try:
            validate_skills_dir(dest, app_dir=self.paths.app_dir, public_dir=self.paths.public_dir, data_dir=self.paths.data_dir)
        except ValueError as exc:
            return None, ({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return None
        allowed = {self.config._resolve_dir(item) for item in configured}
        allowed.add(self.config._resolve_dir("skills"))
        allowed.add(managed)
        allowed.add((self.paths.app_dir / "skills").resolve())
        if dest not in allowed:
            return None, (
                {"error": "只能安装到已添加的 Skill 扫描目录，请先在上方添加该目录"},
                HTTPStatus.FORBIDDEN,
            )
            return None
        return (dest_raw, dest), None

    # ------------------------------------------------------------------
    # Skill 安装布局：散装上传必须先建立独立子目录
    # ------------------------------------------------------------------
    @staticmethod
    def _skill_relative_parts(raw: Any) -> list[str]:
        """把前端提交的相对路径规范化为安全的路径片段列表。"""
        relative = str(raw or "").replace("\\", "/").lstrip("/")
        return [part for part in relative.split("/") if part not in {"", "."}]

    @staticmethod
    def _clean_skill_dir_name(value: str) -> str:
        """清洗出可作为目录名的 Skill 标识，拒绝纯点号/空串等越界名字。"""
        cleaned = re.sub(r"[^\w.\-]+", "_", str(value or "").strip()).strip(" .-")
        return cleaned or "skill"

    def _hidden_relative_roots(self, directory: Path) -> set[str]:
        """返回 ``directory`` 中「已被用户删除（隐藏）」的 Skill 相对目录集合。

        启动时的内置同步与旧目录合并都会往托管目录补文件；如果不跳过这些目录，
        用户删掉的内置 Skill 会在下次启动被重新写回，表现为「删不掉」。
        """
        hidden = set(self.config.get_hidden_skill_ids())
        directory = Path(directory).expanduser().resolve()
        if not hidden or not directory.is_dir():
            return set()
        try:
            probe = SkillCatalog([directory], hidden_ids=[])
        except OSError:
            return set()
        roots: set[str] = set()
        for item in probe.scan():
            if str(item.get("id") or "") not in hidden:
                continue
            try:
                relative = Path(str(item.get("root") or "")).resolve().relative_to(directory)
            except (OSError, ValueError):
                continue
            posix = relative.as_posix().strip("/")
            if posix and posix != ".":
                roots.add(posix)
        return roots

    def _skill_subdir_prefix(self, layouts: list[list[str]], dest: Path, preferred_name: str) -> list[str]:
        """上传内容直接散放在导入根时，返回一个独立 Skill 子目录前缀，否则返回空列表。

        单文件 ``.md`` 导入会被提交为 ``path="SKILL.md"``。若直接写到扫描目录根下，该
        Skill 的 ``root`` 会等于扫描目录本身，删除时 ``delete_skill`` 会 ``shutil.move``
        整个目录，把该目录下的所有 Skill 一并搬走。因此凡是有文件直接落在导入根的上传，
        都先为它建立独立子目录。ZIP 顶层直接散放 ``SKILL.md`` 同理。
        """
        if not any(len(parts) == 1 for parts in layouts):
            return []
        return [_unique_dir(dest, self._clean_skill_dir_name(preferred_name)).name]

    def _migrate_bare_managed_skill(self, managed: Path) -> None:
        """将旧版托管目录根下的 SKILL.md 迁入独立目录，并保留其配置引用。"""
        skill_file = managed / "SKILL.md"
        if not skill_file.is_file():
            return
        try:
            before = next(
                item for item in SkillCatalog([managed]).scan()
                if Path(str(item.get("path") or "")).resolve() == skill_file.resolve()
            )
            text = skill_file.read_text(encoding="utf-8", errors="replace")
            directory = _unique_dir(
                managed,
                self._clean_skill_dir_name(_frontmatter_value(text, "name") or "skill"),
            )
            directory.mkdir(parents=True, exist_ok=False)
            shutil.move(str(skill_file), str(directory / skill_file.name))
            after_file = directory / skill_file.name
            after = next(
                item for item in SkillCatalog([managed]).scan()
                if Path(str(item.get("path") or "")).resolve() == after_file.resolve()
            )
        except (OSError, StopIteration) as exc:
            logger.warning("迁移裸 SKILL.md 失败：%s", exc)
            return

        old_id = str(before["id"])
        new_id = str(after["id"])
        if old_id == new_id:
            return
        changed = False
        with self.config.lock:
            for agent in self.config.data.get("agents", []):
                skill_ids = agent.get("skill_ids")
                if not isinstance(skill_ids, list) or old_id not in skill_ids:
                    continue
                agent["skill_ids"] = [new_id if item == old_id else item for item in skill_ids]
                changed = True
            hidden = self.config.data.get("hidden_skill_ids")
            if isinstance(hidden, list) and old_id in hidden:
                self.config.data["hidden_skill_ids"] = list(dict.fromkeys(
                    new_id if item == old_id else item for item in hidden
                ))
                changed = True
            if changed:
                self.config.save()
        logger.info("已迁移旧版裸 Skill：%s -> %s", skill_file, directory)

    @staticmethod
    def _preferred_skill_dir_name(entries: list[tuple[list[str], bytes]], fallback: str) -> str:
        """散装文件夹上传时推导子目录名：body.name → SKILL.md 的 frontmatter name → 文件名。"""
        for parts, data in entries:
            if parts[-1] == "SKILL.md" and len(parts) == 1:
                text = data.decode("utf-8", errors="replace")
                return _frontmatter_value(text, "name") or fallback or Path(parts[0]).stem
        return fallback or "skill"

    @staticmethod
    def _zip_skill_dir_name(archive: zipfile.ZipFile, members: list[Any], fallback: str) -> str:
        """散装压缩包上传时推导子目录名：顶层 SKILL.md 的 frontmatter name → 压缩包文件名。"""
        root_md = next(
            (
                member for member in members
                if not member.is_dir()
                and Path(member.filename).name == "SKILL.md"
                and len(Path(member.filename).parts) == 1
            ),
            None,
        )
        if root_md is None:
            return fallback
        try:
            text = archive.read(root_md).decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - 目录名推导失败不应阻断安装
            return fallback
        return _frontmatter_value(text, "name") or fallback



APP: NaibaChatApp

