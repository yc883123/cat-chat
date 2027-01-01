"""跨模块契约定义（重构哲学指引 §0.6 第②条"边显式化"的载体）。

- ``RunContext``：run/工具/技能/视觉层共享的"上下文袋"契约（原裸字典，16 键 + 扩展键）。
  TypedDict 方案：运行时仍是 dict（行为零变化），但在类型层面把键与消费方钉死；
  阶段 2 切分 async_tasks 时可平滑升级为带默认值/校验的 dataclass。
- ``EventType``：前后端事件流 type 枚举。前端可处置的种类必须 ⊆ 本枚举
  （测试 test_contracts 从 public/app.js 反查校验，防止两端漂移）。
- ``MetadataKeys``：消息 metadata JSON 键常量（写入方与重放方的唯一契约来源）。
- ``CHOICE_GROUP_KEYS`` / ``CHOICE_MODES`` / ``CHOICE_SOURCES``：AI 回复里「交互选项组」的
  结构契约。实时事件（run/chat）、消息 metadata 与历史读取（http）三条路径共用
  ``core.choices.normalize_choice_groups`` 这一个规范化入口，结构本身登记在这里。
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Callable, Literal, NotRequired, Protocol, TypedDict, runtime_checkable

import threading  # noqa: F401  (供 run_context 键类型引用；协议成员注解用)

# Per-model capability declarations and the read-only reasoning menu response.
REASONING_EFFORTS_FIELD = "reasoning_efforts"
REASONING_CAPABILITY_FIELDS = frozenset({"options", "source", "preset", "model"})

# SkillAgent → ModelRuntime 单次调用选项，值为 (会话 ID, 子代理作业 ID 或空串)。
MODEL_SESSION_SCOPE_OPTION = "model_session_scope"

# 模型调用与发包分开计数，账本只存数字，不可混入圆环或模型请求。
NETWORK_SEND_COUNT_KEY = "network_send_count"
OBSERVE_NETWORK_SENDS_OPTION = "observe_network_sends"
RETRY_USAGE_KEY = "retry_usage"  # 同一次 complete 内先前响应的用量，末次单独走 last_usage。
USAGE_COMPACTION_KIND = "compaction"
USAGE_BY_KIND = "by_kind"  # /api/usage/stats 按 chat、subagent、compaction 等来源拆分。
USAGE_CURRENT_REPORT = "_current_usage"  # 只活到本次 complete 收尾，不进入 last_diagnostics。
USAGE_COUNTER_KEYS = ("network_send_count", "network_retries", "network_unobserved",
                      "usage_reported", "usage_unreported", "cache_unreported", "failed_requests")


class UsageDetail(TypedDict, total=False):
    """usage_records.detail 只留累计计数和受控身份，不保存原始 diagnostics。"""

    network_send_count: int  # 未观测时缺省；不等同供应商受理数。
    network_retries: int
    network_unobserved: int
    usage_reported: int
    usage_unreported: int
    cache_unreported: int
    failed_requests: int
    reasoning_tokens: int
    generator: str
    source_run_id: str
    status: str


class UsageObservation(TypedDict, total=False):
    """整理尝试的 input_tokens 是估算，不得计费。"""

    actual_input_tokens: int
    output_tokens: int
    cached_tokens: int
    total_tokens: int
    reasoning_tokens: int
    cache_reported: bool  # 缺失兼容旧消息；False 时 cache_hit_rate=null，不能显示 0%。
    network_send_count: int
    retry_usage: list[dict[str, int]]
    reason: str


class WirePrefixFingerprint(TypedDict):
    """debug_cache 的 wire 诊断：各段仅含摘要，历史下标从 0 开始。"""

    system: str
    tools: str
    history: list[str]
    options: str


# 主对话的能力模式与界面偏好分离。旧库及未指定模式的 API 调用保留专业模式。
CHAT_MODE_FIELD = "chat_mode"
CHAT_MODE_SMART = "smart"
CHAT_MODE_PRO = "pro"
CHAT_MODES = frozenset({CHAT_MODE_SMART, CHAT_MODE_PRO})
SMART_CHAT_AGENT_ID = "master"
# 会话创建时冻结的 MCP 具体名称 list[str]，仅供智能模式发现，不并入原生工具声明。
SMART_MCP_TOOLS_FIELD = "smart_mcp_tools"
# 只有显式限制工具集（包括空集）的 Run 快照带此标记，禁止事后追加发现入口。
TOOLS_RESTRICTED = "tools_restricted"
# 只在普通智能主会话的 Run 副本声明，不能并入会话普通工具或下放给子任务。
SMART_SKILL_SEARCH = "skill_search"
SMART_SKILL_READ = "skill_read"
SMART_MCP_SEARCH = "mcp_search"
SMART_MCP_SCHEMA = "mcp_schema"
SMART_MCP_CALL = "mcp_call"
# 单模型显式能力；模型请求控制项只在受信任的整理路径使用。
NATIVE_COMPACTION_FIELD = "native_compaction"
NATIVE_COMPACTION_OPTION = "native_compaction_result"
NATIVE_COMPACTION_ITEM = "_native_compaction_item"
SMART_COMPACTION_GENERATOR = "smart-summary"
NATIVE_COMPACTION_GENERATOR = "responses-v2"
EMERGENCY_COMPACTION_GENERATOR = "local-recovery"


class NativeCompactionItem(TypedDict):
    """整理结果 {item} 与历史 {item, scope, tokens?} 共享的白名单。

    tokens 只作本地预算（非负整数）；只有 item 可回传，不作正文或诊断。
    """

    type: Literal["compaction"]
    encrypted_content: str
    id: NotRequired[str]


# POST /api/conversations/{id}/compact，缺省仍为模型摘要。local 先预览，再凭 preview_id 确认。
# 仅将服务端重算的摘录和 context_tokens_after 放入最后一条可见重放消息的 compaction，原 usage 不变。
LOCAL_COMPACTION_STRATEGY = "local"
LOCAL_COMPACTION_GENERATOR = "local-extract"

# 首页只取聊天必需的数据。null 表示未检查/未统计，不能当成异常或零字节。
# 局域网探测与 Skill 目录各自补读，设置页沿用 migration/health、imaging/stats。
BOOTSTRAP_DEFERRED = "deferred"
BOOTSTRAP_SKILLS_PATH = "/api/bootstrap/skills"
BOOTSTRAP_NETWORK_PATH = "/api/bootstrap/network"
# Web 文档内的目录就绪通知和本地失败状态，不随 HTTP 或 Run 落库。
BOOTSTRAP_SKILLS_READY_EVENT = "naiba:skills-loaded"
BOOTSTRAP_SKILLS_UNAVAILABLE = "skillsUnavailable"
STARTUP_HEADER = "X-Cat-Startup"
# 只在首页首次打开时请求最近一页；不传参数的调用仍得到完整历史。
HISTORY_PAGE_SIZE = "page_size"
HISTORY_HAS_MORE = "has_more"
HISTORY_BEFORE = "before"
HISTORY_MAX_PAGE_SIZE = 200

# 工具分页由执行端完成，给续读坐标、搜索汇总和命令诊断留出空间，避免下游再次截断。
READ_FILE_PAGE_CHARS = 12_000
READ_FILE_START_CHAR = "start_char"  # start_line 行内跳过的字符数，0 起始
SEARCH_FILES_PAGE_CHARS = 8_000
SEARCH_FILES_START_MATCH = "start_match"  # 同一查询中的命中序号，1 起始
PWSH_DEFAULT_OUTPUT = 8_000
PWSH_MAX_OUTPUT = 12_000

# POST /api/imaging/clean：显式模式仅限单个目录。缺省沿用按阈值保留历史的旧行为。
CACHE_CLEAN_MODE = "mode"
CACHE_CLEAN_UNUSED = "unused"
CACHE_CLEAN_INCLUDE_HISTORY = "include_history"
CACHE_CLEAN_FAILED = "failed"
# 只用于会话详情的附件/产物展示，不改写消息、模型历史或撤销快照。
CACHE_FILE_MISSING = "cache_missing"
# 嵌套文件记录：原件路径只供界面定位，不替代媒体 source，不进入模型历史。
MEDIA_ORIGINAL_PATH = "original_path"
MEDIA_ORIGINAL_MISSING = "original_missing"  # 仅历史展示时判定
FILE_PATH_UNRESOLVED = "path_unresolved"  # 旧 files 记录缺少可核实的运行目录
# 编辑/重发提交本次实际使用的附件路径，截断前与 /api/uploads/check 同口径校验。
MESSAGE_EDIT_PATHS = "paths"

# Crew sessions retain full messages independently of finite SuperAgent threads.
CREW_RULE_DEFAULTS = {"show_handoffs": True, "ask_before_execute": True, "wait_after_review": False, "cross_group": False}
# collaboration_presets stores only id/name, ordered CREW_MEMBER_FIELDS and rules.
CREW_PRESET_FIELDS = frozenset({"name", "members", "rules"})
CREW_MEMBER_POLICY_DEFAULTS = {"permission_mode": "confirm", "reasoning_effort": "auto"}
CREW_MEMBER_FIELDS = frozenset({"agent_id", "reports_to", "provider_id", "model_key", "model_name", *CREW_MEMBER_POLICY_DEFAULTS})


CREW_MEMBER_QUEUE = "member_queue"
CREW_HUMAN_EPOCH = "crew_human_epoch"
CREW_INPUT_BASELINE = "crew_input_baseline"
# v46 crew_decisions: one receipt per (crew_id, request_id), frozen responders
# and candidate Run IDs. Each crew_decision_holds row protects just one Run.
CREW_DECISION = "crew_decision"
CREW_SUMMARY = 'crew_summary'
CREW_DECISION_ACTIONS = frozenset({'resume', 'summary', 'progress', 'pause', 'new', 'clarify'})
CREW_QUEUE_ID = "member_queue_id"
CREW_HANDOFF_ACTIONS = frozenset({"assign", "deliver", "transfer"})
CREW_REVIEW_ACTIONS = frozenset({"accept", "return"})


class CrewWork(TypedDict):
    batch: str
    initiator: str
    reviewer: str
    item: int
    version: int
    stages: list[str]
    predecessor: str
    mode: str


class CrewCallUsage(TypedDict):
    calls: int
    input_tokens: int | None
    output_tokens: int | None


class CrewActiveStep(TypedDict):
    """在跑成员此刻的步骤。只报事实来源（模型调用），不猜工具名。

    群聊占位卡用它把「正在回复」细化为「正在调用模型」；缺这一项时前端只显示基础形态。
    """

    member_id: str
    step: str


class CrewTaskItem(TypedDict):
    """一个根任务下、某位成员负责的一项。由真实账本只读推导，不落新表。

    ``task_key`` = ``<根消息 ID>:<成员 ID>``，前端用它定位任务详情。
    """

    task_key: str
    root_id: str
    member_id: str
    name: str
    status: Literal['pending', 'queued', 'assigned', 'running', 'waiting_approval',
                    'completed', 'waiting_user', 'delivered', 'accepted', 'returned', 'failed', 'cancelled']
    waiting_on: str
    run_id: NotRequired[str]


class CrewRootSummary(TypedDict):
    """根任务汇总：交付、验收、最终完成、失败、取消分开计数，分母都是本根的任务数。"""

    root_id: str
    revision: int
    total: int
    status: str
    tasks: list[CrewTaskItem]


class CrewRuntimeStatus(TypedDict):
    status: str
    active_member_ids: list[str]
    queued_count: int
    usage: CrewCallUsage
    paused: NotRequired[bool]
    can_stop: NotRequired[bool]
    active_root_id: NotRequired[str]
    # 真并发：可以同时有多条根在推进，id 列表按「在途调用优先、再按根消息序号」排序。
    active_root_ids: NotRequired[list[str]]
    active_run_id: NotRequired[str]
    active_runs: NotRequired[list[dict[str, str]]]
    run_confirmations: NotRequired[list[RunConfirmationSnapshot]]
    active_steps: NotRequired[list[CrewActiveStep]]
    # 任务投影（只读推导）：在跑任务、按根汇总、以及「投影内容摘要」游标。
    active_tasks: NotRequired[list[CrewTaskItem]]
    # Matching runtime_cursor omits root_summaries. Retain the previous list.
    root_summaries: NotRequired[list[CrewRootSummary]]
    runtime_cursor: NotRequired[str]


class CrewApproval(TypedDict):
    id: str
    card_message_id: str
    root_message_id: str
    member_id: str
    tool_name: str
    choice: NotRequired[str]
    decided_at: NotRequired[int]
    decided_by: NotRequired[str]
    expires_at: int
    job_id: NotRequired[str]
    submitted_count: NotRequired[int]
    source_message_id: str
    status: str
    summary: str
    detail: str
    choices: list[Literal['allow', 'trial', 'reject']]


class CrewActivityIdentity(TypedDict, total=False):
    name: str
    avatar: str
    reports_to: str
    reports_to_name: str
    recipient_names: dict[str, str]
    provider_name: str
    model_name: str


class CrewActivityItem(TypedDict):
    id: str
    order: int
    type: Literal['message', 'call']
    revision: int
    source_message_id: str
    run_id: str
    status: str
    message_id: NotRequired[str]
    created_at: NotRequired[int]
    member_snapshot: NotRequired[CrewActivityIdentity]
    tool_detail: NotRequired[str | None]
    seq: NotRequired[int]
    kind: NotRequired[str]
    sender_id: NotRequired[str]
    recipient_ids: NotRequired[list[str]]
    content: NotRequired[str]
    root_message_id: NotRequired[str]
    snapshot_known: NotRequired[bool]
    messages: NotRequired[list[dict[str, str]] | None]
    attachments: list[dict[str, str]] | None
    output: NotRequired[str | None]
    error: NotRequired[str | None]
    usage: NotRequired[dict[str, int | None]]
    action: NotRequired[dict | None]
    history_result: NotRequired[dict | None]


class CrewActivityPage(TypedDict):
    crew_id: str
    member_id: str
    items: list[CrewActivityItem]
    next_cursor: str
    has_more: bool


class CrewMessage(TypedDict):
    native_message: NotRequired[dict[str, Any]]
    id: str
    crew_id: str
    seq: int
    revision: int
    kind: str
    sender_id: str
    recipient_ids: list[str]
    content: str
    attachments: list[dict[str, Any]]
    member_snapshot: dict[str, Any]
    metadata: dict[str, Any]
    source_message_id: str
    run_id: str
    created_at: int


# 提词库 module 枚举；prose 为小说写作，区别于影视剧本 script 与工作台 writer 任务域。
STUDIO_CATALOG_MODULES = frozenset({"vs", "h3", "vi", "ec", "global", "script", "prose", "game", "style"})

# Host-only resource snapshot served to desktop and LAN clients; unavailable
# measurements stay null rather than masquerading as zero usage.
class ResourceMemory(TypedDict):
    available: bool
    total_bytes: int | None
    used_bytes: int | None
    percent: float | None


class ResourceGpu(TypedDict):
    index: int
    name: str
    total_bytes: int
    used_bytes: int
    percent: float


class SystemResourceSnapshot(TypedDict):
    source: Literal["host"]
    sampled_at: int
    memory: ResourceMemory
    gpus: list[ResourceGpu]
    gpu_available: bool
    error: NotRequired[str]
    reason: NotRequired[str]


# Writer request_snapshot fields. Full baseline stays server-side; only its tail
# enters a continuation task. Previous chapter always means current pointer,
# never the newest historical candidate. Rebase replaces both atomically.
WRITER_CHAPTER_BASELINE_KEY = "chapter_baseline"
WRITER_PREVIOUS_CHAPTER_KEY = "previous_chapter"
# Per-chapter end-of-chapter state rows (list of {no, source_version_id, state})
# frozen into single-chapter snapshots at start; chapter_all re-reads per step.
WRITER_CHAPTER_STATES_KEY = "chapter_states"
# Imported continuations freeze their effective setup, including any summary
# restored from the manifest, so retry cannot drift after setup edits/deletion.
WRITER_SETUP_SNAPSHOT_KEY = "setup_snapshot"
# Cancellation blocks further pipeline steps immediately. This nonterminal
# status persists until the submitted Studio task actually reaches a terminal
# state; current_task_id remains available for polling and recovery.
WRITER_PIPELINE_STOPPING = "stopping"
# Durable writeback and resume identities belong to a logical generation, not
# the replacement Studio execution ID. Manual drafts never share AI artifacts.
WRITER_COMPLETED_GENERATIONS_KEY = "completed_generation_ids"
WRITER_RESULT_RESUME_KEY = "result_resume"
WRITER_MANUAL_DRAFT_KEY = "manual_draft"

# Persisted Writer decision identity; display/editor data is separate from the
# server-validated partial result and the receipt's request digest.
WRITER_PIPELINE_NEEDS_USER = "needs_user"
WRITER_DECISION_ACTIONS = frozenset({"retry", "supplement", "accept", "skip"})
WRITER_PENDING_USER_KEY = "pending_user"
WRITER_PENDING_ACCEPTED_KEY = "pending_accepted"
WRITER_DECISION_DIGEST_KEY = "request_digest"
WRITER_DECISION_REVISION_KEY = "decision_revision"
WRITER_DECISION_HISTORY_KEY = "decision_history"
WRITER_DECISION_REQUEST_KEY = "request_key"
# Retry refuses stale frozen input before creating another model execution.
WRITER_REBASE_REQUIRED_CODE = "writer_rebase_required"
STUDIO_RESULT_ISSUE_KEY = "result_issue"


class WriterPendingUser(TypedDict):
    step: str
    step_index: int
    attempt: int
    issue: str
    category: str
    editor: str
    raw: str
    raw_truncated: bool
    partial: Any
    partial_truncated: bool
    resume_txt: bool
    missing: list[str]
    counts: dict[str, int]
    available_actions: list[str]
    skip_consequence: str
    body_saved: bool
    chapter_no: int
    part_no: int


# Frontend-only provider-change subscription; listeners receive affected model_key
# strings after bootstrap is updated and shared catalogs/in-flight reads expire.
FRONTEND_PROVIDERS_CHANGED_HOOK = "onProvidersChanged"

# Workbench generation rules are explicit per request; saved defaults are never
# applied by the task runner. Followups and retries reuse the frozen input.
# New workbench projects opt in. Studio carries the exact candidate target and
# generation identity; a candidate is never a current chapter or script version.
WRITER_REPORT_AVAILABLE_KEY = "continuity_report_available"
WRITING_KIND_KEY = "writing_kind"
WRITING_CREATE_KEY = "writing_create_key"
WRITING_TASK_KEY = "writing_candidate"
WRITING_EPISODE_COUNT_KEY = "episode_count"
WRITING_PROJECT_KEY = "writing_project"
WRITING_KINDS = frozenset({"prose", "original", "adaptation", "imported"})


class WritingTask(TypedDict):
    book_id: str
    action: str
    target: str
    request_key: str
    base_revision: int
    batch: int


# Workbench clients send auto to follow the exact model. Stored tasks keep the
# resolved choice; absent means legacy. Actual attempts are grouped by role.
WORK_EFFORT_KEY = "reasoning_effort"
WORK_USED_EFFORTS_KEY = "used_reasoning_efforts"
WORK_VISION_EFFORT_KEY = "work_vision_effort"
LABELER_REVERSE_SINGLE_SEND = "reverse_single_send"
LABELER_REVERSE_IMAGE_KEY = "image_ref"
WORK_EFFORT_CHOICES = ("auto", "off", "low", "medium", "high", "xhigh", "max")

STUDIO_SYSTEM_PROMPT_KEY = "system_prompt"
WORK_GLOBAL_SYSTEM_PROMPT_KEY = "global_system_prompt"
WORK_GLOBAL_SYSTEM_PROMPT_REVISION_KEY = "global_system_prompt_revision"
WRITER_OUTPUT_MODE_KEY = "output_mode"
# Novel structured output shares the Writer key name, but is frozen per task in
# input.novel. Old tasks without it (or non-JSON stages) keep free text.
NOVEL_OUTPUT_MODE_KEY = "output_mode"
NOVEL_SCHEMA_VERSION_KEY = "schema_version"
# Studio keeps the empty-result auto-retry budget and the structured failure
# reason on the task record so a restart cannot reset the budget.
STUDIO_AUTO_RETRY_KEY = "auto_retries_used"
STUDIO_RESULT_FAILURE_KEY = "result_failure"
STORYBOARD_PROMPT_CONFIG_KEY = "storyboard_prompt_config"
# Storyboard requests select one saved script version; omitted/null/empty means
# current. Resolved version and scene text are frozen in the Studio input, with
# the same version recorded in novel.sources for previews and task provenance.
NOVEL_SCRIPT_VERSION_KEY = "script_version"
STUDIO_PROMPT_SOURCE_KEY = "prompt_source"
STUDIO_SKILL_IDS_KEY = "skill_ids"
STUDIO_SKILL_SNAPSHOT_KEY = "skill_snapshot"
STUDIO_THREAD_ID_KEY = "thread_id"
STUDIO_PARENT_TASK_ID_KEY = "parent_task_id"
STUDIO_HISTORY_MESSAGES_KEY = "history_messages"
STUDIO_TRACE_MESSAGES_KEY = "trace_messages"
# Task-local, versioned TXT output. These values are assigned by the server
# before queuing; a missing manifest never falls back to a model final reply.
STUDIO_OUTPUT_CONTRACT_VERSION_KEY = "output_contract_version"
STUDIO_RESULT_ARTIFACT_KEY = "result_artifact"
STUDIO_LOGICAL_GENERATION_ID_KEY = "logical_generation_id"
STUDIO_RESUMED_FROM_KEY = "result_resumed_from"
STUDIO_RESUMED_INTO_KEY = "result_resumed_into"
STUDIO_OUTPUT_CONTRACT_VERSION = 1


class StudioResultArtifact(TypedDict, total=False):
    schema_version: int
    status: Literal["partial", "final", "invalid"]
    chars: int  # Unicode characters, counted by the server.
    segments: int
    sha256: str  # Exact UTF-8 bytes, including original newlines/whitespace.
    blocks: int
    completed_blocks: int
    error: str


class StudioResultOutput(TypedDict, total=False):
    output_contract_version: int
    logical_generation_id: str
    result_artifact: StudioResultArtifact
    result_resumed_from: str
    result_resumed_into: str


class StudioResultFailure(TypedDict, total=False):
    """Why a TXT-backed task stopped, without matching exception strings."""

    category: str  # empty | incomplete | storage | network | invalid_file
    detail: str
    confirmed_chars: int
    auto_retries_used: int
    auto_retries_budget: int
    finish_reason: str
    requests: int
    model_requests: int


class NovelStageOutput(TypedDict, total=False):
    """Novel task snapshot: output mode is frozen when the task is created."""

    output_mode: str  # text | json
    schema_version: int


class WorkbenchPromptConfig(TypedDict, total=False):
    system_prompt: str
    global_system_prompt: str
    global_system_prompt_revision: int
    prompt_source: Literal["template", "skill"]
    skill_ids: list[str]
    skill_snapshot: dict[str, Any]
    thread_id: str
    parent_task_id: str
    history_messages: list[dict[str, Any]]
    trace_messages: list[dict[str, Any]]


class StoryboardPromptConfig(TypedDict, total=False):
    prompt_source: Literal["template", "skill"]
    template_draft: str  # Stored template draft; generation accepts system_prompt for compatibility.
    skill_ids: list[str]
    revision: int

# Durable Job continuation identity. The child snapshot and source result are
# written in the same SQLite transaction; checkpoints never identify a job.
JOB_RESUMED_FROM_KEY = "_resumed_from"
JOB_RESUMED_INTO_KEY = "resumed_into"
# A submitted request without a durable handle is unknown, never safe to replay.
JOB_SUBMISSION_PENDING_KEY = "submission_pending"
JOB_SUBMISSION_GUARD_KEY = "submission_guard_version"
# ComfyUI checkpoints persist each segment's submitting/unknown state.
COMFYUI_SUBMISSIONS_KEY = "submissions"
# ImageContainer selected_json remains an ordered JSON string (at most six
# native {name, subfolder, type} entries). Newly picked files carry this host-only
# upload reference until the runner uploads them and removes the private key.
COMFYUI_IMAGE_CONTAINER_MEDIA_KEY = "_cat_chat_media"
COMFYUI_IMAGE_CONTAINER_MAX_IMAGES = 6


class ComfyUIImageContainerMedia(TypedDict):
    path: str
    name: str
    thumb_path: str


class ComfyUIImageContainerEntry(TypedDict):
    name: str  # Relative ComfyUI filename, including nested relative names.
    subfolder: NotRequired[str | None]  # Missing/null means no subfolder.
    type: NotRequired[Literal["", "input", "output", "temp"] | None]  # Missing/empty/null means input.
    _cat_chat_media: NotRequired[ComfyUIImageContainerMedia]


# Editing metadata only: this does not change a ComfyUI graph or execution.
COMFYUI_BATCH_CONVERT_KEY = "convert"
# Managed ComfyUI output directory fields (legacy tasks omit version or < 2 and
# always fall back to outputs/<task_id>). output_dir_move records crash-safe intent.
COMFYUI_OUTPUT_LAYOUT_VERSION_KEY = "output_layout_version"
COMFYUI_OUTPUT_LAYOUT_MANAGED_VERSION = 2
COMFYUI_OUTPUT_DIR_KEY = "output_dir"
COMFYUI_OUTPUT_DIR_MOVE_KEY = "output_dir_move"
COMFYUI_OUTPUT_DIR_CLASSIFY_PENDING_KEY = "output_dir_classify_pending"
# History pagination limits each response, never the retained history. Cursors
# order by immutable (created_at, id) and belong to their list/filter scope.
COMFYUI_HISTORY_PAGE_SIZE_KEY = "page_size"
COMFYUI_HISTORY_CURSOR_KEY = "cursor"
COMFYUI_HISTORY_SCOPE_KEY = "scope"
COMFYUI_HISTORY_NEXT_CURSOR_KEY = "next_cursor"
COMFYUI_HISTORY_HAS_MORE_KEY = "has_more"
COMFYUI_HISTORY_IDS_KEY = "ids"
COMFYUI_HISTORY_MISSING_IDS_KEY = "missing_ids"


class ComfyUIHistoryPage(TypedDict, total=False):
    tasks: list[dict[str, Any]]
    batches: list[dict[str, Any]]
    count: int  # Number of records in this page, not a retained-history limit.
    next_cursor: str  # Empty on the last page.
    has_more: bool
    missing_ids: list[str]  # Explicitly absent IDs in a bounded lookup request.


# Replacer result is local-only; attempt_id binds it to pending-update.json.
UPDATE_INSTALL_RESULT_FILE = "install-result.json"


class UpdateInstallResult(TypedDict):
    attempt_id: str
    status: Literal["starting", "installed", "error"]
    target_commit: str
    stage: str
    error: str
    finished_at: int


class CompactionCheckpoint(TypedDict, total=False):
    """消息整理标记的私有回放字段，不是操作授权，也不进入 UI。"""
    retained_users: list[str]
    native_checkpoint: dict[str, Any]


class CompactionResult(TypedDict, total=False):
    preview_id: str  # 本地预览的版本指纹，确认时由服务端重新计算核对。
    marker_row_id: str  # 预览锚点，末尾可能还有未消费的插话。
    region_tokens: int
    compacted: bool
    reason: str
    error: str  # Bounded, credential-redacted provider/storage diagnosis.
    region_messages: int
    freed_est: int
    summary: str
    marker_message_id: str
    attempts: list[dict[str, Any]]
    context_tokens_before: int
    context_tokens_after: int  # Effective replay history, never prior billed usage.


# 原始当前轮轨迹与已接受投影在同一个运行快照提交中关联；重启仅恢复记录，不重放工具。
CHAT_CONTEXT_CHECKPOINT_KEY = "context_checkpoint"

# Labeler settings patch is an atomic per-provider update; it is mutually
# exclusive with the legacy full-replacement provider_limits request.
LABELER_PROVIDER_LIMITS_PATCH_KEY = "provider_limits_patch"
# Saved concurrency defaults (enabled + worker slots + supervisor), so the
# custom labeling page reopens with the user's last setup instead of empty slots.
LABELER_CONCURRENCY_SETTINGS_KEY = "concurrency"
# Internal-only task snapshot, never accepted as client-supplied rules.
LABELER_SUPERVISION_RULES_KEY = "supervision_rules"
# Exact accepted TXT delivery, with or without supervision; None marks legacy
# annotations that have no preserved delivery text.
LABELER_APPROVED_TXT_KEY = "approved_txt"
# Cached annotations retain the original model, but an unknown original slot
# must not be confused with the worker that merely claimed the cache hit.
LABELER_UNKNOWN_WORKER_SLOT = -1


class LabelerSettingsUpdate(TypedDict, total=False):
    provider_limits: dict[str, int]
    provider_limits_patch: dict[str, int]
    concurrency: dict[str, Any]


class LabelerSupervisionCandidate(TypedDict, total=False):
    tags: list[str]
    description: str
    # Full staged delivery, not a shortened caption reconstructed from tags.
    txt_content: str


class LabelerApprovedArtifact(TypedDict, total=False):
    approved_txt: str | None


class LabelerAttemptUsageCarrier(Protocol):
    # Provider failures carry every known call in this image attempt, including
    # successful tool rounds before the failed call; the runner sums once.
    labeler_attempt_usage: dict[str, Any]


class WriterNovelChapterSource(TypedDict):
    """Immutable provenance for a read-only chapter from NovelStore or TXT."""
    source_book_id: str
    source_manuscript_id: str
    source_chapter_no: int
    imported_at: int
    source_kind: Literal["original", "manuscript", "txt"]
    source_import_id: NotRequired[str]
    source_filename: NotRequired[str]


class WriterNovelTxtPreview(TypedDict):
    """TXT staging adds no NovelStore book; JSON preview/commit use import_id."""
    source_kind: Literal["txt"]
    import_id: str
    source_import_id: str
    source_filename: str
    encoding: str
    split_level: str
    split_level_label: str
    max_file_bytes: int


class WriterContinuationSummary(TypedDict):
    """User-confirmed context; importing never infers a book's plot or lore."""
    characters_state: str
    relations_state: str
    plot_state: str
    next_outline: str


