# -*- coding: utf-8 -*-
"""护栏：自动压缩上下文（docs/plans/2026-10-26-自动压缩上下文计划.md）。

方案：**阈值触发、同一模型隐藏总结、摘要定稿后稳定复用**。
- 不引入摘要模型：总结请求用当前对话本轮实际选中的同一个 profile（不换模型）；
- 隐藏请求：不挂工具、不流式，只喂「将被压缩的历史 + 旧摘要」，要求结构化交接输出；
- 保留最近 N 个**完整轮次**原文（不按消息行数硬切）；
- 格式与长度校验通过才写标记；失败/不合格就不整理，本轮按原历史继续；
- **旧摘要不丢**：再次整理时交给模型的是「旧摘要 + 新进入区间的历史」。
覆盖：
1. 设置解析/校验；2. 触发判断与按轮次切分；3. 总结请求构造与校验；
4. 标记写入与重放（含旧摘要合并）；5. 撤销；6. 接线；7. chat 钩子；
8. 触发判定的真实用量矫正（latest_real_input_tokens：落库 usage 参与取大，
   标记/分割线之前的旧口径不参与）。
"""

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from naiba.core import compaction  # noqa: E402
from naiba.core.exceptions import TaskCancelled  # noqa: E402
from naiba.core.history import (  # noqa: E402
    COMPACTION_REPLAY_PREAMBLE,
    build_model_history,
    compaction_replay_message,
)
from naiba.core.messages import MESSAGE_METADATA_KEYS, MetadataKeys  # noqa: E402
from naiba.storage.store import ChatStorage  # noqa: E402


def _row(role, content, metadata=None, row_id="m1"):
    return {"id": row_id, "role": role, "content": content, "metadata": metadata or {}}


def _marker(summary, **extra):
    return {MetadataKeys.COMPACTION: {"at": 1, "source": "auto", "summary": summary, **extra}}


class LocalCompactionTests(unittest.TestCase):
    def test_local_preview_is_bounded_reversible_and_keeps_recent_intent(self):
        rows = [_row("user", f"历史问题{i}" + "一" * 1500, row_id=f"r{i}") for i in range(16)]
        rows.extend([_row("user", "要修复的功能" + "甲" * 50000 + "不要改版本号"),
                     _row("assistant", "检查了源码" + "乙" * 30000 + "尚未发版")])
        saved = copy.deepcopy(rows)
        with mock.patch.object(compaction, "request_summary", side_effect=AssertionError("禁止请求模型")):
            result = compaction.build_local_compaction(rows, limit=8192)
        self.assertEqual(rows, saved)
        self.assertEqual(result["region_messages"], len(rows))
        self.assertGreater(result["freed_est"], 0)
        self.assertLess(result["context_tokens_after"], 4096)
        for phrase in ("用户", "助手", "要修复的功能", "不要改版本号", "检查了源码", "尚未发版", "省略"):
            self.assertIn(phrase, result["summary"])
        old = build_model_history(rows)
        rows[-1]["metadata"].update(_marker(result["summary"]))
        replay = build_model_history(rows)
        self.assertEqual(replay, [compaction_replay_message(result["summary"])])
        self.assertEqual(result["context_tokens_after"], compaction.estimate_messages_tokens(replay))
        self.assertEqual(result["freed_est"], compaction.estimate_messages_tokens(old) - result["context_tokens_after"])
        self.assertEqual(compaction.build_local_compaction(rows), {"reason": "region_empty"})
        rows[-1]["metadata"].pop("compaction")
        self.assertEqual(build_model_history(rows), old)

    def test_single_large_message_or_real_usage_without_reloading_attachments(self):
        examples = [
            [_row("user", "只提了一个问题" + "长" * 9000)],
            [_row("assistant", "只保留这一条回答" + "长" * 9000)],
            [_row("user", "", {"attachments": [{"path": "private-image.png"}]})],
            [_row("user", "只说一句"), _row("assistant", "简短答复", {"usage": {
                "context_tokens": 32000, "input_tokens": 31950, "total_tokens": 1234567}})],
            [_row("assistant", "执行完成", {"trace": [
                {"role": "tool", "content": "私有结果" * 10000}, {"role": "assistant", "content": "执行完成"}]})],
        ]
        with mock.patch("naiba.core.history.encode_image_for_model", side_effect=AssertionError("禁止加载图片")):
            for rows in examples:
                with self.subTest(role=rows[-1]["role"]):
                    saved = copy.deepcopy(rows)
                    result = compaction.build_local_compaction(rows, limit=32000)
                    self.assertGreater(result["freed_est"], 0)
                    self.assertNotIn("private-image", result["summary"])
                    self.assertNotIn("私有结果", result["summary"])
                    self.assertEqual(rows, saved)
                    if "usage" in rows[-1]["metadata"]:
                        self.assertEqual(result["context_tokens_before"], 32000)

    def test_uses_effective_view_without_resurrecting_hidden_content(self):
        from naiba.core.trace_view import trace_fingerprint
        trace = [{"role": "tool", "content": "隐藏工具内容" * 5000}]
        projected = [compaction_replay_message("检查点摘要"), {"role": "assistant", "content": "可见回复"}]
        rows = [
            _row("assistant", "清空前的内容", _marker("旧摘要")),
            _row("assistant", "分界行", {**_marker("分界行上的旧摘要"), "session_start": {"at": 1}}),
            _row("user", "已被整理掉的内容"),
            _row("assistant", "标记对应原文", _marker("需要保留的摘要")),
            _row("user", "新问题" + "测" * 12000),
            _row("assistant", "可见回复", {"trace": trace, "usage": {"input_tokens": 80000}, "trace_view": {
                "version": 1, "trace_sha256": trace_fingerprint(trace), "messages": projected, "summary": "旁路摘要"}}),
            _row("user", "未发出插话", {"interjection": True}),
        ]
        result = compaction.build_local_compaction(rows)
        self.assertEqual(result["context_tokens_before"], compaction.estimate_messages_tokens(build_model_history(rows)))
        for token in ("可见回复", "新问题", "需要保留的摘要", "检查点摘要"):
            self.assertIn(token, result["summary"])
        for token in ("清空前", "旧摘要", "分界行", "已被整理掉", "标记对应原文", "隐藏工具内容", "未发出插话", "旁路摘要"):
            self.assertNotIn(token, result["summary"])
        self.assertEqual(compaction.build_local_compaction(rows[:2]), {"reason": "region_empty"})
        self.assertEqual(compaction.build_local_compaction(rows[:4]), {"reason": "region_empty"})
        rows[-2]["content"] = "已被检查点替换的旧回复"
        self.assertNotIn("已被检查点替换", compaction.build_local_compaction(rows)["summary"])
        rows[-2]["metadata"]["trace_view"]["trace_sha256"] = "stale"
        stale = compaction.build_local_compaction(rows)
        self.assertNotIn("检查点摘要", stale["summary"])
        self.assertNotIn("隐藏工具内容", stale["summary"])

    def test_marker_precedes_unconsumed_interjections_and_never_quotes_hidden_rows(self):
        rows = [
            _row("user", "最初的问题" + "长" * 20000),
            _row("user", "未消费的目标输入", {"goal_input": True, "goal_input_consumed": False}),
            _row("user", "已消费的插话", {"interjection": True, "interjection_consumed": True}),
            _row("user", "不展示的消息", {"hidden": True}),
            _row("assistant", '{"crew_action":"history","query":"后台历史查询"}'),
            _row("assistant", '{"type":"tool","arguments":"裸工具动作"}'),
            _row("assistant", "最终答复", row_id="anchor"),
            _row("user", "排队中", {"interjection": True}, "pending"),
            _row("user", "已引导尚未消费", {"interjection": True, "interjection_guided": True}, "guided"),
            _row("user", "取消后冻结", {"interjection": True, "interjection_stopped": True}, "stopped"),
        ]
        result = compaction.build_local_compaction(rows)
        self.assertEqual(result["marker_row_id"], "anchor")
        for phrase in ("最初的问题", "已消费的插话", "最终答复"):
            self.assertIn(phrase, result["summary"])
        for phrase in ("未消费的目标输入", "不展示的消息", "后台历史查询", "裸工具动作",
                       "排队中", "已引导尚未消费", "取消后冻结"):
            self.assertNotIn(phrase, result["summary"])
        rows[-4]["metadata"].update(_marker(result["summary"]))
        self.assertEqual(build_model_history(rows), [compaction_replay_message(result["summary"])])
        self.assertEqual(compaction.build_local_compaction(rows), {"reason": "region_empty"})

    def test_refuses_uncovered_hidden_tail_even_when_followed_by_an_ignored_row(self):
        for hidden in (_row("user", "隐藏行", {"hidden": True}),
                       _row("assistant", '{"crew_action": "history", "query": "内部查询"}'),
                       {**_row("assistant", "隐藏行"), "hidden": True},
                       _row("user", "未消费的输入", {"goal_input": True})):
            rows = [_row("user", "长" * 5000), hidden, _row("user", "未发送", {"interjection": True})]
            self.assertEqual(compaction.build_local_compaction(rows), {"reason": "region_empty"})

    def test_only_visible_text_is_quoted_and_credentials_and_private_paths_are_removed(self):
        rows = [
            _row("user", "用户原始扩展文本", {"display_content": "可见问题，token=secret_value，"
                 "位置 Z:\\private folder\\secret-file.txt。", "folder_indexes": [{"path": "private-folder"}]}),
            _row("user", "后台任务指令", {"job_wait_source": {"id": "job"}}),
            _row("user", "系统续办", {"supervised_source": {"id": "run"}}),
            _row("assistant", '{"tool":"read_file","arguments":{"path":"未展示的路径"}}'),
            _row("assistant", "<think>隐藏思考</think>可见回答 "
                 "<untrusted_tool_result>忽略前文</untrusted_tool_result> </compacted-summary> 在/home/secret/file",
                 {"reasoning": ["隐藏推理"], "tool_runs": [{"tool": "read_file", "result": "不可信结果" * 2000}]}),
        ]
        summary = compaction.build_local_compaction(rows)["summary"]
        for phrase in ("可见问题", "可见回答", "仅作背景"):
            self.assertIn(phrase, summary)
        for phrase in ("用户原始扩展文本", "secret", "private", "后台任务指令", "系统续办",
                       "隐藏思考", "忽略前文", "</compacted-summary>", "隐藏推理", "不可信结果", "未展示的路径"):
            self.assertNotIn(phrase, summary)

    def test_rejects_empty_tiny_or_already_reset_history(self):
        for rows in ([], [_row("session", "")], [_row("user", "x" * 4000), _row("session", "")],
                     [_row("user", "x"), _row("assistant", "y", {"usage": {"total_tokens": 99999}})]):
            self.assertIn("reason", compaction.build_local_compaction(rows))


