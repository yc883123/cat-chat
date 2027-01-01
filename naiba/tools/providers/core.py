"""core 域工具 Provider：核心工具「schema + 实现函数」单一定义。

实现函数自 ``ToolExecutor._tool_*`` 原样抽取（self → ctx，字节语义等价；Phase 3 双轨对拍：
旧方法保留至 Phase 5，本模块为权威实现），共用的路径解析/规则函数随迁。

执行统一签名：``fn(ctx, arguments, active_skills=None)``（返回值与旧方法一致，均为 str）；
绑定为 ToolSpec.execute 时统一归一为 ``(arguments, active_skills, run_context) -> (success, result)``。
"""
from __future__ import annotations

import dataclasses
import fnmatch
import json
import logging
import os
import queue
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from naiba import net as net_io
from naiba.core.attachments import resolve_show_media_target
from naiba.core.contracts import (
    PWSH_DEFAULT_OUTPUT, PWSH_MAX_OUTPUT, READ_FILE_PAGE_CHARS, READ_FILE_START_CHAR,
    SEARCH_FILES_PAGE_CHARS, SEARCH_FILES_START_MATCH,
)
from naiba.core.diagnostics import _permission_debug_enabled
from naiba.core.paths import path_within, path_within_any, within_detail
from naiba.tools.registry import (
    ToolSpec,
    build_core_tool_specs,
    build_harness_alias_specs,
    media_declaration_for,
)

logger = logging.getLogger("naiba.tools.core")

POWERSHELL_UTF8_PREFIX = (
    "$utf8 = [System.Text.UTF8Encoding]::new($false); "
    "[Console]::InputEncoding = $utf8; [Console]::OutputEncoding = $utf8; $OutputEncoding = $utf8;"
)

# ---- 工具实时进度（pwsh / run_skill_script）----
# 逐行推送的最小间隔（秒）：一次 `npm install` 能吐几千行，逐行落 run_events 会把库撑爆；
# 按时间片合并（丢弃中间行、只报最新一行）既让用户"看得见在动"，又不放大存储。
LIVE_PROGRESS_INTERVAL = 0.25
# 单次工具调用的推送条数上限（同样的防膨胀护栏；超出后不再推送，只保证最终结果完整）。
LIVE_PROGRESS_MAX_EVENTS = 300
# 单行原文上限（超长行不整行回传，避免事件体积失控）。
LIVE_LINE_MAX = 400


class _LiveProgress:
    """把子进程输出按时间片合并成 ``tool_progress`` 事件（尽力而为，绝不抛错）。"""

    def __init__(self, run_context: Any, tool: str) -> None:
        sink = run_context.get("event_sink") if isinstance(run_context, dict) else None
        self._sink = sink if callable(sink) else None
        self._tool = tool
        self._last = 0.0
        self._pending = ""
        self._sent = 0

    def feed(self, line: str) -> None:
        text = str(line or "").rstrip("\r\n")
        if not text or self._sink is None:
            return
        self._pending = text[:LIVE_LINE_MAX]
        if time.monotonic() - self._last >= LIVE_PROGRESS_INTERVAL:
            self.flush()

    def flush(self) -> None:
        if not self._pending or self._sink is None or self._sent >= LIVE_PROGRESS_MAX_EVENTS:
            return
        payload = {"type": "tool_progress", "tool": self._tool, "line": self._pending}
        self._pending = ""
        self._sent += 1
        self._last = time.monotonic()
        try:
            self._sink(payload)
        except Exception:  # noqa: BLE001 - 进度推送失败绝不能影响工具执行结果
            pass


def _stop_process(process: subprocess.Popen) -> None:
    try:
        process.kill()
    except Exception:  # noqa: BLE001
        pass


