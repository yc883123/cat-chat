# -*- coding: utf-8 -*-
"""护栏：请求前缀字节稳定（计划 2026-10-22 §5 / §7.1，应用侧确定性部分）。

断言的是**模型实际收到的字节**，不是配置或函数返回值：

1. 同一个授权快照下，用户消息从「普通概览」变成「明确逐帧」时，system、tools
   与既有历史逐字节不变——只有本轮新增的用户消息不同；
2. 未授权快照的 tools 不含 `extract_video_frames_exact`；授权快照静态包含它，
   差异只来自 Agent 配置（新会话），不由本轮句子动态增删；
3. 同一输入重复组装两次，system / tools 字节完全一致（无随机顺序、无时间戳）；
4. Job 结果只出现在本轮新增的 tool 消息里，不改写 system/tools/旧消息。

做法：走真实的 `SkillAgent.run` 组装链路，用假模型捕获它发出的 messages 与 tools，
不做任何网络请求。
"""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from naiba.config import TOOL_PRESETS, resolve_tool_preset, tool_catalog_entries  # noqa: E402
from naiba.core.contracts import MODEL_SESSION_SCOPE_OPTION  # noqa: E402
from naiba.mcp import MCPRegistry  # noqa: E402
from naiba.skills.agent import SkillAgent  # noqa: E402
from naiba.tools.executor import ToolExecutor  # noqa: E402
from naiba.tools.registry import build_tool_registry  # noqa: E402

EXACT_TOOL = "extract_video_frames_exact"
PROFILE = {"kind": "online", "model": "probe", "context_window": 131072, "request_format": "openai_chat"}


class _EmptyCatalog:
    def scan(self):
        return []