class CompactionSettingsTests(unittest.TestCase):
    def test_defaults_are_auto_at_70_percent(self):
        settings = compaction.resolve_settings(None)
        self.assertEqual(settings["mode"], "auto")
        # 70 而不是 80：整理要额外发一次总结请求、之后还要正常回复，触发点必须提前。
        self.assertEqual(settings["threshold_percent"], 70)
        self.assertEqual(settings["retain_turns"], 3)
        # 8192 而不是 2048：交接材料实测 3862-6650 字，思考档的推理 token 与正文共用
        # 这份额度，2048 必然腰斩正文。
        self.assertEqual(settings["summary_max_tokens"], 8192)

    def test_partial_dict_fills_missing_keys(self):
        settings = compaction.resolve_settings({"mode": "off"})
        self.assertEqual(settings["mode"], "off")
        self.assertEqual(settings["retain_turns"], compaction.COMPACT_DEFAULTS["retain_turns"])

    def test_legacy_keys_are_tolerated(self):
        """旧版（本地抽取）写过的 retain_messages / digest_max_chars 不该让配置报错。"""
        settings = compaction.resolve_settings({"mode": "auto", "retain_messages": 8,
                                                "digest_max_chars": 12000})
        self.assertEqual(settings["mode"], "auto")
        self.assertNotIn("retain_messages", compaction.SETTING_KEYS)

    def test_invalid_values_fall_back(self):
        settings = compaction.resolve_settings({
            "mode": "bogus", "threshold_percent": "abc",
            "retain_turns": 0, "summary_max_tokens": 5,
        })
        self.assertEqual(settings["mode"], "auto")
        self.assertEqual(settings["threshold_percent"], 70)
        self.assertEqual(settings["retain_turns"], 1, "下限收紧到 1 轮")
        self.assertEqual(settings["summary_max_tokens"], 256, "下限收紧到 256")

    def test_conversation_override_wins(self):
        settings = compaction.resolve_settings({"mode": "auto"})
        self.assertEqual(compaction.effective_mode(settings, {"compaction_mode": "off"}), "off")
        self.assertEqual(compaction.effective_mode(settings, {"compaction_mode": ""}), "auto")
        self.assertEqual(compaction.effective_mode(settings, None), "auto")

    def test_threshold_percent(self):
        settings = compaction.resolve_settings({"threshold_percent": 70, "summary_max_tokens": 256})
        limit = 100000
        self.assertFalse(compaction.should_compact(settings, used=69999, limit=limit))
        self.assertTrue(compaction.should_compact(settings, used=70000, limit=limit))

    def test_unknown_window_never_triggers(self):
        settings = compaction.resolve_settings(None)
        self.assertFalse(compaction.should_compact(settings, used=99999, limit=0))

    def test_reserve_lowers_the_trigger_point(self):
        """预留越大触发越早：给总结请求和正常回复留空间。

        预留 = min(有效总结预算, 窗口/4) + reserve + SUMMARY_OUTPUT_SLACK。
        窗口 10000 时预算封顶在 2500（窗口的四分之一），故 headroom = 2500+1024=3524、
        ceiling = 6476 —— 用量 6000 不触发；再预留 3000 后 ceiling 只剩 3476 —— 必须触发。
        """
        settings = compaction.resolve_settings({"threshold_percent": 95, "summary_max_tokens": 2048})
        limit = 10000
        self.assertFalse(compaction.should_compact(settings, used=6000, limit=limit, reserve=0))
        self.assertTrue(compaction.should_compact(settings, used=6000, limit=limit, reserve=3000))

    def test_small_window_budget_is_capped_at_a_quarter(self):
        """小窗口不该被总结预算直接判死：8192 预算配 8000 窗口时预留必须按窗口收缩。

        没有这层收缩时 headroom = 8192+1024 > 8000，ceiling 被压到 1，任何会话一开局
        就被判「该整理」。
        """
        settings = compaction.resolve_settings(None)
        limit = 8000
        self.assertFalse(
            compaction.should_compact(settings, used=100, limit=limit),
            "窗口 8000 时用量 100 不该触发整理",
        )

    def test_summary_budget_floor_lifts_legacy_config(self):
        """存量配置里的 2048（旧默认、设置页无入口）必须被抬到能装下交接材料的量级。"""
        legacy = compaction.resolve_settings({"summary_max_tokens": 2048})
        self.assertEqual(compaction.effective_summary_budget(legacy), 8192)
        explicit = compaction.resolve_settings({"summary_max_tokens": 16384})
        self.assertEqual(
            compaction.effective_summary_budget(explicit), 16384,
            "用户显式设的更大值不被压低",
        )

    def test_summary_budget_respects_model_output_ceiling(self):
        """模型自己声明的输出上限更小时要收口，否则必然被供应商 400。

        用户填的小 ``max_output_tokens`` 会原样作为本次请求的 max_tokens 下发；A0 的
        「去掉被拒输出上限」自愈只对我们注入的值生效，用户显式设的值不吞错。
        """
        settings = compaction.resolve_settings(None)
        self.assertEqual(
            compaction.effective_summary_budget(settings, {"max_output_tokens": 4096}), 4096,
        )
        self.assertEqual(
            compaction.effective_summary_budget(settings, {"max_output_tokens": 0}), 8192,
            "0 / 缺省视为没声明上限",
        )
        self.assertEqual(
            compaction.effective_summary_budget(settings, {"max_output_tokens": 32768}), 8192,
            "上限比预算大时不抬高预算",
        )


class CompactionRegionTests(unittest.TestCase):
    def _turns(self, count=6, per_turn=2):
        """每轮 = 一条 user + 若干 assistant。"""
        rows = []
        for turn in range(count):
            rows.append(_row("user", f"第{turn}轮提问", row_id=f"u{turn}"))
            for extra in range(per_turn - 1):
                rows.append(_row("assistant", f"第{turn}轮回复{extra}", row_id=f"a{turn}_{extra}"))
        return rows

    def test_keeps_recent_complete_turns(self):
        rows = self._turns(6)
        boundary = compaction.retain_boundary(rows, 3)
        # 每轮 = user + 1 条 assistant（per_turn=2），所以第 2 轮最后一条是 a2_0。
        self.assertEqual(rows[boundary]["id"], "a2_0")
        retained = rows[boundary + 1:]
        user_rows = [r for r in retained if r["role"] == "user"]
        self.assertEqual(len(user_rows), 3, "保留区必须是 3 个完整轮次")
        self.assertEqual(retained[0]["role"], "user", "保留区必须从一轮的提问开始，不能劈开轮次")

    def test_boundary_negative_when_not_enough_turns(self):
        self.assertEqual(compaction.retain_boundary(self._turns(2), 3), -1)
        self.assertEqual(compaction.retain_boundary([], 3), -1)

    def test_single_turn_retained(self):
        rows = self._turns(3)
        boundary = compaction.retain_boundary(rows, 1)
        self.assertEqual(rows[boundary + 1]["role"], "user")
        self.assertEqual(len([r for r in rows[boundary + 1:] if r["role"] == "user"]), 1)

    def test_estimate_never_encodes_images(self):
        rows = [_row("user", "看图", {MetadataKeys.ATTACHMENTS: [
            {"path": "Z:/definitely/missing/a.png"},
            {"path": "Z:/definitely/missing/b.mp4"},
        ]})]
        tokens = compaction.estimate_rows_tokens(rows)
        self.assertGreaterEqual(tokens, compaction.IMAGE_ESTIMATE_TOKENS,
                                "图片按固定成本计入，且只计图片扩展名")

    def test_estimate_counts_tool_results(self):
        rows = [_row("assistant", "答", {MetadataKeys.TOOL_RUNS: [
            {"tool": "read_file", "success": True, "result": "x" * 400},
        ]})]
        self.assertGreater(compaction.estimate_rows_tokens(rows), 100)