class WriterExportResult(TypedDict):
    text: str
    missing_chapters: list[int]
    has_body: bool
    # Actual selected payload: body or requested nonempty extras, never title alone.
    has_content: bool
    filename: str


class WriterChapterBaseline(TypedDict):
    chapter_no: int
    title: str
    beat: str
    hook: str
    content: str
    current_version_id: str
    revision: int


class WriterPreviousChapter(TypedDict):
    chapter_no: int
    title: str
    current_version_id: str
    revision: int
    excerpt: str
    status: Literal["included", "first_chapter", "missing_chapter", "no_current_version",
                    "empty_content", "unavailable"]


# Durable Super-agent correlation stored in executor snapshots/Job params. It is
# generated by the server, never accepted as an HTTP authority or permission.
SUPER_AGENT_EXECUTION_KEY = "_super_agent_execution"
SUPER_AGENT_POLICY_KEY = "_super_agent_v1"
SUPER_AGENT_CLAIMS_KEY = "_super_agent_claims"
SUPER_AGENT_BINDING_KEY = "_super_agent_binding"
SUBAGENT_OUTCOME_KEY = "execution_outcome"
SUPER_AGENT_BASELINE_KEY = "_super_agent_baseline"
SUPER_AGENT_DEPENDENCY_KEY = "_super_agent_dependency_source"
# ---- 普通等待（job_wait notify_on_completion）----
# 单次工具调用的宿主控制槽：工具在其中登记**可信**等待结果分类（不是模型正文推断）。
# 值：{"kind": "completed|pending_timeout|failed|cancelled|interrupted|handoff",
#      "waited": bool, "wait_id": str, "reason": str}
JOB_WAIT_OUTCOME_KEY = "job_wait_outcome"
# 按调用序号隔离的槽位表（Agent 循环在 `_call_context` 写入；并行工具各占一格）。
JOB_WAIT_CALL_SLOTS_KEY = "_job_wait_call_slots"
# 本轮 Run 的来源类型（普通用户 / 监督续办 / 依赖续办 / 等待续答）：决定能否登记普通等待
# 与是否为续答结果轮。
RUN_ORIGIN_KEY = "run_origin"
RUN_ORIGIN_USER = "user"
RUN_ORIGIN_SUPERVISED = "supervised"
RUN_ORIGIN_DEPENDENCY = "dependency"
RUN_ORIGIN_JOB_WAIT = "job_wait"
RUN_ORIGIN_GOAL = "goal"
GOAL_RUN_KEY = "goal_run"
GOAL_STATUSES = ("queued", "running", "waiting_tool", "pausing", "paused", "needs_user", "blocked",
                 "awaiting_review", "cancelling", "cancelled", "completed")
