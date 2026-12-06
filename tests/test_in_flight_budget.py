"""请求前 in-flight 上下文保护：余量判据、安全区间放宽与 wire 稳定性。

这里的模型与工具全是确定性的本地替身：不联网、不读用户数据。
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from naiba import net as net_io
from naiba.app import NaibaChatApp
from naiba.config import ConfigStore
from naiba.core import compaction
from naiba.core.trace_view import complete_tool_boundaries, is_summary_message
from naiba.paths import PathContext
from tests.test_compaction import GOOD_SUMMARY
from tests.test_llm_runtime_retry import FakeResponse

ENDPOINT = "http://127.0.0.1:1/v1/chat/completions"
PROVIDER_KEY = "online:in-flight"
MODEL = "gpt-5-in-flight-fixture"


def tool_call(name, arguments, call_id):
    return {"id": call_id, "type": "function",
            "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)}}


def reply(content, finish="stop", *, call=None, usage=None):
    message = {"role": "assistant", "content": content}
    if call is not None:
        message["tool_calls"] = [call]
    choice = {"index": 0, "message": message}
    if finish is not None:
        choice["finish_reason"] = finish
    return FakeResponse({"choices": [choice], **({"usage": usage} if usage else {})})


def document(number, size):
    return f"[part:{number:03}]\n" + "独立的合成资料，用于校验请求前预算保护。" * size


class ScriptedTransport:
    """只回放确定的脚本；摘要请求单独记账，便于比对 wire 载荷。"""

    def __init__(self, *, parts, size):
        self.parts = parts
        self.size = size
        self.chat = []
        self.summary = []

    def open(self, request, *, timeout):
        if request.full_url != ENDPOINT:
            raise AssertionError(f"Unexpected model request: {request.full_url}")
        body = json.loads(request.data)
        if any(str(m.get("content") or "").startswith(compaction.SUMMARIZE_INSTRUCTION)
               for m in body["messages"]):
            self.summary.append(body)
            return reply(GOOD_SUMMARY, usage={"prompt_tokens": 2500, "completion_tokens": 300,
                                              "total_tokens": 2800})
        self.chat.append(body)
        step = len(self.chat)
        # 每一步读一份资料，最后回一句正文。usage 按真实口径回：prompt_tokens 就是这一次
        # 请求的完整输入（含系统提示与工具 schema），循环里的「最近一次真实输入」才有
        # 校准意义；故意不带任何缓存字段（缓存命中率因此无法实测）。
        prompt_tokens = compaction.estimate_messages_tokens(body["messages"]) + 200
        usage = {"prompt_tokens": prompt_tokens, "completion_tokens": 10,
                 "total_tokens": prompt_tokens + 10}
        if step <= self.parts:
            return reply(None, "tool_calls",
                         call=tool_call("read_file", {"path": f"part-{step:03}.txt"}, f"call-{step}"),
                         usage=usage)
        return reply("资料整理完成。", usage=usage)


class InFlightBudgetTests(unittest.TestCase):
    def transport(self, *, parts=4, size=400, window=16000, mode="off", threshold=30):
        tmp = self.enterContext(tempfile.TemporaryDirectory(prefix="naiba-in-flight-"))
        root = Path(tmp).resolve()
        workspace = root / "workspace"
        workspace.mkdir()
        for number in range(1, parts + 1):
            (workspace / f"part-{number:03}.txt").write_text(document(number, size), encoding="utf-8")
        paths = PathContext.local(root, root / "config.json")
        config = ConfigStore(paths.config_path, paths=paths)
        config.data.update({"workspace_dir": str(workspace), "mcp_servers": [],
                            "auto_compaction": {"mode": mode, "threshold_percent": threshold},
                            "providers": [{"id": "in-flight", "kind": "online", "name": "In-flight fixture",
                                           "base_url": ENDPOINT.rsplit("/", 2)[0], "api_key": "",
                                           "request_format": "openai_chat", "model": MODEL,
                                           "context_window": window, "max_output_tokens": 2048}]})
        config.save()
        fake = ScriptedTransport(parts=parts, size=size)
        self.enterContext(patch.dict(os.environ, {"NAIBA_ERROR_DUMP_DIR": tmp}))
        self.enterContext(patch.object(net_io, "open", side_effect=fake.open))
        app = NaibaChatApp(paths=paths)
        self.addCleanup(app.stop)
        cid = app.storage.create_conversation("隔离 in-flight 任务", model_key=PROVIDER_KEY, model_name=MODEL,
            permission_mode="full", workspace_dir=str(workspace), reasoning_effort="high")["id"]
        app.storage.set_enabled_tool_ids(cid, ["read_file"])
        app.storage.set_conversation_chat_supports_images(cid, False)
        app.storage.update_conversation_settings(cid, stream_enabled=False)
        run_id = app.runs.submit_chat({"conversation_id": cid, "message": "按顺序读资料后回一句结论。"})["id"]
        with app.runs._lock:
            thread = app.runs._threads.get(run_id)
        if thread is not None:
            thread.join(timeout=90)
            self.assertFalse(thread.is_alive(), "Chat worker did not finish")
        rows = app.storage.get_conversation(cid)["messages"]
        events = app.runs._all_run_events(run_id)
        assistant, = [row for row in rows if row["role"] == "assistant"]
        return {"app": app, "fake": fake, "rows": rows, "events": events, "assistant": assistant,
                "status": app.runs.get(run_id)["status"], "workspace": str(workspace)}

    @staticmethod
    def normalized(bodies, workspace):
        """把临时目录与随机工具调用 id 换成占位符，其余必须逐项可比。

        工具调用 id 带 uuid4 后缀（跨轮唯一，避免供应商报重复 call_id），两次运行
        本来就不会相同——比对口径是内容、顺序与次数。
        """
        def scrub(value):
            if isinstance(value, str):
                value = value.replace(workspace, "<WS>")
                return re.sub(r"call_\d+_\d+_[0-9a-f]{8}", "call-<id>", value)
            if isinstance(value, list):
                return [scrub(item) for item in value]
            if isinstance(value, dict):
                return {key: scrub(item) for key, item in value.items()}
            return value
        return scrub(bodies)

    @staticmethod
    def splice_of(before, after):
        """``after`` 是否是「保留前缀 + 摘要 + before 的尾部 + 追加消息」。

        相邻两次请求之间本来就会追加新的工具调用/结果，所以这里查的是
        「摘要之后紧跟 before 的某个后缀」，而不是整串相等。
        """
        summary_at = next((index for index, row in enumerate(after) if is_summary_message(row)), None)
        if summary_at is None:
            return False
        if after[:summary_at] != before[:summary_at]:
            return False
        tail = after[summary_at + 1:]
        # start 要小于 len(before)：至少保留一条原有消息（最近一组工具结果不能一起被摘要掉）。
        for start in range(summary_at + 1, len(before)):
            kept = before[start:]
            if len(tail) >= len(kept) and tail[:len(kept)] == kept:
                return True
        return False

    # ---- 纯函数：余量与投影 ------------------------------------------------

    def test_margin_follows_window_size(self):
        self.assertEqual(compaction.IN_FLIGHT_SAFETY_MARGIN_TOKENS, 4096)
        self.assertEqual(compaction.in_flight_margin(256000), 4096)
        self.assertEqual(compaction.in_flight_margin(32768), 1024)
        self.assertEqual(compaction.in_flight_margin(8192), 512, "小窗口不能留 4k 余量")
        self.assertEqual(compaction.in_flight_margin(0), 4096, "窗口未知时仍按固定余量保守估计")

    def test_projection_calibrates_with_the_latest_input_only(self):
        # 最近一次请求真值 90000、当时估算 80000；之后又长了 20000 → 用的是 110000，
        # 不是把多次请求的 token 累加。
        projection = compaction.in_flight_usage(estimate=100000, last_input=90000,
                                                estimate_at_last_input=80000, limit=256000, budget=400000)
        self.assertTrue(projection["calibrated"])
        self.assertEqual(projection["growth"], 20000)
        self.assertEqual(projection["used"], 110000)
        self.assertEqual(projection["projected"], 110000 + 4096)
        self.assertFalse(projection["over_budget"])
        self.assertFalse(projection["near_budget"])

    def test_projection_falls_back_to_the_estimate_without_usage(self):
        projection = compaction.in_flight_usage(estimate=5000, last_input=0,
                                                estimate_at_last_input=0, limit=0, budget=0)
        self.assertFalse(projection["calibrated"])
        self.assertEqual(projection["used"], 5000)
        self.assertEqual(projection["growth"], 0)
        self.assertFalse(projection["over_budget"], "没有窗口信息时不能判成越界")

    def test_margin_only_moves_the_projection_not_the_reported_usage(self):
        projection = compaction.in_flight_usage(estimate=1000, last_input=1000,
                                                estimate_at_last_input=1000, limit=32000, budget=1200)
        self.assertEqual(projection["used"], 1000)
        self.assertEqual(projection["margin"], 1000)
        self.assertEqual(projection["projected"], 2000)
        self.assertTrue(projection["near_budget"])
        self.assertFalse(projection["over_budget"], "余量只提前触发，不改写已用量")

    def test_uncompacted_step_does_not_calibrate_twice(self):
        """未整理时不能把校准后的值再喂回投影：同一校准基准每步只算一次。

        否则 ``used`` 会变成 ``estimate + 2*(last_input - baseline)``，把「真实输入比估算
        偏大」的这份偏差叠加两遍——越界判得比实际更早、诊断里的 used/projected 也虚高。
        """
        calls = []
        real = compaction.in_flight_usage

        def spy(**kwargs):
            calls.append(kwargs)
            return real(**kwargs)

        with patch.object(compaction, "in_flight_usage", side_effect=spy):
            observed = self.transport(parts=3, size=40, window=80000, mode="off")
        self.assertGreaterEqual(len(calls), 3)
        pairs = [(call["last_input"], call["estimate_at_last_input"]) for call in calls]
        self.assertEqual(len(pairs), len(set(pairs)),
                         "同一校准基准下重复投影 = 把 (真实输入 - 估算) 的偏差叠加两遍")
        self.assertFalse([e for e in observed["events"] if e["type"] == "context_full"],
                         "大窗口下不该出现上下文上限事件")

    # ---- 未触发保护：wire 载荷与基线逐字节一致 ------------------------------

    def test_untouched_run_sends_identical_payloads_at_any_window(self):
        """不触发保护时，请求内容、次数与顺序必须与同脚本的大窗口基线完全一致。"""
        wide = self.transport(window=200000)
        narrow = self.transport(window=60000)
        wide_bodies = self.normalized([body["messages"] for body in wide["fake"].chat], wide["workspace"])
        narrow_bodies = self.normalized([body["messages"] for body in narrow["fake"].chat], narrow["workspace"])
        self.assertEqual(len(wide_bodies), wide["fake"].parts + 1)
        self.assertEqual(len(narrow_bodies), len(wide_bodies), "请求次数必须一致")
        self.assertEqual(narrow_bodies, wide_bodies, "未触发时请求内容与顺序必须逐项一致")
        self.assertFalse([e for e in narrow["events"] if e["type"] == "context_full"],
                         "窗口够用时不该出现上下文上限事件")
        self.assertFalse(narrow["fake"].summary, "窗口够用时不该有摘要请求")

    # ---- 触发保护：只动被摘要的那段历史 ------------------------------------

    def test_triggered_run_only_rewrites_the_summarized_region(self):
        observed = self.transport(parts=4, size=80, window=24000, mode="auto")
        self.assertTrue(observed["fake"].summary, "窗口吃紧时应真的发起过整理")
        bodies = [self.normalized(body["messages"], observed["workspace"])
                  for body in observed["fake"].chat]
        self.assertGreaterEqual(len(bodies), 3)
        changed = 0
        for before, after in zip(bodies, bodies[1:]):
            if before == after:
                continue
            changed += 1
            if any(is_summary_message(row) for row in after):
                self.assertTrue(self.splice_of(before, after),
                                "跨请求的差异必须只是「一段历史被摘要替换」，其余消息原样保留")
                self.assertIn(before[-1], after, "上一次请求的最后一条消息必须还在工作视图里")
            else:
                self.assertEqual(after[:len(before)], before, "不整理时只能是纯追加")
            self.assertEqual(before[0], after[0], "系统提示（固定前缀）不能被改写")
        self.assertGreaterEqual(changed, 1, "触发保护时至少有一次请求体发生变化")
        for body in observed["fake"].chat:
            self.assertEqual(body.get("model"), MODEL)
            self.assertEqual(body.get("max_tokens"), 2048)

    def test_summary_region_keeps_a_single_closed_group_as_the_floor(self):
        """只剩两组已闭合工具组时也能摘要更早那组，但最近一组必须留在工作视图里。"""
        observed = self.transport(parts=2, size=200, window=24000, mode="auto")
        trace = observed["assistant"]["metadata"]["trace"]
        tool_results = [row for row in trace if row["role"] == "tool"]
        self.assertEqual(len(tool_results), observed["fake"].parts, "原始工具结果一条都不能少")
        self.assertEqual(len(complete_tool_boundaries([r for r in trace if r["role"] != "user"])),
                         len(tool_results))
        self.assertTrue(observed["fake"].summary, "只剩一个较早的闭合组时也应当能整理")
        self.assertTrue(observed["assistant"]["metadata"].get("trace_view"),
                        "整理成功后必须留下可回放的 trace_view")

    # ---- 越界即停：超预算的请求绝不抵达模型 --------------------------------

    def test_guard_stops_before_an_over_budget_request(self):
        observed = self.transport(parts=6, size=400, window=12000, mode="off")
        full = [e for e in observed["events"] if e["type"] == "context_full"]
        self.assertEqual(len(full), 1, "窗口吃紧且无法整理时必须走一次上限收尾")
        payload = full[0]
        self.assertEqual(payload["source"], "in_flight_guard")
        self.assertEqual(payload["margin"], compaction.in_flight_margin(payload["limit"]))
        self.assertGreater(payload["projected"], payload["budget"], "判据是带余量的投影")
        self.assertGreaterEqual(payload["projected"], payload["used"])
        self.assertFalse(payload["compacted"], "没有安全区间时不能声称已整理")
        self.assertIn("calibrated", payload)
        self.assertLess(len(observed["fake"].chat), observed["fake"].parts + 1,
                        "超预算的那次请求绝不能发给模型")
        trace = observed["assistant"]["metadata"]["trace"]
        self.assertEqual(len([row for row in trace if row["role"] == "tool"]),
                         len(observed["fake"].chat), "已完成的工具结果全部保留")
        self.assertEqual(observed["status"], "completed", "宿主侧仍是正常收尾，不是失败")

    def test_guard_notice_distinguishes_partial_results_from_compaction_failure(self):
        from naiba.skills import agent
        self.assertIn("已停止继续调用工具", agent._CONTEXT_LOOP_NOTICE)
        self.assertIn("已完成的工具结果", agent._CONTEXT_LOOP_NOTICE)
        self.assertIn("不是压缩失败", agent._CONTEXT_LOOP_NOTICE)
        self.assertIn("拆小", agent._CONTEXT_LOOP_NOTICE)
        self.assertNotIn("压缩失败", compaction.failure_message("freed_too_small"))


if __name__ == "__main__":
    unittest.main()