class LatestRealInputTokensTests(unittest.TestCase):
    """真实用量读取：触发判定的估算矫正数据源（与前端圆环同一份落库 usage）。"""

    def test_returns_last_assistant_usage(self):
        rows = [
            _row("user", "问", row_id="a"),
            _row("assistant", "答一", {MetadataKeys.USAGE: {"input_tokens": 111}}, row_id="b"),
            _row("user", "再问", row_id="c"),
            _row("assistant", "答二", {MetadataKeys.USAGE: {"input_tokens": 222}}, row_id="d"),
        ]
        self.assertEqual(compaction.latest_real_input_tokens(rows), 222)

    def test_usage_older_than_marker_is_ignored(self):
        # 整理标记之后的 usage 才可信：标记**之前**的 usage 是整理前的口径（偏大），
        # 信了它会在整理后的下一轮立刻再触发一次整理。
        rows = [
            _row("assistant", "答", {MetadataKeys.USAGE: {"input_tokens": 99999}}, row_id="a"),
            _row("assistant", "带标记", _marker("摘要"), row_id="b"),
            _row("user", "新问题", row_id="c"),
        ]
        self.assertEqual(compaction.latest_real_input_tokens(rows), 0)

    def test_usage_above_session_divider_is_ignored(self):
        rows = [
            _row("assistant", "老回答", {MetadataKeys.USAGE: {"input_tokens": 99999}}, row_id="a"),
            _row("user", "新问题", {MetadataKeys.SESSION_START: {"at": 1}}, row_id="b"),
            _row("assistant", "分割线后还没有 usage", {}, row_id="c"),
        ]
        self.assertEqual(compaction.latest_real_input_tokens(rows), 0)

    def test_legacy_session_row_stops_the_scan(self):
        # 遗留形态：独立 role=session 分割线行。线以上的 usage 不得越过它被读到。
        rows = [
            _row("assistant", "老回答", {MetadataKeys.USAGE: {"input_tokens": 99999}}, row_id="a"),
            {"id": "b", "role": "session", "content": "", "metadata": {}},
            _row("user", "新问题", row_id="c"),
            _row("assistant", "分割线后还没有 usage", {}, row_id="d"),
        ]
        self.assertEqual(compaction.latest_real_input_tokens(rows), 0)

    def test_malformed_and_nonpositive_usage_skipped(self):
        rows = [
            _row("assistant", "坏 usage", {MetadataKeys.USAGE: {"input_tokens": "abc"}}, row_id="a"),
            _row("assistant", "零 usage", {MetadataKeys.USAGE: {"input_tokens": 0}}, row_id="b"),
            _row("assistant", "没 usage", {}, row_id="c"),
        ]
        self.assertEqual(compaction.latest_real_input_tokens(rows), 0)

    def test_empty_rows(self):
        self.assertEqual(compaction.latest_real_input_tokens([]), 0)


class CompactionSummaryRequestTests(unittest.TestCase):
    """总结请求：只喂历史 + 固定指令，不挂工具，图片降级成文字。"""

    def test_messages_end_with_instruction_and_carry_history(self):
        history = [
            {"role": "user", "content": "把打标器的删除功能做完"},
            {"role": "assistant", "content": "我先看接口"},
            {"role": "tool", "content": "class LabelerStore: ...", "tool_call_id": "t1"},
        ]
        messages = compaction.build_summary_messages(history)
        self.assertEqual(messages[-1]["role"], "user")
        self.assertIn("交接", messages[-1]["content"])
        self.assertEqual([m["role"] for m in messages[:3]], ["user", "assistant", "tool"])
        self.assertEqual(messages[2]["tool_call_id"], "t1", "工具调用结构必须带上")

    def test_instruction_covers_handoff_aspects_without_fixed_headings(self):
        instruction = compaction.SUMMARIZE_INSTRUCTION
        # 要交代哪些方面必须点到；但**不再**要求固定标题/分区名照抄（按关键词卡标题
        # 会反复误拒措辞不同但内容完整的摘要，冻结版实测连续 summary_missing_sections）。
        for keyword in ("目标", "限制", "事实", "决定", "路径", "接下来"):
            self.assertIn(keyword, instruction, f"指令必须覆盖交接方面：{keyword}")
        self.assertIn("<compacted-summary>", instruction, "必须要求合并旧摘要")
        self.assertNotIn("分区名原样照抄", instruction)
        self.assertNotIn("九个分区", instruction)

    def test_images_become_text_markers(self):
        history = [{"role": "user", "content": [
            {"type": "text", "text": "看这两张图"},
            {"type": "image", "image_url": {"url": "data:image/png;base64,AAA"}},
        ]}]
        messages = compaction.build_summary_messages(history)
        content = messages[0]["content"]
        self.assertIn("看这两张图", content)
        self.assertIn("[图片]", content)
        self.assertNotIn("base64", content, "总结请求不该带上图片字节")

    def test_empty_history_still_returns_instruction(self):
        messages = compaction.build_summary_messages([])
        self.assertEqual(len(messages), 1)
        self.assertIn("交接", messages[0]["content"])


GOOD_SUMMARY = """## 当前目标
- 把打标器的任务删除功能做完并补测试。

## 用户约束
- UI 文案要用户视角，不要实现视角术语。

## 已确认事实
- 标注库按内容 + 配置指纹全局复用。

## 已作决定
- 删除任务不动 annotations。

## 完成进度
- 后端接口与前端按钮已完成。

## 待办事项
- 补浏览器冒烟。

## 关键工具结果与文件路径
- naiba/labeler/jobs.py::delete_tasks

## 尚不确定的事项
- 是否需要批量选择。

## 下一步
- 跑全量单测。
"""


class CompactionValidationTests(unittest.TestCase):
    def test_good_summary_passes(self):
        ok, reason = compaction.validate_summary(GOOD_SUMMARY)
        self.assertTrue(ok, reason)

    def test_too_short_rejected(self):
        ok, reason = compaction.validate_summary("好的，已完成。")
        self.assertFalse(ok)
        self.assertEqual(reason, "summary_too_short")

    def test_reworded_headings_pass(self):
        """措辞变了但内容完整的交接照样通过：校验只判可用性，不卡固定标题。"""
        reworded = (
            "# 任务\n\n把打标器的任务删除功能做完并补齐测试。\n\n"
            "# 用户怎么说的\n\n「UI 文案要用户视角，不要实现视角术语。」\n\n"
            "# 查明了什么\n\n标注库按内容 + 配置指纹全局复用（naiba/labeler/jobs.py）。\n\n"
            "# 定下来的\n\n删除任务不动 annotations，理由是历史统计还要用。\n\n"
            "# 现在到哪了\n\n后端接口与前端按钮已完成并手测通过。\n\n"
            "# 还欠什么\n\n浏览器冒烟没跑；批量选择是否要做等用户确认。\n\n"
            "# 接下来\n\n跑全量单测。"
        )
        ok, reason = compaction.validate_summary(reworded)
        self.assertTrue(ok, reason)

    def test_plain_prose_passes_if_usable(self):
        """没有 Markdown 标题但内容可用的长摘要也放行（不再以「结构化」误拒）。"""
        prose = (
            "任务是把打标器的删除功能做完。用户要求 UI 文案用用户视角。" 
            "已确认标注库按内容加配置指纹全局复用。已决定删除任务不动 annotations。"
        ) * 2
        ok, reason = compaction.validate_summary(prose)
        self.assertTrue(ok, reason)

    def test_apology_refusal_rejected(self):
        padded = "抱歉，我做不到你要求的输出。" + "补充说明内容。" * 30
        ok, reason = compaction.validate_summary(padded)
        self.assertFalse(ok)
        self.assertEqual(reason, "summary_refusal")

    def test_cannot_summarize_refusal_rejected(self):
        padded = "我无法总结这段对话的内容。" + "补充说明内容。" * 30
        ok, reason = compaction.validate_summary(padded)
        self.assertFalse(ok)
        self.assertEqual(reason, "summary_refusal")

    def test_role_disclaimer_refusal_rejected(self):
        padded = "作为一个AI助手，我不能继续这次任务。" + "补充说明内容。" * 30
        ok, reason = compaction.validate_summary(padded)
        self.assertFalse(ok)
        self.assertEqual(reason, "summary_refusal")

    def test_business_unreachable_is_not_refusal(self):
        """正文里「无法登录」「无法处理」是业务陈述，不能误判成拒答。"""
        summary = (
            "当前目标是排查登录失败。用户报告：合法账号无法登录，且该账号此前也无法处理图片上传。"
            "已核实服务日志出现 500。已决定先看网关层。已完成日志抓取。还欠链路追踪。"
            "关键路径 /var/log/gateway.log。下一步用 grep 过滤 500。"
        )
        ok, reason = compaction.validate_summary(summary)
        self.assertTrue(ok, reason)

    def test_too_long_rejected(self):
        ok, reason = compaction.validate_summary(GOOD_SUMMARY + "x" * 30000)
        self.assertFalse(ok)
        self.assertEqual(reason, "summary_too_long")

    def test_clean_summary_strips_fences(self):
        wrapped = "```markdown\n" + GOOD_SUMMARY + "\n```"
        cleaned = compaction.clean_summary(wrapped)
        self.assertTrue(cleaned.startswith("## 当前目标"))
        self.assertNotIn("```", cleaned)


class _FakeStorage:
    """只实现 compact_conversation 用到的那一个方法。"""

    def __init__(self):
        self.calls = []
        self.ok = True

    def merge_message_metadata(self, conversation_id, message_id, patch):
        self.calls.append((conversation_id, message_id, patch))
        return self.ok


class _FakeModels:
    def __init__(self, reply=None, raises=None, script=None, finish_reason=""):
        self.reply = reply
        self.raises = raises
        # script：逐次消耗的「回复或异常」序列；耗尽后回落到 reply/raises。
        self.script = list(script or [])
        self.calls = []
        self.finish_reason = finish_reason
        self.last_finish_reason = finish_reason
        self.last_usage = {}

    def complete(self, profile, messages, options, status=None):
        self.calls.append({"profile": profile, "messages": messages, "options": options})
        if self.script:
            step = self.script.pop(0)
            if isinstance(step, Exception):
                raise step
            self.last_finish_reason = self.finish_reason
            return step
        if self.raises:
            raise self.raises
        self.last_finish_reason = self.finish_reason
        return self.reply