GOAL_DEFAULT_LIMITS = {"model_requests": 256, "tool_actions": 200, "rounds": 32}
GOAL_MAX_LIMITS = {"model_requests": 4096, "tool_actions": 4096, "rounds": 512}
GOAL_EXECUTION_POLICIES = ("continuous", "bounded")
GOAL_COMPLETION_POLICIES = ("machine_all", "mixed", "manual")
GOAL_CHECK_VERSION = 1
GOAL_PLAN_VERSION = 1
GOAL_LOCAL_CHECK_KIND = "goal_check"
GOAL_STOP_CODES = ("", "budget_model", "budget_tools", "budget_rounds", "deadline", "no_progress", "loop_detected",
                   "configuration", "source_changed", "unknown_write", "job_missing", "job_failed", "check_failed", "error")


class GoalCriterion(TypedDict, total=False):
    id: str
    kind: str
    path: str
    sha256: str
    contains: str
    check_id: str
    params: dict[str, Any]
    label: str
    stage_id: str
    source_line: int


class GoalPlanSource(TypedDict):
    path: str
    name: str
    sha256: str
    parser_version: int
    criteria: list[GoalCriterion]
    stages: list[dict[str, Any]]
    manual_items: list[dict[str, Any]]


class GoalWaitBinding(TypedDict, total=False):
    kind: str
    target_id: str
    goal_id: str
    run_id: str
    action_id: str
    state: str
    result: dict[str, Any]
    input_fingerprint: str
    check_version: int