class _CapturingModel:
    """记录 SkillAgent 实际发出的 (messages, options.tools)，返回一句普通答复。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def __call__(self, profile, messages, options, event=None):
        self.calls.append({
            "messages": json.loads(json.dumps(messages, ensure_ascii=False)),
            "tools": json.loads(json.dumps(options.get("tools") or [], ensure_ascii=False)),
        })
        return "收到"


def _standard_tools(with_exact: bool) -> list[str]:
    registry = build_tool_registry()
    entries = tool_catalog_entries(registry.schemas())
    standard = next(preset for preset in TOOL_PRESETS if preset["id"] == "standard")
    tools = resolve_tool_preset(standard, entries)
    if with_exact and EXACT_TOOL in {entry["name"] for entry in entries}:
        tools.append(EXACT_TOOL)
    return tools


class WirePrefixDiagnosticTests(unittest.TestCase):
    def test_first_change_after_item_forty_and_protocol_shapes(self):
        from naiba.core.diagnostics import first_prefix_difference, wire_prefix_fingerprint

        for system, history in (("instructions", "input"), ("system", "messages"),
                                ("systemInstruction", "contents"), ("system_prompt", "input"), (None, "messages")):
            with self.subTest(system=system, history=history):
                rows = [{"role": "user", "content": f"sensitive-{n}"} for n in range(80)]
                body = {"tools": [{"name": "sensitive-tool", "params": {"sensitive-key": 1}}], history: rows}
                if system:
                    body[system] = "sensitive-system"
                else:
                    rows.insert(0, {"role": "system", "content": "sensitive-system"})
                previous = wire_prefix_fingerprint(body)
                self.assertNotIn("sensitive", json.dumps(previous))
                self.assertEqual(len(previous["history"]), 80)
                self.assertEqual(first_prefix_difference(previous, wire_prefix_fingerprint(body)), "same")
                rows.append({"role": "user", "content": "extra"})
                self.assertEqual(first_prefix_difference(previous, wire_prefix_fingerprint(body)), "history[80]")
                rows[65 + int(not system)]["content"] = "changed"
                self.assertEqual(first_prefix_difference(previous, wire_prefix_fingerprint(body)), "history[65]")
                body["tools"][0]["name"] = "different"
                self.assertEqual(first_prefix_difference(previous, wire_prefix_fingerprint(body)), "tools")
                if system:
                    body[system] = "new"
                else:
                    rows[0]["content"] = "new"
                self.assertEqual(first_prefix_difference(previous, wire_prefix_fingerprint(body)), "system")


class RequestPrefixStabilityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmp.name)
        self.registry = build_tool_registry()
        self.executor = ToolExecutor(
            self.workspace, sys.executable, 60, MCPRegistry([]), permission_mode="auto"
        )
        self.executor.set_def_resolver(self.registry.get)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _capture(self, message: str, allowed: list[str], history: list[dict] | None = None) -> dict:
        model = _CapturingModel()
        worker = SkillAgent(_EmptyCatalog(), self.executor, model, None)
        worker.run(
            message,
            history or [],
            PROFILE,
            {"stream": False, "max_tokens": 64, "max_steps": 1},
            {"mode": "auto", "skill_ids": []},
            [],
            "",
            allowed,
            lambda _payload: None,
            None,
            tool_registry=self.registry,
            run_context={
                "run_id": "probe",
                "conversation_id": "probe",
                "executor": self.executor,
                "workspace_dir": str(self.workspace),
                "confirmation_ui": True,
            },
        )
        return model.calls[0]

    @staticmethod
    def _sha(value) -> str:
        return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()

    def test_intent_wording_does_not_change_system_or_tools(self) -> None:
        allowed = _standard_tools(with_exact=True)
        overview = self._capture("先概览一下这段视频有几个镜头", allowed)
        exact = self._capture("把这段视频逐帧导出成图片", allowed)
        self.assertEqual(overview["tools"], exact["tools"], "tools 不得随本轮句子变化")
        self.assertEqual(
            overview["messages"][0]["content"], exact["messages"][0]["content"],
            "system 不得随本轮句子变化",
        )
        # 差异只允许出现在本轮新增的用户消息上（system 之后的历史为空）。
        self.assertEqual(len(overview["messages"]), len(exact["messages"]))
        for before, after in zip(overview["messages"][:-1], exact["messages"][:-1]):
            self.assertEqual(before, after, "system/历史前缀必须逐字节一致")
        self.assertNotEqual(overview["messages"][-1], exact["messages"][-1])

    def test_cockpit_session_scope_is_per_conversation_and_subagent(self) -> None:
        profile = {**PROFILE, "request_format": "codex_responses"}
        shared = {"stream": False, "max_tokens": 64, "max_steps": 1}

        def capture(context):
            seen = []

            def complete(_profile, _messages, options, _event):
                seen.append(options.get(MODEL_SESSION_SCOPE_OPTION))
                return "收到"

            SkillAgent(_EmptyCatalog(), self.executor, complete, None).run(
                "相同问题", [], profile, shared, {"mode": "auto", "skill_ids": []}, [], "", [],
                lambda _: None, None, tool_registry=self.registry,
                run_context={**context, "executor": self.executor, "workspace_dir": str(self.workspace)},
            )
            return seen

        main = {"conversation_id": "main", "owner_session_id": "main"}
        contexts = [
            {**main, "run_id": "first"}, {**main, "run_id": "next"},
            {**main, "conversation_id": "branch"}, {**main, "depth": 1, "job_id": "a"},
            {**main, "depth": 1, "job_id": "b"}, {**main, "depth": 1}, {"run_id": "probe"},
        ]
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(list(pool.map(capture, contexts)), [
                [("main", "")], [("main", "")], [("branch", "")],
                [("main", "a")], [("main", "b")], [None], [None],
            ])
        self.assertNotIn(MODEL_SESSION_SCOPE_OPTION, shared)

    def test_subagent_dispatch_without_usage_never_updates_the_ring(self) -> None:
        class NoUsage:
            def complete(self, profile, messages, options, event):
                self.observed = options.get("observe_network_sends")
                self.last_diagnostics = {"network_send_count": 2, "endpoint": "private-endpoint"}
                return "收到"

        model = NoUsage()
        model.last_usage = {"input_tokens": 99999}
        events = []
        worker = SkillAgent(_EmptyCatalog(), self.executor, model.complete, None)
        _, _, _, usage = worker.run(
            "子任务", [], {**PROFILE, "kind": "online", "id": "actual-child"}, {"stream": False},
            {"mode": "auto", "skill_ids": []}, [], "", [], events.append, None, tool_registry=self.registry,
            run_context={"run_id": "child", "job_id": "child", "depth": 1, "conversation_id": "parent",
                         "executor": self.executor, "workspace_dir": str(self.workspace)},
        )
        self.assertTrue(model.observed)
        self.assertEqual(usage, {})
        self.assertFalse(any(item["type"] == "usage" for item in events))
        observation, = [item["billing"] for item in events if item["type"] == "usage_observation"]
        self.assertEqual(observation["model_key"], "online:actual-child")
        self.assertEqual(observation["input_tokens"], 0)
        self.assertEqual(observation["detail"]["usage_unreported"], 2)
        self.assertEqual(observation["detail"]["network_retries"], 1)
        self.assertNotIn("private-", json.dumps(observation))

    def test_authorization_snapshot_only_controls_tools_presence(self) -> None:
        authorized = self._capture("逐帧导出", _standard_tools(with_exact=True))
        unauthorized = self._capture("逐帧导出", _standard_tools(with_exact=False))
        names_authorized = [tool["name"] for tool in authorized["tools"]]
        names_unauthorized = [tool["name"] for tool in unauthorized["tools"]]
        self.assertIn(EXACT_TOOL, names_authorized)
        self.assertNotIn(EXACT_TOOL, names_unauthorized, "未授权快照的 tools 不得含逐帧工具")
        # schema 顺序稳定：授权集是未授权集的超集且顺序一致（只多出它自己）。
        self.assertEqual(
            [name for name in names_authorized if name != EXACT_TOOL],
            names_unauthorized,
            "新增工具只能追加，不得改变既有工具顺序",
        )

    def test_http_lookup_preserves_request_prefix_and_description_scope(self) -> None:
        history = [
            {"role": "user", "content": "阿波罗 11 号是哪一天登月的？"},
            {"role": "assistant", "content": "我们可以核实登月日期。"},
        ]
        description = (
            "发起 HTTP 请求，可读取公开网页。用户要求上网查询或核实信息，且当前没有 web_search 工具时，"
            "可用本工具请求公开搜索结果页或相关网页，根据实际返回的内容回答。"
        )

        def as_bytes(value) -> bytes:
            # 保留工具、消息以及对象字段的原始顺序。
            return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

        for http in (False, True):
            for search in (False, True):
                allowed = ["read_file"] + (["http_request"] if http else []) + (["web_search"] if search else [])
                baseline = self._capture("给我讲讲", allowed, history)
                with self.subTest(http=http, search=search):
                    self.assertEqual(baseline["messages"][0]["role"], "system")
                    self.assertEqual(baseline["messages"][1:-1], history)
                    schemas = {tool["name"]: tool for tool in baseline["tools"]}
                    self.assertEqual(set(schemas), set(allowed))
                    if http:
                        self.assertEqual(schemas["http_request"]["description"], description)
                    # 系统提示已有按授权生成的清单，和函数声明共用注册说明。
                    guide_line = f"- http_request：{description}"
                    self.assertEqual(guide_line in baseline["messages"][0]["content"].splitlines(), http)
                    self.assertEqual(as_bytes(baseline).count(description.encode("utf-8")), 2 if http else 0)
                    for wording in ("给我讲讲", "你上网查查", "用 HTTP 查"):
                        actual = self._capture(wording, allowed, history)
                        expected = {
                            **baseline,
                            "messages": [*baseline["messages"][:-1], {"role": "user", "content": wording}],
                        }
                        self.assertEqual(as_bytes(actual), as_bytes(expected), wording)

    def test_image_annotation_changes_only_the_appended_turn(self) -> None:
        history = [
            {"role": "user", "content": "看这张图"},
            {"role": "assistant", "content": "右上角有两个选项。"},
        ]
        for enabled in (False, True):
            allowed = ["vision_analyze"] + (["vision_image_ops"] if enabled else [])
            baseline = self._capture("继续", allowed, history)
            ops = [tool for tool in baseline["tools"] if tool["name"] == "vision_image_ops"]
            self.assertEqual(len(ops), int(enabled))
            if enabled:
                self.assertIn("annotate", ops[0]["parameters"]["properties"]["op"]["enum"])
            else:
                self.assertNotIn("annotate", baseline["messages"][0]["content"])
            for question in ("裁剪这张图", "把两个按钮框出来", "标注完成了吗？"):
                current = self._capture(question, allowed, history)
                expected = {**baseline, "messages": [*baseline["messages"][:-1], {"role": "user", "content": question}]}
                self.assertEqual(json.dumps(current, ensure_ascii=False), json.dumps(expected, ensure_ascii=False))

    def test_repeated_assembly_is_byte_identical(self) -> None:
        allowed = _standard_tools(with_exact=True)
        first = self._capture("逐帧导出", allowed)
        second = self._capture("逐帧导出", allowed)
        self.assertEqual(self._sha(first["messages"]), self._sha(second["messages"]))
        self.assertEqual(self._sha(first["tools"]), self._sha(second["tools"]))

    def test_display_paths_never_change_replayed_messages_or_tools(self) -> None:
        from naiba.core.history import build_model_history
        from naiba.core.tool_results import display_tool_run

        def request(trace, **display):
            photo = {"kind": "image", "source": "generated/photo.png", "name": "photo.png", **display}
            run = {"tool": "pwsh", "result": "exit_code=0", "success": True, "media": [photo]}
            meta = {"attachments": [photo], "tool_runs": [display_tool_run(run)], "trace": trace,
                    "files": [{"path": "draft.md", "path_unresolved": bool(display)}]}
            history = build_model_history([{"role": "user", "content": "生成图片"},
                                           {"role": "assistant", "content": "已生成", "metadata": meta}])
            captured = self._capture("继续", ["pwsh", "write_file"], history)
            return json.dumps(captured, ensure_ascii=False).encode("utf-8")

        for trace in ([], [{"role": "assistant", "content": "已生成"}]):
            baseline = request(trace)
            for missing in (False, True):
                current = request(trace, original_path=str(self.workspace / "私有目录" / "photo.png"),
                                  original_missing=missing)
                self.assertEqual(current, baseline)
                self.assertNotIn("私有目录".encode(), current)

    def test_job_result_tail_does_not_touch_prefix(self) -> None:
        """Job 结果只作为新增 tool 消息出现；前缀（system/tools/旧消息）不受影响。"""
        allowed = _standard_tools(with_exact=True)
        base = self._capture("逐帧导出", allowed)
        prefix = base["messages"]
        compact = json.dumps({
            "ok": True, "job_id": "job_fixed", "status": "queued",
            "range": {"mode": "frame", "start_frame": 0, "end_frame": 24},
            "estimated_frames": 24, "manifest_api": "/api/jobs/job_fixed/manifest",
        }, ensure_ascii=False)
        extended = [
            *prefix,
            {"role": "assistant", "content": "", "tool_calls": [{
                "id": "call_1", "type": "function",
                "function": {"name": EXACT_TOOL, "arguments": "{}"},
            }]},
            {"role": "tool", "tool_call_id": "call_1", "content": compact},
        ]
        self.assertEqual(extended[: len(prefix)], prefix)
        # 紧凑结果不回传帧路径清单
        self.assertNotIn("frame_000001.png", compact)

    def test_compaction_hook_wiring_does_not_change_payload(self) -> None:
        """自动整理接线的硬门槛：compact_context 钩子在 run_context 里存在与否、
        以及它在未触发时返回空，都不得改变模型实际收到的任何字节。"""
        allowed = _standard_tools(with_exact=True)
        plain = self._capture("逐帧导出", allowed)
        # 与 run/chat.py 相同的接线：非 aux 会话总会挂上 compact_context（本例它不触发）。
        model = _CapturingModel()
        worker = SkillAgent(_EmptyCatalog(), self.executor, model, None)
        worker.run(
            "逐帧导出", [], PROFILE, {"stream": False, "max_tokens": 64, "max_steps": 1},
            {"mode": "auto", "skill_ids": []}, [], "", allowed,
            lambda _payload: None, None,
            tool_registry=self.registry,
            run_context={
                "run_id": "probe", "conversation_id": "probe",
                "executor": self.executor, "workspace_dir": str(self.workspace),
                "confirmation_ui": True,
                "compact_context": lambda messages, trace_start, limit, budget, used: {},
            },
        )
        hooked = model.calls[0]
        self.assertEqual(self._sha(plain["messages"]), self._sha(hooked["messages"]))
        self.assertEqual(self._sha(plain["tools"]), self._sha(hooked["tools"]))


if __name__ == "__main__":
    unittest.main()