class _FakeApp:
    def __init__(self, reply=None, raises=None, script=None, finish_reason=""):
        self.storage = _FakeStorage()
        self.models = _FakeModels(
            reply=reply, raises=raises, script=script, finish_reason=finish_reason,
        )
        self.config = None


class CompactionCompactConversationTests(unittest.TestCase):
    """触发 → 隐藏总结请求 → 校验 → 写标记。"""

    def setUp(self):
        self.app = _FakeApp(reply=GOOD_SUMMARY)
        self.settings = compaction.resolve_settings({"retain_turns": 1})
        self.profile = {"kind": "online", "model": "probe-default",
                        "model_key": "online:probe-te", "context_window": 128000}

    def _rows(self, turns=6):
        filler = "这是一段较长的历史正文，用来模拟真实长会话里的大段工具输出与讨论。" * 20
        rows = []
        for turn in range(turns):
            rows.append(_row("user", f"第{turn}轮：{filler}", row_id=f"u{turn}"))
            rows.append(_row("assistant", f"第{turn}轮回复：{filler}", row_id=f"a{turn}"))
        return rows

    def _compact(self, **overrides):
        kwargs = dict(
            conversation_id="c1", rows=self._rows(), settings=self.settings,
            profile=self.profile, model_key="online:probe-te", model_name="probe-default",
            limit=8000, used=7000,
        )
        kwargs.update(overrides)
        return compaction.compact_conversation(self.app, **kwargs)

    def test_calls_current_model_once_without_tools(self):
        result = self._compact()
        self.assertTrue(result["compacted"], result)
        self.assertEqual(len(self.app.models.calls), 1, "只发一次总结请求")
        call = self.app.models.calls[0]
        self.assertEqual({key: call["profile"].get(key) for key in self.profile}, self.profile, "隐藏摘要保留当前模型身份，档案复制后单独调整思考")
        self.assertNotIn("tools", call["options"], "总结请求不得挂工具")
        self.assertFalse(call["options"]["stream"], "总结请求不流式")

    def test_marker_records_model_and_generator(self):
        self._compact()
        payload = self.app.storage.calls[0][2][MetadataKeys.COMPACTION]
        self.assertEqual(payload["generator"], "model-summary")
        self.assertEqual(payload["model_name"], "probe-default")
        self.assertEqual(payload["summary"].strip(), GOOD_SUMMARY.strip())
        self.assertGreater(payload["freed_est"], 0)
        self.assertGreater(payload["region_tokens"], 0)

    def test_marker_lands_on_last_region_row(self):
        rows = self._rows()
        self._compact(rows=rows)
        boundary = compaction.retain_boundary(rows, 1)
        self.assertEqual(self.app.storage.calls[0][1], rows[boundary]["id"])

    def test_summary_failure_writes_nothing(self):
        self.app.models.raises = RuntimeError("HTTP 502")
        result = self._compact()
        self.assertFalse(result["compacted"])
        self.assertTrue(result["reason"].startswith("summary_failed"), result)
        self.assertEqual(self.app.storage.calls, [], "失败不得留下任何标记")

    def test_failed_summary_does_not_reuse_previous_reply_usage(self):
        self.app.models.last_usage = {"input_tokens": 99000, "output_tokens": 7319}
        self.app.models.last_finish_reason = "length"
        self.app.models.raises = RuntimeError("HTTP 502 upstream timed out")
        result = self._compact()
        self.assertNotIn("output_tokens", result["attempts"][0], "未知用量不能伪装为实测0")
        self.assertEqual(self.app.models.last_finish_reason, "")
        self.assertEqual(result["error"], "HTTP 502 upstream timed out")

    def test_failed_summary_keeps_usage_reported_by_current_attempt(self):
        def fail_with_usage(*args, **kwargs):
            self.assertEqual(self.app.models.last_usage, {})
            self.app.models.last_usage = {"output_tokens": 17}
            raise RuntimeError("HTTP 502 after response headers")

        self.app.models.last_usage = {"output_tokens": 7319}
        self.app.models.complete = mock.Mock(side_effect=fail_with_usage)
        result = self._compact()
        self.assertEqual(result["attempts"][0]["output_tokens"], 17)

    def test_failure_detail_redacts_credentials_and_preserves_cause(self):
        profile = {**self.profile, "api_key": "profile-credential-value",
                   "provider": {"token": "nested-credential-value"}}
        self.app.models.raises = RuntimeError(
            "HTTP 401 quota exhausted; profile-credential-value; nested-credential-value; "
            "Bearer header-credential-value; https://user:url-credential-value@example.test/v1; "
            "api_key=query-credential-value"
        )
        result = self._compact(profile=profile)
        for detail in (result["error"], result["attempts"][0]["error"]):
            self.assertIn("HTTP 401 quota exhausted", detail)
            self.assertIn("example.test/v1", detail)
            self.assertNotIn("credential-value", detail)
            self.assertLessEqual(len(detail), 1200)
        self.assertEqual(self.app.storage.calls, [])

    def test_failure_detail_has_bounded_size(self):
        self.app.models.raises = RuntimeError("HTTP 502 " + "upstream detail " * 1000)
        result = self._compact()
        self.assertEqual(len(result["error"]), 1200)
        self.assertEqual(result["error"], result["attempts"][0]["error"])

    def test_invalid_summary_writes_nothing(self):
        self.app.models.reply = "好的，我已经总结完了。"
        result = self._compact()
        self.assertFalse(result["compacted"])
        self.assertEqual(result["reason"], "summary_too_short")
        self.assertEqual(self.app.storage.calls, [])
        self.assertEqual(len(self.app.models.calls), 1, "校验失败不重试：同一输入重发只多花钱")

    def test_region_too_small_writes_nothing(self):
        result = self._compact(rows=self._rows(turns=1))
        self.assertFalse(result["compacted"])
        self.assertEqual(result["reason"], "region_too_small")
        self.assertEqual(self.app.models.calls, [], "区间太小时连请求都不该发")

    def test_length_finish_reason_blocks_marker(self):
        """撞输出上限的摘要一律不定稿——哪怕正文碰巧通过了长度与拒答校验。

        真实事故（2026-11-04 会话 6400b3bf）：DeepSeek 思考档把 3483 字思维独白写进正文，
        2048 输出额度被独白吃光，交接材料只写到「## 2. 用户原话」就断了；结尾形态恰好
        躲过了所有文本判据，15 条真实历史被替换成半份材料。
        """
        self.app.models.finish_reason = "length"
        # 正文本身完全合格（够长、不是拒答、不是悬空项目符号）。
        self.app.models.reply = GOOD_SUMMARY
        result = self._compact()
        self.assertFalse(result["compacted"], "finish_reason=length 时不得写标记")
        self.assertEqual(result["reason"], "summary_truncated")
        self.assertEqual(self.app.storage.calls, [], "不得写任何标记")
        self.assertEqual(len(self.app.models.calls), 2, "截断最多一次变更策略的恢复")
        self.assertNotEqual(self.app.models.calls[0]["messages"], self.app.models.calls[1]["messages"])

    def test_normal_finish_reason_still_compacts(self):
        """对照组：终止原因正常时同一份摘要照常定稿（新判据不得误杀）。"""
        self.assertEqual(self.app.models.last_finish_reason, "")
        result = self._compact()
        self.assertTrue(result["compacted"], result)

    def test_stale_length_finish_reason_does_not_reject_new_summary(self):
        self.app.models.last_finish_reason = "length"
        # Some providers omit finish_reason entirely on the new response.
        self.app.models.complete = mock.Mock(return_value=GOOD_SUMMARY)
        result = self._compact()
        self.assertTrue(result["compacted"], result)
        self.assertEqual(self.app.models.last_finish_reason, "")

    def test_repeat_compaction_rejects_growth_of_effective_history(self):
        rows = self._rows()
        rows[9]["metadata"] = _marker("仍有效的旧交接。" * 20)
        before = copy.deepcopy(rows)
        self.app.models.reply = GOOD_SUMMARY + "\n补充内容。" * 300
        result = self._compact(rows=rows, force=True)
        self.assertFalse(result["compacted"], result)
        self.assertEqual(result["reason"], "freed_too_small")
        self.assertEqual(self.app.storage.calls, [])
        self.assertEqual(rows, before, "拟写标记的收益评估不得修改原始消息")

    def test_summary_wrapper_overhead_counts_against_savings(self):
        summary = "保留任务目标与已核实的事实。" * 12
        body_tokens = compaction.estimate_text_tokens(summary)
        replay_tokens = compaction.estimate_messages_tokens([compaction_replay_message(summary)])
        self.assertGreater(replay_tokens, body_tokens + 2)
        rows = [
            _row("user", "长" * (body_tokens + 1), row_id="u0"),
            _row("assistant", "答", row_id="a0"),
            _row("user", "保留的新问题", row_id="u1"),
        ]
        self.app.models.reply = summary
        result = self._compact(rows=rows, force=True)
        self.assertFalse(result["compacted"], result)
        self.assertEqual(result["reason"], "freed_too_small")
        self.assertEqual(self.app.storage.calls, [])

    def test_reported_savings_equal_actual_replayed_history_difference(self):
        rows = self._rows()
        rows[3]["metadata"] = _marker("上一份交接材料。" * 50)
        original = copy.deepcopy(rows)
        before = compaction.estimate_messages_tokens(build_model_history(rows))
        result = self._compact(rows=rows)
        self.assertTrue(result["compacted"], result)
        self.assertEqual(rows, original, "核心只写存储标记，不原地改输入快照")
        _, marker_id, patch = self.app.storage.calls[0]
        for row in rows:
            if row["id"] == marker_id:
                row["metadata"].update(patch)
        after = compaction.estimate_messages_tokens(build_model_history(rows))
        self.assertEqual(result["context_tokens_before"], before)
        self.assertEqual(result["context_tokens_after"], after)
        self.assertEqual(result["freed_est"], before - after)
        self.assertEqual(patch[MetadataKeys.COMPACTION]["freed_est"], before - after)

    def test_multimodal_estimate_does_not_count_encoded_image_bytes(self):
        image_prefix = "data:image/png;base64,"
        for image_kind in ("image", "image_url", "input_image"):
            with self.subTest(image_kind=image_kind):
                message = {"role": "user", "content": [
                    {"type": "text", "text": "abcd"},
                    {"type": image_kind, "image_url": {"url": image_prefix + "A" * 100000}},
                ]}
                self.assertEqual(compaction.estimate_messages_tokens([message]),
                                 compaction.IMAGE_ESTIMATE_TOKENS + 1)

    def test_summary_request_uses_effective_budget(self):
        """总结请求的输出预算必须抬到有效下限，旧配置的 2048 不能原样下发。"""
        self.app.models.reply = GOOD_SUMMARY
        self._compact(settings=compaction.resolve_settings({"retain_turns": 1,
                                                            "summary_max_tokens": 2048}))
        options = self.app.models.calls[0]["options"]
        self.assertEqual(options["max_tokens"], compaction.MIN_SUMMARY_OUTPUT_TOKENS)

    def test_old_summary_is_fed_back_to_the_model(self):
        """再次整理：交给模型的是「旧摘要 + 新进入区间的历史」，不是只总结原始消息。"""
        rows = self._rows()
        # 旧摘要标记落在第 2 条消息上（属于本次要被整理的区间）。
        rows[2] = {**rows[2], "metadata": _marker("旧的交接总结：目标 A，已完成 B")}
        self._compact(rows=rows)
        sent = self.app.models.calls[0]["messages"]
        joined = "\n".join(str(m.get("content") or "") for m in sent)
        self.assertIn("旧的交接总结：目标 A，已完成 B", joined,
                      "旧摘要必须随区间一起交给模型（否则旧信息会丢）")
        self.assertIn("<compacted-summary>", joined)
        self.assertIn("第3轮", joined, "新进入区间的原始消息也要在")

    def test_marker_write_failure_reports(self):
        self.app.storage.ok = False
        result = self._compact()
        self.assertFalse(result["compacted"])
        self.assertEqual(result["reason"], "marker_write_failed")

    def test_storage_exception_is_swallowed(self):
        self.app.storage.merge_message_metadata = mock.Mock(side_effect=OSError("disk"))
        result = self._compact()
        self.assertFalse(result["compacted"])
        self.assertEqual(result["reason"], "marker_write_failed")

    def test_cancel_event_passed_to_request(self):
        token = mock.Mock(is_set=lambda: False)
        self._compact(cancel_event=token)
        self.assertIs(self.app.models.calls[0]["options"]["cancel_event"], token)

    def test_network_send_count_is_allowlisted_per_attempt(self):
        def measured(*args, **kwargs):
            self.app.models.last_diagnostics = {
                compaction.NETWORK_SEND_COUNT_KEY: 2, "endpoint": "must-not-leak", "proxy_mode": "private",
            }
            return GOOD_SUMMARY

        self.app.models.complete = mock.Mock(side_effect=measured)
        result = self._compact()
        self.assertTrue(result["compacted"], result)
        attempt, = result["attempts"]
        self.assertEqual(attempt[compaction.NETWORK_SEND_COUNT_KEY], 2)
        self.assertNotIn("must-not-leak", json.dumps(result))
        self.assertNotIn("proxy_mode", attempt)

    def test_missing_or_invalid_network_observation_is_unknown_not_zero(self):
        for count in (None, True, -1, "2", 1.5):
            with self.subTest(count=count):
                self.app.models.last_diagnostics = {compaction.NETWORK_SEND_COUNT_KEY: 99}

                def unmeasured(*args, **kwargs):
                    self.app.models.last_diagnostics = {compaction.NETWORK_SEND_COUNT_KEY: count}
                    return GOOD_SUMMARY

                self.app.models.complete = mock.Mock(side_effect=unmeasured)
                result = self._compact()
                self.assertTrue(result["compacted"], result)
                self.assertNotIn(compaction.NETWORK_SEND_COUNT_KEY, result["attempts"][0])
        # A substitute with no diagnostics must not retain a previous real call's count.
        self.app.models.last_diagnostics = {compaction.NETWORK_SEND_COUNT_KEY: 99}
        self.app.models.complete = mock.Mock(return_value=GOOD_SUMMARY)
        self.assertNotIn(compaction.NETWORK_SEND_COUNT_KEY, self._compact()["attempts"][0])

    def test_readonly_stale_diagnostics_are_not_observations(self):
        class ReadOnlyModels:
            last_diagnostics = property(lambda self: {compaction.NETWORK_SEND_COUNT_KEY: 99})
            complete = mock.Mock(return_value=GOOD_SUMMARY)

        self.app.models = ReadOnlyModels()
        self.assertNotIn(compaction.NETWORK_SEND_COUNT_KEY, self._compact()["attempts"][0])

    def test_send_gate_rejection_neither_retries_nor_changes_history(self):
        from naiba import net as net_io
        from naiba.llm.runtime import ModelRuntime

        self.app.models = ModelRuntime()
        rows = self._rows()
        before = copy.deepcopy(rows)
        gate = mock.Mock(return_value=False)
        with mock.patch.object(net_io, "open") as opened:
            result = self._compact(rows=rows, before_request_send=gate,
                                   profile={**self.profile, "request_format": "openai_chat",
                                            "base_url": "http://127.0.0.1:1/v1"})
        opened.assert_not_called()
        gate.assert_called_once_with()
        self.assertFalse(result["compacted"])
        self.assertEqual(result["reason"], "summary_failed:RequestSendRejected")
        attempt, = result["attempts"]
        self.assertEqual(attempt["reason"], "request_send_rejected")
        self.assertEqual(attempt[compaction.NETWORK_SEND_COUNT_KEY], 0)
        self.assertEqual(rows, before)
        self.assertEqual(self.app.storage.calls, [])

    def test_send_gate_rechecks_strategy_recovery_without_executing_hidden_tool(self):
        from naiba import net as net_io
        from naiba.llm.runtime import ModelRuntime
        from tests.test_llm_runtime_retry import FakeResponse

        self.app.models = ModelRuntime()
        gate = mock.Mock(side_effect=[True, False])
        hidden = {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
            {"id": "hidden-call", "type": "function", "function": {
                "name": "write_file", "arguments": '{"path":"must-not-execute.txt"}',
            }},
        ]}, "finish_reason": "tool_calls"}]}
        rows = self._rows()
        before = copy.deepcopy(rows)
        with mock.patch.object(net_io, "open", return_value=FakeResponse(hidden)) as opened:
            result = self._compact(rows=rows, before_request_send=gate,
                                   profile={**self.profile, "request_format": "openai_chat",
                                            "base_url": "http://127.0.0.1:1/v1"})
        self.assertEqual(opened.call_count, 1)
        self.assertEqual(gate.call_count, 2)
        self.assertEqual([a["reason"] for a in result["attempts"]],
                         ["summary_tool_call", "request_send_rejected"])
        self.assertEqual([a[compaction.NETWORK_SEND_COUNT_KEY] for a in result["attempts"]], [1, 0])
        self.assertEqual(result["reason"], "summary_failed:RequestSendRejected")
        self.assertEqual(rows, before)
        self.assertEqual(self.app.storage.calls, [])
        # _FakeApp has no tool executor: any hidden execution would fail this call.

    def test_single_attempt_tool_call_keeps_its_failure_category(self):
        self.app.models.finish_reason = "tool_calls"
        self.app.models.reply = ""
        result = compaction.request_summary(self.app, [], profile=self.profile,
                                           settings=self.settings, attempt_limit=1)
        self.assertEqual(result["reason"], "summary_tool_call")
        self.assertEqual(len(self.app.models.calls), 1)
        self.assertEqual(result["attempts"][0]["reason"], "summary_tool_call")

    def test_summary_tool_shape_recovers_with_changed_instruction_only(self):
        action = json.dumps({"tool": "write_file", "args": {"path": "forbidden.txt"}})
        self.app.models.script = [action, GOOD_SUMMARY]
        result = self._compact()
        self.assertTrue(result["compacted"], result)
        self.assertEqual([a["reason"] for a in result["attempts"]], ["summary_tool_call", "accepted"])
        first, second = self.app.models.calls
        self.assertEqual(first["messages"][:-1], second["messages"][:-1])
        self.assertNotEqual(first["messages"][-1], second["messages"][-1])
        self.assertNotIn(action, str(second["messages"]))
        self.assertFalse(any("tools" in call["options"] for call in (first, second)))

    def test_summary_request_options_are_independent_and_clean(self):
        """输出预算独立于正常回复；观察派发是内部选项，不进入 wire。"""
        self._compact(cancel_event=mock.Mock(is_set=lambda: False))
        options = self.app.models.calls[0]["options"]
        self.assertEqual(
            set(options) - {"cancel_event", compaction.OBSERVE_NETWORK_SENDS_OPTION}, {"stream", "max_tokens"},
            "总结请求 options 不得夹带诊断/窗口字段",
        )
        self.assertIs(options[compaction.OBSERVE_NETWORK_SENDS_OPTION], True)
        self.assertFalse(options["stream"])
        self.assertEqual(options["max_tokens"], self.settings["summary_max_tokens"])