# 等待表状态（storage + 协调器共用；前端直接展示 needs_attention 的原因）。
JOB_WAIT_STATUSES = (
    "registered", "waiting", "ready", "dispatched", "completed",
    "cancelled", "expired", "needs_attention",
)
JOB_WAIT_ACTIVE_STATUSES = ("registered", "waiting", "ready", "dispatched")
JOB_WAIT_MAX_TARGETS = 100
JOB_WAIT_MAX_ACTIVE_GLOBAL = 100
JOB_WAIT_DEADLINE_SECONDS = 24 * 60 * 60
JOB_WAIT_SHORT_WAIT_SECONDS = 30
JOB_WAIT_OUTPUT_LIMIT_CHARS = 6000
SUPER_AGENT_SUPERVISION_KEY = "supervision"
SUPERVISED_EXECUTOR = "supervised_chat"
SUPERVISED_DEFAULT_CONTINUATIONS = 3
SUPERVISED_MAX_CONTINUATIONS = 5
SUPERVISED_DEFAULT_WINDOW_MINUTES = 30
SUPERVISED_REVIEW_TIMEOUT_SECONDS = 90
SUPERVISED_ACCEPT_COMPLETION_ACTION = "accept_completion"
# Review evidence reads the bounded event list and exact total atomically;
# a concurrently appended terminal event is not evidence truncation.
SUPERVISED_EVIDENCE_EVENT_LIMIT = 200
# Results are read only through a declared node/attempt binding, never a URI
# supplied in model text. Oversized dependencies stop dispatch, not silent loss.
SUPER_AGENT_DEPENDENCY_MAX_ITEMS = 8
SUPER_AGENT_DEPENDENCY_ITEM_CHARS = 16000
SUPER_AGENT_DEPENDENCY_TOTAL_CHARS = 48000
SUPER_AGENT_DEPENDENCY_MANIFEST_KEY = "_super_agent_dependency_manifest"