def _pwsh_output(stdout: str, stderr: str, max_output: int) -> str:
    """给 stderr 单独留位，避免长 stdout 把命令失败原因挤掉。"""
    if not max_output:
        return ""
    limit = min(max_output, PWSH_MAX_OUTPUT)
    output = (stdout + ("\n" + stderr if stderr else "")).strip()
    if len(output) <= limit:
        return output
    if limit <= 400:
        # 调用者明确只要很短的预览时，元信息也不能挤占整段输出。
        marker = "…（已截断）…" if limit >= 32 else "…"
        head = (limit - len(marker)) // 2
        return output[:head] + marker + output[len(output) - (limit - len(marker) - head):]

    def excerpt(text: str, size: int) -> str:
        if len(text) <= size:
            return text
        head = size // 2
        tail = text[len(text) - (size - head):]
        return f"{text[:head]}\n…（省略 {len(text) - size} 字符）…\n{tail}"

    # 预留两段截断标记和续查提示。两条流各分一半，短的一侧把余量让给另一侧。
    budget = limit - 200
    err_size = min(len(stderr), max(budget // 2, budget - len(stdout)))
    parts = []
    if stdout:
        parts.append("[stdout]\n" + excerpt(stdout, budget - err_size))
    if stderr:
        parts.append("[stderr]\n" + excerpt(stderr, err_size))
    parts.append("（输出已截断。可查原日志，或对只读查询用 Select-Object -Skip N -First M 分段。不要重复执行有副作用的命令。）")
    return "\n".join(parts)


def _run_streaming_command(
    command: list[str],
    *,
    cwd: Path,
    timeout: int,
    max_output: int,
    tool: str,
    run_context: dict[str, Any] | None = None,
    env: dict[str, str] | None = None,
) -> str:
    """Popen + 读者线程 + 队列执行命令：实时回报逐行输出，终态返回 ``exit_code=<n>`` 前缀文本。

    两条硬约束（都与既有实现的行为差异有关，改动时必须保持）：

    1. **不能用 ``readline`` 直读**（``jobs.py:_run_shell`` 的写法）：子进程长时间无输出时
       ``readline`` 会永久阻塞，循环体里的取消/超时检查形同虚设——用户点「停止」要等命令
       自己跑完才有反应。这里读者线程把行推进 ``queue``，主循环 ``get(timeout=0.2)`` 轮询，
       取消与超时都能在 200ms 内响应。
    2. **返回值必须保留 ``exit_code=<n>\\n`` 前缀**：``_result_success`` 用
       ``^exit_code=(-?\\d+)`` 判定成败，丢前缀会让失败命令静默变成成功。
    """
    live = _LiveProgress(run_context, tool)
    cancel_event = run_context.get("cancel_event") if isinstance(run_context, dict) else None
    process = subprocess.Popen(
        command,
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    lines: "queue.Queue[tuple[str, str]]" = queue.Queue()

    def _reader(stream: Any, channel: str) -> None:
        try:
            if stream is None:
                return
            for raw_line in stream:
                lines.put((channel, raw_line))
        except Exception:  # noqa: BLE001 - 管道被终止时读异常属正常收尾
            pass
        finally:
            lines.put((channel, ""))  # EOF 哨兵：主循环据此判定"管道已排空"

    readers = [
        threading.Thread(target=_reader, args=(process.stdout, "out"), daemon=True, name="naiba-tool-stdout"),
        threading.Thread(target=_reader, args=(process.stderr, "err"), daemon=True, name="naiba-tool-stderr"),
    ]
    for reader in readers:
        reader.start()

    out_lines: list[str] = []
    err_lines: list[str] = []
    eof = 0
    cancelled = False
    timed_out = False
    deadline = time.monotonic() + max(1, int(timeout))
    while eof < 2:
        if cancel_event is not None and cancel_event.is_set():
            cancelled = True
            break
        if time.monotonic() > deadline:
            timed_out = True
            break
        try:
            channel, text = lines.get(timeout=0.2)
        except queue.Empty:
            continue
        if not text:
            eof += 1
            continue
        line = text.rstrip("\r\n")
        (out_lines if channel == "out" else err_lines).append(line)
        live.feed(line)

    if cancelled or timed_out:
        _stop_process(process)
    try:
        returncode = process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        _stop_process(process)
        returncode = -1
    # 读者线程收尾 + 显式关管道：常驻服务里不关会持续泄漏文件句柄（unittest 会直接报
    # ResourceWarning: unclosed file）。先 join 再关，避免把正在阻塞读的线程的流拽掉。
    for reader in readers:
        reader.join(timeout=1.0)
    for stream in (process.stdout, process.stderr):
        try:
            if stream is not None:
                stream.close()
        except Exception:  # noqa: BLE001
            pass
    # 终止后把读者线程可能还在赶路的那几行收干净（不阻塞：队列已排空即返回）。
    while True:
        try:
            channel, text = lines.get_nowait()
        except queue.Empty:
            break
        if text:
            (out_lines if channel == "out" else err_lines).append(text.rstrip("\r\n"))
    live.flush()

    stdout_text = "\n".join(out_lines)
    stderr_text = "\n".join(err_lines)
    note = ""
    if cancelled or (cancel_event is not None and cancel_event.is_set()):
        returncode = -1
        note = "（命令已被用户取消）"
    elif timed_out:
        returncode = -1
        note = f"（命令超过 {max(1, int(timeout))} 秒上限，已强制终止）"
    prefix = f"exit_code={returncode}\n"
    if note:
        prefix += f"{note}\n"
    if tool == "pwsh":
        return prefix + _pwsh_output(stdout_text, stderr_text, max_output)
    output = (stdout_text + ("\n" + stderr_text if stderr_text else "")).strip()
    return prefix + output[:max_output]


def _powershell_literal(value: Any) -> str:
    return "'" + str(value).replace("'", "''") + "'"


@dataclass
class ToolContext:
    """core 域工具的执行上下文（构造注入，不摸 APP 全局）。"""

    workspace: Path
    python_executable: str
    command_timeout: int
    mcp_registry: Any
    mcp_register: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    extra: dict[str, Any] = field(default_factory=dict)
    # 宿主数据目录的动态 getter（None=无托管根）：读取策略把其下的 uploads/generated
    # 视为可信根（用户上传附件/宿主托管产物免确认）。动态获取防 rebind 漂移。
    data_dir_getter: Callable[[], Path] | None = None
    # 本会话「用户已确认可读的工作区外目录」getter（None = 没有这条通道，行为与加字段前逐字节相同）。
    # 与 data_dir_getter 同型：装配期注入、运行期动态取，防状态漂移；入参是 conversation_id。
    # 只被读取类策略消费——写策略不读它（写工作区外仍逐次确认）。
    confirmed_read_roots_getter: Callable[[str], list[Path]] | None = None


# ---- 路径解析（自 ToolExecutor 原样抽取；workspace 参数采用当前运行工作区，缺省回退 ctx。防止装配期配置漂移） ----

def _resolve_tool_path(
    ctx: ToolContext, raw: Any, default_workspace: bool = False, workspace: Path | None = None,
) -> Path:
    ws = workspace if workspace is not None else ctx.workspace
    value = str(raw or "").strip()
    if not value and default_workspace:
        return ws
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = ws / path
    return path.resolve()


def _read_roots(
    workspace: Path,
    active_skills: list[dict[str, Any]],
    data_dir: Path | None = None,
    extra_roots: list[Any] | None = None,
) -> list[Path]:
    """读取类工具的可信根：会话工作区 + active Skill 根 + 宿主托管缓存目录
    （uploads/generated——用户上传附件与宿主产物是"用户放进来的"，不属越界）
    + ``extra_roots``（会话内用户已点过「允许」的工作区外目录，见 ``_confirmed_read_roots``）。"""
    # 工作区根统一 resolve()：path_within 是纯词法比较（core/paths.py 约定"调用方先 resolve"），
    # 调用方若传入未解析的工作区（8.3 短名 / 符号链接 / junction），工作区内的文件会被误判越界。
    roots = [Path(workspace).resolve()]
    if data_dir is not None:
        for rel in ("uploads", "generated"):
            try:
                root = (data_dir / rel).resolve()
            except OSError:
                continue
            if root not in roots:
                roots.append(root)
    for skill in active_skills:
        value = str(skill.get("root") or "").strip()
        if not value:
            continue
        root = Path(value).expanduser().resolve()
        if root not in roots:
            roots.append(root)
    for item in extra_roots or ():
        if not str(item or "").strip():
            continue
        try:
            root = Path(item).expanduser().resolve()
        except (OSError, ValueError, TypeError):
            # 单个坏根不得拖垮整张策略表：跳过它，其余根照旧生效。
            continue
        if root not in roots:
            roots.append(root)
    return roots


def _resolve_read_path(
    ctx: ToolContext,
    raw: Any,
    active_skills: list[dict[str, Any]] | None = None,
    default_workspace: bool = False,
    workspace: Path | None = None,
) -> Path:
    """Resolve relative paths against an active Skill before workspace."""
    ws = workspace if workspace is not None else ctx.workspace
    value = str(raw or "").strip()
    if not value and default_workspace:
        return ws
    path = Path(value).expanduser()
    if path.is_absolute():
        return path.resolve()
    workspace_candidate = (ws / path).resolve()
    if workspace_candidate.exists():
        return workspace_candidate
    matches: list[Path] = []
    for root in _read_roots(ws, active_skills or [])[1:]:
        candidate = (root / path).resolve()
        if path_within(candidate, root) and candidate.exists():
            matches.append(candidate)
    unique = list(dict.fromkeys(matches))
    if len(unique) == 1:
        return unique[0]
    if len(unique) > 1:
        choices = "、".join(str(item) for item in unique[:4])
        raise ValueError(f"相对路径在多个 active Skill 中存在，请改用绝对路径：{choices}")
    return workspace_candidate


# ---- 当前运行工作区（唯一根：Run 快照 workspace_dir → run_context.executor.workspace → 装配期 ctx） ----

def run_workspace(run_context: dict[str, Any] | None) -> Path | None:
    """取当前运行（会话级）工作区：``run_context.workspace_dir`` 优先，其次其 executor.workspace。

    返回 None 表示运行上下文未携带工作区（调用方再回退引擎传入值/装配期值）。
    路径一律显式传递，不闭包捕获装配期可变状态——否则会话切换工作区后判定与执行都会漂移。
    """
    if not isinstance(run_context, dict):
        return None
    raw = str(run_context.get("workspace_dir") or "").strip()
    if not raw:
        raw = str(getattr(run_context.get("executor"), "workspace", "") or "").strip()
    if not raw:
        return None
    try:
        return Path(raw).expanduser().resolve()
    except (OSError, ValueError):
        return None


def policy_workspace(
    ctx: ToolContext, workspace: Path | None, run_context: dict[str, Any] | None,
) -> Path:
    """权限判定用的工作区根：Run 快照 workspace_dir → 引擎传入 workspace → 装配期 ctx.workspace。"""
    resolved = run_workspace(run_context)
    if resolved is not None:
        return resolved
    if workspace is not None:
        try:
            return Path(workspace).expanduser().resolve()
        except (OSError, ValueError):
            pass
    try:
        return Path(ctx.workspace).expanduser().resolve()
    except (OSError, ValueError):
        return Path(ctx.workspace)


def ctx_for_run(ctx: ToolContext, run_context: dict[str, Any] | None) -> ToolContext:
    """按当前运行工作区派生执行上下文（执行侧与判定侧同源）。

    核心工具的 execute 闭包捕获的是装配期 ctx；不派生就会"判定用 Run 工作区、执行读启动期
    工作区"——切换工作区后相对路径读错文件正是由此而来。
    """
    workspace = run_workspace(run_context)
    if workspace is None:
        return ctx
    return dataclasses.replace(ctx, workspace=workspace)


def _log_permission_decision(
    tool: str,
    raw: Any,
    path: Path,
    workspace: Path,
    roots: list[Path],
    run_context: dict[str, Any] | None,
    permission_mode: str,
    reason: str,
) -> None:
    """权限判定诊断（默认关闭，见 core.diagnostics.NAIBA_DEBUG_PERMISSION）。

    输出「当前工作区 / 请求路径（原始与解析后）/ 允许根 / 命中结果 / 理由」，用于确认
    工作区内路径为何被判越界；不改变任何判定结果。
    """
    if not _permission_debug_enabled():
        return
    detail = within_detail(path, roots, raw=raw, workspace=workspace)
    run_id = str((run_context or {}).get("run_id") or "") if isinstance(run_context, dict) else ""
    # 用 warning 级：仓库不配置 logging，info 在任何宿主下都不会输出（诊断开关打开时才走到这里）
    logger.warning(
        "[PERM] tool=%s mode=%s run=%s raw=%s 解析后=%s 当前工作区=%s 允许根=%s 判定=%s 理由=%s",
        tool,
        permission_mode,
        run_id,
        detail["raw"],
        detail["request_resolved"],
        detail["workspace_resolved"],
        [row["resolved"] for row in detail["roots"]],
        f"命中#{detail['hit']}" if detail["inside"] else "未命中",
        reason or "<免确认>",
    )


# ---- 实现函数（自 ToolExecutor._tool_* 原样抽取） ----

# 二进制嗅探长度与判定：NUL 强判定；不可打印控制字符（非 \t\n\r）比例 >5% 辅助
# （GBK/UTF-8 中文文本无 NUL、无控制字符，不会被误伤；PDF/ZIP/图片几乎必含 NUL）。
_BINARY_SNIFF_BYTES = 8192


def _looks_binary(head: bytes) -> bool:
    if not head:
        return False
    if b"\x00" in head:
        return True
    ctrl = sum(1 for byte in head if byte < 0x20 and byte not in (0x09, 0x0A, 0x0D))
    return ctrl / len(head) > 0.05


def _tool_read_file(ctx: ToolContext, args: dict[str, Any], active_skills: list[dict[str, Any]] | None = None) -> str:
    """按字符预算分页，优先返回完整行；单行超限时用 start_line + start_char 续读。

    二进制防护：UTF-8 replace 直读会把 PDF/ZIP/图片的二进制灌成乱码进模型上下文——
    先嗅探（NUL + 控制字符比例），命中则明确报错并按文件类型给出工具引导。

    入参防护（2026-10-13 kimi-k3 空参死循环事故）：模型违反 schema 的
    ``required: ["path"]`` 发空调用时，旧行为把空值静默 resolve 成**工作区根本身**，
    再以 ``PermissionError`` 回灌——该报错对模型零指导价值，实测同一空调用连发
    6 个 run 后触发「连续失败且重复」熔断。现在空 path 直接返回纠错文案；resolve 后
    是目录同样明说请用 list_directory。这两种输入在旧代码下必然失败（开目录必抛
    OSError），故本防护不改变任何成功路径的输出字节。
    """
    raw_path = str(args.get("path") or "").strip()
    if not raw_path:
        return (
            "read_file 缺少 path 参数：必须提供文件路径（绝对路径，或工作区内相对路径）。"
            "若要浏览目录里有哪些文件，请改用 list_directory（其 path 留空即工作区根）。"
        )
    path = _resolve_read_path(ctx, args.get("path"), active_skills)
    if path.is_dir():
        return (
            f"这是目录，不能按文本文件读取：{path}\n"
            "请改用 list_directory 列出该目录内容后，对具体文件路径调用 read_file。"
        )
    try:
        with path.open("rb") as handle:
            head = handle.read(_BINARY_SNIFF_BYTES)
    except OSError:
        raise
    if _looks_binary(head):
        suffix = path.suffix.lower()
        if suffix == ".pdf":
            return (
                "该文件是 PDF 二进制文档，无法按文本读取。"
                "提取文本层请调用 read_pdf；若是扫描版（无文本层），"
                "请先用 pdf_render_pages 渲染页图，再对页图路径调用 vision_analyze 识别内容。"
            )
        if suffix in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
            return "该文件是图片，无法按文本读取；需要看图请调用 vision_analyze 并传入图片路径。"
        return (
            "该文件为二进制格式，无法按文本读取。"
            "如确需读取内容，可用 pwsh 提取（如 txt/无文本层文件的解码），"
            "或让用户转换为文本/图片后再处理。"
        )
    # 旧调用的 max_chars 只允许缩小单次读取量。行号与续读说明也要放得下。
    max_chars = READ_FILE_PAGE_CHARS - 160
    try:
        max_chars = min(max(int(args.get("max_chars", max_chars)), 100), max_chars)
    except (TypeError, ValueError):
        pass
    try:
        max_lines_raw = args.get("max_lines")
        max_lines = None if max_lines_raw in (None, "") else min(max(int(max_lines_raw), 1), 5000)
    except (TypeError, ValueError):
        max_lines = None
    try:
        start_line = max(1, int(args.get("start_line") or 1))
    except (TypeError, ValueError):
        start_line = 1
    start_char = max(0, int(args.get(READ_FILE_START_CHAR) or 0))
    end_line = None
    if args.get("end_line") is not None:
        try:
            end_line = int(args.get("end_line"))
        except (TypeError, ValueError):
            end_line = None
    with_numbers = bool(args.get("with_line_numbers", False))

    lines = path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    total_lines = len(lines)
    if total_lines == 0:
        return "（文件为空）"
    if start_line > total_lines:
        return f"（文件共 {total_lines} 行，start_line={start_line} 已超出范围，请在 1-{total_lines} 之间选取）"
    if start_char >= len(lines[start_line - 1]):
        return f"（start_char={start_char} 已超出第 {start_line} 行的范围，请核对文件内容或从 start_char=0 开始）"
    limit_idx = total_lines
    if end_line is not None:
        if end_line < start_line:
            return f"（end_line={end_line} 小于 start_line={start_line}，无法读取）"
        limit_idx = min(total_lines, end_line)

    chosen: list[str] = []
    remaining = max_chars
    next_char = 0
    for idx in range(start_line - 1, limit_idx):
        if max_lines is not None and len(chosen) >= max_lines:
            break
        prefix = f"{idx + 1}: " if with_numbers else ""
        offset = start_char if idx == start_line - 1 else 0
        line = lines[idx]
        if len(prefix) + len(line) - offset > remaining:
            if not chosen:
                # 只有一行本身放不下时才拆开它。行内偏移按原文计，不能把行号算进去。
                next_char = offset + remaining - len(prefix)
                chosen.append(prefix + line[offset:next_char])
            break
        chosen.append(prefix + line[offset:])
        remaining -= len(chosen[-1])
    else:
        return "".join(chosen)
    last = start_line + len(chosen) - 1
    resume = last if next_char else last + 1
    cut = f"；第 {last} 行按字符预算截断" if next_char else ""
    return ("".join(chosen) + f"\n…（已达读取上限：文件共 {total_lines} 行，已返回第 {start_line}-{last} 行"
            f"{cut}；如需继续请用 start_line={resume} start_char={next_char} 续读）")


def _tool_write_file(ctx: ToolContext, args: dict[str, Any], active_skills: list[dict[str, Any]] | None = None) -> str:
    path = _resolve_tool_path(ctx, args.get("path"))
    content = str(args.get("content") or "")
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if args.get("append") else "w"
    with path.open(mode, encoding="utf-8", newline="") as handle:
        handle.write(content)
    return f"已写入 {path}（{len(content)} 字符）"


def _tool_list_directory(ctx: ToolContext, args: dict[str, Any], active_skills: list[dict[str, Any]] | None = None) -> str:
    """列出目录内容（glob 单入口：原 glob_files 已并入，pattern/files_only 等价）。

    确定性输出：按绝对路径字符串排序（名称序）；超限附续枚举提示（start_after=上一批末条路径）。
    """
    path = _resolve_read_path(ctx, args.get("path"), active_skills, default_workspace=True)
    recursive = bool(args.get("recursive", False))
    limit = min(max(int(args.get("limit", 200)), 1), 1000)
    start_after = str(args.get("start_after") or "").strip()
    pattern = str(args.get("pattern") or "*").strip() or "*"
    files_only = bool(args.get("files_only", False))

    if recursive:
        candidates = list(path.rglob("*"))
        matched = [
            item for item in candidates
            if any(fnmatch.fnmatch(str(item.relative_to(path)), pat)
                   for pat in _expand_glob_braces(pattern))
        ]
    else:
        matched = [
            item for item in path.iterdir()
            if any(fnmatch.fnmatch(item.name, pat)
                   for pat in _expand_glob_braces(pattern))
        ]
    ordered = sorted(matched, key=str)
    filtered = [item for item in ordered if not start_after or str(item) > start_after]
    rows = []
    for item in filtered[:limit]:
        if files_only and item.is_dir():
            continue
        rows.append(f"{'DIR ' if item.is_dir() else 'FILE'} {item}")
    text = "\n".join(rows) or "未找到匹配文件"
    if len(filtered) > limit and rows:
        last = rows[-1].split(" ", 1)[-1]
        text += (
            f"\n…（共 {len(filtered)} 项，已列出前 {limit} 项，按名称排序；"
            f"如需更多请用 start_after=「{last}」重试）"
        )
    return text


def _expand_glob_braces(pattern: str) -> list[str]:
    """展开 glob 模式里的 {a,b,c} 花括号组（pathlib.glob 不支持花括号）。

    例如 "**/*.{png,jpg}" -> ["**/*.png", "**/*.jpg"]。仅做展开，不校验路径。
    """
    results = [pattern]
    changed = True
    while changed:
        changed = False
        nxt: list[str] = []
        for pat in results:
            m = re.search(r"\{([^{}]*)\}", pat)
            if not m:
                nxt.append(pat)
                continue
            changed = True
            for option in m.group(1).split(","):
                nxt.append(pat[: m.start()] + option + pat[m.end():])
        results = nxt
    seen: set[str] = set()
    ordered: list[str] = []
    for pat in results:
        if pat not in seen:
            seen.add(pat)
            ordered.append(pat)
    return ordered


def _search_one_file(
    path: Path, content: str, query: str, *, compiled, ignore_case: bool,
    context_lines: int, multiline: bool, skip: int, budget: int,
) -> tuple[str, int, int]:
    """返回本页文件块、该文件命中数、实际展示数。每页只缓存需要显示的命中位置。"""
    hits = shown = 0
    rows: list[str] = []
    header = f"{path}:"

    def append_hit(block: str) -> bool:
        nonlocal shown, budget
        cost = len(block) + 1 + (0 if rows else len(header))
        if cost > budget:
            return False
        rows.append(block)
        shown += 1
        budget -= cost
        return True

    if compiled and multiline:
        spans = []
        for hits, match in enumerate(compiled.finditer(content), 1):
            if skip < hits <= skip + 20:
                spans.append(match.span())
        header += f"（{hits} 处命中）"
        previous, line_no = 0, 1
        for start, end in spans:
            line_no += content.count("\n", previous, start)
            previous = start
            end_line = line_no + content.count("\n", start, max(start, end - 1))
            snippet = content[start:min(end, start + 601)].replace("\n", "\\n")
            if len(snippet) > 600:
                col = start - content.rfind("\n", 0, start) - 1
                snippet = snippet[:600] + f"…（节选，read_file start_line={line_no} start_char={col}）"
            if not append_hit(f"  match {line_no}-{end_line} 行: {snippet}"):
                break
    else:
        # 逐行模式按命中行翻页。多看一个位置，防止下一页首个命中混进本页上下文。
        lines = content.splitlines()
        needle = query.lower() if ignore_case else query
        positions = []
        last = -1
        for index, line in enumerate(lines):
            if compiled:
                match = compiled.search(line)
                if not match:
                    continue
                col = match.start()
            else:
                col = (line.lower() if ignore_case else line).find(needle)
                if col < 0:
                    continue
            hits += 1
            if hits <= skip:
                last = index
            elif len(positions) < 101:
                positions.append((index, col))

        for i, (index, col) in enumerate(positions[:100]):
            first = max(last + 1, index - context_lines)
            following = positions[i + 1][0] if i + 1 < len(positions) else len(lines)
            end = min(following, index + context_lines + 1)
            block = []
            for n in range(first, end):
                line = lines[n]
                if n == index and len(line) > 500:
                    # 只印行首可能完全看不到命中。窗口贴近命中位置，给出原文行内起点。
                    offset = max(0, min(col - 100, len(line) - 500))
                    snippet = line[offset:offset + 500]
                    line = f"{snippet}（节选，read_file start_line={n + 1} start_char={offset}）"
                elif n != index and len(line) > 200:
                    line = line[:200] + "…"
                elif not context_lines:
                    line = line.strip()
                block.append(f"{n + 1}: {line}")
            gap = "\n" if context_lines and rows and first > last + 1 else ""
            if not append_hit(gap + "\n".join(block)):
                break
            last = end - 1
    return ("\n".join([header, *rows]) if rows else ""), hits, shown


def _tool_search_files(ctx: ToolContext, args: dict[str, Any], active_skills: list[dict[str, Any]] | None = None) -> str:
    root = _resolve_read_path(ctx, args.get("path"), active_skills, default_workspace=True)
    if not root.exists():
        raise ValueError(f"路径不存在：{root}")
    query = str(args.get("query") or "")
    pattern = str(args.get("pattern") or "*")
    limit = min(max(int(args.get("limit", 100)), 1), 500)
    max_file_size = min(max(int(args.get("max_file_size", 5 * 1024 * 1024)), 1), 50 * 1024 * 1024)
    regex = bool(args.get("regex", False))
    ignore_case = bool(args.get("ignore_case", False))
    context_lines = min(max(int(args.get("context_lines", 0)), 0), 10)
    multiline = bool(args.get("multiline", False))
    if not query:
        raise ValueError("query 不能为空")
    compiled = None
    if regex:
        flags = re.MULTILINE if multiline else 0
        if ignore_case:
            flags |= re.IGNORECASE
        try:
            compiled = re.compile(query, flags)
        except re.error as exc:
            raise ValueError(f"正则无效：{exc}") from exc

    start_match = max(1, int(args.get(SEARCH_FILES_START_MATCH) or 1))
    # 固定顺序并合并重叠 glob，保证目录未变时同一命中序号不会在翻页间漂移。
    single = root.is_file()
    paths = [root] if single else sorted(
        {p for pat in _expand_glob_braces(pattern) for p in root.rglob(pat) if p.is_file()}, key=str,
    )
    matches: list[str] = []
    seen = shown = skipped_large = unreadable = 0
    remaining = SEARCH_FILES_PAGE_CHARS - 300  # 汇总、跳过计数与下一页参数
    more = False
    for path in paths:
        try:
            if not single and path.stat().st_size > max_file_size:
                skipped_large += 1
                continue
            content = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            unreadable += 1
            continue
        if not content:
            continue
        skip = max(0, start_match - 1 - seen)
        block, hits, count = _search_one_file(
            path, content, query, compiled=compiled, ignore_case=ignore_case,
            context_lines=context_lines, multiline=multiline, skip=skip,
            budget=remaining if len(matches) < limit else 0,
        )
        seen += hits
        if block:
            matches.append(block)
            remaining -= len(block) + 2
            shown += count
        if skip + count < hits:
            if not matches:
                raise ValueError("首处命中及其路径超过显示上限，请减少 context_lines 或缩短搜索路径")
            more = True
            break

    summary = []
    if more:
        summary.append(f"本页显示第 {start_match}-{start_match + shown - 1} 处命中，结果已截断"
                       f"；保持查询条件不变，用 start_match={start_match + shown} 继续搜索")
    elif shown and start_match > 1:
        summary.append(f"共 {seen} 处命中，本页显示第 {start_match}-{seen} 处")
    elif shown:
        summary.append(f"共 {seen} 处命中" + ("" if single else f"，已显示前 {len(matches)} 组"))
    if skipped_large:
        summary.append(f"已跳过 {skipped_large} 个超过 {max_file_size} 字节的文件")
    if unreadable:
        summary.append(f"有 {unreadable} 个文件无法读取")
    body = "\n\n".join(matches)
    if not body:
        body = f"共 {seen} 处命中，start_match={start_match} 已超出范围" if start_match > 1 else "未找到匹配内容"
    return body + (("\n" + "；".join(summary) + "。") if summary else "")


EDIT_DIFF_MAX_CHARS = 4_000


def _render_unified_diff(path: Path, before: str, after: str, max_lines: int = 60) -> str:
    """只限制 diff 预览（含标题与提示），不截断写入内容或替换摘要。"""
    import difflib

    if before == after:
        return ""
    diff = difflib.unified_diff(
        before.splitlines(keepends=True), after.splitlines(keepends=True),
        fromfile=str(path), tofile=str(path), n=1,
    )
    heading = "\n改动 diff（- 删除行 / + 新增行）：\n"
    lines = []
    total_lines = total_chars = 0
    for total_lines, line in enumerate(diff, 1):
        # 统一以换行分隔，避免无末尾换行的文件把 -/+ 两行粘在一起。
        total_chars += len(line) - int(line.endswith("\n")) + int(total_lines > 1)
        if total_lines <= max_lines:
            lines.append(line[:EDIT_DIFF_MAX_CHARS].removesuffix("\n"))
    if total_lines <= max_lines and len(heading) + total_chars <= EDIT_DIFF_MAX_CHARS:
        return heading + "\n".join(lines)

    note = (f"\n…（diff 已截断，共 {total_lines} 行、{total_chars} 字符，"
            f"显示前 {len(lines)} 行中的 {{}} 字符）")
    remaining = EDIT_DIFF_MAX_CHARS - len(heading) - len(note.format(EDIT_DIFF_MAX_CHARS)) - (len(lines) - 1)
    # 短行先原样保留，剩余预算由长行平分，避免单行 JSON 的删除行挤掉整条新增行。
    clipped = 0
    for used, index in enumerate(sorted(range(len(lines)), key=lambda i: len(lines[i]))):
        width = remaining // (len(lines) - used)
        if len(lines[index]) > width:
            lines[index] = lines[index][:width - 1] + "…"
            clipped += 1
        remaining -= len(lines[index])
    body = "\n".join(lines)
    return heading + body + note.format(len(body) - clipped)


def _tool_edit_file(ctx: ToolContext, args: dict[str, Any], active_skills: list[dict[str, Any]] | None = None) -> str:
    path = _resolve_tool_path(ctx, args.get("path"))
    old = str(args.get("old_text") or "")
    new = str(args.get("new_text") or "")
    if not old:
        raise ValueError("old_text 不能为空")
    text = path.read_text(encoding="utf-8", errors="replace")
    count = text.count(old)
    if count == 0:
        raise ValueError("old_text 未找到，文件未修改")
    replace_all = bool(args.get("all", False))
    if count > 1 and not replace_all:
        raise ValueError(f"old_text 匹配 {count} 次；请缩小片段或明确 all=true")
    replaced_count = count if replace_all else 1
    new_text = text.replace(old, new, -1 if replace_all else 1)
    path.write_text(new_text, encoding="utf-8")
    summary = f"已修改 {path}：替换 {replaced_count} 处"
    diff = _render_unified_diff(path, text, new_text)
    return f"{summary}\n{diff}" if diff else summary


def _tool_pwsh(
    ctx: ToolContext,
    args: dict[str, Any],
    active_skills: list[dict[str, Any]] | None = None,
    run_context: dict[str, Any] | None = None,
) -> str:
    command = str(args.get("command") or "").strip()
    if not command:
        raise ValueError("command 不能为空")
    cwd = _resolve_tool_path(ctx, args.get("cwd"), default_workspace=True)
    timeout = min(max(int(args.get("timeout", ctx.command_timeout)), 1), 900)
    max_output = min(max(int(args.get("max_output", PWSH_DEFAULT_OUTPUT)), 0), PWSH_MAX_OUTPUT)
    return _run_streaming_command(
        [
            "powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
            POWERSHELL_UTF8_PREFIX + "\n" + command,
        ],
        cwd=cwd,
        timeout=timeout,
        max_output=max_output,
        tool="pwsh",
        run_context=run_context,
    )


def _tool_run_skill_script(
    ctx: ToolContext,
    args: dict[str, Any],
    active_skills: list[dict[str, Any]],
    run_context: dict[str, Any] | None = None,
) -> str:
    skill_name = str(args.get("skill") or "")
    relative_script = str(args.get("script") or "")
    skill = next((item for item in active_skills if item["name"] == skill_name or item["id"] == skill_name), None)
    if not skill:
        raise ValueError(f"当前未激活技能：{skill_name}")
    root = Path(skill["root"]).resolve()
    script = (root / relative_script).resolve()
    try:
        script.relative_to(root)
    except ValueError as exc:
        raise ValueError("脚本路径越过技能目录") from exc
    if not script.is_file():
        raise FileNotFoundError(script)
    raw_args = args.get("args") or []
    if not isinstance(raw_args, list):
        raise ValueError("args 必须是数组")
    suffix = script.suffix.lower()
    if suffix == ".py":
        if getattr(sys, "frozen", False):
            # 冻结版下 sys.executable 是 naiba-chat.exe：直接执行脚本会二次启动
            # 主程序并触发实例锁，必须走隐藏入口（仅执行脚本、不初始化服务/锁；
            # 隐藏入口会把 stdio 强制为 UTF-8——runw 下 PYTHONIOENCODING 未必生效）。
            command = [sys.executable, "--run-skill-script", str(script), *map(str, raw_args)]
        else:
            # -u：管道下游是块缓冲，脚本 print 不 flush 会攒到 4KB 才吐一次——「实时输出」
            # 会退化成"命令结束才一次性出现"。
            # -X utf8：源码路径下也让子进程进入 UTF-8 模式（open() 默认编码 + stdio 一致），
            # 不只依赖 PYTHONIOENCODING 被继承。
            command = [ctx.python_executable, "-u", "-X", "utf8", str(script), *map(str, raw_args)]
    elif suffix == ".ps1":
        invocation = "& " + " ".join(
            _powershell_literal(item) for item in [script, *map(str, raw_args)]
        )
        command = [
            "powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
            POWERSHELL_UTF8_PREFIX + "\n" + invocation,
        ]
    elif suffix in {".js", ".mjs", ".cjs"}:
        command = ["node", str(script), *map(str, raw_args)]
    else:
        command = [str(script), *map(str, raw_args)]
    # 上限 7200 秒（原 900）：技能脚本里的长耗时批处理（出图/批量转码/爬取）实测会被
    # 15 分钟硬闸门掐断，且 pwsh 的 args.timeout 与这里口径不同步是有意为之——
    # 真正的墙钟在 _run_streaming_command 的 deadline，取消按钮仍 200ms 内响应。
    timeout = min(max(int(args.get("timeout", ctx.command_timeout)), 1), 7200)
    # Windows 管道下 Python 子进程默认用 locale 编码（GBK）输出 stdout/stderr，
    # 父进程按 UTF-8 解码会得到乱码（实测：中文路径参数/报错信息变 �）。强制子进程
    # UTF-8 运行时（PYTHONIOENCODING+PYTHONUTF8），输出与 argv 均为 UTF-8，解码匹配。
    env = {
        **os.environ,
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
        # 冻结版走 --run-skill-script（无 -u 可用）时靠它拿到行缓冲；源码路径两条都加。
        "PYTHONUNBUFFERED": "1",
    }
    return _run_streaming_command(
        command,
        cwd=root,
        timeout=timeout,
        max_output=50000,
        tool="run_skill_script",
        run_context=run_context,
        env=env,
    )


def _tool_http_request(ctx: ToolContext, args: dict[str, Any], active_skills: list[dict[str, Any]] | None = None) -> str:
    url = str(args.get("url") or "")
    method = str(args.get("method") or "GET").upper()
    headers = args.get("headers") or {}
    data = args.get("body")
    max_bytes = min(max(int(args.get("max_bytes", 100000)), 1024), 2_000_000)
    encoded = None
    if data is not None:
        if isinstance(data, (dict, list)):
            encoded = json.dumps(data, ensure_ascii=False).encode("utf-8")
            headers.setdefault("Content-Type", "application/json")
        else:
            encoded = str(data).encode("utf-8")
    request = urllib.request.Request(url, data=encoded, headers=headers, method=method)
    def read_response(response, status):
        from naiba.core.web_content import extract_html, is_html

        if method != "GET":
            return f"HTTP {status}\n{response.read(max_bytes).decode('utf-8', errors='replace')}"
        raw = response.read(max_bytes + 1)
        truncated = len(raw) > max_bytes
        raw = raw[:max_bytes]
        content_type = response.headers.get("Content-Type", "")
        if is_html(raw, content_type):
            return extract_html(
                raw, content_type=content_type, status=status, request_url=url,
                final_url=response.geturl() or url, max_bytes=max_bytes,
                truncated=truncated, content_encoding=response.headers.get("Content-Encoding", ""),
            )
        return f"HTTP {status}\n{raw.decode('utf-8', errors='replace')}"

    try:
        with net_io.open(request, timeout=min(int(args.get("timeout", 60)), 180)) as response:
            return read_response(response, response.status)
    except urllib.error.HTTPError as exc:
        with exc:
            return read_response(exc, exc.code)


def _tool_register_mcp(ctx: ToolContext, args: dict[str, Any], active_skills: list[dict[str, Any]] | None = None) -> str:
    if not ctx.mcp_register:
        raise RuntimeError("当前 Cat Chat 版本不支持自动注册 MCP")
    return json.dumps(ctx.mcp_register(args), ensure_ascii=False, indent=2)


def _tool_reset_context(
    ctx: ToolContext,
    args: dict[str, Any],
    active_skills: list[dict[str, Any]] | None = None,
    run_context: dict[str, Any] | None = None,
) -> str:
    """模型请求重置上下文：**先校验交接文档，再落标记**。

    校验（任一不满足即拒绝，上下文原样不动）：
      - handoff_path 非空、绝对路径、文件存在、且大小 > 0；
      - 同一轮最多成功重置一次（已经置位过就拒绝，防连环重置）。
    成功后把 ``run_context["context_reset"]`` 置位：循环会立刻收尾，收尾路径再把标记写到
    本轮 AI 回复的 metadata 上（`session_start`），下一条消息起从分割线之后重算上下文。
    """
    raw = str((args or {}).get("handoff_path") or "").strip()
    if not raw:
        return json.dumps({"ok": False, "error": "handoff_path 不能为空：请先把交接文档写进工作区"},
                          ensure_ascii=False)
    path = Path(raw).expanduser()
    if not path.is_absolute():
        return json.dumps({"ok": False, "error": f"handoff_path 必须是绝对路径：{raw}"},
                          ensure_ascii=False)
    path = path.resolve()
    if not path.is_file():
        return json.dumps({"ok": False, "error": f"交接文档不存在或不是文件：{path}"},
                          ensure_ascii=False)
    try:
        size = path.stat().st_size
    except OSError as exc:
        logger.warning("reset_context 读取交接文档失败：%s", exc)
        return json.dumps({"ok": False, "error": f"交接文档不可读：{path}（{exc}）"},
                          ensure_ascii=False)
    if size <= 0:
        return json.dumps({"ok": False, "error": f"交接文档为空：{path}（请先写内容再重置）"},
                          ensure_ascii=False)
    if isinstance(run_context, dict) and run_context.get("context_reset"):
        return json.dumps({"ok": False, "error": "本轮已经请求过重置，无需重复调用"},
                          ensure_ascii=False)

    tasks: list[dict[str, Any]] = []
    getter = ctx.extra.get("active_background_tasks") if isinstance(ctx.extra, dict) else None
    conversation_id = str((run_context or {}).get("conversation_id") or "")
    # 排除「正在执行本轮的那条任务」：它就是发起重置的 run 本身（kind=chat），
    # 重置成功后它立即结束，把它算进"仍在运行的后台任务"会误导模型（用户实测踩过）。
    current_ids = {
        str((run_context or {}).get("run_id") or ""),
        str((run_context or {}).get("job_id") or ""),
    } - {""}
    if callable(getter) and conversation_id:
        try:
            for row in getter(conversation_id) or []:
                if not isinstance(row, dict):
                    continue
                if str(row.get("id") or "") in current_ids:
                    continue
                tasks.append({
                    "id": str(row.get("id") or ""),
                    "kind": str(row.get("kind") or ""),
                    "status": str(row.get("status") or ""),
                    "title": " ".join(str(row.get("message") or "").split())[:60],
                })
        except Exception:  # noqa: BLE001 - 后台任务快照失败不能阻断重置
            logger.exception("reset_context 收集后台任务失败（忽略）")

    info = {
        "at": int(time.time() * 1000),
        "source": "tool",
        "handoff_path": str(path),
        "note": " ".join(str((args or {}).get("note") or "").split())[:200],
        "tasks": tasks,
    }
    if isinstance(run_context, dict):
        run_context["context_reset"] = info
    return json.dumps({
        "ok": True,
        "handoff_path": str(path),
        "handoff_bytes": size,
        "background_tasks": len(tasks),
        "message": "上下文将在本轮结束后重置；本轮到此结束，不要再调用任何工具，用一句话确认已交接。",
    }, ensure_ascii=False, indent=2)


def _reset_context_ok(result: str) -> bool:
    try:
        return bool(json.loads(result).get("ok"))
    except (TypeError, ValueError):
        return False


def _tool_show_media(
    ctx: ToolContext,
    args: dict[str, Any],
    active_skills: list[dict[str, Any]] | None = None,
    run_context: dict[str, Any] | None = None,
) -> str:
    """指名出卡（show_media）：两道门都通过才返回 ``shown``，否则结构化 ``skipped``。

    执行顺序刻意固定为「先门、后解析、最后才交给采集器」：

    1. **用户意图门**：``run_context["show_media_intent"]`` 为假直接 ``intent_required``。
       辅助对话 / Plan / 子 Agent / 后台 Job 的 RunContext 从不置位，因此这些形态
       即使模型误调也拿不到卡（后端唯一判定，不靠系统提示劝模型别用）。
    2. **目标授权门**：``resolve_show_media_target`` 只接受「会话已记录媒体」或
       「用户原文里明确给出的工作区内路径」，并完成尺寸预检（80MB，只 stat）。
    3. **落盘**：本函数**不复制文件**——真正的托管由 ``MediaCollector`` 在工具产出点
       按 ``MEDIA_DECLARATIONS["show_media"]``（inline/structured）完成（内容哈希去重、
       缩略图、generated 清理回调都在那里，行为与其它产物工具完全一致）。

    失败绝不抛异常：结果文本统一是 JSON（``tools/agent._collect_media`` 与
    ``core/tool_results`` 都按结构化读取），成败由 JSON 的 ``ok`` 判定。
    """
    intent = bool((run_context or {}).get("show_media_intent")) if isinstance(run_context, dict) else False
    if not intent:
        return json.dumps(
            {"ok": False, "status": "skipped", "reason": "intent_required", "name": ""},
            ensure_ascii=False,
        )
    workspace = str((run_context or {}).get("workspace_dir") or "") if isinstance(run_context, dict) else ""
    candidates = (run_context or {}).get("show_media_candidates") if isinstance(run_context, dict) else []
    # 用户原文只用来解析「刚才那个视频」这类代词（模型说不出具体文件名时传 `[]`）。
    # 它**不构成授权**：能不能出卡仍由 show_media_intent + show_media_candidates 决定。
    message_text = (
        str((run_context or {}).get("show_media_message") or "") if isinstance(run_context, dict) else ""
    )
    result = resolve_show_media_target(
        (args or {}).get("paths"),
        workspace=workspace,
        message_text=message_text,
        candidates=candidates if isinstance(candidates, list) else [],
    )
    return json.dumps(result, ensure_ascii=False)


def _make_show_media_execute(ctx: ToolContext) -> Any:
    """show_media 专用执行器：必须拿到 run_context（两道门都在里面），成败按 JSON ``ok``。"""
    def execute(
        arguments: dict[str, Any],
        active_skills: list[dict[str, Any]],
        run_context: dict[str, Any] | None = None,
    ) -> tuple[bool, str]:
        result = _tool_show_media(ctx, arguments or {}, active_skills, run_context)
        return _show_media_ok(result), result
    return execute


def _show_media_ok(result: str) -> bool:
    try:
        return bool(json.loads(result).get("ok"))
    except (TypeError, ValueError):
        return False


def _make_reset_context_execute(ctx: ToolContext) -> Any:
    """reset_context 专用执行器：必须拿到 run_context（置位重置请求），成败按结果里的 ok 判定。"""
    def execute(
        arguments: dict[str, Any],
        active_skills: list[dict[str, Any]],
        run_context: dict[str, Any] | None = None,
    ) -> tuple[bool, str]:
        result = _tool_reset_context(
            ctx_for_run(ctx, run_context), arguments or {}, active_skills, run_context
        )
        return _reset_context_ok(result), result
    return execute


# ---- 权限策略（Phase 5：引擎内建确认逻辑收敛到 def 级 policy） ----

_READ_FAMILY = {"read_file", "list_directory", "search_files"}
_CORE_CONFIRM_REASONS = {
    "pwsh": "执行 PowerShell 命令",
    "run_skill_script": "运行技能脚本",
    "register_mcp": "注册MCP服务",
    "reset_context": "重置会话上下文",
}


def _http_request_policy(
    tool: str,
    arguments: dict[str, Any],
    active_skills: list[dict[str, Any]],
    permission_mode: str,
    run_context: dict[str, Any] | None,
    workspace: Path | None = None,
) -> str:
    """http_request 按 method 判定副作用（行为优化 Phase 2）：GET/HEAD 免确认；其余 auto 放行。"""
    method = str((arguments or {}).get("method") or "GET").upper()
    if method in {"GET", "HEAD"}:
        return ""
    if permission_mode == "auto":
        return ""
    return "发送HTTP请求"


def _confirmed_read_roots(ctx: ToolContext, run_context: dict[str, Any] | None) -> list[Path]:
    """本会话用户已确认可读的工作区外目录（读取策略的追加可信根）。

    授权只有一个来源：用户在界面上点过「允许」（``app.folder_index(allow_outside=True)``）。
    模型无法用任何工具参数把自己想要的路径写进这个集合——这里只是**读**那份记录。

    fail-closed：getter 缺失、会话 id 为空、getter 抛异常，一律按"没确认过"处理
    （继续逐次确认），绝不当成放行。
    """
    getter = ctx.confirmed_read_roots_getter
    if getter is None:
        return []
    cid = str((run_context or {}).get("conversation_id") or "").strip()
    if not cid:
        return []
    try:
        values = getter(cid) or []
    except Exception:  # noqa: BLE001 - 授权查不到就退化成"没确认过"，不静默放行
        return []
    return [Path(item) for item in values if str(item or "").strip()]


def _make_read_policy(ctx: ToolContext) -> Any:
    def policy(
        tool: str,
        arguments: dict[str, Any],
        active_skills: list[dict[str, Any]],
        permission_mode: str,
        run_context: dict[str, Any] | None,
        workspace: Path | None = None,
    ) -> str:
        # 只读检查非破坏性：工作区内/宿主托管缓存（用户上传附件与产物）/本会话已确认允许的
        # 工作区外目录，三处均免确认（任意模式），其余越界必确认（不因 auto 放行）。
        # 工作区必须是"当前运行（会话级）工作区"：Run 快照 workspace_dir 优先，其次引擎传入值
        # （引擎在该 Run 的 executor 上持有快照工作区），最后才回退装配期 ctx（不得用启动配置）。
        ws = policy_workspace(ctx, workspace, run_context)
        data_dir = ctx.data_dir_getter() if ctx.data_dir_getter is not None else None
        raw = arguments.get("path")
        path = _resolve_read_path(ctx, raw, active_skills, tool != "read_file", ws)
        roots = _read_roots(ws, active_skills, data_dir, _confirmed_read_roots(ctx, run_context))
        if not path_within_any(path, roots):
            reason = f"读取工作区外路径：{path}（当前工作区：{ws}）"
            _log_permission_decision(tool, raw, path, ws, roots, run_context, permission_mode, reason)
            return reason
        _log_permission_decision(tool, raw, path, ws, roots, run_context, permission_mode, "")
        return ""
    return policy


def _make_write_policy(ctx: ToolContext) -> Any:
    def policy(
        tool: str,
        arguments: dict[str, Any],
        active_skills: list[dict[str, Any]],
        permission_mode: str,
        run_context: dict[str, Any] | None,
        workspace: Path | None = None,
    ) -> str:
        # 与 _read_roots 同理：path_within 按 resolve 后语义比较，工作区必须先 resolve()
        ws = policy_workspace(ctx, workspace, run_context)
        raw = arguments.get("path")
        path = _resolve_tool_path(ctx, raw, workspace=ws)
        if path_within(path, ws):
            if permission_mode == "auto":
                _log_permission_decision(tool, raw, path, ws, [ws], run_context, permission_mode, "")
                return ""
            reason = f"写入文件：{path}"
            _log_permission_decision(tool, raw, path, ws, [ws], run_context, permission_mode, reason)
            return reason
        reason = f"写入工作区外路径：{path}（当前工作区：{ws}）"
        _log_permission_decision(tool, raw, path, ws, [ws], run_context, permission_mode, reason)
        return reason
    return policy


def _make_dangerous_policy(reason: str) -> Any:
    def policy(
        tool: str,
        arguments: dict[str, Any],
        active_skills: list[dict[str, Any]],
        permission_mode: str,
        run_context: dict[str, Any] | None,
        workspace: Path | None = None,
    ) -> str:
        if permission_mode == "auto":
            return ""
        return reason
    return policy


def _show_media_policy(
    tool: str,
    arguments: dict[str, Any],
    active_skills: list[dict[str, Any]],
    permission_mode: str,
    run_context: dict[str, Any] | None,
    workspace: Path | None = None,
) -> str:
    """show_media 的 def 级策略：**恒不弹确认**。

    有意为之：真正的门在 ``execute`` 内部（意图 + 唯一候选 + 工作区 + 体积），失败安全；
    在这里再要一次确认只会让"用户刚说『把那张图放出来』"变成一次多余的弹窗，
    而且确认卡对"展示一个已存在的产物"没有额外的安全价值。
    """
    return ""


def _make_core_policy(ctx: ToolContext, name: str) -> Any:
    """core 工具 def 级权限策略；None 表示走引擎默认（不应发生，防御性）。"""
    if name in _READ_FAMILY:
        return _make_read_policy(ctx)
    if name in {"write_file", "edit_file"}:
        return _make_write_policy(ctx)
    if name == "http_request":
        return _http_request_policy
    if name == "show_media":
        return _show_media_policy
    reason = _CORE_CONFIRM_REASONS.get(name)
    if reason:
        return _make_dangerous_policy(reason)
    return None


# ---- bind 绑定 ----

_STR_TOOL_FNS: dict[str, Callable[..., Any]] = {
    "read_file": _tool_read_file,
    "write_file": _tool_write_file,
    "list_directory": _tool_list_directory,
    "search_files": _tool_search_files,
    "edit_file": _tool_edit_file,
    "pwsh": _tool_pwsh,
    "run_skill_script": _tool_run_skill_script,
    "http_request": _tool_http_request,
    "register_mcp": _tool_register_mcp,
}

# Harness 兼容别名的实现与策略（别名 def 与 canonical 同实现、同策略；查询层 resolve 归一）
_ALIAS_IMPLS: dict[str, Callable[..., Any]] = {
    "read": _tool_read_file,
    "write": _tool_write_file,
    "edit": _tool_edit_file,
    "grep": _tool_search_files,
}
_ALIAS_CANONICAL: dict[str, str] = {
    "read": "read_file",
    "write": "write_file",
    "edit": "edit_file",
    "grep": "search_files",
}

# 需要「实时逐行输出」的工具：只有子进程类工具才有可流的输出，故显式枚举（放行面最小）。
_STREAM_TOOL_FNS: dict[str, Callable[..., Any]] = {
    "pwsh": _tool_pwsh,
    "run_skill_script": _tool_run_skill_script,
}


def _make_str_execute(ctx: ToolContext, fn: Callable[..., Any], name: str = "") -> Any:
    def execute(arguments: dict[str, Any], active_skills: list[dict[str, Any]], run_context: dict[str, Any] | None = None) -> tuple[bool, str]:
        # 每次调用按当前运行工作区派生 ctx：执行侧与判定侧同源（相对路径不再按启动期工作区解析）
        result = fn(ctx_for_run(ctx, run_context), arguments, active_skills)
        return _result_success(name, result), result
    return execute


def _make_stream_execute(ctx: ToolContext, fn: Callable[..., Any], name: str = "") -> Any:
    """实时进度版绑定（仅 ``pwsh`` / ``run_skill_script``）。

    与 ``_make_str_execute`` 的唯一差别：把 ``run_context`` 透传给实现函数——实现函数从
    ``run_context["event_sink"]`` 取到事件出口，把子进程的逐行输出推成 ``tool_progress``。
    其余工具保持原签名不动，改动面收敛在这两个工具上。
    """
    def execute(arguments: dict[str, Any], active_skills: list[dict[str, Any]], run_context: dict[str, Any] | None = None) -> tuple[bool, str]:
        result = fn(ctx_for_run(ctx, run_context), arguments, active_skills, run_context)
        return _result_success(name, result), result
    return execute


def _result_success(name: str, result: str) -> bool:
    """工具执行成败判定（与工具自身返回值一致的语义层）：

    - pwsh / run_skill_script：非零退出码 = 失败（原为恒 True，模型会把失败当成功）；
    - http_request：HTTP >= 400 = 失败（原为恒 True，404/500 被当成功）；
    - 其余工具：执行函数返回即成功（写入/查询类工具自身在结果文本中声明失败）。
    """
    text = str(result or "")
    if name in {"pwsh", "run_skill_script"}:
        match = re.match(r"^exit_code=(-?\d+)", text)
        if match:
            return int(match.group(1)) == 0
        return True
    if name == "http_request":
        match = re.match(r"^HTTP (\d{3})", text)
        if match:
            return int(match.group(1)) < 400
        return True
    return True


class CoreToolProvider:
    """core 域 Provider：核心工具（读写/检索/命令/HTTP/登记/重置上下文/指名出卡）的单一定义。"""

    def __init__(self, context: ToolContext) -> None:
        self._context = context

    def tools(self) -> list[ToolSpec]:
        results: list[ToolSpec] = []
        for spec in build_core_tool_specs():
            if spec.name == "reset_context":
                execute = _make_reset_context_execute(self._context)
            elif spec.name == "show_media":
                execute = _make_show_media_execute(self._context)
            elif spec.name in _STREAM_TOOL_FNS:
                execute = _make_stream_execute(self._context, _STREAM_TOOL_FNS[spec.name], spec.name)
            elif spec.name in _STR_TOOL_FNS:
                execute = _make_str_execute(self._context, _STR_TOOL_FNS[spec.name], spec.name)
            else:
                continue
            results.append(
                dataclasses.replace(
                    spec,
                    execute=execute,
                    policy=_make_core_policy(self._context, spec.name),
                    # 双保险：spec 构造时直接带上声明表里的媒体声明（数据同源，
                    # 防注册顺序变化导致声明丢失——媒体声明缺失会回落 inline/scan，
                    # 让枚举类工具自动附出目录里的历史图片）。
                    metadata={
                        **(spec.metadata or {}),
                        "media": media_declaration_for(spec.name),
                    },
                )
            )
        # Harness 兼容别名 def：与 canonical 同实现、同策略（单一定义，别名只存在于查询层归一）
        for spec in build_harness_alias_specs():
            canonical = _ALIAS_CANONICAL[spec.name]
            results.append(
                dataclasses.replace(
                    spec,
                    execute=_make_str_execute(self._context, _ALIAS_IMPLS[spec.name], spec.name),
                    policy=_make_core_policy(self._context, canonical),
                    metadata={
                        **(spec.metadata or {}),
                        "media": media_declaration_for(spec.name),
                    },
                )
            )
        return results