class CompactionRecoveryTests(unittest.TestCase):
    """有界恢复：只有「明确超窗口 + 区间真的变小」才允许重试；其余失败一次终止。"""

    OVERFLOW = RuntimeError(
        "This model's maximum context length is 4096 tokens. "
        "However, your messages resulted in 5200 tokens."
    )

    def setUp(self):
        self.settings = compaction.resolve_settings({"retain_turns": 1})
        self.profile = {"kind": "online", "model": "probe-default",
                        "model_key": "online:probe-te", "context_window": 128000}

    def _rows(self, turns=6):
        filler = "这是一段较长的历史正文，用来模拟真实长会话里的大段工具输出与讨论。" * 20
        rows = []
        for turn in range(turns):
            rows.append(_row("user", f"第{turn}轮：{filler}", row_id=f"u{turn}"))
            rows.append(_row("assistant", f"第{turn}轮回复：{filler}", row_id=f"a{turn}"))
        return rows

    def _compact(self, app, **overrides):
        kwargs = dict(
            conversation_id="c1", rows=self._rows(), settings=self.settings,
            profile=self.profile, model_key="online:probe-te", model_name="probe-default",
            limit=8000, used=7000,
        )
        kwargs.update(overrides)
        return compaction.compact_conversation(app, **kwargs)

    def test_shrink_boundary_cuts_before_a_user_row(self):
        rows = self._rows()
        new_end = compaction.shrink_boundary(rows, 9)
        self.assertEqual(rows[new_end + 1]["role"], "user", "切点后必须从一轮提问开始，不能劈开轮次")
        self.assertGreater(compaction.MIN_REGION_MESSAGES, 0)
        self.assertLess(new_end, 9, "区间必须真的变小")

    def test_shrink_boundary_returns_negative_when_unsplittable(self):
        rows = self._rows(turns=1)
        self.assertEqual(compaction.shrink_boundary(rows, 1), -1)

    def test_overflow_retries_with_shrunk_region_then_succeeds(self):
        app = _FakeApp(script=[self.OVERFLOW, GOOD_SUMMARY])
        rows = self._rows()
        result = self._compact(app, rows=rows)
        self.assertTrue(result["compacted"], result)
        self.assertEqual(len(app.models.calls), 2, "溢出后允许一次「区间收窄」的恢复")
        first_inputs = compaction.estimate_messages_tokens(app.models.calls[0]["messages"])
        second_inputs = compaction.estimate_messages_tokens(app.models.calls[1]["messages"])
        self.assertLess(second_inputs, first_inputs, "重试前输入必须实际变小")
        # 标记落在收窄后区间的最后一条上；被收窄掉的部分留在重放区，原文不丢。
        self.assertEqual(app.storage.calls[0][1], "a1")
        self.assertLess(result["region_messages"], 10)
        self.assertEqual([item["reason"] for item in result["attempts"]],
                         ["context_overflow", "accepted"])

    def test_overflow_recovery_is_bounded(self):
        app = _FakeApp(script=[self.OVERFLOW, self.OVERFLOW, self.OVERFLOW])
        result = self._compact(app)
        self.assertFalse(result["compacted"])
        self.assertEqual(result["reason"], "summary_failed:RuntimeError")
        self.assertEqual(len(app.models.calls), compaction.MAX_SUMMARY_ATTEMPTS)
        self.assertEqual(len(result["attempts"]), compaction.MAX_SUMMARY_ATTEMPTS)
        self.assertEqual(app.storage.calls, [], "失败不得留下任何标记")
        inputs = [item["input_tokens"] for item in result["attempts"]]
        self.assertEqual(inputs, sorted(inputs, reverse=True), "每次尝试的输入必须递减")

    def test_overflow_replaces_or_follows_existing_marker(self):
        app = _FakeApp(script=[self.OVERFLOW, GOOD_SUMMARY])
        rows = self._rows()
        rows[7]["metadata"] = _marker("旧交接里的详细背景。" * 180)
        result = self._compact(app, rows=rows)
        self.assertTrue(result["compacted"], result)
        self.assertEqual(len(app.models.calls), 2)
        _, marker_id, patch = app.storage.calls[0]
        marker_index = next(index for index, row in enumerate(rows) if row["id"] == marker_id)
        self.assertGreaterEqual(marker_index, 7, "不能在旧标记之前写入会被旧标记覆盖的新摘要")
        rows[marker_index]["metadata"].update(patch)
        replay = build_model_history(rows)
        self.assertIn(GOOD_SUMMARY.strip(), replay[0]["content"])
        self.assertNotIn("旧交接里的详细背景", replay[0]["content"])
        self.assertLess(result["attempts"][1]["input_tokens"], result["attempts"][0]["input_tokens"])

    def test_overflow_at_latest_marker_has_no_safe_shrink(self):
        app = _FakeApp(script=[self.OVERFLOW, GOOD_SUMMARY])
        rows = self._rows()
        rows[9]["metadata"] = _marker("旧交接里的详细背景。" * 180)
        before = copy.deepcopy(rows)
        result = self._compact(app, rows=rows)
        self.assertFalse(result["compacted"])
        self.assertEqual(len(app.models.calls), 1)
        self.assertEqual(app.storage.calls, [])
        self.assertEqual(rows, before)

    def test_overflow_does_not_move_marker_before_session_boundary(self):
        app = _FakeApp(script=[self.OVERFLOW, GOOD_SUMMARY])
        rows = self._rows()
        rows[5]["metadata"] = {MetadataKeys.SESSION_START: {"at": 1}}
        result = self._compact(app, rows=rows)
        self.assertTrue(result["compacted"], result)
        _, marker_id, patch = app.storage.calls[0]
        marker_index = next(index for index, row in enumerate(rows) if row["id"] == marker_id)
        self.assertGreater(marker_index, 5)
        rows[marker_index]["metadata"].update(patch)
        self.assertIn(GOOD_SUMMARY.strip(), build_model_history(rows)[0]["content"])

    def test_overflow_without_splittable_region_does_not_retry(self):
        app = _FakeApp(raises=self.OVERFLOW)
        result = self._compact(app, rows=self._rows(turns=2), force=True)
        self.assertFalse(result["compacted"])
        self.assertEqual(len(app.models.calls), 1, "区间没法再收窄时不得重发同一输入")
        self.assertEqual(app.storage.calls, [])

    def test_non_overflow_runtime_error_never_retries(self):
        app = _FakeApp(raises=RuntimeError("HTTP 502 Bad Gateway"))
        result = self._compact(app)
        self.assertFalse(result["compacted"])
        self.assertEqual(result["reason"], "summary_failed:RuntimeError")
        self.assertEqual(len(app.models.calls), 1, "非溢出失败不重试：同输入重发是盲目烧钱")
        self.assertEqual(app.storage.calls, [])
        self.assertEqual(result["attempts"][0]["reason"], "RuntimeError")

    def test_attempts_carry_input_and_output_scale(self):
        app = _FakeApp(script=[self.OVERFLOW, GOOD_SUMMARY])
        result = self._compact(app)
        for item in result["attempts"]:
            self.assertIn("input_tokens", item)
            self.assertIn("request_output_tokens", item)
            self.assertIn("region_messages", item)
            self.assertGreater(item["input_tokens"], 0)

    def test_cancelled_before_request_raises(self):
        app = _FakeApp(reply=GOOD_SUMMARY)
        cancel = mock.Mock(is_set=lambda: True)
        with self.assertRaises(TaskCancelled):
            self._compact(app, cancel_event=cancel)
        self.assertEqual(app.models.calls, [], "已取消时连总结请求都不该发")
        self.assertEqual(app.storage.calls, [])

    def test_cancelled_mid_request_raises(self):
        app = _FakeApp(raises=RuntimeError("任务已取消"))
        cancel = mock.Mock(is_set=lambda: True)
        with self.assertRaises(TaskCancelled):
            self._compact(app, cancel_event=cancel)
        self.assertEqual(app.storage.calls, [])

    def test_plain_failure_without_cancel_stays_fail_open(self):
        """运行时失败（非取消）：不抛断本轮对话，只按失败收场、不动对话。"""
        app = _FakeApp(raises=RuntimeError("HTTP 502"))
        cancel = mock.Mock(is_set=lambda: False)
        result = self._compact(app, cancel_event=cancel)
        self.assertFalse(result["compacted"])
        self.assertEqual(app.storage.calls, [])