class SuperAgentNodeCapabilities(TypedDict):
    start: bool
    cancel: bool
    retry: bool
    resume: bool


class SuperAgentNotSubmitted(TypedDict):
    """A new user request may retry; replaying the old key keeps this receipt."""
    error: str
    submission: Literal["not_submitted"]


class SubagentExecutionOutcome(TypedDict):
    version: Literal[1]
    status: Literal["completed", "not_executed", "failed"]
    reason_code: str
    summary: str
    uncompleted_actions: list[Any]
    artifact_refs: list[str]


class SuperAgentExecutionResult(TypedDict):
    node_id: str
    executor_id: str
    attempt: int
    status: str
    text: str
    summary: str
    output_refs: list[str]
    compatibility: str
    message_id: NotRequired[str]
    content_hash: NotRequired[str]


class SuperAgentDependencyReference(TypedDict):
    node_id: str
    executor_id: str
    attempt: int
    content_hash: str


class SuperAgentDependencySource(TypedDict):
    thread_id: str
    node_id: str
    sources: list[SuperAgentDependencyReference]
    text: str
    total_chars: int
    provided_chars: int
    truncated: bool


class SupervisedUsage(TypedDict, total=False):
    """Unknown provider usage remains null, never an invented zero."""
    execution_tokens: int | None
    review_tokens: int | None
    total_tokens: int | None
    known_tokens: int
    has_unknown: bool


class SupervisedCompletion(TypedDict, total=False):
    """Explicit acceptance is distinct from an evidence/model-reviewed pass."""
    completion_source: Literal["user", "review"]
    user_confirmed_at: int
    can_accept_completion: bool
    review_attempt_count: int
    review_retry_count: int | None
    execution_attempt_count: int
    execution_retry_count: int | None


class SupervisedCallObservation(TypedDict, total=False):
    """metadata.performance.chat_requests and round execution/review calls."""
    attempts: int | None
    retries: int | None
    usage: dict[str, int] | None
    status: str
    review_id: str


class SupervisedCriterionResult(TypedDict):
    criterion: int
    status: Literal["passed", "failed", "unknown"]
    evidence_refs: list[str]
    judgment: Literal["evidence", "model"]


class SupervisedReview(TypedDict):
    decision: Literal["done", "continue", "needs_user", "blocked"]
    summary: str
    criteria_results: list[SupervisedCriterionResult]
    missing_items: list[str]
    next_instruction: str
    user_question: str
    progress_summary: str


class RunConfirmationSnapshot(TypedDict):
    """Safe live confirmation projection; never an authorization source."""

    confirm_id: str
    run_id: str
    conversation_id: str
    tool: str
    reason: str
    status: Literal["pending", "processing"]
    executor_kind: NotRequired[Literal["subagent"]]
    parameters: NotRequired[dict[str, str]]
    action_source: NotRequired[Literal["native", "fenced"]]
    scope: NotRequired[str]


class SuperAgentChatConfirmation(RunConfirmationSnapshot):
    node_id: str


# GET thread detail always includes this list (empty after resolution/restart).
SUPER_AGENT_CHAT_CONFIRMATIONS_KEY = "chat_confirmations"

RUN_CONTEXT_KEYS: tuple[str, ...] = (
    "run_id", "job_id", "conversation_id", "owner_session_id", "parent_job_id",
    "depth", "allowed_tools", "skill_policy", "job_registry", "executor",
    "cancel_event", "vision_budget", "interaction_mode", "routing_message",
    "execution_guard", "execution_outcome", "crew_ask_before_execute", "crew_artifacts",
    "member_input_pending", "member_input_yielded",
    "pull_interjections", "mark_interjections_consumed",
    "mcp_active", "trace_messages", "plan_exit_content", "plan_step_title",
    "model_has_vision", "tool_defs", "workspace_dir", "media_intent",
    "tool_schemas", "resolve_mcp_call",
    "annotation_candidates",
    # 「指名出卡」（show_media）的两道门（计划 2026-10-20 §2.1）：
    # show_media_intent —— 本轮用户原文是否明确要求展示某个已有媒体；
    # show_media_candidates —— 本轮可授权展示的媒体候选快照（会话已记录媒体 + 原文明确路径）；
    # show_media_message —— 本轮用户**原文**（只给 show_media 解析代词/文件名用）。
    #   为什么需要它：用户常说「刚才那个视频」——模型拿不到指代对象，只能把整句塞进
    #   `paths`。有了原文，工具就能按「媒体类型 + 候选唯一性」自己判定，模型传 `[]` 即可。
    #   它只做**解析提示**，不构成授权：能不能出卡仍由 intent + candidates 两枚键决定。
    "show_media_intent", "show_media_candidates", "show_media_message",
    # 「精确逐帧」（extract_video_frames_exact）的授权门（计划 2026-10-22 §4.2）：
    # video_frames_intent —— 本轮用户原文是否**明确要求**逐帧/连续帧抽取；
    # 只有承载原始请求的普通主对话 Run 置位，辅助对话/Plan/子 Agent/后台 Job 恒 False。
    # 工具执行层据此 fail closed：没有这枚键就不创建 Job、不写一帧。
    "video_frames_intent",
    "event_sink", "truncation", "partial",
    # 本 Run 是否有「工具确认」回路：普通对话/计划执行 True，子 Agent 与后台 Job False。
    # 围栏来源动作在 False 的形态下直接按原文收尾（不执行、不挂起、不等待超时）。
    "confirmation_ui",
    # 两枚**曾经逃逸出契约**的跨层裸键（§九.148，源码扫描当场逮到）：
    # trace_system —— SkillAgent 带出的完整系统提示词原文（trace 只记增量、不含 system）；
    # context_reset —— reset_context 工具置位的「本轮重置请求」，收尾路径据此落 metadata.session_start。
    "trace_system", "context_reset",
    # 本轮是这条会话的第几个用户轮次（1 起；由 `run/chat.py` 组装时算好）：供 skills/agent.py
    # 给图片批注入标签标注「第 N 轮装载」——标签会被 trace 重放进后续每一轮，不带轮次就分不清
    # 「历史旧图」与「当前成品」（§九.150）。
    "turn_index",
    # Agent 循环内自动整理的入口（run/chat 只给普通主对话与计划置位；aux 恒缺省）：
    # callable(messages, trace_start, limit, budget, used) -> {"history", "limit", "budget"}。
    # skills/agent 在步与步之间调用；返回 history 为空 = 本步不整理，照常发请求。
    "compact_context", "adaptive_compact",
    "trace_view", "trace_checkpoint", "tool_loop_complete", "model_view_transform", "goal_cycle", "goal_id",
    # 整理完成后，下一次完整请求组装好时推送一次包含 system/schema 的占用估算。
    "context_estimate_pending",
    "model_key", "context_limit", "context_limit_source",
    # 普通等待（job_wait notify_on_completion，计划 2026-11-16）：
    # conv_kind / run_origin —— 登记授权面（辅助对话、监督/依赖续办不得登记）；
    # job_wait_handoff —— 交接事实（wait_id/targets），Agent 循环据此走专用出口。
    "conv_kind", "run_origin", "job_wait_handoff",
)

