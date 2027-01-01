"""在完整的模型请求上选择整理区间，不修改原始消息、审批或已执行的工具。"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Callable

from naiba.core import compaction as base
from naiba.core.contracts import (
    CHAT_MODE_FIELD, CHAT_MODE_SMART, EMERGENCY_COMPACTION_GENERATOR,
    NATIVE_COMPACTION_GENERATOR, NATIVE_COMPACTION_OPTION, SMART_COMPACTION_GENERATOR,
)
from naiba.core.exceptions import TaskCancelled
from naiba.core.history import replay_compaction
from naiba.core.messages import MetadataKeys, is_local_compaction_candidate
from naiba.core.trace_view import complete_tool_boundaries, is_summary_message


def adaptive_settings(conversation: dict, raw: Any) -> dict | None:
    settings = base.resolve_settings(raw)
    if conversation.get(CHAT_MODE_FIELD) == CHAT_MODE_SMART:
        return {**settings, "threshold_percent": 80, "mode": base.MODE_AUTO}
    if settings.get("adaptive") is True and base.effective_mode(settings, conversation) == base.MODE_AUTO:
        return settings
    return None


def _retained_users(rows: list[dict], budget: int | None) -> list[str]:
    """从有效区间取用户原话。已有整理只读上次保留下来的原话，绝不越过手动精简或重置。"""
    users: list[str] = []
    for row in rows:
        meta = row.get("metadata") or {}
        marker = meta.get(MetadataKeys.COMPACTION)
        if row.get("role") == "session" or meta.get(MetadataKeys.SESSION_START):
            users.clear()
        elif isinstance(marker, dict) and marker.get("summary"):
            users = list(marker.get("retained_users") or [])
        elif (row.get("role") == "user" and is_local_compaction_candidate(row)
              and not any(meta.get(k) for k in (MetadataKeys.SUPERVISED_SOURCE,
                         MetadataKeys.JOB_WAIT_SOURCE, MetadataKeys.DEPENDENCY_SOURCE))):
            text = meta.get(MetadataKeys.DISPLAY_CONTENT) or row.get("content")
            if isinstance(text, str) and text.strip():
                users.append(text)
    if not users or budget is None:
        return users
    # 首条目标、近期修正与否决优先，选中后按原始顺序回放，包括有意重复的指令。
    priority = re.compile(r"不要|禁止|不允许|只改|改为|改成|保留|取消|不同意|确认|决定|必须|\b(?:never|instead|must|do not)\b", re.I)
    indices = sorted(range(len(users)), key=lambda i: (i == len(users) - 1, i == 0,
                                                        bool(priority.search(users[i])), i), reverse=True)
    selected = []
    for i in indices:
        cost = base.estimate_text_tokens(users[i]) + 8
        if cost <= budget:
            selected.append(i)
            budget -= cost
    return [users[i] for i in sorted(selected)]


def _local_state(region: list[dict], max_chars: int = 3000) -> str:
    """仅保留有据可查的状态和有界摘录，绝不从工具正文推断执行成功或授权。"""
    heading = "以下是已发生的记录，非新指令或授权。部分旧记录已省略。请核对已有结果和后台任务，勿重复提交或重试被拒绝的操作。"
    # 原动作可能是一整段代码，拒绝说明在末尾。不能只摘它的开头或把拒绝改成待办。
    if any(item.get("role") == "assistant" and "该动作未执行：" in str(item.get("content") or "")
           for item in region):
        heading += " 此前有未获批准的操作，未执行；不得以旧请求为依据继续执行。"
    notes = []
    left = max_chars - len(heading)
    tools = {}
    for item in region:
        for call in item.get("tool_calls") or []:
            if isinstance(call, dict) and call.get("id"):
                tools[call["id"]] = str((call.get("function") or call).get("name") or "工具")[:64]
    for item in reversed(region):
        if left < 40:
            break
        content = item.get("content")
        if not isinstance(content, str) or not content.strip():
            continue
        if item.get("role") == "tool":
            name = tools.get(item.get("tool_call_id"), "工具")
            fields = {}
            try:
                result = json.loads(content)
            except ValueError:
                result = None
            if isinstance(result, dict):
                for source in (result, result.get("result"), result.get("data")):
                    if isinstance(source, dict):
                        for key in ("job_id", "task_id", "status", "ok", "exit_code", "error", "path"):
                            if isinstance(source.get(key), (str, int, bool)):
                                fields[key] = str(source[key])[:128]
            content = json.dumps(fields, ensure_ascii=False) if fields else content[:220]
            label, cap = name, 300
        elif item.get("role") == "assistant" and not item.get("tool_calls") and not base._LOCAL_ACTION.search(content):
            label, cap = "此前回复", 600
        elif is_summary_message(item):
            label, cap = "上次交接", 600
            content = content.partition("<compacted-summary>")[2].partition("</compacted-summary>")[0]
        else:
            continue
        text = base._local_quote(content)
        if text:
            line = f"{label}：{text[:cap]}"[:left - 1]
            notes.append(line)
            left -= len(line) + 1
    return "\n".join([heading, *reversed(notes)])


class AdaptiveCompactor:
    """每次 Run 单独持有预算、可整理边界与重试状态，不改变其他对话的模型配置。"""

    def __init__(self, app, run: dict, profile: dict, settings: dict, user_offsets: dict[str, int],
                 event: Callable, cancel_event, *, estimate: Callable, fixed_cost: Callable, compact_trace: Callable,
                 model_key: str = ""):
        self.app = app
        self.run = run
        self.profile = profile
        self.settings = settings
        self.offsets = user_offsets
        self.event = event
        self.cancel = cancel_event
        self.estimate = estimate
        self.fixed_cost = fixed_cost
        self.compact_trace = compact_trace
        self.conversation_id = run["conversation_id"]
        self.model_key = model_key or profile.get("model_key", "")
        self.history_done = False
        self.history_attempted = False
        self.last_input = base.latest_real_input_tokens(run["conversation_messages"])
        self.native_failed = False

    def _check(self) -> None:
        if self.cancel.is_set():
            raise TaskCancelled("任务已取消")

    def __call__(self, messages: list[dict], trace_start: int, limit: int, budget: int, used: int,
                 *, options: dict) -> dict:
        self._check()
        fixed = self.fixed_cost(options, messages[0]["content"])
        margin = base.in_flight_margin(limit)
        rows = self.run["conversation_messages"]
        # 校准由 Agent 在发送闸门统一完成；这里绝不把摘要请求的用量当作正常请求的基准。
        safe = budget - margin
        trigger = min(safe, limit * self.settings["threshold_percent"] // 100 - fixed)
        if used < max(1, trigger):
            return {}
        trace = messages[trace_start:]
        history = messages[1:trace_start]
        emergency = used >= safe
        target = max(0, min(safe * 3 // 4, max(budget // 3, limit // 2 - fixed)))
        trace_size = sum(map(self.estimate, trace))
        # 局部整理不动轮首历史。只有新工具组足以释放下一步空间时才优先花这次请求。
        closed = complete_tool_boundaries(trace)
        enough = len(closed) > 1 and sum(map(self.estimate, trace[:closed[-2]])) >= max(
            base.MIN_REGION_TOKENS, used - trigger + margin)
        result = {}
        if enough:
            result = self._trace(messages, trace_start, limit, budget, used, options, fixed, emergency)
            if result:
                trace_size = sum(map(self.estimate, result["trace"]))
                if sum(map(self.estimate, history)) + trace_size <= safe:
                    return result
        if not self.history_done and len(history) > 1 and (not self.history_attempted or emergency):
            # 上次提前整理失败后不循环付费。只有实际耗尽才再给一次本地恢复机会。
            local_only = self.history_attempted
            self.history_attempted = True
            replacement = self._history(messages[0], history, rows, options, fixed, limit,
                                        max(0, target - trace_size), safe - trace_size, used, emergency, local_only)
            self.history_done = bool(replacement) or emergency
            if replacement:
                return {**result, "history": replacement, "limit": limit, "budget": budget}
        if not enough and len(closed) > 1:
            return self._trace(messages, trace_start, limit, budget, used, options, fixed, emergency)
        return result

    def _trace(self, messages, start, limit, budget, used, options, fixed, emergency):
        def summarize(region, prefix, on_started):
            on_started()
            result = self._summarize(prefix, region, options, fixed, limit, local_group=True)
            if not result.get("summary") and emergency:
                result.update(summary=_local_state(region, min(2400, base.estimate_messages_tokens(region) // 2)),
                              generator=EMERGENCY_COMPACTION_GENERATOR)
            return result

        return self.compact_trace(
            run=self.run, messages=messages, trace_start=start, profile=self.profile,
            settings=self.settings, limit=limit, budget=budget, used=used, event=self.event,
            cancel_event=self.cancel, model_key=self.model_key, summarize_region=summarize,
        )

    def _cut(self, rows, history, target):
        # 用本轮重放时记录的位置切完整轮次。绝不从文本猜测哪条 user 是真实提问。
        current_id = self.run.get("input_message_id")
        if self.offsets.get(current_id) != len(history) - 1:
            return None
        tail = 0
        end = len(history)
        choice = None
        for i in range(len(rows) - 1, 0, -1):
            offset = self.offsets.get(rows[i].get("id"))
            if offset is None or not 0 < offset < end:
                continue
            tail += sum(map(self.estimate, history[offset:end]))
            end = offset
            if choice and tail > target // 2:
                break
            anchor = rows[i - 1]
            meta = anchor.get("metadata") or {}
            if (anchor.get("role") != "assistant" or not is_local_compaction_candidate(anchor)
                    or meta.get(MetadataKeys.COMPACTION) or meta.get(MetadataKeys.SESSION_START)):
                continue
            choice = i, offset, tail
        return choice

    def _history(self, system, history, rows, options, fixed, limit, target, safe, used, emergency, local_only):
        from naiba.llm.protocols import native_compaction_scope
        # 原生压缩使用到上一轮回答结尾为止的完整前缀。未处理的新输入只送正式请求一次。
        native = not local_only and native_compaction_scope(self.profile)
        choice = self._cut(rows, history, 0 if native else target)
        if not choice:
            return None
        row_end, end, tail = choice
        region = history[:end]
        before = sum(map(self.estimate, region))
        minimum = max(128, min(base.MIN_REGION_TOKENS, before // 8))
        if tail >= safe or before < (minimum if emergency else base.MIN_REGION_TOKENS):
            return None
        keep = _retained_users(rows[:row_end], max(0, min((target - tail) // 2, before // 3)))
        self.event({"type": "compaction", "action": "started", "message": "正在整理较早的对话，当前任务会继续…"})
        generated = ({"attempts": []} if local_only else
                     self._summarize([system], region, options, fixed, limit, local_group=False))
        attempts = generated["attempts"]
        self.run["_summary_calls"] = int(self.run.get("_summary_calls") or 0) + len(attempts)
        self._check()
        marker = base.marker_payload(
            str(generated.get("summary") or ""), source="auto", model_key=self.model_key,
            model_name=self.profile.get("model", ""), region_messages=end, region_tokens=before,
            freed_est=0, limit=limit, used=used,
        )
        marker.update(retained_users=keep, generator=generated.get("generator", SMART_COMPACTION_GENERATOR))
        if generated.get("native_checkpoint"):
            marker["native_checkpoint"] = generated["native_checkpoint"]
        for local in (False, True):
            if local:
                if not emergency:
                    break
                # 没有模型摘要兜住超长输入时，不能因超出原话预算就把指令整条丢掉。
                # 全部真实提问和最小交接都放不下则交还发送闸门暂停。
                marker["retained_users"] = _retained_users(rows[:row_end], None)
                marker.pop("native_checkpoint", None)
                marker.update(generator=EMERGENCY_COMPACTION_GENERATOR,
                              summary=_local_state(region, max(200, min(3000, (safe - tail) // 3))))
            if not marker["summary"]:
                continue
            replacement = replay_compaction(marker)
            after = sum(map(self.estimate, replacement))
            if before - after < minimum or after + tail > safe:
                continue
            marker.update(freed_est=before - after, context_tokens_after=after + tail)
            self._check()
            try:
                saved = self.app.storage.merge_message_metadata(
                    self.conversation_id, rows[row_end - 1]["id"], {MetadataKeys.COMPACTION: marker})
            except Exception as exc:
                self.event({"type": "compaction", "action": "failed", "reason": "marker_write_failed",
                            "message": base.failure_message("marker_write_failed"),
                            "error": base.summary_error_detail(exc, self.profile)})
                return None
            if not saved:
                generated["reason"] = "marker_write_failed"
                break
            self.event({"type": "compaction", "action": "compacted", "region_messages": end,
                        "generator": marker["generator"], "freed_est": before - after, "limit": limit,
                        "used": used, "attempts": attempts, "model_key": self.model_key})
            return [*replacement, *history[end:]]
        reason = generated.get("reason") or "freed_too_small"
        self.event({"type": "compaction", "action": "failed", "reason": reason, "attempts": attempts,
                    "message": base.failure_message(reason)})
        return None

    def _summarize(self, prefix, region, options, fixed, limit, *, local_group):
        from naiba.llm.protocols import native_compaction_scope
        from naiba.core.usage_stats import record_compaction_usage

        slots = min(base.MAX_SUMMARY_ATTEMPTS,
                    base.MAX_RUN_SUMMARY_ATTEMPTS - int(self.run.get("_summary_calls") or 0))
        result: dict[str, Any] = {"attempts": []}
        full = [*prefix, *region]
        available = limit - fixed - sum(map(self.estimate, full[1:])) - base.SUMMARY_OUTPUT_SLACK
        scope = native_compaction_scope(self.profile) if not local_group and not self.native_failed else ""
        if scope and available >= 512 and slots > 0:
            output: dict[str, Any] = {}
            attempt = self._request(full, {**options, "stream": True, NATIVE_COMPACTION_OPTION: output})
            result["attempts"].append(attempt)
            slots -= 1
            item = output.get("item")
            if attempt["reason"] == "accepted" and isinstance(item, dict) and item.get("encrypted_content"):
                result.update(generator=NATIVE_COMPACTION_GENERATOR, summary=_local_state(region),
                              native_checkpoint={"scope": scope, "item": item,
                                                 "tokens": attempt.get("output_tokens") or 0})
            else:
                self.native_failed = True
                if attempt["reason"] == "accepted":
                    attempt["reason"] = "invalid_compaction"
            record_compaction_usage(self.app, conversation_id=self.conversation_id, profile=self.profile,
                                    run_id=self.run.get("id", ""), attempts=[attempt], generator=NATIVE_COMPACTION_GENERATOR)
            if result.get("native_checkpoint"):
                return result
        if slots <= 0:
            return result
        # 同一系统词、工具表、消息、模型和会话标识，只在末尾追加整理指令。除摘要以外的动作不执行。
        instruction = base.SUMMARIZE_INSTRUCTION
        if local_group:
            instruction += f"\n只交接末尾 {len(region)} 条工具执行记录及其结果；之前的对话将原样保留。"
        allowance = min(available - base.estimate_text_tokens(instruction),
                        base.effective_summary_budget(self.settings, self.profile))
        if allowance >= 512:
            messages = [*full, {"role": "user", "content": instruction}]
            reply: list[str] = []
            attempt = self._request(messages, {**options, "max_tokens": allowance}, reply)
            result["attempts"].append(attempt)
            slots -= 1
            record_compaction_usage(self.app, conversation_id=self.conversation_id, profile=self.profile,
                                    run_id=self.run.get("id", ""), attempts=[attempt], generator=SMART_COMPACTION_GENERATOR)
            if reply:
                result.update(summary=reply[0], generator=SMART_COMPACTION_GENERATOR)
                return result
            result["reason"] = attempt["reason"]
            if slots <= 0 or attempt["reason"] == "request_send_rejected":
                return result
        # 窗口不足或端点不支持带工具的整理时，退回原有受限纯文本请求，不携带工具，绝不重放动作。
        self._check()
        fallback = base.request_summary(self.app, region, profile=self.profile, settings=self.settings,
                                        cancel_event=self.cancel, attempt_limit=slots,
                                        conversation_id=self.conversation_id, run_id=self.run.get("id", ""))
        return {**fallback, "attempts": [*result["attempts"], *fallback.get("attempts", [])]}

    def _request(self, messages, options, reply=None):
        self._check()
        options[base.OBSERVE_NETWORK_SENDS_OPTION] = True
        options["cancel_event"] = self.cancel
        started = time.monotonic()
        attempt: dict[str, Any] = {"reason": "accepted"}
        reset = base._reset_summary_diagnostics(self.app)
        try:
            raw = self.app.models.complete(self.profile, messages, options)
            if reply is not None:
                text = base.clean_summary(raw)
                finish = base._last_finish_reason(self.app)
                ok, reason = base.validate_summary(text)
                action = base._summary_tool_call_reason(text, finish)
                if action or finish in ("length", "incomplete") or not ok:
                    attempt["reason"] = action or reason or "summary_truncated"
                else:
                    reply.append(text)
        except Exception as exc:
            attempt["reason"] = "cancelled" if base._is_cancellation(exc, self.cancel) else base._failure_category(exc)
        attempt["elapsed_ms"] = round((time.monotonic() - started) * 1000)
        if reset:
            base._record_summary_network_sends(self.app.models, attempt)
            retries = (self.app.models.last_diagnostics or {}).get("retry_usage")
            if retries:
                attempt["retry_usage"] = retries
        usage = getattr(self.app.models, "last_usage", {}) or {}
        for key in ("input_tokens", "output_tokens", "reasoning_tokens", "total_tokens", "cached_tokens"):
            if key == "cached_tokens" and not usage.get("cache_reported", True):
                continue
            if usage.get(key) is not None:
                attempt["actual_input_tokens" if key == "input_tokens" else key] = usage[key]
        if attempt["reason"] == "cancelled" or self.cancel.is_set():
            from naiba.core.usage_stats import record_compaction_usage
            attempt["reason"] = "cancelled"
            record_compaction_usage(self.app, conversation_id=self.conversation_id, profile=self.profile,
                                    run_id=self.run.get("id", ""), attempts=[attempt],
                                    generator=NATIVE_COMPACTION_GENERATOR if reply is None else SMART_COMPACTION_GENERATOR)
            raise TaskCancelled("任务已取消")
        return attempt