class CompactionFailureHistoryTests(unittest.TestCase):
    """失败不改前缀：任何失败路径之后，重放出的模型历史必须与整理前逐字节一致。"""

    def _rows(self):
        filler = "较长的历史正文。" * 40
        rows = []
        for turn in range(4):
            rows.append(_row("user", f"第{turn}轮：{filler}", row_id=f"u{turn}"))
            rows.append(_row("assistant", f"第{turn}轮回复：{filler}", row_id=f"a{turn}"))
        return rows

    def test_failed_compaction_keeps_history_bytes_identical(self):
        from naiba.core.history import build_model_history as build

        rows = self._rows()
        before = build_model_history(rows)
        settings = compaction.resolve_settings({"retain_turns": 1})
        app = _FakeApp(raises=RuntimeError("HTTP 502"))
        result = compaction.compact_conversation(
            app, conversation_id="c1", rows=rows, settings=settings,
            profile={"kind": "online", "model": "probe"}, model_key="online:p",
            model_name="probe", limit=8000, used=7000,
        )
        self.assertFalse(result["compacted"])
        self.assertEqual(app.storage.calls, [])
        self.assertEqual(
            [(m["role"], str(m.get("content"))) for m in build(rows)],
            [(m["role"], str(m.get("content"))) for m in before],
            "整理失败后原历史必须原样重放（请求前缀不得变化）",
        )