# 运行期保持 dict 形态（零行为变化）；"带默认值/校验"经由工厂与校验函数落地，
# 避免把 TypedDict 硬切成 dataclass 的改写型手术风险（哲学⑥ 守则④）。
def default_run_context() -> dict[str, Any]:
    """构造带默认值的 RunContext（缺失键由消费方按需读取，字段按类型入位）。"""
    return {
        "run_id": "",
        "job_id": "",
        "conversation_id": "",
        "owner_session_id": "",
        "parent_job_id": "",
        "depth": 0,
        "allowed_tools": [],
        "skill_policy": {},
        "job_registry": None,
        "executor": None,
        "cancel_event": None,
        "vision_budget": None,
        "interaction_mode": "craft",
        "routing_message": "",
        # 插话回调（由 run/chat 组装时注入）：缺省 None = 本轮不支持插话，
        # agent 侧的消费点会直接跳过（子 Agent/计划等形态不排队插话）。
        "pull_interjections": None,
        "mark_interjections_consumed": None,
        # 自动整理入口（run/chat 只给非 aux 的 Run 置位）：缺省 None = 循环内不整理。
        "compact_context": None,
        "adaptive_compact": None,
        "trace_view": None,
        "trace_checkpoint": None,
        "tool_loop_complete": None,
        "model_view_transform": None,
        "member_input_pending": None,
        "member_input_yielded": False,
        "goal_cycle": None,
        "goal_id": "",
        "context_estimate_pending": False,
        "model_key": "",
        "context_limit": 0,
        "context_limit_source": "unknown",
        "mcp_active": False,
        "trace_messages": [],
        "plan_exit_content": "",
        "plan_step_title": "",
        "model_has_vision": False,
        "tool_defs": None,
        "tool_schemas": None,
        "resolve_mcp_call": None,
        "crew_ask_before_execute": False,
        "crew_artifacts": None,
        "execution_guard": None,
        "execution_outcome": None,
        "workspace_dir": "",
        "media_intent": False,
        "annotation_candidates": None,
        # 指名出卡（show_media）：缺省 False + 空候选 = **一律拒绝出卡**。
        # 只有承载用户原始请求的普通主对话 Run 才置位（辅助对话 / Plan / 子 Agent /
        # 后台 Job 永不置位），因此"忘装配"退化成"不出卡"而不是"随便出卡"。
        "show_media_intent": False,
        "show_media_candidates": [],
        # 本轮用户原文（只给 show_media 解析代词/文件名用；空 = 没有原文，按无指代处理）。
        "show_media_message": "",
        # 精确逐帧授权门：缺省 False = 一律拒绝（"忘装配"退化成"不创建 Job"，
        # 而不是"任何会话都能把整段视频抽成几千张图"）。
        "video_frames_intent": False,
        # 用户轮次序号（1 起）：0 = 未提供（子代理/计划执行没有"轮"的概念）。
        "turn_index": 0,
        # 事件出口（可调用）：工具实现把「实时进度」交给它，由宿主统一落库 + SSE 广播。
        # 工具层不直接持有 manager，避免把 run 内部结构泄漏到工具实现里。
        "event_sink": None,
        # 本轮答复的截断自述信息（{"finish_reason","truncated","continued"}）；
        # 由 skills/agent.py 写入、run/chat.py 落进消息 metadata。
        "truncation": {},
        # 默认「有确认回路」：只有明确知道没有确认入口的形态（子 Agent / 后台 Job）
        # 才显式置 False，避免缺失字段时把正常自动化误伤成「不可确认」。
        "confirmation_ui": True,
        # 本轮正文**不完整**的自述信息（{"reason","attempts"}）：工具协议连续解析失败时
        # agent 仍把模型原文落库，但必须标注「未完成」，由 run/chat.py 落进 metadata.partial
        # （前端已有「未完成」徽标）。与 truncation 的区别：那是长度截断，这是格式校验失败。
        "partial": {},
        # SkillAgent 带出的完整系统提示词原文（trace 增量不含 system）：first_turn 落盘取这份。
        "trace_system": "",
        # reset_context 工具的本轮重置请求（{"at","source","handoff_path","note","tasks"}）：
        # 空 dict = 本轮没有重置请求；收尾路径据此把分割线写进 assistant 消息 metadata。
        "context_reset": {},
        # 普通等待授权面与交接事实（缺省 = 普通用户 Run、没有交接）。
        "conv_kind": "main",
        "run_origin": "user",
        "job_wait_handoff": {},
    }


def validate_run_context(ctx: Any) -> list[str]:
    """校验 RunContext：返回非法键清单（空列表=合法）。

    只做白名单与键名检查；类型错误由各消费方按既有防御式读取兜底（不改变运行行为）。
    """
    if not isinstance(ctx, dict):
        return ["<not-a-dict>"]
    return sorted(set(ctx.keys()) - set(RUN_CONTEXT_KEYS))


# ---- 交互选项组契约（写入方 run/chat，重放方 core/choices + http，消费方前端选择面板）----
# 组结构：{"prompt": 题目标题, "choices": [显示文字...], "choice_values": [提交值...],
#         "mode": "single"|"multi", "source": "explicit"|"natural"}；choice_values 可选，按索引对应。
# 选项也可写成 {"label": 显示文字, "value": 提交值}；旧字符串保持显示/提交相同，原文不截断。
# 兼容历史：message.metadata.choices（纯字符串数组，无题目）由规范化升级为单组。
CHOICE_GROUP_KEYS: tuple[str, ...] = ("prompt", "choices", "choice_values", "mode", "source")
CHOICE_MODES: tuple[str, ...] = ("single", "multi")
SOURCE_EXPLICIT = "explicit"   # 来自回复里的 ```naiba-choices 结构化代码块（有效块优先）
SOURCE_NATURAL = "natural"     # 来自自然语言识别的"请选择…" + 编号/字母列表
CHOICE_SOURCES: tuple[str, ...] = (SOURCE_EXPLICIT, SOURCE_NATURAL)
DEFAULT_CHOICE_MODE = "single"
# 回复中显式结构化选项的围栏语言标记（模型输出约定，不是工具，也不进工具目录）。
EXPLICIT_CHOICE_FENCE = "naiba-choices"


# ---- MCP 服务配置契约（config 写入 / mcp 运行期消费 / 前端列表与编辑表单回显）----
# 「连接建立」超时（毫秒）：每个 MCP 服务可单独配，缺省 20000（= 引入该字段前的硬编码
# 20 秒，旧配置零行为变化）。与 ``env["MCP_TOOL_TIMEOUT"]`` / ``call_timeout_seconds``
# （单次**工具调用**，默认 620 秒）是两件事，**不要合并**。
MCP_START_TIMEOUT_MS_DEFAULT = 20000
MCP_START_TIMEOUT_MS_MIN = 5000
MCP_START_TIMEOUT_MS_MAX = 600000
# ``state()`` 回显的配置字段：env **只回显 KEY**（``env_keys``），值不出接口
# ——env 里常见 GITHUB_TOKEN 一类令牌。
MCP_STATE_CONFIG_KEYS: tuple[str, ...] = ("command", "args", "env_keys", "start_timeout_ms")


class NewConversationDefaultSettings(TypedDict):
    """设置页显式保存的新对话默认；两项成对写入，空串表示未设置。"""

    new_conversation_model_key: str
    new_conversation_model_name: str


NEW_CONVERSATION_DEFAULT_FIELDS = (
    "new_conversation_model_key", "new_conversation_model_name",
)


@runtime_checkable
class ConfigView(Protocol):
    """运行时对 config 的最小访问面（构建时校验；成员 ⊆ ConfigStore 实际面）。"""

    data: dict[str, Any]
    lock: Any

    def profile(self, model_key: str) -> dict[str, Any]: ...
    def resolve_conversation_model_key(self, model_key: str = "", provider_id: str = "") -> str: ...
    def resolve_data_dir(self, raw: str | None = None) -> Any: ...
    def resolve_workspace_dir(self, raw: str | None = None) -> Any: ...
    def resolve_managed_skills_dir(self, raw: str | None = None) -> Any: ...
    def get_agent(self, agent_id: str) -> dict[str, Any] | None: ...
    def default_agent_id(self) -> str: ...
    def workspace_dir_for_group(self, name: str) -> str: ...
    def get_hidden_skill_ids(self) -> list[str]: ...
    def public_agents(self) -> list[dict[str, Any]]: ...
    def update_settings(self, body: dict[str, Any]) -> dict[str, Any]: ...
    def save(self) -> None: ...


@runtime_checkable
class AppContext(Protocol):
    """组装根的最小访问面（NaibaChatApp 实例即满足；运行时模块按此注入而非 Any）。"""

    config: ConfigView
    paths: Any
    storage: Any
    runs: Any
    tasks: Any
    jobs: Any
    job_waits: Any
    system_resources: Any
    studio: Any
    comfyui: Any
    plans: Any
    catalog: Any
    vision: Any
    web_search: Any
    models: Any
    executor: Any
    tool_registry: Any
    updater: Any
    capabilities: Any
    mcp: Any
    # QQ 渠道（NapCatQQ / OneBot v11）：服务只暴露 status/bindings/adapter，
    # 不把 OneBot 解析或 QQ 身份判定塞进 run 域（见 naiba/channels/service.py）。
    onebot: Any
    listener_host: str
    update_restart_callback: Any
    data_migration: dict[str, Any]