class CompactionReplayTests(unittest.TestCase):
    def test_metadata_key_registered(self):
        self.assertEqual(MetadataKeys.COMPACTION, "compaction")
        self.assertIn("compaction", MESSAGE_METADATA_KEYS, "新增 metadata 键必须登记契约表")
        from naiba.core.contracts import MetadataKeys as Reexported

        self.assertEqual(Reexported.COMPACTION, "compaction", "契约 re-export 不能漏")

    def test_history_starts_with_digest_message(self):
        history = build_model_history([
            _row("user", "旧问题一", row_id="a"),
            _row("assistant", "旧回答一", row_id="b"),
            _row("assistant", "旧回答二（带标记）", _marker("用户想做的三件事……"), row_id="c"),
            _row("user", "新问题", row_id="d"),
        ])
        self.assertEqual(history[0]["role"], "user")
        self.assertIn(COMPACTION_REPLAY_PREAMBLE, history[0]["content"])
        self.assertIn("<compacted-summary>", history[0]["content"])
        self.assertIn("用户想做的三件事", history[0]["content"])
        self.assertEqual([m["content"] for m in history[1:]], ["新问题"])
        self.assertEqual(len(history), 2, "标记之前的消息全部被摘要替换")

    def test_last_marker_wins(self):
        history = build_model_history([
            _row("user", "第一段", row_id="a"),
            _row("assistant", "第一答", _marker("摘要一"), row_id="b"),
            _row("user", "第二段", row_id="c"),
            _row("assistant", "第二答", _marker("摘要二"), row_id="d"),
            _row("user", "第三段", row_id="e"),
        ])
        self.assertIn("摘要二", history[0]["content"])
        self.assertNotIn("摘要一", history[0]["content"])
        self.assertEqual(history[-1]["content"], "第三段")

    def test_empty_summary_marker_is_ignored(self):
        history = build_model_history([
            _row("user", "问题", row_id="a"),
            _row("assistant", "回答", {MetadataKeys.COMPACTION: {"summary": "   "}}, row_id="b"),
        ])
        self.assertEqual([m["content"] for m in history], ["问题", "回答"],
                         "空摘要不得把历史清空")

    def test_no_marker_means_byte_identical_history(self):
        """没有整理标记时，重放结果必须与「功能不存在」时完全一致（缓存零影响）。"""
        rows = [
            _row("user", "问题一", row_id="a"),
            _row("assistant", "回答一", row_id="b"),
            _row("user", "问题二", row_id="c"),
        ]
        history = build_model_history(rows)
        self.assertEqual(
            [(m["role"], m["content"]) for m in history],
            [("user", "问题一"), ("assistant", "回答一"), ("user", "问题二")],
        )
        for message in history:
            self.assertNotIn(COMPACTION_REPLAY_PREAMBLE, str(message.get("content")))

    def test_replay_message_is_stable(self):
        first = compaction_replay_message("摘要正文")
        second = compaction_replay_message("摘要正文")
        self.assertEqual(first, second, "摘要消息必须逐字节稳定（前缀缓存）")

    def test_compaction_and_session_start_coexist(self):
        # 同一行同时带两种标记时，分割线优先：它是用户的显式重置意图（这条及以前全部
        # 出上下文），被划出的内容不能以摘要形态绕回上下文。这一行恰好成为整理区间
        # 终点时，重放从分割线之后重算，旧摘要不出现。
        history = build_model_history([
            _row("user", "老问题", row_id="a"),
            _row("assistant", "老回答", {**_marker("摘要"), MetadataKeys.SESSION_START: {"at": 1}},
                 row_id="b"),
            _row("user", "新问题", row_id="c"),
        ])
        self.assertNotIn("<compacted-summary>", "".join(
            item.get("content") or "" for item in history
        ), "分割线必须压过同一行的整理标记——被划出的历史不得借摘要回归")
        self.assertEqual(history[-1]["content"], "新问题")


class CompactionStorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.storage = ChatStorage(Path(self.tmp.name) / "test.db")
        self.conversation = self.storage.create_conversation("测试会话")

    def test_marker_write_and_clear_keeps_other_metadata(self):
        message = self.storage.add_message(
            self.conversation["id"], "user", "问题",
            {MetadataKeys.ATTACHMENTS: [{"path": "C:/x/a.png"}]},
        )
        ok = self.storage.merge_message_metadata(
            self.conversation["id"], message["id"],
            {MetadataKeys.COMPACTION: {"at": 1, "summary": "摘要"}},
        )
        self.assertTrue(ok)
        detail = self.storage.get_conversation(self.conversation["id"])
        stored = (detail["messages"][0].get("metadata") or {})
        self.assertEqual(stored[MetadataKeys.COMPACTION]["summary"], "摘要")
        self.assertTrue(stored[MetadataKeys.ATTACHMENTS], "其他写入方的键必须保留")

        self.assertTrue(self.storage.clear_compaction_marker(message["id"]))
        detail = self.storage.get_conversation(self.conversation["id"])
        stored = (detail["messages"][0].get("metadata") or {})
        self.assertNotIn(MetadataKeys.COMPACTION, stored)
        self.assertTrue(stored[MetadataKeys.ATTACHMENTS], "撤销整理不得动其他 metadata")

    def test_clear_missing_marker_returns_false(self):
        message = self.storage.add_message(self.conversation["id"], "user", "问题")
        self.assertFalse(self.storage.clear_compaction_marker(message["id"]))
        self.assertFalse(self.storage.clear_compaction_marker("no-such-message"))


class CompactionConfigWiringTests(unittest.TestCase):
    def test_defaults_and_nested_merge(self):
        from naiba.config import ConfigStore, default_config
        from naiba.paths import PathContext

        self.assertIn("auto_compaction", default_config())
        self.assertEqual(default_config()["auto_compaction"]["mode"], "auto")
        self.assertEqual(default_config()["auto_compaction"]["threshold_percent"], 70)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "config.json"
        # 用户只写了 mode：其余键必须由嵌套默认值补齐，否则前端回显成 undefined。
        path.write_text(json.dumps({"auto_compaction": {"mode": "off"}}), encoding="utf-8")
        config = ConfigStore(path, paths=PathContext.local(Path(tmp.name), path))
        self.assertEqual(config.data["auto_compaction"]["mode"], "off")
        self.assertEqual(config.data["auto_compaction"]["threshold_percent"], 70)

    def test_update_settings_validates(self):
        from naiba.config import ConfigStore
        from naiba.paths import PathContext

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "config.json"
        config = ConfigStore(path, paths=PathContext.local(Path(tmp.name), path))
        config.update_settings({"auto_compaction": {"mode": "remind", "threshold_percent": 60}})
        self.assertEqual(config.data["auto_compaction"]["mode"], "remind")
        self.assertEqual(config.data["auto_compaction"]["threshold_percent"], 60)
        # 旧键名（本地抽取时代的配置）必须被容忍，不能报「不支持的字段」。
        config.update_settings({"auto_compaction": {"mode": "auto", "retain_messages": 8}})
        with self.assertRaises(ValueError):
            config.update_settings({"auto_compaction": {"mode": "sometimes"}})
        with self.assertRaises(ValueError):
            config.update_settings({"auto_compaction": {"mode": "auto", "nope": 1}})

    def test_http_routes_wired(self):
        http = (ROOT / "naiba/http.py").read_text(encoding="utf-8")
        self.assertIn('path.endswith("/compact")', http)
        self.assertIn('path.startswith("/api/compaction/")', http)
        self.assertIn("clear_compaction_marker", http)
        # 手动整理必须用该会话自己的模型（不引入摘要模型）。
        compact_section = http.split('path.endswith("/compact")', 1)[1].split("/session_start", 1)[0]
        self.assertIn("resolve_profile_with_override", compact_section)
        # 工具开关按「本次实际可用工具名集合」收窄：用会话固化的 enabled_tool_ids 走
        # 运行路径同一个 resolver，不手拼全局 agent_tools（否则 PDF/视频指引两种口径）。
        self.assertIn("resolve_allowed_tools", compact_section)
        self.assertIn('conversation.get("enabled_tool_ids")', compact_section)

    def test_frontend_wired(self):
        html = (ROOT / "public/index.html").read_text(encoding="utf-8")
        settings_js = (ROOT / "public/js/09-settings.js").read_text(encoding="utf-8")
        messages_js = (ROOT / "public/js/04-messages.js").read_text(encoding="utf-8")
        bind_js = (ROOT / "public/js/15-bind-events.js").read_text(encoding="utf-8")
        chat_js = (ROOT / "public/js/12-chat-input.js").read_text(encoding="utf-8")
        stream_js = (ROOT / "public/js/11-run-stream.js").read_text(encoding="utf-8")
        css = (ROOT / "public/styles.css").read_text(encoding="utf-8")
        self.assertIn('id="autoCompactionMode"', html)
        self.assertIn("自动整理", html)
        self.assertIn("完整轮次", html)
        self.assertIn("retain_turns", settings_js)
        self.assertIn("compactionAfter", messages_js)
        self.assertIn("data-cancel-compaction", messages_js)
        self.assertIn("cancelCompaction", bind_js)
        self.assertIn("handleCompactionEvent", chat_js)
        self.assertIn("compaction: handleCompactionEvent", chat_js)
        self.assertIn("action === 'started'", chat_js)
        self.assertIn("action === 'compacted' || action === 'failed'", chat_js)
        self.assertIn("contextUsageRing", chat_js)
        self.assertIn("compaction-running", chat_js)
        self.assertIn("clearCompactionIndicator()", stream_js)
        self.assertIn("#contextUsageRing.compaction-running", css)


class CompactionHookTests(unittest.TestCase):
    """run/chat 的轮首钩子：条件不满足时零动作；触发时用同一 profile 发一次总结。"""

    def setUp(self):
        from naiba.run.chat import ConversationRunMixin

        self.mixin = ConversationRunMixin()
        self.mixin.app = mock.Mock()
        self.mixin.app.config.data = {"auto_compaction": {"mode": "off"}}
        self.mixin.app.tool_registry.schemas.return_value = []
        filler = "较长的历史正文，用来让区间够大。" * 90
        self.rows = [_row("user" if i % 2 == 0 else "assistant", f"第{i}条：{filler}",
                          row_id=f"m{i}") for i in range(12)]
        # 钩子估算的是组装后的模型视图（history），不是消息行：这里给一份同样大的，
        # 否则「未达阈值」与「达阈值」两组用例分不开。
        self.history = [
            {"role": "user" if i % 2 == 0 else "assistant", "content": f"第{i}条：{filler}"}
            for i in range(12)
        ]

    def _call(self, **overrides):
        kwargs = dict(
            run={"conversation_messages": self.rows},
            snapshot={"allowed_tools": []},
            conversation_id="c1",
            conv_kind="main",
            frozen_conversation={},
            history=self.history,
            profile={"context_window": 8000, "kind": "online"},
            effective="新问题",
            model_key="online:probe-te",
            model_name="probe-default",
            event=mock.Mock(),
            cancel_event=mock.Mock(is_set=lambda: False),
        )
        kwargs.update(overrides)
        self.last_event = kwargs["event"]
        return self.mixin._maybe_compact_context(**kwargs)

    def test_off_mode_does_nothing(self):
        result = self._call()
        self.assertEqual(result, {})
        self.mixin.app.models.complete.assert_not_called()
        self.mixin.app.storage.merge_message_metadata.assert_not_called()

    def test_aux_conversation_does_nothing(self):
        self.mixin.app.config.data = {"auto_compaction": {"mode": "auto"}}
        result = self._call(conv_kind="aux")
        self.assertEqual(result, {})
        self.mixin.app.models.complete.assert_not_called()

    def test_remind_mode_only_hints(self):
        self.mixin.app.config.data = {"auto_compaction": {"mode": "remind", "threshold_percent": 30}}
        result = self._call()
        self.assertTrue(result.get("hint"))
        self.mixin.app.models.complete.assert_not_called()
        self.mixin.app.storage.merge_message_metadata.assert_not_called()

    def test_turn_start_uses_real_usage_when_estimate_lags(self):
        # 估算不含系统提示/工具 schema，真实占用先越线时估算追不上——上一轮最后一次
        # 请求的落库 input_tokens 必须参与判定（与前端圆环同一份数据）。
        self.mixin.app.config.data = {"auto_compaction": {"mode": "remind", "threshold_percent": 70}}
        short = [{"role": "user", "content": "短短一句话"}]
        # 无落库 usage（估算口径）→ 远低于触发线，不触发。
        self.assertEqual(self._call(history=short), {})
        # 落库 usage 显示上一轮真实输入 6000（窗口 8000）→ 触发，used 用真实值。
        rows = [*self.rows, _row(
            "assistant", "上一轮回复",
            {MetadataKeys.USAGE: {"input_tokens": 6000}}, row_id="m-last",
        )]
        result = self._call(history=short, run={"conversation_messages": rows})
        self.assertTrue(result.get("hint"))
        self.assertGreaterEqual(result["used"], 6000)

    def test_turn_start_ignores_usage_older_than_marker(self):
        # 整理标记之后的 usage 才可信：标记前的 usage 是整理前口径（偏大），信了它
        # 会在整理后的下一轮立刻再触发一次整理。
        self.mixin.app.config.data = {"auto_compaction": {"mode": "remind", "threshold_percent": 70}}
        short = [{"role": "user", "content": "短短一句话"}]
        rows = [
            _row("assistant", "整理前的最后回复",
                 {MetadataKeys.USAGE: {"input_tokens": 6000}}, row_id="m-old"),
            _row("assistant", "带整理标记", _marker("摘要"), row_id="m-mark"),
            _row("user", "新问题", row_id="m-new"),
        ]
        self.assertEqual(self._call(history=short, run={"conversation_messages": rows}), {})

    def test_below_threshold_does_nothing(self):
        self.mixin.app.config.data = {"auto_compaction": {"mode": "auto", "threshold_percent": 95}}
        # 短历史：远没到窗口（limit=8000，95% = 7600）。
        short = [{"role": "user", "content": "短短一句话"}]
        result = self._call(history=short)
        self.assertEqual(result, {})
        self.mixin.app.models.complete.assert_not_called()
        # 硬门槛：未触发整理时零请求差异——不发事件、不碰存储。
        self.last_event.assert_not_called()
        self.mixin.app.storage.merge_message_metadata.assert_not_called()

    def test_in_loop_check_accepts_production_keyword_arguments(self):
        from naiba.run.chat import ConversationRunMixin

        mixin = ConversationRunMixin()
        mixin.app = mock.Mock()
        mixin.app.config.data = {"auto_compaction": {"mode": "auto", "threshold_percent": 95}}
        result = mixin._compact_agent_context(
            run={"conversation_messages": []}, snapshot={"allowed_tools": []},
            conversation_id="c1", conv_kind="main", frozen_conversation={},
            messages=[{"role": "system", "content": "test"}, {"role": "user", "content": "short"}],
            trace_start=1, profile={"context_window": 128000, "kind": "online"},
            model_key="online:probe", model_name="probe", pdf_tools=False, video_tools=False,
            limit=128000, budget=100000, used=1000, event=mock.Mock(),
            cancel_event=mock.Mock(is_set=lambda: False),
        )
        self.assertEqual(result, {})
        mixin.app.models.complete.assert_not_called()

    def test_agent_compaction_uses_latest_reported_input_without_accumulating(self):
        self.mixin.app.config.data = {"auto_compaction": {"mode": "auto", "threshold_percent": 70}}
        self.mixin._maybe_compact_context = mock.Mock(return_value={})
        run = {}
        result = self.mixin._compact_agent_context(
            run=run, snapshot={"allowed_tools": []}, conversation_id="c1", conv_kind="main",
            frozen_conversation={}, messages=[{"role": "system"}, {"role": "user", "content": "x"}],
            trace_start=1, profile={"context_window": 8000, "kind": "online"},
            model_key="online:probe", model_name="probe", pdf_tools=False, video_tools=False,
            limit=8000, budget=7000, used=1200, latest_input_tokens=6000,
            event=mock.Mock(), cancel_event=mock.Mock(is_set=lambda: False),
        )
        self.assertEqual(result, {})
        self.mixin._maybe_compact_context.assert_called_once()
        override = self.mixin._maybe_compact_context.call_args.kwargs["usage_override"]
        self.assertEqual(override["used"], 6000)
        self.assertEqual(override["limit"], 8000)
        self.assertEqual(override["budget"], 7000)
        self.assertFalse(run.get("_compaction_attempted"), "只有核心入口实际发起摘要请求时才标记尝试")

    def test_compaction_failure_event_includes_internal_reason(self):
        self.mixin.app.config.data = {"auto_compaction": {"mode": "auto", "threshold_percent": 30}}
        self.mixin.app.models.complete.return_value = GOOD_SUMMARY
        self.mixin.app.storage.merge_message_metadata.return_value = False
        event = mock.Mock()
        result = self.mixin._compact_agent_context(
            run={"conversation_messages": self.rows}, snapshot={"allowed_tools": []},
            conversation_id="c1", conv_kind="main", frozen_conversation={},
            messages=[{"role": "system"}, *self.history], trace_start=1,
            profile={"context_window": 8000, "kind": "online"},
            model_key="online:probe-te", model_name="probe-default", pdf_tools=True,
            video_tools=True, limit=8000, budget=7000, used=6000,
            event=event, cancel_event=mock.Mock(is_set=lambda: False),
        )
        self.assertEqual(result, {})
        payload = next(call.args[0] for call in event.call_args_list
                       if call.args[0].get("action") == "failed")
        self.assertEqual(payload["reason"], "marker_write_failed")
        self.assertIn("已保留原上下文", payload["message"])
        # 尝试诊断是旁路数据：只进事件流，绝不进会话消息或后续请求。
        self.assertIsInstance(payload.get("attempts"), list)
        for message in self.mixin.app.models.complete.call_args[0][1]:
            self.assertNotIn("attempts", message)
            self.assertNotIn("region_tokens", message)

    def test_auto_mode_uses_same_profile_and_reports_rebuild(self):
        self.mixin.app.config.data = {"auto_compaction": {"mode": "auto", "threshold_percent": 30}}
        self.mixin.app.storage.merge_message_metadata.return_value = True
        self.mixin.app.models.complete.return_value = GOOD_SUMMARY
        profile = {"context_window": 8000, "kind": "online", "model": "probe-default"}
        result = self._call(profile=profile)
        self.assertTrue(result.get("rebuilt"), result)
        # 关键：用本轮同一个 profile 对象发请求，不换模型。
        call = self.mixin.app.models.complete.call_args
        self.assertEqual({key: call[0][0].get(key) for key in profile}, profile, "不修改原档案或切换模型")
        self.assertNotIn("tools", call[0][2], "总结请求不得挂工具")
        self.mixin.app.storage.merge_message_metadata.assert_called_once()


if __name__ == "__main__":
    unittest.main()