class RunContext(TypedDict, total=False):
    """一轮执行（Run/Job/子 Agent）的共享上下文。所有键均可选：不同执行形态按需填充。"""

    run_id: str                      # 本轮 Run id
    job_id: str                      # 本 Job id（子 Agent/后台任务形态）
    conversation_id: str             # 会话 id
    owner_session_id: str            # 归属会话（job_kill 的读写边界）
    parent_job_id: str               # 父 Job id（父子级联取消用）
    depth: int                       # 子 Agent 嵌套深度
    allowed_tools: list[str]         # 本轮可用工具集
    skill_policy: dict[str, Any]     # Skill 策略（冻结集/引用集）
    job_registry: Any                # JobRegistry（后台 Job 工具用）
    executor: Any                    # ToolExecutor（工具执行与权限确认）
    cancel_event: Any                # threading.Event（取消信号）
    crew_artifacts: Any  # Host-bound output scope. Never accepted from a tool or HTTP caller.
    crew_ask_before_execute: bool
    member_input_pending: Callable[[], bool] | None
    member_input_yielded: bool
    execution_guard: Callable[[], str] | None
    execution_outcome: dict[str, Any] | None
    vision_budget: Any               # VisionBudget（本轮视觉预算）
    interaction_mode: str            # craft / plan / ask
    routing_message: str             # 触发本轮的用户消息
    pull_interjections: Any          # 拉取「已引导待消费」插话回调（返回 list[dict]）
    mark_interjections_consumed: Any # 标记插话已消费回调（callable(message_ids)）
    # ---- 扩展键（生产方写入、消费方读取，属既有隐式协议，一并显式化）----
    mcp_active: bool                 # 本轮是否激活 MCP（skills 写入）
    trace_messages: list[Any]        # 本轮 trace 原样消息（技能层写入）
    plan_exit_content: str           # Plan 出口内容（async_tasks 读取）
    plan_step_title: str             # 当前计划步骤标题（metadata 用）
    model_has_vision: bool           # 会话大脑模型是否支持图片（vision_analyze 执行分流）
    tool_defs: dict[str, Any] | None # 会话化 def 覆盖（如 vision_analyze 按模型能力换形态）
    tool_schemas: list[dict[str, Any]] | None  # 本次智能主会话已筛选的模型声明，同步用于工具列表和首轮
    resolve_mcp_call: Callable[..., Any] | None  # 仅宿主可注入：解析到单次已授权的实际 MCP 工具和复核上下文
    workspace_dir: str               # 本轮会话工作区（解析后的绝对路径；产物类工具落盘默认位置）
    media_intent: bool               # 用户本轮是否明确要求看图（枚举类工具的 intent_gated 门禁）
    # 只在标注路径失效时，从本轮冻结历史取得媒体记录；不向模型发送、不授予额外读权限。
    annotation_candidates: Callable[[], list[dict[str, Any]]] | None
    # ---- 指名出卡（show_media）的两道门 ----
    # show_media_intent：本轮用户原文是否明确要求展示某个已有媒体（只由普通主对话 Run 置位）
    show_media_intent: bool
    # 可授权展示的媒体候选快照：[{kind, name, source, thumb_path}]；只来自会话已记录媒体
    # （metadata.attachments / tool_runs[].media）与本轮用户原文里明确给出的工作区路径。
    show_media_candidates: list[dict[str, Any]]
    # 本轮用户原文：只给 show_media 解析「刚才那个视频」这类代词用（不构成授权）。
    show_media_message: str
    # 精确逐帧授权门：本轮用户原文是否明确要求逐帧/连续帧抽取（只由普通主对话 Run 置位）
    video_frames_intent: bool
    # ---- 透明化/截断自述（工具实时进度出口 + 本轮答复截断信息）----
    event_sink: Any                  # 工具实时进度出口（callable(dict) -> None；缺省不报进度）
    truncation: dict[str, Any]       # 本轮答复截断信息（finish_reason / truncated / continued）
    confirmation_ui: bool            # 本 Run 是否有工具确认回路（子 Agent / 后台 Job 为 False）
    partial: dict[str, Any]          # 本轮正文不完整（reason / attempts）→ 消息 metadata.partial
    # ---- 两枚曾逃逸的跨层键（§九.148：写侧在技能/工具层，读侧在 run/chat 收尾）----
    trace_system: str                # SkillAgent 带出的完整系统提示词原文（first_turn 落盘用）
    context_reset: dict[str, Any]    # reset_context 的本轮重置请求 → 消息 metadata.session_start
    turn_index: int                  # 本轮是第几个用户轮次（1 起）→ 图片批标签「第N轮装载」
    adaptive_compact: Any           # 收到最终的 system、工具与请求选项后，在首轮和工具循环按预算整理。
    compact_context: Any             # Agent 循环内自动整理入口（callable；缺省 None = 本步不整理）
    trace_view: dict[str, Any] | None # 原始执行轨迹的版本化模型投影，缺省重放完整轨迹
    trace_checkpoint: Any            # 整理后持久化原轨迹追加段与投影的可信回调
    tool_loop_complete: Any          # 可信任务适配器的工具组完成钩子，返回正文或 None
    model_view_transform: Any        # 可信任务适配器的下一请求视图变换，不修改原始 trace
    goal_cycle: Any                  # 可信 GOAL 轮次；模型/普通聊天请求不能填写
    goal_id: str                     # 归属 GOAL 编号（供子代理/后台任务跨轮关联与级联取消）
    context_estimate_pending: bool   # 下一次正式请求前推送整理后的完整输入估算
    model_key: str                   # 本轮模型键（供实时用量事件标记）
    context_limit: int                # 本轮有效窗口（profile 或类型回退）
    context_limit_source: str         # 窗口来源（profile / local_default / unknown）
    # ---- 普通等待（job_wait notify_on_completion）----
    conv_kind: str                   # main / aux（辅助对话不得登记自动回复）
    run_origin: str                  # user / supervised / dependency / job_wait
    # 交接事实（仅本次 Run 内有效）：{"wait_id": str, "targets": list[str]}
    # 由 job_wait 处理器在登记成功后写入；Agent 循环据此走专用交接出口。
    job_wait_handoff: dict[str, Any]


class EventType(str, Enum):
    """流式事件 type 契约（前端无线变更；新增事件必须先加进这里）。"""

    # ---- 对话流（前端 handleChatEvent 可处置）----
    DELTA = "delta"
    REASONING = "reasoning"
    REASONING_START = "reasoning_start"
    REASONING_DELTA = "reasoning_delta"
    REASONING_END = "reasoning_end"
    STATUS = "status"
    SKILLS = "skills"
    SKILL_WARNING = "skill_warning"
    TOOLS_AVAILABLE = "tools_available"
    TOOL_START = "tool_start"
    TOOL_PROGRESS = "tool_progress"
    TOOL_RESULT = "tool_result"
    TOOL_CONFIRM = "tool_confirm"
    CHOICE = "choice"
    CANCELLED = "cancelled"
    RUN_FAILED = "run_failed"
    RUN_STARTED = "run_started"
    CONTEXT_FULL = "context_full"
    # 自动压缩上下文（docs/plans/2026-10-26-自动压缩上下文计划.md）：
    # hint 为仅提醒，skipped 为自动整理没有可用区间。两者共用本轮一次的提示额度。
    COMPACTION = "compaction"
    DONE = "done"
    ERROR = "error"
    DEBUG_CACHE = "debug_cache"
    DEBUG_STREAM = "debug_stream"
    HEARTBEAT = "heartbeat"
    # ---- 插话（interjection）：运行中排队的新指令 ----
    # user_guidance 用户点了「引导」；interjection_consumed agent 已在某一步取走。
    USER_GUIDANCE = "user_guidance"
    INTERJECTION_CONSUMED = "interjection_consumed"

    # ---- Agent 循环记录（无消费事件已随阶段 4 清理）----
    # Subagent Job event sinks retain these internal activity facts for logs.
    TOOL_REQUESTED = "tool_requested"
    TOOL_STARTED = "tool_started"
    # ---- Job 域（字段动态展开，宽松）----
    JOB_STATUS = "job_status"
    JOB_FINISHED = "job_finished"
    JOB_LOG = "job_log"
    JOB_CHECK = "job_check"
    OUTPUT = "output"
    # ---- 实时用量（流式期间每完成一次请求推送，前端尾端框实时更新）----
    USAGE = "usage"
    USAGE_OBSERVATION = "usage_observation"  # 仅账本，不触发实时用量或上下文圆环。


class EventPayload(TypedDict, total=False):
    """流式事件负载契约（各事件 type 字段的并集；wire 版式零变化，仅类型标注）。

    实际负载键与前端消费键的一致性由 tests/test_contracts 以 golden 基线反查校验：
    任何 emit 负载出现新键而本契约未登记，即判定为漂移；新增事件字段必须先加进这里。
    """

    type: str
    message: str
    content: str
    reasoning: str
    text: str
    # 对话流 / 状态
    run_id: str
    sequence: int
    status: str
    attempt: int
    limit: int
    used: int
    budget: int
    reason: str
    followup_run_id: str
    # done 事件里的「新会话」重置信息（模型调 reset_context 成功时才有）：终态事件不再带
    # 完整消息，前端要靠它在收尾瞬间把种子消息预填进输入框（重载路径只画分割线、不填）。
    session_start: dict[str, Any]
    # 自动压缩上下文（compaction 事件）：region_messages 与
    # freed_est 是整理条数与预计释放量（前端 toast 与整理卡摘要用）；attempts 是失败时
    # 每次总结尝试的输入/输出规模与原因类别（旁路诊断，只进事件流，不进模型请求）。
    action: str
    generator: str
    region_messages: int
    freed_est: int
    attempts: list[dict[str, Any]]
    context_tokens: int
    model_key: str
    context_limit_source: str
    # context_full 的 in-flight 诊断（只进事件流，不进模型请求、不进消息正文）：
    # source 说明是谁判定的越界，estimate/last_input/growth 是请求前的三份口径，
    # margin 是给下一次请求留的安全余量，projected 是带余量的占用，candidates 是
    # 最近一次整理看到的安全边界数，compacted 表示最后一次整理是否真的缩短了工作视图。
    source: str
    estimate: int
    last_input: int
    growth: int
    margin: int
    projected: int
    calibrated: bool
    candidates: int
    compacted: bool
    # 存量形态（v24 前的 cancelled/error 事件会带，新契约不再发射；前端仍容忍重放旧事件流）。
    partial_message: dict[str, Any]
    # 工具流
    tool: str
    tool_name: str
    tool_desc: str
    arguments: dict[str, Any]
    confirm_id: str
    confirm_processing: bool
    confirm_resolved: bool
    success: bool
    # 工具调用实例序号（同一轮并行调用同名工具时，前端据此把事件贴到正确的卡片上）
    seq: int
    # 动作来源（计划 2026-10-01 §3.1）：native / bare_protocol_tail / fenced。
    # fenced（整条响应就是一个围栏块里的工具动作）无论会话档位都先要一次确认。
    action_source: str
    # 媒体（宿主在工具产出时提取的托管记录：kind/name/source/thumb_path，可选 original_path；
    # media_truncated 为分桶截断的自述信息，前端据此渲染提示块）
    media: list[dict[str, Any]]
    media_truncated: dict[str, Any]
    tools: list[dict[str, Any]]
    skills: list[dict[str, Any]]
    choices: list[str]
    choice_groups: list[dict[str, Any]]
    # choice 事件的来源消息 id：前端以「会话 + 来源消息」为键保存临时选择，
    # 缺了它 choice 与随后的 done 会各算一个来源，面板会在两事件之间被重建（选择被清空）。
    message_id: str
    plan: dict[str, Any]
    # 存量形态（v24 前的 cancelled 事件会带，新契约不再发射；前端仍容忍重放旧事件流）。
    aborted_message: dict[str, Any]
    # 诊断
    label: str
    lines: list[str]
    # Job 流
    kind: str
    phase: str
    handle: str
    next_check_in: int
    shot: int
    total: int
    files: list[str]
    index: int
    prompt_id: str
    line: str
    # 子 Agent / 计划
    current_step: str
    error: str
    result: str
    # 实时用量（usage 事件负载；与消息 metadata.usage 同构）
    usage: dict[str, Any]
    billing: dict[str, Any]  # 当前 run 逐次累计，与仅用于圆环的 usage 分开。


# 事件 type → 允许的负载键（不含公共键 type/run_id/sequence/created_at；None = 宽松，
# 仅校验 type 存在性——job 域字段经 **fields/dict 动态展开，无法静态钉死）。
# 权威来源：各发射点取证（阶段 2 契约收口），守门 tests/test_events_contract.py 强制。
# 历史消息排序契约：后端唯一决定消息顺序（(created_at, rowid)），前端按 API
# 返回数组顺序渲染、不自行排序——见 tests/test_contracts.py 守门。
MESSAGE_ORDER_KEYS: tuple[str, ...] = ("created_at", "rowid")

# run 的**终态事件**：事件流里代表"这一轮真的结束了"的三个 type（前端收到即停止轮询）。
# 唯一权威定义，两处消费：
#   ① `http._stream_run` 判"终态事件是否已送达客户端"——状态置终态与终态事件落库不是一次
#      原子写，只看状态就关流会让客户端整轮收不到终态事件（见该函数注释）；
#   ② `storage.terminal_event_sequence` 查该 run 有没有落过终态事件（宽限判据）。
TERMINAL_RUN_EVENT_TYPES: tuple[str, ...] = ("done", "cancelled", "error")

# ---- Studio（工作台）任务事件契约 ----
# Studio 生成任务走 naiba/studio 自己的生命周期（runner 用 ModelRuntime.complete() 的
# status 回调转发增量），事件存 `data_dir/studio/tasks/<id>.events.jsonl`，由
# `/api/studio/tasks/<id>/events?after=<n>` 提供 cursor 读取；与聊天 Run 的
# TERMINAL_RUN_EVENT_TYPES / run_events 无关。
STUDIO_TASK_EVENT_TYPES: tuple[str, ...] = (
    "status", "reasoning_delta", "delta", "usage", "done", "cancelled", "error",
)
STUDIO_TERMINAL_TASK_EVENT_TYPES: tuple[str, ...] = ("done", "cancelled", "error")
# 任务状态机（store/runner/jobs 与前端共用口径）：
# queued → running → done | cancelled | failed；服务启动遗留 running 收敛为 interrupted。
STUDIO_TASK_STATUSES: tuple[str, ...] = (
    "queued", "running", "done", "cancelled", "failed", "interrupted",
)

EVENT_PAYLOAD_KEYS: dict[str, frozenset[str] | None] = {
    # ---- 对话流（前端 handleChatEvent 可处置）----
    "run_started": frozenset({"run_id"}),
    "status": frozenset({"message"}),
    "skills": frozenset({"skills"}),
    "skill_warning": frozenset({"message"}),
    "tools_available": frozenset({"tools"}),
    "delta": frozenset({"content"}),
    "reasoning_start": frozenset(),
    "reasoning_delta": frozenset({"content"}),
    "reasoning_end": frozenset(),
    "reasoning": frozenset({"content"}),
    "tool_start": frozenset({"tool", "arguments", "reason", "seq", "action_source"}),
    "tool_requested": frozenset({"tool", "arguments", "reason", "seq", "action_source"}),
    "tool_started": frozenset({"tool"}),
    # 工具实时进度（pwsh / run_skill_script 逐行 stdout+stderr）：line 为一行原文，
    # seq 与 tool_start/tool_result 同值，前端据此把行贴到正确的运行卡片上。
    "tool_progress": frozenset({"tool", "line", "seq"}),
    "tool_result": frozenset({"tool", "success", "result", "arguments", "reason", "media", "media_truncated", "seq", "action_source"}),
    "tool_confirm": frozenset({"tool_name", "tool_desc", "arguments", "confirm_id", "action_source", "confirm_processing", "confirm_resolved"}),
    "choice": frozenset({"choices", "choice_groups", "message_id"}),
    # cancelled / error 也**不再携带**完整消息对象（aborted_message / partial_message）：
    # 与 done 同一口径——消息本体先落库，事件里带一份等于写进 run_events 再被终态瘦身删掉
    # （error 的 partial_message 连瘦身都没覆盖过，会永久留在库里）。前端收尾时重载会话
    # （GET /api/conversations/<id>）拿完整消息；`message` 仍是短文案/错误原因本身。
    "cancelled": frozenset({"message"}),
    "run_failed": frozenset({"error"}),
    "context_full": frozenset({"limit", "used", "budget", "source", "estimate", "last_input", "growth",
                               "margin", "projected", "calibrated", "candidates", "compacted"}),
    # 自动整理：action=hint / skipped / started / compacted / estimated / failed。estimated 只更新占用。
    "compaction": frozenset({"action", "generator", "region_messages", "freed_est", "used", "limit", "message", "reason", "attempts", "error", "context_tokens", "model_key", "context_limit_source"}),
    # done **不带** `message`：终态消息由前端收尾时重载会话（GET /api/conversations/<id>）
    # 拿到，事件里带着它等于把整份消息（含 metadata.trace，实测最长 318KB）写进 run_events
    # 再被终态瘦身删掉。这里只放"只有事件能给的即时动作"字段。
    "done": frozenset({"session_start", "followup_run_id", "plan"}),
    "error": frozenset({"message"}),
    "debug_cache": frozenset({"label", "lines"}),
    "debug_stream": frozenset({"label", "lines"}),
    "heartbeat": frozenset(),
    # ---- 插话（interjection）----
    # user_guidance：用户点了「引导」→ 前端把队列行升格成正式消息行 + 撤销旧工具确认。
    # interjection_consumed：agent 已在某一步取走该插话（前端把队列行置灰移除）。
    "user_guidance": frozenset({"message_id", "message"}),
    "interjection_consumed": frozenset({"message_id", "message"}),
    # ---- Job 域（字段动态展开，宽松）----
    "job_status": None,
    "job_finished": None,
    "job_log": frozenset({"line"}),
    "job_check": None,
    "output": frozenset({"line"}),
    # ---- 实时用量 ----
    "usage": frozenset({"usage", "billing"}),
    "usage_observation": frozenset({"billing"}),
}


# ---- 对话侧栏批量管理（归档 / 删除）----
# 动作名、单次上限与逐项失败码。前端按这里登记的口径分批提交（归档 100 / 删除 20），
# 路由 `POST /api/conversations/batch` 复用同一集合校验。
CONVERSATION_BATCH_ACTIONS: tuple[str, ...] = ("archive", "unarchive", "delete")
CONVERSATION_BATCH_MAX_IDS = 100
CONVERSATION_BATCH_FAILURE_CODES: tuple[str, ...] = ("not_main", "missing", "busy")


class ConversationBatchFailure(TypedDict):
    id: str
    code: str
    error: str


class ConversationBatchResult(TypedDict):
    action: str
    # 删除对「已经不存在的会话」算成功（重复提交不报错）。
    succeeded: list[str]
    failed: list[ConversationBatchFailure]


# 已迁往 naiba.core.messages（收官线 ③；保留 re-export 兼容，既有导入零改动）。
from naiba.core.messages import MESSAGE_METADATA_KEYS, MetadataKeys  # noqa: E402,F401
